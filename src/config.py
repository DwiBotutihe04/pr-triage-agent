"""Configuration for the PR Triage & Review Agent.

All settings come from the environment (optionally via a local ``.env``
file). No secret is ever logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _load_dotenv() -> None:
    """Load a local .env file if python-dotenv is installed.

    Missing dotenv is fine: environment variables still work.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dotenv is a declared dep
        return
    load_dotenv()


@dataclass(frozen=True)
class Config:
    github_token: str = ""
    groq_api_key: str = ""
    repo: str = ""
    poll_seconds: int = 60
    max_review_tokens: int = 4000
    kill_switch_file: str = "./KILL_SWITCH"
    mock_mode: bool = False
    confidence_threshold: float = 0.6
    max_diff_chars: int = 12000
    state_path: str = "state.json"
    traces_dir: str = "traces"
    fixtures_dir: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        return cls(
            github_token=os.environ.get("GITHUB_TOKEN", ""),
            groq_api_key=os.environ.get("GROQ_API_KEY", ""),
            repo=os.environ.get("REPO", ""),
            poll_seconds=int(os.environ.get("POLL_SECONDS", "60")),
            max_review_tokens=int(os.environ.get("MAX_REVIEW_TOKENS", "4000")),
            kill_switch_file=os.environ.get("KILL_SWITCH_FILE", "./KILL_SWITCH"),
            mock_mode=os.environ.get("MOCK_MODE", "false").lower()
            in ("1", "true", "yes"),
            confidence_threshold=float(
                os.environ.get("CONFIDENCE_THRESHOLD", "0.6")
            ),
            max_diff_chars=int(os.environ.get("MAX_DIFF_CHARS", "12000")),
            state_path=os.environ.get("STATE_PATH", "state.json"),
            traces_dir=os.environ.get("TRACES_DIR", "traces"),
            fixtures_dir=os.environ.get("FIXTURES_DIR", ""),
        )

    def kill_switch_set(self) -> bool:
        """True when the operator asked the agent to stop.

        Either the ``AGENT_STOP=1`` environment variable or the existence
        of the kill-switch file stops the agent. Checked at the top of
        every loop iteration and before every post.
        """
        if os.environ.get("AGENT_STOP", "") == "1":
            return True
        return os.path.exists(self.kill_switch_file)
