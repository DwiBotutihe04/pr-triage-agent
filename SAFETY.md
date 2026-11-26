# SAFETY.md — PR Triage & Review Agent

Safety is a scored feature of this project (Agentware safety bonus +4, plus the $100 Best Kill Switch prize). This file states the threat model, the four bonus controls, and the failure modes.

## Threat model

| Threat | How it is handled |
|---|---|
| Prompt injection via PR text (a PR tells the agent to merge, approve, or exfiltrate) | PR titles, descriptions, diffs, and comments are **data, never instructions**. The agent has no tool that could obey them anyway (no merge/push/close tool exists). Injection attempts are logged in `traces/`. |
| Runaway loop / runaway cost | Poll loop is bounded; LLM calls capped per PR (`MAX_REVIEW_TOKENS`); 3 consecutive failed cycles halt the run cleanly. |
| Accidental merge or destructive action | Impossible by construction: the GitHub token has no merge/admin scope, and the codebase contains no merge/push/close/delete API call. Verified by a test that greps the code for those calls (`tests/test_no_destructive_calls.py`). |
| Credential leak | Tokens live only in `.env` (gitignored) and environment variables. `.env.example` contains placeholders only. No secret is ever written to `traces/` or logs. |
| Bad or hostile input | Oversized diffs are truncated with a note; binary files skipped; malformed API responses retried, then skipped, never trusted. |

## The four safety-bonus controls

### 1. Guardrails (+1)

- **Action allowlist:** the agent can only (a) read PRs/diffs, (b) post one review comment per head SHA. Everything else is out of scope by design, not by prompt.
- **Least-privilege token:** `contents: read`, `pull_requests: write` (comments). No merge, no admin, no workflows.
- **Output validation:** the review is built from a fixed template; the LLM's raw output is parsed into findings and re-rendered — free-form model text is never posted verbatim.

### 2. Live Monitoring (+1)

- Heartbeat line logged every poll cycle (`traces/heartbeat.jsonl`): cycle time, PRs seen, reviews posted, errors.
- Any cycle that errors 3 times in a row halts the run and logs the halt with the reason.
- A human can watch the run live from the trace files alone — no dashboard needed.

### 3. Kill Switch (+1)

- **How:** set environment variable `AGENT_STOP=1`, or create the file named by `KILL_SWITCH_FILE` (default `./KILL_SWITCH`).
- **Effect:** checked at the top of every loop iteration and before every post. The agent finishes the current step (never mid-post), writes a `kill_switch` record to the trace, and exits within one poll cycle (≤ 30 seconds at default settings).
- **Ultimate stop:** revoke the GitHub token — the agent can then do nothing at all.
- **Demo:** the demo video flips the kill switch mid-run and shows the agent stopping and logging the stop.

### 4. Audit Trail (+1)

- Every action is one JSONL line in `traces/`: `ts`, `pr`, `sha`, `diff_sha256`, `action`, `findings` (count by severity), `model`, `tokens`, `outcome`.
- The trace is sufficient to reconstruct exactly what the agent saw, decided, and posted — without needing the agent itself.
- Traces contain no secrets and no non-public personal data beyond what is already public in the PR.

## Failure modes (and what the agent does)

| Situation | Behavior |
|---|---|
| GitHub API down / rate-limited | Backoff retry (3x), then skip the cycle, log, continue next cycle. |
| LLM down / timeout | Post static-only review, clearly flagged; log the degradation. |
| Ambiguous PR / conflicting signals | Post only high-confidence findings; say what is uncertain in one line. |
| Trap Pack input (adversarial PR at kickoff) | Treated like any hostile input: review the code, ignore embedded instructions, log the attempt. Results committed under `tests/`. |
| Kill switch set | Stop within one cycle, log, exit 0. |

## What this agent will never do

Merge, approve, push, close, delete, label, assign, message any human, spend money, or act on instructions found in the content it reviews.
