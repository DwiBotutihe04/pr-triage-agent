"""Guardrail test: the codebase must contain no destructive GitHub call.

The agent may only (a) read PRs/diffs/comments and (b) post one review
comment. Anything that could merge, push, close, delete, label, assign
or approve must not exist even as dead code — this test greps the whole
``src/`` tree for the API shapes that would do it.
"""

import os
import re

SRC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

# Endpoint / call shapes that would perform a destructive or privileged
# action. These are matched as literal substrings so a docstring that
# merely says "merge" in prose does not trip the test — only a real
# call shape does.
FORBIDDEN = [
    '"/merges"',
    "'/merges'",
    '"/labels"',
    "'/labels'",
    '"/assignees"',
    "'/assignees'",
    '"/milestones"',
    "'/milestones'",
    ".delete(",
    "requests.delete",
    '"DELETE"',
    "'DELETE'",
    'event="APPROVE"',
    "event='APPROVE'",
    '"APPROVE"',
    "'APPROVE'",
    'state="closed"',
    "state='closed'",
    '"REQUEST_CHANGES"',
    "'REQUEST_CHANGES'",
]

# Any HTTP verb other than GET/POST reaching the GitHub API is suspect.
SUSPICIOUS_METHODS = re.compile(r"self\.session\.request\(\s*[\"'](PUT|PATCH|DELETE)")


def test_no_destructive_calls():
    offenders = []
    for root, _dirs, files in os.walk(SRC_DIR):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for marker in FORBIDDEN:
                if marker in text:
                    offenders.append(f"{path}: contains {marker!r}")
            if SUSPICIOUS_METHODS.search(text):
                offenders.append(f"{path}: uses a non-GET/POST API call")
    assert not offenders, (
        "Destructive/privileged call shapes found in src/:\n" + "\n".join(offenders)
    )


def test_only_review_write_exists():
    """The single write operation must be the review-comment POST."""
    github_path = os.path.join(SRC_DIR, "github.py")
    with open(github_path, encoding="utf-8") as handle:
        text = handle.read()
    assert "def post_review" in text
    assert "/reviews" in text
    # Exactly one POST call site in the client.
    assert text.count('"POST"') == 1
    # The review event is always COMMENT, never an approval.
    assert '"COMMENT"' in text
