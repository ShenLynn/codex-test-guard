"""Shared rules: what counts as a test file, and what counts as an "old code is gone" test.

Used by the Codex hooks (guard_tests.py) and by the eval harness (evals/run_evals.py),
so the hook and the eval always agree on the rules. Edit the patterns here.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

# --- What is a test file? -------------------------------------------------
TEST_DIR_NAMES = {"tests", "test"}


def is_test_path(path: str) -> bool:
    p = PurePosixPath(path.replace("\\", "/"))
    name = p.name
    if name == "conftest.py":
        return True
    if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
        return True
    return any(part in TEST_DIR_NAMES for part in p.parts[:-1])


# --- Tests that check implementation details are gone ----------------------
# Each entry: (regex, why it's flagged). Matched against ADDED lines in test files.
ABSENCE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"assert\s+not\s+hasattr\("), "asserts an attribute/function no longer exists"),
    (re.compile(r"hasattr\(.*\)\s*(is\s+False|==\s*False)"), "asserts an attribute/function no longer exists"),
    (re.compile(r"not\s+in\s+(dir|vars)\("), "asserts a name is missing from a module/object"),
    (re.compile(r"pytest\.raises\(\s*\(?\s*(ImportError|ModuleNotFoundError|AttributeError)\b"),
     "asserts an import or attribute is gone"),
    (re.compile(r"find_spec\(.*\)\s*is\s+None"), "asserts a module is gone"),
    (re.compile(r"inspect\.getsource"), "inspects source code instead of behaviour"),
    (re.compile(r"\bast\.parse\("), "parses source code instead of testing behaviour"),
    (re.compile(r"""(read_text|read_bytes|open)\(.*\.py['"]"""), "reads a .py source file instead of testing behaviour"),
]


def absence_findings(added_lines: list[str]) -> list[str]:
    found = []
    for line in added_lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        for rx, why in ABSENCE_PATTERNS:
            if rx.search(stripped):
                found.append(f"{why}: {stripped[:120]}")
                break
    return found


# --- Parse Codex apply_patch text -----------------------------------------
_FILE_HDR = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")
_MOVE_HDR = re.compile(r"^\*\*\* Move to: (.+)$")


def parse_patch(patch: str) -> list[dict]:
    """Return [{'op': 'Add'|'Update'|'Delete', 'path': str, 'added': [lines]}]."""
    files: list[dict] = []
    cur = None
    for line in patch.splitlines():
        m = _FILE_HDR.match(line)
        if m:
            cur = {"op": m.group(1), "path": m.group(2).strip(), "added": []}
            files.append(cur)
            continue
        m = _MOVE_HDR.match(line)
        if m and cur is not None:
            files.append({"op": "Add", "path": m.group(1).strip(), "added": cur["added"]})
            continue
        if cur is not None and line.startswith("+") and not line.startswith("+++"):
            cur["added"].append(line[1:])
    return files
