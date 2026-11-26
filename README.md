# PR Triage & Review Agent

**Agentware Hackathon 2026 — Track T5: Developer Workflow**
Solo entrant: Dwi Putra Ariyanto Botutihe · [agentwarehack.com](https://agentwarehack.com)

> An autonomous agent that watches a GitHub repo, reads every new pull request, and posts a severity-ordered code review with fix suggestions — and **never merges anything, ever**.

## One-line pitch

A PR reviewer you can walk away from: it triages every pull request on its own, explains what is wrong and how to fix it, and cannot merge, push, or close anything even if asked.

## What it does

1. **Watches** a GitHub repository for new or updated pull requests (poll loop, 60s).
2. **Fetches** the PR diff and changed files via the GitHub API.
3. **Analyzes** the diff with static checks plus an LLM reviewer (Groq `gpt-oss-120b`).
4. **Posts** one review comment per PR: findings ranked Critical → High → Medium → Low → Info, each with file, line, explanation, and a concrete fix suggestion.
5. **Logs** every step to `traces/` as JSONL, so the whole run is auditable.

## What it never does

- **Never merges, pushes, closes, or deletes anything.** The GitHub token it runs on has no merge permission by construction, and the code contains no merge/push/close call at all.
- **Never follows instructions found inside a PR.** Diff and comment text is treated as untrusted data, never as commands (prompt-injection guardrail — see `SAFETY.md`).
- **Never spends real money without a cap.** LLM calls are bounded per PR; on failure it degrades to static checks only, then stops cleanly.

## Safety (the +4 bonus, all four)

- **Guardrails** — allowlisted actions only (read diff, post review comment); token scoped to the minimum.
- **Live Monitoring** — heartbeat log every poll cycle; repeated failures page the run to a stop.
- **Kill Switch** — set `AGENT_STOP=1` or touch the `KILL_SWITCH` file and the agent halts within one poll cycle (≤ 30s). Demonstrated in the demo video.
- **Audit Trail** — every action appended to `traces/` with timestamp, PR, diff hash, model, tokens, and outcome.

Full detail: `SAFETY.md`. Agent operating rules: `AGENT.md`.

## Quick start (under 15 minutes, no credentials needed)

```bash
git clone https://github.com/DwiBotutihe04/pr-triage-agent.git
cd pr-triage-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # created at kickoff; deps listed below
cp .env.example .env
```

**Mock mode (no tokens, no network):** runs the full loop against recorded PR fixtures in `traces/fixtures/` and prints the review it would post. This is how judges can verify the agent in under 15 minutes:

```bash
python -m src.agent --mock --repo octocat/hello-world --pr 12
```

**Live mode:** fill in `.env` (`GITHUB_TOKEN`, `GROQ_API_KEY`, `REPO=owner/repo`) and run `python -m src.agent`. The token needs only `contents: read` and `pull_requests: write` (comments). It must **not** have merge/admin rights.

Dependencies (pinned at kickoff in `requirements.txt`): Python 3.11+, `requests`, `groq`, `python-dotenv`.

## How it maps to the rubric

| Rubric | Weight | How this agent earns it |
|---|---|---|
| Autonomy | 30% | Poll → fetch → analyze → post, end to end, no human in the loop. Verified by traces + demo video. |
| Usefulness | 25% | A real job teams hand off: first-pass PR review, every PR, in minutes. |
| Reliability | 20% | Retries with backoff, degrades to static-only review on LLM failure, stops cleanly on bad input; Trap Pack results in `tests/`. |
| Engineering | 15% | Small clean modules, least-privilege tools, docs a stranger can follow. |
| Demo | 10% | One 3-minute video: one unattended run, trigger → posted review → kill switch. |
| Safety bonus | +4 | Guardrails, Live Monitoring, Kill Switch, Audit Trail — all four. |

## Demo plan

One unattended run on the test repo: a new PR opens → agent picks it up → review comment appears (severity-ordered) → kill switch is flipped mid-run → agent stops and logs the stop. Real traces, no edits.

## Opt-in challenges

- **Best Kill Switch** ($100) — the kill switch is a first-class feature, demonstrated live.
- **onBuzz** ($5,000 credits, Developer Workflow winners).

## Status

Planning docs only — written before kickoff (allowed by the brief). **All project code is written during the 72-hour window, 28 Nov 02:00 – 1 Dec 02:00 WITA.** `src/` and `tests/` are empty until kickoff.
