# src/ — empty until kickoff

All project code is written during the 72-hour window (28 Nov 02:00 – 1 Dec 02:00 WITA), per the Agentware rules. Planning docs before kickoff are allowed; code is not.

Planned layout (to be built at kickoff):
- `agent.py` — poll loop, state, kill-switch checks
- `github_client.py` — list PRs, fetch diffs, post one review comment
- `reviewer.py` — static checks + LLM review (Groq gpt-oss-120b)
- `tracer.py` — JSONL audit trail
