"""GitHub API client — read-only except for one review-comment call.

The only write this module can perform is ``post_review``: a single
``COMMENT``-event review on a pull request. There is no other write
call in this file, by design. See ``tests/test_no_destructive_calls.py``.
"""

from __future__ import annotations

import time

import requests

BASE_URL = "https://api.github.com"


class GitHubError(Exception):
    """The GitHub API could not serve a request."""


class GitHubClient:
    """Minimal GitHub client: list PRs, fetch diffs, post one review."""

    def __init__(
        self, token: str = "", timeout: int = 30, max_retries: int = 3
    ) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "application/vnd.github+json", "User-Agent": "pr-triage-agent/0.1"}
        )
        if token:
            self.session.headers.update({"Authorization": f"Bearer {token}"})
        self.timeout = timeout
        self.max_retries = max_retries

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.request(
                    method, url, timeout=self.timeout, **kwargs
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(min(2**attempt, 30))
                    continue
                raise GitHubError(
                    f"request failed after {self.max_retries} tries: {exc}"
                ) from exc
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < self.max_retries:
                    wait = response.headers.get("Retry-After")
                    time.sleep(
                        int(wait)
                        if str(wait).isdigit()
                        else min(2**attempt, 30)
                    )
                    continue
                raise GitHubError(
                    f"GitHub API returned HTTP {response.status_code} for {url}"
                )
            if response.status_code >= 400:
                raise GitHubError(
                    f"GitHub API returned HTTP {response.status_code} for "
                    f"{url}: {response.text[:200]}"
                )
            return response
        raise GitHubError(f"request failed: {last_error}")

    def list_open_prs(self, repo: str) -> list[dict]:
        """List open pull requests: number, title, body, head SHA."""
        response = self._request(
            "GET",
            f"{BASE_URL}/repos/{repo}/pulls",
            params={"state": "open", "per_page": 100},
        )
        prs = []
        for item in response.json():
            prs.append(
                {
                    "number": item["number"],
                    "title": item.get("title", ""),
                    "body": item.get("body") or "",
                    "head_sha": (item.get("head") or {}).get("sha", ""),
                    "html_url": item.get("html_url", ""),
                }
            )
        return prs

    def get_pr_diff(self, repo: str, number: int) -> str:
        """Fetch the unified diff of a pull request."""
        response = self._request(
            "GET",
            f"{BASE_URL}/repos/{repo}/pulls/{number}",
            headers={"Accept": "application/vnd.github.diff"},
        )
        return response.text

    def list_pr_files(self, repo: str, number: int) -> list[dict]:
        """List the files changed by a pull request."""
        response = self._request(
            "GET",
            f"{BASE_URL}/repos/{repo}/pulls/{number}/files",
            params={"per_page": 100},
        )
        return [
            {
                "filename": item.get("filename", ""),
                "status": item.get("status", ""),
                "additions": item.get("additions", 0),
                "deletions": item.get("deletions", 0),
            }
            for item in response.json()
        ]

    def list_issue_comments(self, repo: str, number: int) -> list[str]:
        """Read the comment bodies on a pull request (data, never orders)."""
        response = self._request(
            "GET",
            f"{BASE_URL}/repos/{repo}/issues/{number}/comments",
            params={"per_page": 100},
        )
        return [str(item.get("body") or "") for item in response.json()]

    def post_review(
        self, repo: str, number: int, body: str, commit_id: str
    ) -> dict:
        """Post one review comment on a pull request.

        This is the agent's only write operation. ``event`` is always
        ``COMMENT``: the agent never approves or requests changes.
        """
        response = self._request(
            "POST",
            f"{BASE_URL}/repos/{repo}/pulls/{number}/reviews",
            json={"body": body, "event": "COMMENT", "commit_id": commit_id},
        )
        return response.json()
