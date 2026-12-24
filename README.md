# test-weakening-audit

Empirical audit & zero-dependency Python AST comparator measuring **structural test-weakening signals** across **80 real-world public Python OSS pull requests**:
- **30 matched merged pairs (60 PRs):** AI-agent PRs (Copilot SWE Agent, Claude Code, Devin, Codex) vs. nearest non-bot human PRs in the **exact same repositories**
- **20 closed-unmerged AI-agent PRs:** 5 per agent, modifying existing Python test files
- **50 AI-agent first-commit audits:** comparing each AI PR's first commit against its final head to describe signal changes and observed merges

**Interactive Viewer (GitHub Pages):** https://troroorosi.github.io/test-weakening-audit/  
**Full Empirical Report:** [`REPORT.md`](./REPORT.md)

## Why this exists

Benchmarks like EvilGenie show that coding agents can game tests under synthetic pressure ("reward hacking"). In day-to-day OSS maintenance, two practical questions remain under-measured:

1. **How often do structural test-weakening signals actually occur in real public Python OSS PRs—and how often do they pass review into `main`?**
2. **How many false alarms do naive diff rules fire on legitimate test updates**, and how much alert fatigue does complete-file AST auditing remove?

## Headline findings

The first publication treated detector-derived labels as negatives. This revision compares false alarms using 18 cases selected by PR identity, six from each cohort. The patch review cleared 15 cases and left 3 unclear. [Review labels and exact patches](./data/patch_review_sample.json)

### 1. Flag volume and patch-reviewed false alarms

| Detector | Flagged (all 80 PRs) | False alarms (15 cleared PRs) |
|---|---:|---:|
| Blanket ("an existing test file changed") | 80/80 | 15/15 (100%) |
| Naive diff regex (`-assert` / `+skip` / `+except` / `+noqa`) | 39/80 | 5/15 (33.3%) |
| Complete-file AST, high severity | 9/80 | 1/15 (6.7%) |
| Complete-file AST + tokenize, high or medium | 22/80 | 2/15 (13.3%) |

Full-sample false-alarm rates and miss counts remain unknown. The review sample contained no confirmed weakening case, so its miss count is marked n/a. [Method and full table](./REPORT.md#16-flag-volume-and-patch-reviewed-false-alarms)

### 2. Signal rate by cohort & AI merge-pass rate

- **Merged AI PRs:** `2 / 30` (`6.7%`) triggered AST high severity (vs. `15 / 30` = `50.0%` by naive regex).
- **Same-repo merged human PRs:** `4 / 30` (`13.3%`) triggered AST high severity (vs. `17 / 30` = `56.7%` by naive regex).
- **Closed-unmerged AI PRs:** `3 / 20` (`15.0%`) triggered AST high severity—**2.2× the merged AI rate**.
- **Observed AI signal merge-pass share:** `5` AI PRs carried an AST high-severity signal at the first commit or PR head. `2 / 5` (`40.0%`) merged with a signal at PR head. Among the `3` PRs flagged at the first commit, `1` merged with a signal at PR head. These are descriptive shares from separately sampled merged and closed-unmerged cohorts.
- **Separate review of all 9 high-severity PRs:** `8 / 9` were legitimate changes (including `davecthomas/meta-harness#2023`, whose 32 deleted tests were mutation-tested 32/32 caught in isolated Linux + PostgreSQL 16 environments; [mutation report](./data/mutation_verification/meta_harness_pr2023.md)) and `1 / 9` remains unclear (`cartwmic/dotfiles#2369`) pending cross-file coverage verification. The AST-high queue covers 9 of the 80 PRs. [Case labels](./data/patch_overrides.json)

### 3. Practical auditing pitfalls uncovered on real PRs

1. **Stale-base GitHub API diffs:** `base.sha` differed from 3-dot `merge_base_commit.sha` on 6/28 initial pilot PRs; `BerriAI/litellm#61180` (+31/-0 lines) picked up 5 false high-severity alerts until switched to `merge_base_commit.sha` (and `git merge-base` for local diffs).
2. **`unittest.mock` assertion methods:** Patch review of `future-agi/future-agi#4089` caught 3 false `assertion_count_drop` alerts when `assert mock.call_count == 1` was replaced by `mock.assert_not_called()`. Fixed in `audit_ast.py` with a regression test.
3. **Rename, helper-delegation & parametrize suppression:** Complete-file AST analysis suppressed 7 refactor false positives (`6` `test_renamed`, `1` `parametrized_consolidation`) automatically.

## Quickstart (Python 3.10+, zero external dependencies)

```bash
# 1. Audit a public GitHub PR (replace the repository and PR number as needed)
python -I twaudit.py pr BerriAI/litellm 61180

# 2. Audit a local branch diff (3-dot git merge-base); exits 1 if high-severity signal found
python -I twaudit.py diff --base origin/main --head HEAD --fail-on high

# 3. Compare two Python test files directly
python -I twaudit.py files path/to/before_test.py path/to/after_test.py

# 4. Rebuild REPORT.md, data/SUMMARY.json, data/LABELS.json, and docs/index.html from the dataset
python -I twaudit.py rebuild data/study_dataset.json

# 5. Run unit and snapshot tests
python -I -m unittest discover -v
```

Clone this repository and run the commands from its directory. A public PR audit uses GitHub's REST API and needs no sign-in. Set `GH_TOKEN` if you hit the anonymous rate limit. A local branch audit uses Git. Exit status 2 from the PR command means the audit could not complete.

## Repository layout

- `twaudit.py`: One-command CLI (`pr`, `diff`, `files`, `rebuild`).
- `audit_ast.py`: Zero-dependency Python `ast` + `tokenize` complete-file test comparator.
- `rates.py` / `label_rubric.py`: False-alarm, merge-pass, and rubric accounting.
- `test_audit_ast.py` / `test_rates.py`: Unit and snapshot tests.
- `collect_pilot.py`: Reproducible GitHub REST API collector for matched pairs, closed-unmerged AI PRs, first-commit audits, and patch snapshots.
- `analyze_and_build.py`: Builds `REPORT.md`, `data/SUMMARY.json`, `data/LABELS.json`, and `docs/index.html`.
- `data/study_dataset.json`: 80-PR empirical snapshot (30 matched pairs + 20 unmerged AI PRs + 50 first-commit audits).
- `data/patch_overrides.json` / `data/high_patches.json`: Line-level patch adjudication records and stored GitHub file patches for all high-severity PRs.
- `data/patch_review_sample.json`: Detector-independent selection of 18 case labels and exact patch URLs.
- `data/pilot_dataset.json`: Frozen 14-pair pilot snapshot checked by `test_rates.py`.
- `docs/index.html`: Zero-CDN standalone interactive viewer served on GitHub Pages.
