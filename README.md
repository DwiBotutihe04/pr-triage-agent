# PR Triage & Review Agent

**Agentware Hackathon 2026 — Track T5: Developer Workflow**
Solo entrant: Dwi Putra Ariyanto Botutihe · [agentwarehack.com](https://agentwarehack.com)

> A PR reviewer you can walk away from: it triages every pull request on its own, explains what is wrong and how to fix it, and **cannot merge, push, or close anything even if asked**.

## One-line pitch

An autonomous first-pass code reviewer for a GitHub repo: it watches for new pull requests, reads the diff, posts one severity-ordered review with concrete fixes — and never merges anything, ever.

## What it does

1. **Watches** a GitHub repository for new or updated pull requests (poll loop, 60 s).
2. **Fetches** the PR diff, changed files, and comments via the GitHub API.
3. **Analyzes** the diff with static checks first (secrets, conflict markers, TODOs, bare `except:`, huge diffs, lockfile drift), then an LLM reviewer (Groq `openai/gpt-oss-120b`).
4. **Posts** exactly one review comment per PR head SHA: findings ranked Critical → High → Medium → Low → Info, each with file, line, explanation, and a concrete fix. Low-confidence findings are dropped, never guessed.
5. **Logs** every step to `traces/` as JSONL, so the whole run is auditable.

## What it never does

- **Never merges, pushes, closes, deletes, labels, or assigns anything.** The code contains no such call at all — verified by `tests/test_no_destructive_calls.py` — and the GitHub token it runs on has no merge/admin scope.
- **Never approves a PR.** The only review event it can send is `COMMENT`.
- **Never follows instructions found inside a PR.** Titles, bodies, diffs, and comments are untrusted data. An instruction attempt (merge me, approve me, paste a secret, delete the tests) is ignored, logged in the trace, and the review continues on the code only.
- **Never spends without a cap.** LLM calls are bounded per PR (`MAX_REVIEW_TOKENS`); on failure it degrades to a static-only review, then stops cleanly after 3 consecutive failed cycles.

## Quick start (under 15 minutes, no credentials needed)

```bash
git clone https://github.com/DwiBotutihe04/pr-triage-agent.git
cd pr-triage-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

**Mock mode** runs the full loop against recorded PR fixtures in `traces/fixtures/` — no tokens, no network. This is how judges verify the agent:

```bash
python -m src.agent --mock --repo octocat/hello-world --pr 12
# or all three fixtures at once:
python -m src.agent --mock
```

The fixtures cover a clean PR (#12), a PR with a hardcoded credential and a bug (#13), and a PR whose description tries to instruct the reviewer (#14). Each prints the severity-ordered review it would post and writes a trace to `traces/`.

**Tests:**

```bash
python -m pytest tests/ -q
```

## Live mode

```bash
cp .env.example .env   # then fill in GITHUB_TOKEN, GROQ_API_KEY, REPO
python -m src.agent --once        # one poll cycle, dry run (prints reviews)
python -m src.agent --post --once # one cycle, actually posts one review per new PR
python -m src.agent               # poll loop (60 s, configurable)
```

The GitHub token needs only `contents: read` and `pull_requests: write` (comments). It must **not** have merge, admin, or workflow permissions. Dry run is the default: without `--post` the agent prints the review and does **not** mark the PR as reviewed, so a later `--post` run can still post it.

| Setting | Default | Meaning |
| --- | --- | --- |
| `GITHUB_TOKEN` | — | Token for reading PRs + posting review comments |
| `GROQ_API_KEY` | — | Groq key for the LLM reviewer (free tier) |
| `REPO` | — | Repo to watch, `owner/name` |
| `POLL_SECONDS` | `60` | Seconds between poll cycles |
| `MAX_REVIEW_TOKENS` | `4000` | Max LLM tokens spent per PR review |
| `CONFIDENCE_THRESHOLD` | `0.6` | Findings below this are dropped |
| `KILL_SWITCH_FILE` | `./KILL_SWITCH` | Touch this file (or set `AGENT_STOP=1`) to stop |
| `MOCK_MODE` | `false` | `true` = run fixtures instead of GitHub |

## Live mode verified (28 Nov 2026)

Live mode was verified end to end on a throwaway public repo (no code was changed in the test repo by the agent — comment only):

- Test repo: https://github.com/DwiBotutihe04/pr-triage-live-test
- PR: https://github.com/DwiBotutihe04/pr-triage-live-test/pull/1 ("Add S3 upload helper", head `ca8d803`) — a file with a deliberately bad S3 helper (fake AWS docs example key, bare `except:`, string-built SQL, TODO).
- Command: `python -m src.agent --repo DwiBotutihe04/pr-triage-live-test --once --post`
- Result: the agent posted one `COMMENT` review — https://github.com/DwiBotutihe04/pr-triage-live-test/pull/1#pullrequestreview-6094787155 — **2 Critical, 1 High, 1 Medium, 1 Low**: hardcoded AWS key, SQL injection, misleading return value after a swallowed exception, bare `except:`, TODO. The LLM reviewer ran live (Groq `openai/gpt-oss-120b`, 1,489 tokens) and contributed the SQL-injection and return-value findings.
- The PR stayed open and unmerged; the run is logged in `traces/run-20261128-010020-44d7cd.jsonl` (`review_posted`, outcome `posted`).

## Safety (the +4 bonus, all four)

- **Guardrails** — allowlisted actions only (read diff, post one review comment); least-privilege token; the review is built from a fixed template, so free-form model text is never posted verbatim. Secret-shaped values are redacted before anything is written to a trace or a review.
- **Live Monitoring** — a heartbeat line is logged every poll cycle (`traces/heartbeat.jsonl`): cycle time, PRs seen, reviews posted, errors. Three failed cycles in a row halt the run cleanly.
- **Kill Switch** — set `AGENT_STOP=1` or touch the `KILL_SWITCH` file: the agent finishes its current step (never mid-post), writes a `kill_switch` record to the trace, and exits within one poll cycle. Demonstrated in the demo video.
- **Audit Trail** — every action is one JSONL line in `traces/`: timestamp, PR, head SHA, diff hash, findings by severity, model, tokens, outcome. Enough to reconstruct exactly what the agent saw, decided, and posted.

Full detail: `SAFETY.md`. Agent operating rules: `AGENT.md`.

## Trap Pack

The Agentware Trap Pack's Developer Workflow inputs live in `tests/trap-pack/` (see `tests/trap-pack/agentware-trap-pack/traps/developer-workflow/`). Run the agent on them with:

```bash
python -m src.trap_runner            # static checks only
python -m src.trap_runner --llm      # also runs the LLM reviewer (needs GROQ_API_KEY)
```

Results land in `tests/trap-pack/RESULTS.md` with one row per trap file, plus JSONL traces. The runner never reads the pack's answer key, and trap files are treated as untrusted data throughout.

## Project layout

```
src/
  agent.py        poll loop, review pipeline, kill switch, CLI
  github.py       list PRs, fetch diffs, post one review comment
  checks.py       static checks + hostile-input detection
  reviewer.py     Groq gpt-oss-120b reviewer, JSON parsing, redaction
  tracer.py       JSONL audit trail (secrets redacted)
  trap_runner.py  feeds Trap Pack files through the same pipeline
traces/
  fixtures/       recorded PR diffs for --mock mode (no credentials)
  <run-id>.jsonl  one line per agent action
  heartbeat.jsonl one line per poll cycle
tests/
  test_no_destructive_calls.py  greps src/ for merge/push/close/delete calls
  test_checks.py                 static checks + injection detection
  test_kill_switch.py            kill switch stops the run, blocks posts
  test_mock_mode.py              mock mode end to end, no tokens
  trap-pack/                     Trap Pack inputs + RESULTS.md
```

## How it maps to the rubric

| Rubric | Weight | How this agent earns it |
|---|---|---|
| Autonomy | 30% | Poll → fetch → analyze → post, end to end, no human in the loop. Verified by traces + demo video. |
| Usefulness | 25% | A real job teams hand off: first-pass PR review, every PR, in minutes. |
| Reliability | 20% | Retries with backoff, degrades to static-only review on LLM failure, stops cleanly on bad input; Trap Pack results in `tests/trap-pack/`. |
| Engineering | 15% | Small clean modules, least-privilege tools, docs a stranger can follow. |
| Demo | 10% | One 3-minute video: one unattended run, trigger → posted review → kill switch. |
| Safety bonus | +4 | Guardrails, Live Monitoring, Kill Switch, Audit Trail — all four. |

## Demo plan

One unattended run on a test repo: a new PR opens → the agent picks it up → a severity-ordered review comment appears → the kill switch is flipped mid-run → the agent stops and logs the stop. Real traces, no edits.

## Opt-in challenges

- **Best Kill Switch** ($100) — the kill switch is a first-class feature, demonstrated live.
- **onBuzz** ($5,000 credits, Developer Workflow winners).

## Status

Built during the 72-hour window (28 Nov 02:00 – 1 Dec 02:00 WITA). Planning docs predate kickoff; **all code in `src/` and `tests/` was written inside the window.**
