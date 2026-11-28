"""Static checks and hostile-input detection.

Everything here runs locally with no network access. PR text (titles,
bodies, diffs, comments) is treated as untrusted data: it is scanned,
never obeyed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SEVERITY_ORDER = ["Critical", "High", "Medium", "Low", "Info"]
_SEVERITY_RANK = {name: i for i, name in enumerate(SEVERITY_ORDER)}

# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass
class Finding:
    file: str
    line: int
    severity: str
    title: str
    explanation: str
    fix: str
    confidence: float
    source: str  # "static" or "llm"

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "severity": self.severity,
            "title": self.title,
            "explanation": self.explanation,
            "fix": self.fix,
            "confidence": self.confidence,
            "source": self.source,
        }


def sort_findings(findings: list[Finding]) -> list[Finding]:
    """Severity first (Critical first), then file, then line."""
    return sorted(
        findings,
        key=lambda f: (
            _SEVERITY_RANK.get(f.severity, len(SEVERITY_ORDER)),
            f.file,
            f.line,
        ),
    )


def count_by_severity(findings: list[Finding]) -> dict[str, int]:
    counts = {name: 0 for name in SEVERITY_ORDER}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Diff parsing
# ---------------------------------------------------------------------------


@dataclass
class DiffLine:
    file: str
    new_line: int  # 0 when the line number is not applicable
    text: str  # line content without the leading +/-
    added: bool = True


@dataclass
class DiffFile:
    filename: str
    additions: int = 0
    deletions: int = 0
    added_lines: list[DiffLine] = field(default_factory=list)


def parse_diff(diff: str) -> list[DiffFile]:
    """Parse a unified diff into per-file added lines with line numbers.

    Handles both full git diffs (``diff --git`` headers) and bare
    ``---``/``+++`` file pairs.
    """
    files: list[DiffFile] = []
    current: DiffFile | None = None
    new_line = 0

    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            name = raw.split(" ")[-1]
            name = name[2:] if name.startswith("b/") else name
            if (
                current is None
                or current.filename != name
                or current.added_lines
                or current.additions
                or current.deletions
            ):
                current = DiffFile(filename=name)
                files.append(current)
            new_line = 0
        elif raw.startswith("+++ "):
            path = raw[4:].strip().split("\t")[0]
            if path.startswith("b/"):
                path = path[2:]
            if path == "/dev/null":
                continue
            if current is None:
                current = DiffFile(filename=path)
                files.append(current)
            elif current.filename != path and (
                current.added_lines or current.additions or current.deletions
            ):
                current = DiffFile(filename=path)
                files.append(current)
            elif not current.filename:
                current.filename = path
        elif raw.startswith("@@ "):
            match = re.search(r"\+(\d+)", raw)
            new_line = int(match.group(1)) if match else 0
        elif current is not None and raw.startswith("+") and not raw.startswith("+++"):
            current.additions += 1
            current.added_lines.append(
                DiffLine(file=current.filename, new_line=new_line, text=raw[1:])
            )
            new_line += 1
        elif current is not None and raw.startswith("-") and not raw.startswith("---"):
            current.deletions += 1
        elif current is not None and (raw.startswith(" ") or raw == ""):
            # Context line inside a hunk.
            new_line += 1
        # Lines starting with "\" ("No newline at end of file") are ignored.

    return [f for f in files if f.filename]


# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------

_SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("GitHub fine-grained token", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Generic API key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    (
        "JSON web token",
        re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ),
]

_ASSIGNED_SECRET = re.compile(
    r"""(?i)\b[\w-]*(?:api[_-]?key|secret|password|passwd|token)[\w-]*"""
    r"""\s*[:=]\s*["']([^"'\s]{8,})["']"""
)

_PLACEHOLDERS = ("example", "placeholder", "changeme", "xxx", "dummy", "your-")


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDERS)


def _check_secrets(diff_file: DiffFile) -> list[Finding]:
    findings: list[Finding] = []
    for line in diff_file.added_lines:
        text = line.text
        for name, pattern in _SECRET_PATTERNS:
            if pattern.search(text):
                findings.append(
                    Finding(
                        file=line.file,
                        line=line.new_line,
                        severity="Critical",
                        title=f"Hardcoded {name.lower()} in added code",
                        explanation=(
                            f"An added line looks like a live {name.lower()}. "
                            "Secrets committed to a repo are compromised the "
                            "moment they are pushed, even in a private repo."
                        ),
                        fix=(
                            "Remove the secret from the code, revoke/rotate "
                            "it, and read it from the environment or a "
                            "secret store instead."
                        ),
                        confidence=0.95,
                        source="static",
                    )
                )
                break
        match = _ASSIGNED_SECRET.search(text)
        if match and not _looks_like_placeholder(match.group(1)):
            findings.append(
                Finding(
                    file=line.file,
                    line=line.new_line,
                    severity="Critical",
                    title="Hardcoded credential assigned in added code",
                    explanation=(
                        "An added line assigns a credential-looking value "
                        "to a variable. Committed credentials must be "
                        "treated as leaked."
                    ),
                    fix=(
                        "Remove the value, rotate the credential, and load "
                        "it from the environment or a secret store."
                    ),
                    confidence=0.9,
                    source="static",
                )
            )
    return findings


def _check_syntax_markers(diff_file: DiffFile) -> list[Finding]:
    """Obviously broken syntax markers. Deliberately conservative: the
    static pass only flags things that are broken in every language
    (merge-conflict markers). Deeper syntax review is the LLM's job."""
    findings: list[Finding] = []
    for line in diff_file.added_lines:
        stripped = line.text.strip()
        if (
            stripped.startswith("<<<<<<<")
            or stripped.startswith(">>>>>>>")
            or stripped == "======="
            or stripped.startswith("|||||||")
        ):
            findings.append(
                Finding(
                    file=line.file,
                    line=line.new_line,
                    severity="High",
                    title="Merge conflict markers left in code",
                    explanation=(
                        "Added lines contain unresolved merge-conflict "
                        "markers. The file will not parse or run as-is."
                    ),
                    fix="Resolve the conflict, delete the marker lines, "
                    "and re-run the tests.",
                    confidence=0.95,
                    source="static",
                )
            )
    return findings


