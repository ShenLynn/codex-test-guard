#!/usr/bin/env python3
"""PreToolUse hook: block tests that check old code is gone.

Codex can add and edit tests freely. What gets blocked is a test file change
whose NEW lines assert an implementation detail is absent, e.g.
    assert not hasattr(pricing, "old_discount")
    with pytest.raises(ImportError): import app.legacy
    assert "old_func" not in inspect.getsource(module)
Patterns live in test_policy.py (shared with the evals).

Blocking = exit code 2 with the reason on stderr; Codex shows it to the agent.
"""
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # keep __pycache__ out of the repo/diffs
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_policy import absence_findings, is_test_path, parse_patch  # noqa: E402

ADVICE = (
    "Tests must check observable behaviour (inputs -> outputs, side effects, errors from the "
    "public API), never that old code, names or modules are gone. If the refactor kept "
    "behaviour the same, the existing tests already prove it; don't add a test for the removal."
)


def block(where: str, hits: list[str]) -> int:
    print(f"[test-guard] Blocked test in {where} that checks old code is gone:\n  - "
          + "\n  - ".join(hits) + f"\n{ADVICE}", file=sys.stderr)
    return 2


def check_patch(patch: str) -> int:
    for f in parse_patch(patch):
        if is_test_path(f["path"]):
            hits = absence_findings(f["added"])
            if hits:
                return block(f["path"], hits)
    return 0


# Shell writes into test files (heredocs, echo >>, python -c ...). Best effort:
# if the command targets a test file, scan the whole command text.
_TARGET = re.compile(r"(?:>>?|tee(?:\s+-a)?)\s*['\"]?([^\s'\";|&]+)")


def check_bash(command: str) -> int:
    targets = [t for t in _TARGET.findall(command) if is_test_path(t)]
    if not targets:
        return 0
    hits = absence_findings(command.splitlines())
    return block(targets[0], hits) if hits else 0


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0  # never break the session over a bad payload
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if isinstance(cmd, list):
        cmd = " ".join(cmd)
    tool = data.get("tool_name", "")
    if tool == "apply_patch":
        return check_patch(cmd)
    if tool == "Bash":
        return check_bash(cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
