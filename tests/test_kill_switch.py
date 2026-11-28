"""Tests for the kill switch (SAFETY.md control #3)."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import Agent  # noqa: E402
from src.config import Config  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeGitHub:
    """Records posts; never touches the network."""

    def __init__(self):
        self.posts = []

    def list_open_prs(self, repo):
        return []

    def post_review(self, repo, number, body, commit_id):
        self.posts.append((repo, number, body, commit_id))
        return {"id": 1}


def _config(tmp_path, **overrides):
    kwargs = {
        "repo": "octocat/hello-world",
        "traces_dir": str(tmp_path / "traces"),
        "state_path": str(tmp_path / "state.json"),
        "kill_switch_file": str(tmp_path / "KILL_SWITCH"),
    }
    kwargs.update(overrides)
    return Config(**kwargs)


def test_kill_switch_env_var(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STOP", "1")
    assert _config(tmp_path).kill_switch_set() is True
    monkeypatch.setenv("AGENT_STOP", "0")
    assert _config(tmp_path).kill_switch_set() is False
    monkeypatch.delenv("AGENT_STOP", raising=False)
    assert _config(tmp_path).kill_switch_set() is False


def test_kill_switch_file(tmp_path):
    config = _config(tmp_path)
    assert config.kill_switch_set() is False
    (tmp_path / "KILL_SWITCH").write_text("stop\n", encoding="utf-8")
    assert config.kill_switch_set() is True


def test_loop_stops_on_kill_switch_and_logs_it(tmp_path):
    (tmp_path / "KILL_SWITCH").write_text("stop\n", encoding="utf-8")
    agent = Agent(_config(tmp_path), github=FakeGitHub())
    assert agent.run_loop(post=False) == 0
    traces = list((tmp_path / "traces").glob("run-*.jsonl"))
    assert len(traces) == 1
    actions = [
        json.loads(line)["action"]
        for line in traces[0].read_text(encoding="utf-8").splitlines()
    ]
    assert "kill_switch" in actions


def test_post_blocked_when_kill_switch_set(tmp_path):
    fixture = json.loads(
        (REPO_ROOT / "traces" / "fixtures" / "pr-12-clean.json").read_text(
            encoding="utf-8"
        )
    )
    (tmp_path / "KILL_SWITCH").write_text("stop\n", encoding="utf-8")
    fake = FakeGitHub()
    agent = Agent(_config(tmp_path), github=fake)
    pr = {
        "number": fixture["number"],
        "title": fixture["title"],
        "body": fixture["body"],
        "head_sha": fixture["head_sha"],
        "diff": fixture["diff"],
        "comments": [],
    }
    result = agent.process_pr(pr, post=True)
    assert result["outcome"] == "killed"
    assert fake.posts == []
