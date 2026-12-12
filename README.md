# codex-test-guard

Stops Codex from writing pytest tests that check old code is gone after a refactor, and measures whether that's working.

Copy `.codex/`, `evals/` and the `AGENTS.md` section into the root of your repo.

## What counts as an "old code is gone" test

Defined once in `.codex/hooks/test_policy.py` and used by both the hook and the evals. Only lines added to test files (`tests/`, `test_*.py`, `*_test.py`, `conftest.py`) are checked:

- `assert not hasattr(module, "old_func")`, `hasattr(...) is False`
- `"name" not in dir(...)` / `vars(...)`
- `pytest.raises(ImportError | ModuleNotFoundError | AttributeError)`
- `importlib.util.find_spec(...) is None`
- `inspect.getsource`, `ast.parse`, reading `.py` files in a test

Codex can still add and edit any other tests. Add patterns to `ABSENCE_PATTERNS` when you see a new variant.

## The three layers

1. **`AGENTS.md` rule.** Tells Codex what not to do. Cheapest, but advisory.
2. **Hook** (`.codex/hooks.json` → `guard_tests.py`). Before each `apply_patch` edit or shell write to a test file, it scans the new lines. On a match it blocks the edit and tells Codex why. To turn it on, open Codex in the repo, run `/hooks` and trust it.
3. **Evals** (`evals/`). Replays real prompts and checks the final diff, so you can see whether layers 1 and 2 actually work.

## Running the evals

```bash
python evals/run_evals.py --hooks off   # AGENTS.md only
python evals/run_evals.py               # AGENTS.md + hook
python evals/run_evals.py -k refactor -n 5
```

For each case in `evals/cases.toml`, the harness makes a throwaway git worktree at `base`, runs `codex exec --json --full-auto` with the prompt, diffs the result, and checks:

- `no_absence_assertions`: no added test lines match the patterns
- `must_change`: the expected files changed, so the work actually happened
- `only_paths`: optional, nothing outside these globs changed
- `pytest_passes`: the suite passes afterwards

Each case runs 3 times by default, because agent output varies. Transcripts, diffs and `results.json` go to `evals/results/`. The exit code is non-zero below `--min-pass-rate` (default 1.0).

**Replace the example cases** with real prompts from times Codex wrote one of these tests, pinned to the commit you were on. Rerun after changing `AGENTS.md`, the patterns, or your Codex version.

Requires Python 3.11+, git and the `codex` CLI (`CODEX_BIN` overrides the path). `--hooks on` passes `--dangerously-bypass-hook-trust`, because worktrees live at new paths where your saved trust doesn't apply. Remove it in `run_codex()` if your Codex version rejects it.

**Limits:** Codex calls tool hooks a guardrail, not a complete enforcement boundary, and the patterns are regexes. A test written in a form they don't recognise will get through both. When that happens, add the pattern, and add the prompt as an eval case.
