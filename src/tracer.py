"""JSONL audit trail.

Every action the agent takes is one JSON line in ``traces/``. Secrets
are redacted before anything is written, so a trace can never leak a
credential the agent happened to see in a diff.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone

_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
]


def redact(value):
    """Recursively replace secret-shaped values with ``[REDACTED]``."""
    if isinstance(value, str):
        out = value
        for pattern in _SECRET_PATTERNS:
            out = pattern.sub("[REDACTED]", out)
        return out
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


class TraceLogger:
    """Appends JSONL records to ``traces/<run-id>.jsonl`` and heartbeats
    to ``traces/heartbeat.jsonl``."""

    def __init__(self, traces_dir: str) -> None:
        self.traces_dir = traces_dir
        os.makedirs(traces_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self.run_id = f"run-{stamp}-{secrets.token_hex(3)}"
        self.path = os.path.join(traces_dir, f"{self.run_id}.jsonl")
        self.heartbeat_path = os.path.join(traces_dir, "heartbeat.jsonl")

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _write(self, path: str, record: dict) -> None:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(redact(record), ensure_ascii=False) + "\n")

    def log(self, action: str, **fields) -> None:
        record = {"ts": self._now(), "action": action}
        record.update(fields)
        self._write(self.path, record)

    def heartbeat(self, **fields) -> None:
        record = {"ts": self._now(), "action": "heartbeat"}
        record.update(fields)
        self._write(self.heartbeat_path, record)
