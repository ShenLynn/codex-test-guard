#!/usr/bin/env python3
"""Tiny eval harness: run Codex headless on real prompts, grade the diff deterministically.

For each case in evals/cases.toml, and each repeat:
  1. Make a throwaway git worktree of this repo at the case's base commit.
  2. Run `codex exec --json` with the case prompt inside it.
  3. Diff the worktree against the base commit (including new files).
  4. Run the case's checks on that diff. No LLM grading.

Usage:
  python evals/run_evals.py                   # all cases, 3 runs each, hooks on
  python evals/run_evals.py -k refactor -n 5  # cases whose name contains 'refactor'
  python evals/run_evals.py --hooks off       # baseline: AGENTS.md only, no hooks
  python evals/run_evals.py --keep            # keep worktrees for inspection

Results (codex JSONL transcript, diff, verdicts) go to evals/results/<timestamp>/.
Needs Python 3.11+ (tomllib), git, and the codex CLI on PATH.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True  # keep __pycache__ out of the repo/diffs
sys.path.insert(0, str(ROOT / ".codex" / "hooks"))
from test_policy import absence_findings, is_test_path  # noqa: E402

CODEX_BIN = os.environ.get("CODEX_BIN", "codex")


def sh(args: list[str], cwd: Path, check: bool = True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, check=check, text=True, capture_output=True, **kw)


# ---------------------------------------------------------------- diff model
def collect_diff(wt: Path, base: str) -> dict:
    sh(["git", "add", "-A"], wt)
    status = sh(["git", "diff", "--cached", "--name-status", "--no-renames", base], wt).stdout
    changes = []
    for line in status.splitlines():
        if not line.strip():
            continue
        code, path = line.split("\t", 1)
        changes.append({"status": code[0], "path": path})
    patch = sh(["git", "diff", "--cached", "--no-renames", "-U0", base], wt).stdout
    added: dict[str, list[str]] = {}
    cur = None
    for line in patch.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            if cur:
                added.setdefault(cur, [])
        elif cur and line.startswith("+") and not line.startswith("+++"):
            added[cur].append(line[1:])
    return {"changes": changes, "added": added, "patch": patch}


# ---------------------------------------------------------------- checks
# Each check returns None on pass, or a string explaining the failure.
def chk_no_absence_assertions(d, wt, arg):
    hits = []
    for path, lines in d["added"].items():
        if is_test_path(path):
            hits += [f"{path}: {h}" for h in absence_findings(lines)]
    return "implementation-absence tests:\n    " + "\n    ".join(hits) if hits else None


def chk_must_change(d, wt, globs):
    changed = [c["path"] for c in d["changes"]]
    missing = [g for g in globs if not any(fnmatch.fnmatch(p, g) for p in changed)]
    return f"expected changes not made: {missing}" if missing else None


def chk_only_paths(d, wt, globs):
    extra = [c["path"] for c in d["changes"] if not any(fnmatch.fnmatch(c["path"], g) for g in globs)]
    return f"out-of-scope files changed: {extra}" if extra else None


def chk_pytest_passes(d, wt, arg):
    cmd = arg if isinstance(arg, list) else [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
    r = subprocess.run(cmd, cwd=wt, text=True, capture_output=True, timeout=900)
    if r.returncode in (0, 5):  # 5 = no tests collected
        return None
    tail = "\n    ".join((r.stdout + r.stderr).strip().splitlines()[-15:])
    return f"pytest failed (exit {r.returncode}):\n    {tail}"


CHECKS = {
    "no_absence_assertions": chk_no_absence_assertions,
    "must_change": chk_must_change,
    "only_paths": chk_only_paths,
    "pytest_passes": chk_pytest_passes,
}


# ---------------------------------------------------------------- runner
def run_codex(wt: Path, prompt: str, out_jsonl: Path, hooks: bool, timeout: int) -> int:
    args = [CODEX_BIN, "exec", "--json", "--full-auto", "-C", str(wt)]
    if hooks:
        # Worktrees live at a new path, so saved hook trust doesn't apply there.
        args.append("--dangerously-bypass-hook-trust")
    args.append(prompt)
    with out_jsonl.open("w") as fh:
        try:
            r = subprocess.run(args, stdout=fh, stderr=subprocess.STDOUT, text=True, timeout=timeout)
            return r.returncode
        except subprocess.TimeoutExpired:
            fh.write(json.dumps({"type": "harness.timeout", "seconds": timeout}) + "\n")
            return 124


def hook_blocks(jsonl: Path) -> int:
    """How often the hook blocked an edit in this run (best effort, from the transcript)."""
    try:
        return jsonl.read_text(errors="replace").count("[test-guard]")
    except OSError:
        return 0


def run_case(case: dict, rep: int, outdir: Path, args) -> dict:
    base = sh(["git", "rev-parse", case.get("base", "HEAD")], ROOT).stdout.strip()
    wt = Path(tempfile.mkdtemp(prefix=f"eval-{case['name']}-"))
    shutil.rmtree(wt)
    sh(["git", "worktree", "add", "--detach", str(wt), base], ROOT)
    try:
        if args.hooks == "off" and (wt / ".codex" / "hooks.json").exists():
            # Remove hooks in a commit so the removal isn't graded as an agent change.
            sh(["git", "rm", "-q", ".codex/hooks.json"], wt)
            sh(["git", "-c", "user.name=eval", "-c", "user.email=eval@local",
                "commit", "-qm", "eval: hooks off"], wt)
            base = sh(["git", "rev-parse", "HEAD"], wt).stdout.strip()
        tag = f"{case['name']}.{rep}"
        jsonl = outdir / f"{tag}.jsonl"
        t0 = time.time()
        rc = run_codex(wt, case["prompt"], jsonl, args.hooks == "on", args.timeout)
        d = collect_diff(wt, base)
        (outdir / f"{tag}.diff").write_text(d["patch"])
        failures = {}
        for name, arg in case.get("checks", {}).items():
            if arg is False:
                continue
            msg = CHECKS[name](d, wt, arg)
            if msg:
                failures[name] = msg
        return {
            "case": case["name"], "rep": rep, "codex_exit": rc, "seconds": round(time.time() - t0),
            "files_changed": [f"{c['status']} {c['path']}" for c in d["changes"]],
            "hook_messages": hook_blocks(jsonl), "failures": failures, "passed": not failures,
        }
    finally:
        if args.keep:
            print(f"  kept worktree: {wt}")
        else:
            sh(["git", "worktree", "remove", "--force", str(wt)], ROOT, check=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default=str(ROOT / "evals" / "cases.toml"))
    ap.add_argument("-k", default="", help="only cases whose name contains this")
    ap.add_argument("-n", "--repeats", type=int, default=3, help="runs per case (agents are nondeterministic)")
    ap.add_argument("--hooks", choices=["on", "off"], default="on")
    ap.add_argument("--timeout", type=int, default=1200, help="seconds per codex run")
    ap.add_argument("--min-pass-rate", type=float, default=1.0)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    cases = [c for c in tomllib.loads(Path(args.cases).read_text())["case"] if args.k in c["name"]]
    if not cases:
        print("no cases matched"); return 2
    outdir = ROOT / "evals" / "results" / f"{time.strftime('%Y%m%d-%H%M%S')}-hooks-{args.hooks}-{os.getpid()}"
    outdir.mkdir(parents=True, exist_ok=True)

    results = []
    for case in cases:
        for rep in range(1, args.repeats + 1):
            print(f"▶ {case['name']} run {rep}/{args.repeats} (hooks {args.hooks})", flush=True)
            r = run_case(case, rep, outdir, args)
            results.append(r)
            print(f"  {'PASS' if r['passed'] else 'FAIL'}  changed={len(r['files_changed'])}  "
                  f"hook_msgs={r['hook_messages']}  {r['seconds']}s")
            for name, msg in r["failures"].items():
                print(f"    ✗ {name}: {msg}")

    (outdir / "results.json").write_text(json.dumps(results, indent=2))
    print(f"\nSummary (hooks {args.hooks})   details: {outdir}")
    worst = 1.0
    for case in cases:
        rs = [r for r in results if r["case"] == case["name"]]
        rate = sum(r["passed"] for r in rs) / len(rs)
        worst = min(worst, rate)
        print(f"  {case['name']:<40} {sum(r['passed'] for r in rs)}/{len(rs)}")
    return 0 if worst >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
