# traces/ — run logs land here

- `<run-id>.jsonl` — one JSONL line per agent action (see AGENT.md for fields).
- `heartbeat.jsonl` — one line per poll cycle (live monitoring).
- `fixtures/` — recorded PR diffs for `--mock` mode (no credentials needed).

No secrets are ever written to traces/.
