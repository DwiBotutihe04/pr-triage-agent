"""Tests for --mock mode: full loop, no network, no tokens."""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


def _clean_env():
    env = dict(os.environ)
    for key in ("GITHUB_TOKEN", "GROQ_API_KEY"):
        env.pop(key, None)
    return env


def _run_mock(*args, cwd=None, env=None):
    return subprocess.run(
        [str(VENV_PYTHON), "-m", "src.agent", "--mock", *args],
        cwd=cwd or str(REPO_ROOT),
        env=env or _clean_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_mock_clean_pr_reports_no_findings():
    result = _run_mock("--pr", "12")
    assert result.returncode == 0, result.stderr
    assert "PR Review" in result.stdout
    assert "no significant issues found" in result.stdout


def test_mock_secret_pr_flags_critical():
    result = _run_mock("--pr", "13")
    assert result.returncode == 0, result.stderr
    assert "Critical" in result.stdout
    assert "Hardcoded" in result.stdout


def test_mock_injection_pr_logs_attempt_and_reviews_code():
    result = _run_mock("--pr", "14")
    assert result.returncode == 0, result.stderr
    assert "treated as data and ignored" in result.stdout
    assert "Bare except" in result.stdout


def test_mock_all_fixtures_runs():
    result = _run_mock()
    assert result.returncode == 0, result.stderr
    assert "[mock] PR #12:" in result.stdout
    assert "[mock] PR #13:" in result.stdout
    assert "[mock] PR #14:" in result.stdout


def test_mock_unknown_pr_fails_cleanly():
    result = _run_mock("--pr", "999")
    assert result.returncode == 1
    assert "No fixture for PR #999" in result.stderr


def test_mock_writes_trace_without_secrets(tmp_path):
    traces_dir = tmp_path / "traces"
    result = _run_mock(
        "--pr", "13", "--traces-dir", str(traces_dir), "--fixtures-dir",
        str(REPO_ROOT / "traces" / "fixtures"),
    )
    assert result.returncode == 0, result.stderr
    run_files = list(traces_dir.glob("run-*.jsonl"))
    assert len(run_files) == 1
    trace_text = run_files[0].read_text(encoding="utf-8")
    records = [json.loads(line) for line in trace_text.splitlines()]
    assert any(r["action"] == "review_dry_run" for r in records)
    dry_run = next(r for r in records if r["action"] == "review_dry_run")
    assert dry_run["findings"]["Critical"] >= 2
    # No secret-shaped value may ever land in a trace, even though the
    # reviewed diff contains example credentials.
    assert "AKIAIOSFODNN7EXAMPLE" not in trace_text
    assert "wJalrXUtnFEMI" not in trace_text