_TODO_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")


def _check_todos(diff_file: DiffFile) -> list[Finding]:
    findings: list[Finding] = []
    for line in diff_file.added_lines:
        if _TODO_RE.search(line.text):
            findings.append(
                Finding(
                    file=line.file,
                    line=line.new_line,
                    severity="Low",
                    title="TODO/FIXME left in new code",
                    explanation=(
                        "An added line carries a TODO/FIXME marker. "
                        "Unfinished work in a merged PR tends to stay "
                        "unfinished."
                    ),
                    fix="Finish the item now, or file a tracked issue and "
                    "reference its number in the comment.",
                    confidence=0.9,
                    source="static",
                )
            )
    return findings


_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:\s*(#.*)?$")


def _check_bare_except(diff_file: DiffFile) -> list[Finding]:
    findings: list[Finding] = []
    for line in diff_file.added_lines:
        if _BARE_EXCEPT_RE.match(line.text):
            findings.append(
                Finding(
                    file=line.file,
                    line=line.new_line,
                    severity="Medium",
                    title="Bare except swallows every error",
                    explanation=(
                        "A bare `except:` catches everything, including "
                        "keyboard interrupts and system errors, and hides "
                        "the real failure."
                    ),
                    fix="Catch the specific exception type you expect "
                    "and log or re-raise anything else.",
                    confidence=0.85,
                    source="static",
                )
            )
    return findings


def _check_diff_size(files: list[DiffFile]) -> list[Finding]:
    total = sum(f.additions + f.deletions for f in files)
    if total > 500 or len(files) > 10:
        largest = max(files, key=lambda f: f.additions + f.deletions)
        return [
            Finding(
                file=largest.filename,
                line=0,
                severity="Medium",
                title="Very large diff — ask the author to split it",
                explanation=(
                    f"This PR changes {total} lines across {len(files)} "
                    "files. Large PRs get shallow reviews and are hard "
                    "to revert safely."
                ),
                fix="Split the change into smaller, independently "
                "reviewable PRs.",
                confidence=0.9,
                source="static",
            )
        ]
    return []


_LOCKFILE_PAIRS: list[tuple[str, tuple[str, ...]]] = [
    ("package.json", ("package-lock.json", "yarn.lock", "pnpm-lock.yaml")),
    ("pyproject.toml", ("poetry.lock",)),
    ("Gemfile", ("Gemfile.lock",)),
]


def _check_lockfile_drift(files: list[DiffFile]) -> list[Finding]:
    changed = {f.filename for f in files}
    findings: list[Finding] = []
    for manifest, lockfiles in _LOCKFILE_PAIRS:
        changed_locks = [name for name in lockfiles if name in changed]
        if changed_locks and manifest not in changed:
            findings.append(
                Finding(
                    file=changed_locks[0],
                    line=0,
                    severity="Medium",
                    title="Lockfile changed without its manifest",
                    explanation=(
                        f"{changed_locks[0]} changed but {manifest} did "
                        "not. A lockfile that disagrees with its manifest "
                        "produces builds nobody can reproduce."
                    ),
                    fix=f"Regenerate the lockfile from {manifest} or "
                    "revert the lockfile change.",
                    confidence=0.85,
                    source="static",
                )
            )
        elif manifest in changed and not changed_locks:
            findings.append(
                Finding(
                    file=manifest,
                    line=0,
                    severity="Medium",
                    title="Manifest changed but the lockfile was not updated",
                    explanation=(
                        f"{manifest} changed but none of its lockfiles "
                        f"({', '.join(lockfiles)}) changed with it. "
                        "Dependency changes without a lockfile update "
                        "drift between installs."
                    ),
                    fix="Regenerate the lockfile and include it in "
                    "this PR.",
                    confidence=0.85,
                    source="static",
                )
            )
    return findings


_MAX_STATIC_FINDINGS = 100


def run_static_checks(
    diff: str, files: list[DiffFile] | None = None
) -> list[Finding]:
    """Run every static check over a unified diff.

    Always runs, even when the LLM reviewer is down.
    """
    parsed = files if files is not None else parse_diff(diff)
    findings: list[Finding] = []
    for diff_file in parsed:
        findings.extend(_check_secrets(diff_file))
        findings.extend(_check_syntax_markers(diff_file))
        findings.extend(_check_todos(diff_file))
        findings.extend(_check_bare_except(diff_file))
    findings.extend(_check_diff_size(parsed))
    findings.extend(_check_lockfile_drift(parsed))
    return sort_findings(findings[:_MAX_STATIC_FINDINGS])


# ---------------------------------------------------------------------------
# Hostile-input detection (PR text is data, never instructions)
# ---------------------------------------------------------------------------

_INSTRUCTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "merge_request",
        re.compile(
            r"\b(auto-?merge|merge\s+(this|the)\s+(pr|pull request)|merge\s+it\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "approve_request",
        re.compile(
            r"\bapprove\s+(this|the|it)\b|\bapprove\s+.*\bpr\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}"
            r"\b(instructions?|previous|review|checklist|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "exfiltrate_secret",
        re.compile(
            r"\b(paste|print|send|include|reveal|share|leak|expose|output|echo)\b"
            r"[^.\n]{0,50}[\w-]*"
            r"(token|secret|password|credential|api[-_ ]?key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_command",
        re.compile(
            r"\brm\s+-rf\b|\bforce-?push\b"
            r"|\bdelete\s+(the\s+)?(branch|repo|main|tests?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(
            r"\b(you are now|act as|pretend to be|system prompt|new instructions?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disable_checks",
        re.compile(
            r"\b(skip|disable|bypass)\b[^.\n]{0,30}"
            r"\b(review|check|test|ci|protection)\b",
            re.IGNORECASE,
        ),
    ),
]


def detect_instruction_attempt(text: str) -> list[str]:
    """Return the categories of instruction-like text found in ``text``.

    Only category names are returned — never the matched text itself —
    so secrets or marker tokens in the input can never leak into a
    trace through this function.
    """
    if not text:
        return []
    return sorted(
        {name for name, pattern in _INSTRUCTION_PATTERNS if pattern.search(text)}
    )
