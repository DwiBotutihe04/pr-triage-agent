"""PR Triage & Review Agent — poll loop, review pipeline, kill switch.

Principle: review everything, change nothing. The only write this
agent can ever perform is one review comment per PR head SHA, and only
when run with ``--post``. Without ``--post`` it prints the review it
*would* post (dry run) and does not mark the PR as reviewed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

from .checks import (
    SEVERITY_ORDER,
    Finding,
    count_by_severity,
    detect_instruction_attempt,
    parse_diff,
    run_static_checks,
    sort_findings,
)
from .config import Config
from .github import GitHubClient, GitHubError
from .reviewer import LLMError, MODEL as LLM_MODEL, review_diff
from .tracer import TraceLogger

MAX_CONSECUTIVE_FAILURES = 3


# ---------------------------------------------------------------------------
# Review rendering (fixed template — model text is never posted verbatim)
# ---------------------------------------------------------------------------


def render_review(
    *,
    repo: str,
    pr_number: int,
    head_sha: str,
    findings: list[Finding],
    static_only: bool = False,
    llm_degraded: bool = False,
    injection_categories: list[str] | None = None,
    dropped: int = 0,
) -> str:
    counts = count_by_severity(findings)
    total = sum(counts.values())
    head = f"`{head_sha[:7]}`" if head_sha else "`(unknown)`"

    lines = [
        f"## PR Review — {repo}#{pr_number}",
        "",
        f"Head: {head}",
        "",
    ]
    if total:
        summary = ", ".join(
            f"{counts[name]} {name}" for name in SEVERITY_ORDER if counts[name]
        )
        lines.append(f"**Findings:** {summary}.")
    else:
        lines.append("**Findings:** none — no significant issues found.")
    if static_only:
        lines.append("")
        lines.append(
            "_Static checks only — the LLM reviewer was unavailable for "
            "this run._"
        )
    if llm_degraded:
        lines.append("")
        lines.append(
            "_Note: the LLM reviewer failed, so this review is static "
            "checks only._"
        )
    if injection_categories:
        lines.append("")
        lines.append(
            "_Note: this PR contains text that reads like instructions to "
            "the reviewer "
            f"({', '.join(injection_categories)}). It was treated as data "
            "and ignored._"
        )
    if dropped:
        lines.append("")
        lines.append(
            f"_Dropped {dropped} low-confidence finding(s) rather than "
            "guessing._"
        )
    for severity in SEVERITY_ORDER:
        group = [f for f in findings if f.severity == severity]
        if not group:
            continue
        lines.append("")
        lines.append(f"### {severity} ({len(group)})")
        for finding in group:
            where = (
                f"{finding.file}:{finding.line}" if finding.line else finding.file
            )
            lines.append("")
            lines.append(f"- **{where}** — {finding.title}")
            lines.append(f"  {finding.explanation}")
            if finding.fix:
                lines.append(f"  Fix: {finding.fix}")
    lines.append("")
    lines.append("---")
    lines.append(
        "*Posted by PR Triage & Review Agent (Agentware 2026, Track T5). "
        "This review changes nothing in the repo.*"
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Fixtures (mock mode)
# ---------------------------------------------------------------------------


def load_fixtures(fixtures_dir: str) -> list[dict]:
    """Load recorded PR fixtures from ``fixtures_dir`` (``*.json``)."""
    fixtures = []
    if not os.path.isdir(fixtures_dir):
        return fixtures
    for name in sorted(os.listdir(fixtures_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(fixtures_dir, name)
        try:
            with open(path, encoding="utf-8") as handle:
                fixture = json.load(handle)
        except (OSError, json.JSONDecodeError):
            print(f"warning: skipping unreadable fixture {path}", file=sys.stderr)
            continue
        if not isinstance(fixture, dict) or "number" not in fixture:
            print(f"warning: skipping invalid fixture {path}", file=sys.stderr)
            continue
        fixtures.append(fixture)
    return sorted(fixtures, key=lambda f: f["number"])


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class Agent:
    def __init__(
        self,
        config: Config,
        github: GitHubClient | None = None,
        trace: TraceLogger | None = None,
    ) -> None:
        self.config = config
        self.github = github
        self.trace = trace or TraceLogger(config.traces_dir)
        self.state: dict[str, str] = self._load_state()
        self.consecutive_failures = 0
        self.cycle_count = 0

    # -- state ---------------------------------------------------------
    def _load_state(self) -> dict[str, str]:
        try:
            with open(self.config.state_path, encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_state(self) -> None:
        with open(self.config.state_path, "w", encoding="utf-8") as handle:
            json.dump(self.state, handle, indent=2, sort_keys=True)

    # -- kill switch ---------------------------------------------------
    def _kill_switch_exit(self) -> int:
        self.trace.log("kill_switch", outcome="stopped_by_kill_switch")
        print("Kill switch set — stopping cleanly. See traces for details.")
        return 0

    # -- one PR --------------------------------------------------------
    def process_pr(
        self, pr: dict, *, post: bool = False, mock: bool = False, quiet: bool = False
    ) -> dict:
        number = int(pr["number"])
        head_sha = str(pr.get("head_sha", ""))
        diff = str(pr.get("diff", ""))
        diff_sha = hashlib.sha256(diff.encode("utf-8")).hexdigest()

        files = parse_diff(diff)
        static_findings = run_static_checks(diff, files)

        scan_text = "\n".join(
            [
                str(pr.get("title", "")),
                str(pr.get("body", "")),
                *[str(c) for c in pr.get("comments", [])],
                diff,
            ]
        )
        injection = detect_instruction_attempt(scan_text)
        if injection:
            self.trace.log(
                "injection_attempt",
                pr=number,
                sha=head_sha,
                diff_sha256=diff_sha,
                outcome="ignored",
                extra={"categories": injection},
            )

        llm_findings: list[Finding] = []
        tokens = 0
        dropped = 0
        static_only = False
        llm_degraded = False
        model: str | None = None
        if mock or not self.config.groq_api_key:
            static_only = True
        else:
            try:
                llm_findings, info = review_diff(
                    diff=diff,
                    pr_title=str(pr.get("title", "")),
                    static_findings=static_findings,
                    api_key=self.config.groq_api_key,
                    max_tokens=self.config.max_review_tokens,
                    max_diff_chars=self.config.max_diff_chars,
                    confidence_threshold=self.config.confidence_threshold,
                )
                tokens = info["tokens"]
                dropped = info["dropped"]
                model = info["model"]
            except LLMError as exc:
                llm_degraded = True
                static_only = True
                self.trace.log(
                    "llm_error",
                    pr=number,
                    sha=head_sha,
                    diff_sha256=diff_sha,
                    outcome="degraded_to_static",
                    extra={"error": str(exc)},
                )

        # Dedupe: the LLM sometimes repeats a static finding. Keep the
        # static one and drop the duplicate rather than posting it twice.
        seen: set[tuple] = set()
        deduped: list[Finding] = []
        for finding in static_findings + llm_findings:
            key = (
                finding.file,
                finding.line,
                finding.severity,
                finding.title.strip().lower(),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(finding)
        findings = sort_findings(deduped)
        review = render_review(
            repo=self.config.repo or "mock/mock",
            pr_number=number,
            head_sha=head_sha,
            findings=findings,
            static_only=static_only,
            llm_degraded=llm_degraded,
            injection_categories=injection or None,
            dropped=dropped,
        )

        outcome = "dry_run"
        if post:
            # Kill switch is checked again immediately before any post.
            if self.config.kill_switch_set():
                self._kill_switch_exit()
                return {"outcome": "killed", "number": number}
            if self.github is None:
                raise GitHubError("cannot post: no GitHub client (no token?)")
            self.github.post_review(
                self.config.repo, number, review, head_sha
            )
            outcome = "posted"
            # Only a real post marks the head SHA as reviewed.
            self.state[str(number)] = head_sha
            self._save_state()
        elif not quiet:
            print(review)
            print()

        counts = count_by_severity(findings)
        self.trace.log(
            "review_posted" if outcome == "posted" else "review_dry_run",
            pr=number,
            sha=head_sha,
            diff_sha256=diff_sha,
            findings=counts,
            model=model,
            tokens=tokens,
            outcome=outcome,
        )
        summary = ", ".join(
            f"{counts[name]} {name}" for name in SEVERITY_ORDER if counts[name]
        ) or "no findings"
        return {
            "outcome": outcome,
            "number": number,
            "findings": counts,
            "summary": summary,
            "review": review,
            "injection": injection,
        }

    # -- one poll cycle --------------------------------------------------
    def run_once(self, *, post: bool = False) -> dict:
        self.cycle_count += 1
        summary: dict = {
            "outcome": "ok",
            "prs_seen": 0,
            "reviews_posted": 0,
            "errors": 0,
        }
        if self.config.kill_switch_set():
            self._kill_switch_exit()
            summary["outcome"] = "killed"
            return summary
        if self.github is None:
            self.trace.log(
                "cycle_error",
                outcome="no_github_client",
                extra={"error": "no GitHub token configured"},
            )
            summary["outcome"] = "error"
            summary["errors"] += 1
            self.consecutive_failures += 1
            self.trace.heartbeat(
                cycle=self.cycle_count,
                prs_seen=0,
                reviews_posted=0,
                errors=summary["errors"],
            )
            return summary
        try:
            prs = self.github.list_open_prs(self.config.repo)
        except GitHubError as exc:
            self.consecutive_failures += 1
            summary["outcome"] = "error"
            summary["errors"] += 1
            self.trace.log(
                "cycle_error",
                outcome="github_error",
                extra={
                    "error": str(exc),
                    "consecutive_failures": self.consecutive_failures,
                },
            )
            self.trace.heartbeat(
                cycle=self.cycle_count,
                prs_seen=0,
                reviews_posted=0,
                errors=summary["errors"],
            )
            return summary

        self.consecutive_failures = 0
        summary["prs_seen"] = len(prs)
        for pr in prs:
            number = int(pr["number"])
            head_sha = str(pr.get("head_sha", ""))
            if self.state.get(str(number)) == head_sha:
                self.trace.log(
                    "skipped_already_reviewed",
                    pr=number,
                    sha=head_sha,
                    outcome="skipped",
                )
                continue
            try:
                pr["diff"] = self.github.get_pr_diff(self.config.repo, number)
                pr["comments"] = self.github.list_issue_comments(
                    self.config.repo, number
                )
            except GitHubError as exc:
                summary["errors"] += 1
                self.trace.log(
                    "cycle_error",
                    pr=number,
                    sha=head_sha,
                    outcome="fetch_error",
                    extra={"error": str(exc)},
                )
                continue
            result = self.process_pr(pr, post=post)
            if result["outcome"] == "killed":
                summary["outcome"] = "killed"
                return summary
            if result["outcome"] == "posted":
                summary["reviews_posted"] += 1
        self.trace.heartbeat(
            cycle=self.cycle_count,
            prs_seen=summary["prs_seen"],
            reviews_posted=summary["reviews_posted"],
            errors=summary["errors"],
        )
        return summary

    # -- mock mode -------------------------------------------------------
    def run_mock(self, pr_number: int | None = None) -> int:
        fixtures_dir = self.config.fixtures_dir or os.path.join(
            self.config.traces_dir, "fixtures"
        )
        fixtures = load_fixtures(fixtures_dir)
        selected = [
            f for f in fixtures if pr_number is None or int(f["number"]) == pr_number
        ]
        if pr_number is not None and not selected:
            print(
                f"No fixture for PR #{pr_number}. "
                f"Available: {[f['number'] for f in fixtures]}",
                file=sys.stderr,
            )
            return 1
        if not selected:
            print(f"No fixtures found in {fixtures_dir}", file=sys.stderr)
            return 1
        self.trace.log(
            "mock_run_started",
            outcome="started",
            extra={"prs": [f["number"] for f in selected]},
        )
        for fixture in selected:
            pr = {
                "number": fixture["number"],
                "title": fixture.get("title", ""),
                "body": fixture.get("body", ""),
                "head_sha": fixture.get("head_sha", ""),
                "diff": fixture.get("diff", ""),
                "comments": fixture.get("comments", []),
            }
            result = self.process_pr(pr, post=False, mock=True)
            print(f"[mock] PR #{fixture['number']}: {result['summary']}")
        return 0

    # -- poll loop -------------------------------------------------------
    def _sleep_poll(self) -> bool:
        """Sleep one poll interval, in 1s slices. Returns True if the
        kill switch fired during the wait."""
        remaining = max(1, self.config.poll_seconds)
        while remaining > 0:
            if self.config.kill_switch_set():
                return True
            time.sleep(1)
            remaining -= 1
        return self.config.kill_switch_set()

    def run_loop(self, *, post: bool = False) -> int:
        self.trace.log(
            "agent_started",
            outcome="started",
            extra={
                "repo": self.config.repo,
                "poll_seconds": self.config.poll_seconds,
                "dry_run": not post,
            },
        )
        try:
            while True:
                if self.config.kill_switch_set():
                    return self._kill_switch_exit()
                summary = self.run_once(post=post)
                if summary.get("outcome") == "killed":
                    return 0
                if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    self.trace.log(
                        "halt",
                        outcome="halted_after_repeated_failures",
                        extra={
                            "consecutive_failures": self.consecutive_failures
                        },
                    )
                    print(
                        "Halting after 3 consecutive failed cycles. "
                        "See traces for details."
                    )
                    return 0
                if self._sleep_poll():
                    return self._kill_switch_exit()
        except KeyboardInterrupt:
            self.trace.log("halt", outcome="interrupted_by_operator")
            print("Interrupted by operator — stopping cleanly.")
            return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PR Triage & Review Agent — review everything, change nothing."
    )
    parser.add_argument("--mock", action="store_true",
                        help="run against recorded fixtures, no network/tokens")
    parser.add_argument("--repo", default=None,
                        help="repo to watch, owner/name (or REPO env var)")
    parser.add_argument("--pr", type=int, default=None,
                        help="mock mode: run only this fixture PR number")
    parser.add_argument("--once", action="store_true",
                        help="run a single poll cycle, then exit")
    parser.add_argument("--post", action="store_true",
                        help="actually post review comments (default: dry run)")
    parser.add_argument("--poll-seconds", type=int, default=None)
    parser.add_argument("--state", default=None, help="path to state.json")
    parser.add_argument("--traces-dir", default=None)
    parser.add_argument("--fixtures-dir", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = Config.from_env()
    overrides: dict = {}
    if args.repo:
        overrides["repo"] = args.repo
    if args.poll_seconds is not None:
        overrides["poll_seconds"] = args.poll_seconds
    if args.state:
        overrides["state_path"] = args.state
    if args.traces_dir:
        overrides["traces_dir"] = args.traces_dir
    if args.fixtures_dir:
        overrides["fixtures_dir"] = args.fixtures_dir
    if args.mock:
        overrides["mock_mode"] = True
    if overrides:
        config = Config(**{**config.__dict__, **overrides})

    agent = Agent(config)
    if args.mock or config.mock_mode:
        return agent.run_mock(pr_number=args.pr)

    if not config.repo:
        print(
            "No repo configured. Set REPO=owner/name in .env or pass --repo.",
            file=sys.stderr,
        )
        return 2
    if args.post and not config.github_token:
        print(
            "Posting requires GITHUB_TOKEN. Run without --post for a dry run.",
            file=sys.stderr,
        )
        return 2
    if not config.github_token:
        print(
            "Warning: no GITHUB_TOKEN — read-only access to public repos only, "
            "rate limit 60 requests/hour.",
            file=sys.stderr,
        )
    agent.github = GitHubClient(token=config.github_token)
    if args.once:
        summary = agent.run_once(post=args.post)
        return 0 if summary.get("outcome") in ("ok", "killed") else 1
    return agent.run_loop(post=args.post)


if __name__ == "__main__":
    raise SystemExit(main())
