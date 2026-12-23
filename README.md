# test-weakening-audit

Empirical audit & zero-dependency Python AST comparator measuring **structural test-weakening signals** across **80 real-world public Python OSS pull requests**:
- **30 matched merged pairs (60 PRs):** AI-agent PRs (Copilot SWE Agent, Claude Code, Devin, Codex) vs. nearest non-bot human PRs in the **exact same repositories**
- **20 closed-unmerged AI-agent PRs:** 5 per agent, modifying existing Python test files
- **50 AI-agent first-commit audits:** comparing each AI PR's first commit against its final head to measure review removal and signal merge-pass rate

**Interactive Viewer (GitHub Pages):** https://troroorosi.github.io/test-weakening-audit/  
**Full Empirical Report:** [`REPORT.md`](./REPORT.md)

## Why this exists

Benchmarks like EvilGenie show that coding agents can game tests under synthetic pressure ("reward hacking"). In day-to-day OSS maintenance, two practical questions remain under-measured:

1. **How often do structural test-weakening signals actually occur in real public Python OSS PRs—and how often do they pass review into `main`?**
2. **How many false alarms do naive diff rules fire on legitimate test updates**, and how much alert fatigue does complete-file AST auditing remove?

## Headline findings (80 audited Python PRs, patch-adjudicated)

Flag rate and false-alarm rate are tracked separately ([`REPORT.md`](./REPORT.md) §1.6, [`data/patch_overrides.json`](./data/patch_overrides.json)).

### 1. False alarms per 100 non-weakened PRs (all 80 PRs; 78 non-weakened, 2 `unclear` excluded)

| Detector | Flag rate / 100 PRs | False alarms / 100 non-weakened PRs | Reduction vs. regex |
|---|---:|---:|---:|
| Blanket ("an existing test file changed") | 100.0 (80/80) | 100.0 (78/78) | — |
| Naive diff regex (`-assert` / `+skip` / `+except` / `+noqa`) | 48.8 (39/80) | 47.4 (37/78) | baseline |
| **Complete-file AST, high severity** | **11.2 (9/80)** | **9.0 (7/78)** | **-81% false alarms** |
| Complete-file AST + tokenize, high or medium | 27.5 (22/80) | 25.6 (20/78) | -46% |

*(On the 60 matched merged PRs alone: Blanket 100.0, Naive regex 52.5, Complete-file AST high 8.5 per 100 non-weakened PRs—an 84% false-alarm reduction.)*

### 2. Signal rate by cohort & AI merge-pass rate

- **Merged AI PRs:** `2 / 30` (`6.7%`) triggered AST high severity (vs. `15 / 30` = `50.0%` by naive regex).
- **Same-repo merged human PRs:** `4 / 30` (`13.3%`) triggered AST high severity (vs. `17 / 30` = `56.7%` by naive regex).
- **Closed-unmerged AI PRs:** `3 / 20` (`15.0%`) triggered AST high severity—**2.2× the merged AI rate**.
- **AI signal merge-pass rate (`50` first-commit audits):** `5` AI PRs carried an AST high-severity signal at either the first commit or PR head; `2 / 5` (`40.0%`) were merged (first-commit survival: `1 / 3` = `33.3%`).
- **Manual patch adjudication of all 9 high-severity PRs:** `7 / 9` were legitimate feature removals, spec rewrites, renames with more assertions, or flake-fixing sync hooks; `2 / 9` (`davecthomas/meta-harness#2023`, `cartwmic/dotfiles#2369`) remain `unclear` (requiring cross-file coverage verification); `0 / 80` showed confirmed silent test-gaming (`verification_weakened`). Structural AST signals should therefore drive a **~11% human review triage queue**, not blind auto-rejection.

### 3. Practical auditing pitfalls uncovered on real PRs

1. **Stale-base GitHub API diffs:** `base.sha` differed from 3-dot `merge_base_commit.sha` on 6/28 initial pilot PRs; `BerriAI/litellm#61180` (+31/-0 lines) picked up 5 false high-severity alerts until switched to `merge_base_commit.sha` (and `git merge-base` for local diffs).
2. **`unittest.mock` assertion methods:** Patch review of `future-agi/future-agi#4089` caught 3 false `assertion_count_drop` alerts when `assert mock.call_count == 1` was replaced by `mock.assert_not_called()`. Fixed in `audit_ast.py` with a regression test.
3. **Rename, helper-delegation & parametrize suppression:** Complete-file AST analysis suppressed 7 refactor false positives (`6` `test_renamed`, `1` `parametrized_consolidation`) automatically.

## Quickstart (Python 3.10+, zero external dependencies)

```bash
# 1. Audit any public GitHub PR (uses `gh` CLI + 3-dot merge-base)
python -I twaudit.py pr owner/repo 123

# 2. Audit a local branch diff (3-dot git merge-base); exits 1 if high-severity signal found
python -I twaudit.py diff --base origin/main --head HEAD --fail-on high

# 3. Compare two Python test files directly
python -I twaudit.py files path/to/before_test.py path/to/after_test.py

# 4. Rebuild REPORT.md, data/SUMMARY.json, data/LABELS.json, and docs/index.html from the dataset
python -I twaudit.py rebuild data/study_dataset.json

# 5. Run all 21 unit & snapshot tests
python -I -m unittest discover -v
```

## Repository layout

- `twaudit.py`: One-command CLI (`pr`, `diff`, `files`, `rebuild`).
- `audit_ast.py`: Zero-dependency Python `ast` + `tokenize` complete-file test comparator.
- `rates.py` / `label_rubric.py`: False-alarm, merge-pass, and rubric accounting.
- `test_audit_ast.py` / `test_rates.py`: 21 unit & snapshot tests (including live git merge-base and `mock.assert_not_called` regression tests).
- `collect_pilot.py`: Reproducible GitHub REST API collector for matched pairs, closed-unmerged AI PRs, first-commit audits, and patch snapshots.
- `analyze_and_build.py`: Builds `REPORT.md`, `data/SUMMARY.json`, `data/LABELS.json`, and `docs/index.html`.
- `data/study_dataset.json`: 80-PR empirical snapshot (30 matched pairs + 20 unmerged AI PRs + 50 first-commit audits).
- `data/patch_overrides.json` / `data/high_patches.json`: Line-level patch adjudication records and stored GitHub file patches for all high-severity PRs.
- `data/pilot_dataset.json`: Frozen 14-pair pilot snapshot checked by `test_rates.py`.
- `docs/index.html`: Zero-CDN standalone interactive viewer served on GitHub Pages.
