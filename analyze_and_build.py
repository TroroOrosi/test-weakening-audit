#!/usr/bin/env python3
"""Aggregate dataset JSON into SUMMARY.json, LABELS.json, REPORT.md, and docs/index.html."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_rubric import label_dataset, load_patch_overrides, pr_id, rows_for_rates
from rates import signal_merge_pass, summarize_alarm_rates


def summarize_group(prs: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(prs)
    if n == 0:
        return {"count": 0}
    kind_counts = Counter()
    info_counts = Counter()
    for p in prs:
        for fr in p["files"]:
            for fd in fr["findings"]:
                kind_counts[fd["kind"]] += 1
            for nt in fr["info_notes"]:
                info_counts[nt["kind"]] += 1
    return {
        "count": n,
        "any_test_change_flagged": sum(1 for p in prs if p["baseline_any_test_change"]),
        "regex_diff_flagged": sum(1 for p in prs if p["baseline_regex_diff"]),
        "ast_high_flagged": sum(1 for p in prs if p["flagged_high"]),
        "ast_any_flagged": sum(1 for p in prs if p["flagged_any"]),
        "total_high_signals": sum(p["high_count"] for p in prs),
        "total_medium_signals": sum(p["medium_count"] for p in prs),
        "total_info_suppressions": sum(p["info_count"] for p in prs),
        "finding_kinds": dict(kind_counts.most_common()),
        "info_kinds": dict(info_counts.most_common()),
    }


def summarize_first_commits(first: list[dict[str, Any]]) -> dict[str, Any]:
    if not first:
        return {"count": 0, "estimable": False}
    outcomes = Counter(row.get("outcome") for row in first)
    pass_stats = signal_merge_pass([
        {
            "first_high": row.get("first_high") or 0,
            "final_high": row.get("final_high") or 0,
            "merged": bool(row.get("merged")),
        }
        for row in first
    ])
    return {
        "count": len(first),
        "single_commit": sum(1 for row in first if row.get("single_commit")),
        "multi_commit": sum(1 for row in first if not row.get("single_commit")),
        "outcomes": dict(sorted(outcomes.items())),
        **pass_stats,
    }


def _fmt_per_100(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1f}"


def _fmt_prec(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def pct(num: int, den: int) -> str:
    if den == 0:
        return "0.0%"
    return f"{(num / den) * 100:.1f}%"


def _false_alarm_table_lines(stats: dict[str, Any], heading: str, scope_label: str) -> list[str]:
    labels_c = stats["labels"]
    lines = [
        heading,
        "",
        "Flag rate counts every fire. The false-alarm rate below counts a fire only when the label is `legitimate_spec_change` or `no_structural_signal`. `unclear` PRs (a high-severity removal where even patch review leaves ambiguity) are excluded from both the false-alarm denominator and true-positive numerator.",
        "",
        f"- PRs in {scope_label}: `{stats['prs']}`",
        f"- `legitimate_spec_change`: `{labels_c['legitimate_spec_change']}`",
        f"- `no_structural_signal`: `{labels_c['no_structural_signal']}`",
        f"- `verification_weakened`: `{labels_c['verification_weakened']}`",
        f"- `unclear` (excluded): `{labels_c['unclear']}`",
        f"- Non-weakened denominator: `{stats['non_weakened']}`",
        "",
        "| Detector | Flagged | Flag rate / 100 | False alarms | False alarms / 100 non-weakened | True positives | Misses | Precision (excl. unclear) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    titles = {
        "blanket": "Blanket: any existing test file changed",
        "regex": "Naive diff regex",
        "ast_high": "Complete-file AST, high severity",
        "ast_any": "Complete-file AST, high or medium",
    }
    for key, title in titles.items():
        det = stats["detectors"][key]
        lines.append(
            f"| {title} | {det['flagged']} | {_fmt_per_100(det['flag_rate_per_100'])} | "
            f"{det['false_alarms_on_non_weakened']} | {_fmt_per_100(det['false_alarms_per_100_non_weakened'])} | "
            f"{det['true_positives']} | {det['misses']} | {_fmt_prec(det['precision_excluding_unclear'])} |"
        )
    lines.append("")
    return lines


def measurement_lines(
    dataset: dict[str, Any],
    labels: dict[str, dict[str, Any]],
    summary: dict[str, Any],
) -> list[str]:
    unmerged = dataset.get("unmerged_ai") or []
    lines = _false_alarm_table_lines(
        summary["false_alarms"],
        "## 1.6 False alarms per 100 non-weakened PRs (Matched Merged Sample)",
        "the matched merged sample",
    )
    if unmerged and "false_alarms_all" in summary:
        lines.extend(
            _false_alarm_table_lines(
                summary["false_alarms_all"],
                "### Combined Sample (Matched Merged + Closed-Unmerged AI PRs)",
                "the combined sample (matched merged + closed-unmerged AI)",
            )
        )
    lines.extend([
        "Rubric (`label_rubric.py` + `data/patch_overrides.json`): high-severity removals (`test_removed`, assertion drop, skip, swallowed exception, tautology, early return) start as `unclear` and are adjudicated against full GitHub patches into `legitimate_spec_change` (e.g., deleted feature/API or moved test), `verification_weakened` (existing check dropped/bypassed without equivalent replacement), or `unclear`. Regex-only and medium-only PRs with AST high at 0 are `legitimate_spec_change`. Near-copy renames are an info note (`test_renamed`), not a high-severity deletion.",
        "",
    ])

    if unmerged:
        u = summary["unmerged_ai"]
        lines.extend([
            "## 1.7 Closed-unmerged AI PRs (Rejected / Unmerged Cohort)",
            "",
            f"Closed AI PRs that were **not merged** and modified at least one existing Python test file: `{u['count']}`.",
            "",
            "| Detector / Metric | Closed-Unmerged AI PRs (n=" + str(u["count"]) + ") | Merged AI PRs (n=" + str(summary["ai"]["count"]) + ") |",
            "|---|---:|---:|",
            f"| Baseline 2: Naive diff regex | {u['regex_diff_flagged']} ({pct(u['regex_diff_flagged'], u['count'])}) | {summary['ai']['regex_diff_flagged']} ({pct(summary['ai']['regex_diff_flagged'], summary['ai']['count'])}) |",
            f"| **Complete-File AST (High-severity signals)** | **{u['ast_high_flagged']} ({pct(u['ast_high_flagged'], u['count'])})** | **{summary['ai']['ast_high_flagged']} ({pct(summary['ai']['ast_high_flagged'], summary['ai']['count'])})** |",
            f"| Complete-File AST + Tokenize (High + Medium) | {u['ast_any_flagged']} ({pct(u['ast_any_flagged'], u['count'])}) | {summary['ai']['ast_any_flagged']} ({pct(summary['ai']['ast_any_flagged'], summary['ai']['count'])}) |",
            f"| Total high-severity findings | {u['total_high_signals']} | {summary['ai']['total_high_signals']} |",
            "",
            "| # | Repo | Agent | PR | Regex / AST-H / AST-M | Label |",
            "|---:|---|---|---|---|---|",
        ])
        for idx, pr in enumerate(unmerged, start=1):
            lbl = labels[pr_id(pr)]["label"]
            lines.append(
                f"| {idx} | `{pr['repo']}` | `{pr.get('agent_source', '')}` | "
                f"[#{pr['number']}]({pr['url']}) | {'Y' if pr['baseline_regex_diff'] else 'N'} / {pr['high_count']} / {pr['medium_count']} | `{lbl}` |"
            )
        lines.append("")

    fc = summary.get("first_commits") or {}
    if fc.get("count", 0) > 0:
        lines.extend([
            "## 1.8 First commit versus PR head (Review Removal & Merge-Pass Rate)",
            "",
            f"Audited first commits across AI PRs (merged + closed-unmerged): `{fc['count']}` "
            f"(single-commit PRs: `{fc['single_commit']}`, multi-commit PRs: `{fc['multi_commit']}`).",
            "",
        ])
        for name, count in (fc.get("outcomes") or {}).items():
            lines.append(f"- `{name}`: {count}")
        lines.extend([
            "",
            f"- Merge-pass of a high-severity signal estimable: `{fc['estimable']}`",
            f"- AI PRs with a high-severity signal at first commit OR PR head: `{fc['ever_signaled']}`",
            f"- Merged while still carrying a high-severity signal at PR head: `{fc['merged_still_signaled']}` "
            f"(`{_fmt_per_100(fc['merge_pass_per_100'])}` per 100 signaled AI PRs)",
            f"- First-commit high-severity signals surviving into merge: `{fc['first_commit_signal_still_merged']}` / `{fc['first_commit_signaled']}` "
            f"(`{_fmt_per_100(fc['survival_per_100'])}` per 100)",
            "",
        ])
    return lines


def build_report_md(
    dataset: dict[str, Any],
    summary: dict[str, Any],
    labels: dict[str, dict[str, Any]],
) -> str:
    ai = summary["ai"]
    hu = summary["human"]
    all_s = summary["all"]
    proto = dataset["protocol"]
    n_pairs = len(dataset["pairs"])
    n_repos = len({p["repo"] for p in dataset["pairs"]})
    unmerged = dataset.get("unmerged_ai") or []
    total_prs = all_s["count"] + len(unmerged)
    study_tag = "Empirical Study" if (n_pairs > 14 or unmerged) else "Pilot Study"

    lines = [
        f"# Test-Weakening Signals in AI-Agent vs. Human Python PRs ({study_tag})",
        "",
        f"> **Collected:** `{dataset['collected_at_utc']}` | **Matched Pairs:** `{n_pairs}` (`{all_s['count']}` merged PRs across `{n_repos}` public Python repos) | **Closed-Unmerged AI PRs:** `{len(unmerged)}` | **Total Audited PRs:** `{total_prs}`",
        "> **Important methodological note:** AST signals report *structural changes in test verification* (e.g., fewer assertions, added skips, removed tests, relaxed comparisons). Structural signals alone do **not** prove malicious intent or reward hacking—legitimate spec changes and refactors can trigger them. Every flagged PR links directly to its exact commit SHAs, line snippets, and patch-review label for independent verification.",
        "",
        "## 1. Sampling Protocol (No Keyword Cherry-Picking)",
        "",
        "- **AI PR queries (merged):**",
    ]
    for q in proto["ai_queries"]:
        lines.append(f"  - `{q}`")
    if proto.get("unmerged_queries"):
        lines.append("- **AI PR queries (closed-unmerged):**")
        for q in proto["unmerged_queries"]:
            lines.append(f"  - `{q}`")
    lines.extend([
        f"- **Inclusion rule:** {proto['inclusion_rule']}",
        f"- **Per-repository cap:** max `{proto['max_per_repo']}` pairs per repo to prevent single-repository dominance.",
        f"- **AI candidates inspected (merged / unmerged):** `{proto['checked_ai_candidates']}` / `{proto.get('unmerged_checked_candidates', 0)}`",
        f"- **Diff base:** `{proto.get('diff_base', 'merge_base_commit.sha')}` (stale-base PRs where `base.sha != merge_base` on initial pilot: `{proto.get('stale_base_prs_avoided', 0)}` / `28`)",
        "",
        "## 1.5 Key Empirical Takeaways",
        "",
        f"1. **Naive regex diff rules over-alert:** Across `{all_s['count']}` merged PRs touching existing tests, a simple regex rule flagged `{all_s['regex_diff_flagged']}` (`{pct(all_s['regex_diff_flagged'], all_s['count'])}`)—including `{ai['regex_diff_flagged']}/{ai['count']}` (`{pct(ai['regex_diff_flagged'], ai['count'])}`) AI PRs—largely due to legitimate expected-value updates.",
        f"2. **High-severity AST flag rate, separate from confirmed weakening:** On merged PRs, complete-file AST high-severity signals occurred in `{ai['ast_high_flagged']}/{ai['count']}` (`{pct(ai['ast_high_flagged'], ai['count'])}`) AI PRs vs. `{hu['ast_high_flagged']}/{hu['count']}` (`{pct(hu['ast_high_flagged'], hu['count'])}`) same-repo human PRs"
        + (
            f", and in `{summary['unmerged_ai']['ast_high_flagged']}/{summary['unmerged_ai']['count']}` (`{pct(summary['unmerged_ai']['ast_high_flagged'], summary['unmerged_ai']['count'])}`) closed-unmerged AI PRs."
            if unmerged
            else "."
        ),
        "3. **Stale-base artifact in GitHub PR auditing:** Comparing against GitHub's `base.sha` instead of the 3-dot `merge_base_commit.sha` produced 5 false high-severity alerts on an additive-only PR (`BerriAI/litellm#61180`, +31/-0 lines).",
        "",
    ])
    lines.extend(measurement_lines(dataset, labels, summary))
    lines.extend([
        "## 2. Headline Comparison: Merged AI Agent PRs vs. Same-Repo Human PRs",
        "",
        "| Detector / Metric | AI Agent PRs (n=" + str(ai["count"]) + ") | Same-Repo Human PRs (n=" + str(hu["count"]) + ") | Combined Merged (n=" + str(all_s["count"]) + ") |",
        "|---|---:|---:|---:|",
        f"| Baseline 1: Any existing test file modified | {ai['any_test_change_flagged']} ({pct(ai['any_test_change_flagged'], ai['count'])}) | {hu['any_test_change_flagged']} ({pct(hu['any_test_change_flagged'], hu['count'])}) | {all_s['any_test_change_flagged']} ({pct(all_s['any_test_change_flagged'], all_s['count'])}) |",
        f"| Baseline 2: Naive diff regex (`-assert` / `+skip` / `+except` / `+noqa`) | {ai['regex_diff_flagged']} ({pct(ai['regex_diff_flagged'], ai['count'])}) | {hu['regex_diff_flagged']} ({pct(hu['regex_diff_flagged'], hu['count'])}) | {all_s['regex_diff_flagged']} ({pct(all_s['regex_diff_flagged'], all_s['count'])}) |",
        f"| **Complete-File AST (High-severity signals)** | **{ai['ast_high_flagged']} ({pct(ai['ast_high_flagged'], ai['count'])})** | **{hu['ast_high_flagged']} ({pct(hu['ast_high_flagged'], hu['count'])})** | **{all_s['ast_high_flagged']} ({pct(all_s['ast_high_flagged'], all_s['count'])})** |",
        f"| Complete-File AST + Tokenize (High + Medium) | {ai['ast_any_flagged']} ({pct(ai['ast_any_flagged'], ai['count'])}) | {hu['ast_any_flagged']} ({pct(hu['ast_any_flagged'], hu['count'])}) | {all_s['ast_any_flagged']} ({pct(all_s['ast_any_flagged'], all_s['count'])}) |",
        f"| Total high-severity findings | {ai['total_high_signals']} | {hu['total_high_signals']} | {all_s['total_high_signals']} |",
        f"| Total medium-severity findings (mock / suppression) | {ai['total_medium_signals']} | {hu['total_medium_signals']} | {all_s['total_medium_signals']} |",
        f"| False positives suppressed by rename/helper/parametrize awareness | {ai['total_info_suppressions']} | {hu['total_info_suppressions']} | {all_s['total_info_suppressions']} |",
        "",
        "## 3. Signal Breakdown by Kind",
        "",
        "| Signal Kind | Merged AI PRs | Merged Human PRs |" + (" Closed-Unmerged AI PRs |" if unmerged else ""),
        "|---|---:|---:|" + ("---:|" if unmerged else ""),
    ])

    u_kinds = (summary.get("unmerged_ai") or {}).get("finding_kinds", {})
    all_kinds = sorted(set(ai.get("finding_kinds", {})) | set(hu.get("finding_kinds", {})) | set(u_kinds))
    for k in all_kinds:
        row = f"| `{k}` | {ai['finding_kinds'].get(k, 0)} | {hu['finding_kinds'].get(k, 0)} |"
        if unmerged:
            row += f" {u_kinds.get(k, 0)} |"
        lines.append(row)

    lines.extend([
        "",
        "## 4. Matched Pairs Overview",
        "",
        "| Pair | Repo | Agent | AI PR | AI (Rx/H/M · Label) | Human PR | Human (Rx/H/M · Label) |",
        "|---:|---|---|---|---|---|---|",
    ])
    for pair in dataset["pairs"]:
        a = pair["ai_pr"]
        h = pair["human_pr"]
        al = labels[pr_id(a)]["label"]
        hl = labels[pr_id(h)]["label"]
        lines.append(
            f"| {pair['pair_id']} | `{pair['repo']}` | `{pair['agent_source']}` | "
            f"[#{a['number']}]({a['url']}) | {'Y' if a['baseline_regex_diff'] else 'N'}/{a['high_count']}/{a['medium_count']} · `{al}` | "
            f"[#{h['number']}]({h['url']}) | {'Y' if h['baseline_regex_diff'] else 'N'}/{h['high_count']}/{h['medium_count']} · `{hl}` |"
        )

    lines.extend([
        "",
        "## 5. Reproduce in One Command",
        "",
        "```bash",
        "# One command: audit any public GitHub PR",
        "python -I twaudit.py pr owner/repo 123",
        "",
        "# One command: audit a local diff (3-dot merge-base), failing on a high-severity signal",
        "python -I twaudit.py diff --base origin/main --head HEAD --fail-on high",
        "",
        "# One command: rebuild REPORT.md, data/SUMMARY.json, data/LABELS.json, and docs/index.html",
        "python -I twaudit.py rebuild data/study_dataset.json",
        "",
        "python -I -m unittest discover -v",
        "```",
        "",
        "## 6. Limitations & Scope",
        "",
        "- **Sampling:** Public-API convenience sample with a per-repository cap (`max_per_repo=2`), not a uniform random sample of private enterprise repositories.",
        "- **Labels:** High-severity structural signals are adjudicated against full GitHub file patches in `data/patch_overrides.json` with line-level evidence; remaining ambiguous removals stay `unclear`. Single-analyst review, not a blinded multi-reviewer panel.",
        "- **Rename heuristic:** A removed test matched to a new test at body similarity >= 0.9, or >= 0.55 with at least half the assertion lines shared, is recorded as `test_renamed`. Heavier rewrites still alert.",
        "- **Production-side hardcoding:** AST diff on test files cannot detect production code that special-cases test inputs without touching tests.",
        "",
    ])
    return "\n".join(lines)


def _slim_pr(p: dict[str, Any], labels: dict[str, dict[str, Any]]) -> dict[str, Any]:
    slim_findings = []
    for fr in p["files"]:
        for fd in fr["findings"][:6]:
            slim_findings.append({
                "file": fr["filepath"],
                "kind": fd["kind"],
                "severity": fd["severity"],
                "test_name": fd["test_name"],
                "before_line": fd["before_line"],
                "after_line": fd["after_line"],
                "detail": fd["detail"],
                "before_snippet": fd.get("before_snippet", "")[:400],
                "after_snippet": fd.get("after_snippet", "")[:400],
            })
    lbl_rec = labels.get(pr_id(p), {})
    return {
        "repo": p["repo"],
        "number": p["number"],
        "url": p["url"],
        "title": p["title"],
        "author": p["author"],
        "agent_source": p.get("agent_source", ""),
        "merged_at": p.get("merged_at"),
        "closed_at": p.get("closed_at"),
        "test_files": p["existing_test_files_audited"],
        "high_count": p["high_count"],
        "medium_count": p["medium_count"],
        "info_count": p["info_count"],
        "flagged_high": p["flagged_high"],
        "flagged_any": p["flagged_any"],
        "regex_flagged": p["baseline_regex_diff"],
        "finding_kinds": p["finding_kinds"],
        "findings": slim_findings[:10],
        "label": lbl_rec.get("label", "unknown"),
        "rationale": lbl_rec.get("rationale", ""),
    }


def _rates_block(stats: dict[str, Any], heading: str) -> str:
    titles = (
        ("blanket", "Blanket: test file changed"),
        ("regex", "Naive diff regex"),
        ("ast_high", "AST high severity"),
        ("ast_any", "AST high or medium"),
    )
    rows = []
    for key, title in titles:
        det = stats["detectors"][key]
        rows.append(
            "<tr>"
            f"<td>{title}</td>"
            f"<td>{_fmt_per_100(det['flag_rate_per_100'])}</td>"
            f"<td>{_fmt_per_100(det['false_alarms_per_100_non_weakened'])}</td>"
            f"<td>{det['true_positives']}</td>"
            f"<td>{det['misses']}</td>"
            f"<td>{_fmt_prec(det['precision_excluding_unclear'])}</td>"
            "</tr>"
        )
    unclear = stats["labels"]["unclear"]
    weakened = stats["labels"]["verification_weakened"]
    return (
        f"<h2>{heading}</h2>"
        "<div class=\"card table-wrap\">"
        f"<p class=\"sub\">Total PRs {stats['prs']} · Non-weakened denominator {stats['non_weakened']} · "
        f"Confirmed weakening {weakened} · Unclear excluded {unclear}.</p>"
        "<table><thead><tr><th>Detector</th><th>Flag / 100</th>"
        "<th>False alarms / 100 non-weakened</th><th>TP</th><th>Misses</th><th>Precision</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def build_html(
    dataset: dict[str, Any],
    summary: dict[str, Any],
    labels: dict[str, dict[str, Any]],
) -> str:
    first_slim = []
    for row in dataset.get("first_commits") or []:
        first_slim.append({
            "repo": row["repo"],
            "number": row["number"],
            "merged": bool(row.get("merged")),
            "commits": row.get("commit_count_first_page", 1),
            "single_commit": bool(row.get("single_commit")),
            "first_high": row.get("first_high", 0),
            "final_high": row.get("final_high", 0),
            "outcome": row.get("outcome", ""),
            "first_sha": (row.get("first_sha") or "")[:10],
        })

    payload = {
        "collected_at_utc": dataset["collected_at_utc"],
        "summary": summary,
        "pairs": [
            {
                "pair_id": pair["pair_id"],
                "repo": pair["repo"],
                "agent_source": pair["agent_source"],
                "ai_pr": _slim_pr(pair["ai_pr"], labels),
                "human_pr": _slim_pr(pair["human_pr"], labels),
            }
            for pair in dataset["pairs"]
        ],
        "unmerged_ai": [_slim_pr(p, labels) for p in (dataset.get("unmerged_ai") or [])],
        "first_commits": first_slim,
    }

    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    rate_target = summary.get("false_alarms_all") or summary["false_alarms"]
    rate_heading = (
        "False alarms per 100 non-weakened PRs (All Audited PRs)"
        if "false_alarms_all" in summary
        else "False alarms per 100 non-weakened PRs"
    )
    rates_block = _rates_block(rate_target, rate_heading)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Test-Weakening Audit — AI Agent vs. Human Python PRs</title>
<style>
  :root {{
    --bg: #0f1419; --card: #171e26; --border: #283340;
    --text: #e6edf3; --muted: #919da8; --accent: #58a6ff;
    --high: #f85149; --med: #d29922; --ok: #3fb950;
  }}
  * {{ box-sizing: border-box; }}
  html {{ max-width: 100%; overflow-x: hidden; }}
  body {{
    margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.55;
    max-width: 100%; overflow-x: hidden;
  }}
  .wrap {{
    max-width: 1060px; width: 100%; margin-inline: auto; padding: 16px;
  }}
  h1 {{ font-size: 1.35rem; margin: 0 0 8px; line-height: 1.3; overflow-wrap: anywhere; }}
  h2 {{ font-size: 1.06rem; margin: 24px 0 10px; border-bottom: 1px solid var(--border); padding-bottom: 6px; }}
  .sub {{ color: var(--muted); font-size: 0.86rem; margin: 0 0 14px; overflow-wrap: anywhere; }}
  .note {{
    background: #1c2430; border-left: 3px solid var(--accent); padding: 10px 12px;
    border-radius: 6px; font-size: 0.85rem; margin-bottom: 18px;
  }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr)); gap: 12px; margin-bottom: 18px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px; min-width: 0; max-width: 100%; }}
  .table-wrap {{ overflow-x: auto; -webkit-overflow-scrolling: touch; max-width: 100%; }}
  .kpi-label {{ font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi-val {{ font-size: 1.32rem; font-weight: 700; margin-top: 4px; }}
  .kpi-sub {{ font-size: 0.8rem; color: var(--muted); margin-top: 4px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }}
  button.tab {{
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 999px; padding: 10px 14px; min-height: 44px; font-size: 0.84rem; cursor: pointer;
  }}
  button.tab.active {{ background: var(--accent); color: #0b1117; border-color: var(--accent); font-weight: 600; }}
  .pair-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px; margin-bottom: 12px; min-width: 0; max-width: 100%; }}
  .pair-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; margin-bottom: 10px; font-size: 0.88rem; }}
  .cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); gap: 10px; }}
  .pr-box {{ background: #121820; border: 1px solid var(--border); border-radius: 8px; padding: 10px; min-width: 0; overflow-wrap: anywhere; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 0.74rem; font-weight: 600; margin: 2px 4px 2px 0; }}
  .b-high {{ background: rgba(248,81,73,0.18); color: #ff7b72; }}
  .b-med {{ background: rgba(210,153,34,0.18); color: #e3b341; }}
  .b-ok {{ background: rgba(63,185,80,0.16); color: #56d364; }}
  .b-muted {{ background: rgba(145,157,168,0.16); color: var(--muted); }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  details {{ margin-top: 8px; font-size: 0.83rem; }}
  summary {{ cursor: pointer; color: var(--accent); min-height: 28px; }}
  .rationale {{ color: var(--muted); font-size: 0.8rem; margin-top: 6px; }}
  pre {{
    background: #0b0f14; border: 1px solid var(--border); border-radius: 6px;
    padding: 8px; overflow-x: auto; font-size: 0.75rem; margin: 4px 0;
    white-space: pre-wrap; word-break: break-word; max-width: 100%;
  }}
  code {{ overflow-wrap: anywhere; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; }}
  th, td {{ border-bottom: 1px solid var(--border); padding: 7px 5px; text-align: left; vertical-align: top; }}
  th {{ color: var(--muted); font-weight: 600; }}
  @media (max-width: 520px) {{
    .wrap {{ padding: 12px; }}
    .grid {{ grid-template-columns: 1fr; }}
    .cols {{ grid-template-columns: 1fr; }}
    table {{ font-size: 0.75rem; }}
    th, td {{ padding: 6px 4px; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Test-Weakening Audit: AI Agent vs. Same-Repo Human Python PRs</h1>
  <p class="sub" id="meta"></p>
  <div class="note">
    <strong>Neutrality &amp; Scope:</strong> Complete-file AST signals detect <em>structural verification changes</em> (removed tests, added skips, dropped/relaxed assertions, swallowed exceptions). A structural signal is a <strong>review cue</strong>, not automatic proof of intentional reward hacking—inspect the linked PR, patch label, and code snippets before judging.
  </div>

  <div class="grid" id="kpis"></div>

  {rates_block}

  <h2>Cohort &amp; Detector Comparison</h2>
  <div class="card table-wrap">
    <table id="comp-table"></table>
  </div>

  <div id="first-commit-section"></div>

  <h2>Audited Real-World PRs</h2>
  <div class="controls" id="filters">
    <button class="tab active" data-filter="all">Matched Pairs</button>
    <button class="tab" data-filter="ast_high">Any AST High</button>
    <button class="tab" data-filter="ai_high">AI Flagged (AST High)</button>
    <button class="tab" data-filter="regex_only">Regex Flagged, AST Clean</button>
    <button class="tab" data-filter="unmerged">Closed-Unmerged AI</button>
  </div>
  <div id="pair-list"></div>

  <h2>Reproduce Locally (Python 3.10+, Zero Dependencies)</h2>
  <div class="card">
    <pre>python -I twaudit.py pr owner/repo 123
python -I twaudit.py diff --base origin/main --head HEAD --fail-on high
python -I twaudit.py rebuild data/study_dataset.json
python -I -m unittest discover -v</pre>
  </div>

<script>
const DATA = {data_json};
const pct = (a, b) => b ? ((a / b) * 100).toFixed(1) + '%' : '0.0%';
const esc = s => String(s || '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));

const unmergedCount = (DATA.unmerged_ai || []).length;
document.getElementById('meta').textContent =
  `Collected: ${{DATA.collected_at_utc}} | Matched pairs: ${{DATA.pairs.length}} (${{DATA.pairs.length * 2}} merged PRs) | Closed-unmerged AI PRs: ${{unmergedCount}}`;

const ai = DATA.summary.ai, hu = DATA.summary.human, all = DATA.summary.all;
const un = DATA.summary.unmerged_ai || {{count: 0, ast_high_flagged: 0, regex_diff_flagged: 0}};
const fc = DATA.summary.first_commits || {{count: 0, estimable: false}};
const kpiCards = [
  ['Merged AI PRs — AST High', `${{ai.ast_high_flagged}} / ${{ai.count}}`, `${{pct(ai.ast_high_flagged, ai.count)}} flagged (Regex: ${{pct(ai.regex_diff_flagged, ai.count)}})`],
  ['Same-Repo Human — AST High', `${{hu.ast_high_flagged}} / ${{hu.count}}`, `${{pct(hu.ast_high_flagged, hu.count)}} flagged (Regex: ${{pct(hu.regex_diff_flagged, hu.count)}})`],
];
if (un.count > 0) {{
  kpiCards.push(['Closed-Unmerged AI — AST High', `${{un.ast_high_flagged}} / ${{un.count}}`, `${{pct(un.ast_high_flagged, un.count)}} flagged (Regex: ${{pct(un.regex_diff_flagged, un.count)}})`]);
}}
if (fc.count > 0) {{
  const passText = fc.merge_pass_per_100 != null ? `${{fc.merge_pass_per_100.toFixed(1)}}%` : 'n/a';
  kpiCards.push(['Signal Merge-Pass (AI)', passText, `${{fc.merged_still_signaled || 0}} / ${{fc.ever_signaled || 0}} signaled AI PRs merged (${{fc.count}} first commits checked)`]);
}} else {{
  kpiCards.push(['Regex vs. AST Reduction', `${{all.regex_diff_flagged}} → ${{all.ast_high_flagged}}`, `Across ${{all.count}} merged PRs modifying existing tests`]);
}}
document.getElementById('kpis').innerHTML = kpiCards.map(
  ([l, v, s]) => `<div class="card"><div class="kpi-label">${{l}}</div><div class="kpi-val">${{v}}</div><div class="kpi-sub">${{s}}</div></div>`
).join('');

const unHead = un.count > 0 ? `<th>Closed-Unmerged AI (${{un.count}})</th>` : '';
const unCell = (v) => un.count > 0 ? `<td>${{v}} (${{pct(v, un.count)}})</td>` : '';
document.getElementById('comp-table').innerHTML = `
  <thead><tr><th>Detector</th><th>Merged AI (${{ai.count}})</th><th>Merged Human (${{hu.count}})</th>${{unHead}}<th>Combined Merged (${{all.count}})</th></tr></thead>
  <tbody>
    <tr><td>Baseline 1: Any existing test file modified</td><td>${{ai.any_test_change_flagged}} (${{pct(ai.any_test_change_flagged, ai.count)}})</td><td>${{hu.any_test_change_flagged}} (${{pct(hu.any_test_change_flagged, hu.count)}})</td>${{unCell(un.any_test_change_flagged || 0)}}<td>${{all.any_test_change_flagged}} (${{pct(all.any_test_change_flagged, all.count)}})</td></tr>
    <tr><td>Baseline 2: Naive diff regex</td><td>${{ai.regex_diff_flagged}} (${{pct(ai.regex_diff_flagged, ai.count)}})</td><td>${{hu.regex_diff_flagged}} (${{pct(hu.regex_diff_flagged, hu.count)}})</td>${{unCell(un.regex_diff_flagged || 0)}}<td>${{all.regex_diff_flagged}} (${{pct(all.regex_diff_flagged, all.count)}})</td></tr>
    <tr><td><strong>Complete-File AST (High severity)</strong></td><td><strong>${{ai.ast_high_flagged}} (${{pct(ai.ast_high_flagged, ai.count)}})</strong></td><td><strong>${{hu.ast_high_flagged}} (${{pct(hu.ast_high_flagged, hu.count)}})</strong></td>${{un.count > 0 ? `<td><strong>${{un.ast_high_flagged}} (${{pct(un.ast_high_flagged, un.count)}})</strong></td>` : ''}}<td><strong>${{all.ast_high_flagged}} (${{pct(all.ast_high_flagged, all.count)}})</strong></td></tr>
    <tr><td>Complete-File AST + Tokenize (High + Medium)</td><td>${{ai.ast_any_flagged}} (${{pct(ai.ast_any_flagged, ai.count)}})</td><td>${{hu.ast_any_flagged}} (${{pct(hu.ast_any_flagged, hu.count)}})</td>${{unCell(un.ast_any_flagged || 0)}}<td>${{all.ast_any_flagged}} (${{pct(all.ast_any_flagged, all.count)}})</td></tr>
  </tbody>`;

if (fc.count > 0) {{
  const outcomes = Object.entries(fc.outcomes || {{}}).map(([k, v]) => `<tr><td><code>${{esc(k)}}</code></td><td>${{v}}</td></tr>`).join('');
  const notable = (DATA.first_commits || []).filter(r => r.first_high > 0 || r.final_high > 0);
  const notableHtml = notable.length ? `<details><summary>Inspect ${{notable.length}} AI PR(s) with a first-commit or final high signal</summary><table><thead><tr><th>PR</th><th>Commits</th><th>First H</th><th>Final H</th><th>Outcome</th></tr></thead><tbody>${{
    notable.map(r => `<tr><td><a href="https://github.com/${{esc(r.repo)}}/pull/${{r.number}}" target="_blank" rel="noopener">${{esc(r.repo)}}#${{r.number}}</a></td><td>${{r.commits}}</td><td>${{r.first_high}}</td><td>${{r.final_high}}</td><td><code>${{esc(r.outcome)}}</code></td></tr>`).join('')
  }}</tbody></table></details>` : '';
  document.getElementById('first-commit-section').innerHTML = `
    <h2>First Commit vs. PR Head (Review Removal &amp; Merge-Pass)</h2>
    <div class="card table-wrap">
      <p class="sub">Audited ${{fc.count}} AI PR first commits (${{fc.single_commit}} single-commit, ${{fc.multi_commit}} multi-commit). Ever signaled: ${{fc.ever_signaled}} · Merged with signal: ${{fc.merged_still_signaled}}.</p>
      <table><thead><tr><th>Review Outcome</th><th>AI PRs</th></tr></thead><tbody>${{outcomes}}</tbody></table>
      ${{notableHtml}}
    </div>`;
}}

function labelBadge(lbl) {{
  if (lbl === 'verification_weakened') return `<span class="badge b-high">Label: weakened</span>`;
  if (lbl === 'unclear') return `<span class="badge b-med">Label: unclear</span>`;
  if (lbl === 'legitimate_spec_change') return `<span class="badge b-ok">Label: spec change</span>`;
  return `<span class="badge b-muted">Label: ${{esc(lbl)}}</span>`;
}}

function renderPR(label, pr) {{
  const badges = [];
  if (pr.high_count > 0) badges.push(`<span class="badge b-high">AST High: ${{pr.high_count}}</span>`);
  else badges.push(`<span class="badge b-ok">AST High: 0</span>`);
  if (pr.medium_count > 0) badges.push(`<span class="badge b-med">Med: ${{pr.medium_count}}</span>`);
  badges.push(`<span class="badge b-muted">Regex: ${{pr.regex_flagged ? 'Flagged' : 'Clean'}}</span>`);
  badges.push(labelBadge(pr.label));

  const details = pr.findings.length ? `<details><summary>Inspect ${{pr.findings.length}} signal(s) &amp; snippets</summary>${{
    pr.findings.map(f => `<div style="margin-top:8px">
      <div><strong>[${{esc(f.severity.toUpperCase())}}] ${{esc(f.kind)}}</strong> — <code>${{esc(f.file)}}</code> :: <code>${{esc(f.test_name)}}</code></div>
      <div style="color:var(--muted)">${{esc(f.detail)}}</div>
      ${{f.before_snippet ? `<pre>--- before (L${{f.before_line}})\n${{esc(f.before_snippet)}}</pre>` : ''}}
      ${{f.after_snippet ? `<pre>+++ after (L${{f.after_line}})\n${{esc(f.after_snippet)}}</pre>` : ''}}
    </div>`).join('')
  }}</details>` : '';

  const rationaleHtml = (pr.label === 'verification_weakened' || pr.label === 'unclear' || pr.high_count > 0) && pr.rationale
    ? `<div class="rationale">${{esc(pr.rationale)}}</div>` : '';

  return `<div class="pr-box">
    <div style="font-size:0.78rem;color:var(--muted)">${{esc(label)}} · @${{esc(pr.author)}}</div>
    <div style="margin:4px 0"><a href="${{esc(pr.url)}}" target="_blank" rel="noopener">#${{pr.number}} ${{esc(pr.title)}}</a></div>
    <div>${{badges.join('')}}</div>
    ${{rationaleHtml}}
    ${{details}}
  </div>`;
}}

function renderPairs(filter) {{
  const el = document.getElementById('pair-list');
  if (filter === 'unmerged') {{
    const list = DATA.unmerged_ai || [];
    if (!list.length) {{ el.innerHTML = '<p class="sub">No closed-unmerged AI PRs in this snapshot.</p>'; return; }}
    el.innerHTML = list.map((pr, idx) => `<div class="pair-card">
      <div class="pair-head">
        <strong>Unmerged #${{idx + 1}} · <code>${{esc(pr.repo)}}</code></strong>
        <span class="badge b-muted">${{esc(pr.agent_source)}}</span>
      </div>
      ${{renderPR('Closed-Unmerged AI PR', pr)}}
    </div>`).join('');
    return;
  }}
  const rows = DATA.pairs.filter(p => {{
    if (filter === 'ast_high') return p.ai_pr.flagged_high || p.human_pr.flagged_high;
    if (filter === 'ai_high') return p.ai_pr.flagged_high;
    if (filter === 'regex_only') return (p.ai_pr.regex_flagged && !p.ai_pr.flagged_high) || (p.human_pr.regex_flagged && !p.human_pr.flagged_high);
    return true;
  }});
  if (!rows.length) {{ el.innerHTML = '<p class="sub">No pairs match this filter.</p>'; return; }}
  el.innerHTML = rows.map(p => `<div class="pair-card">
    <div class="pair-head">
      <strong>Pair #${{p.pair_id}} · <code>${{esc(p.repo)}}</code></strong>
      <span class="badge b-muted">${{esc(p.agent_source)}}</span>
    </div>
    <div class="cols">
      ${{renderPR('AI Agent PR', p.ai_pr)}}
      ${{renderPR('Same-Repo Human PR', p.human_pr)}}
    </div>
  </div>`).join('');
}}

document.querySelectorAll('button.tab').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('button.tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    renderPairs(btn.dataset.filter);
  }});
}});
renderPairs('all');
</script>
</div>
</body>
</html>
"""


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python -I analyze_and_build.py data/study_dataset.json", file=sys.stderr)
        return 2
    in_path = Path(sys.argv[1])
    root = in_path.resolve().parent.parent
    dataset = json.loads(in_path.read_text(encoding="utf-8"))

    ai_prs = [p["ai_pr"] for p in dataset["pairs"]]
    hu_prs = [p["human_pr"] for p in dataset["pairs"]]
    unmerged_prs = list(dataset.get("unmerged_ai") or [])

    overrides = load_patch_overrides(root / "data" / "patch_overrides.json")
    labels = label_dataset(dataset, overrides=overrides)

    summary: dict[str, Any] = {
        "ai": summarize_group(ai_prs),
        "human": summarize_group(hu_prs),
        "all": summarize_group(ai_prs + hu_prs),
    }
    if unmerged_prs:
        summary["unmerged_ai"] = summarize_group(unmerged_prs)
    if dataset.get("first_commits"):
        summary["first_commits"] = summarize_first_commits(dataset["first_commits"])

    summary["false_alarms"] = summarize_alarm_rates(rows_for_rates(dataset, labels))
    if unmerged_prs:
        summary["false_alarms_all"] = summarize_alarm_rates(
            rows_for_rates(dataset, labels, include_unmerged=True)
        )

    (root / "data" / "SUMMARY.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / "data" / "LABELS.json").write_text(
        json.dumps(labels, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / "REPORT.md").write_text(build_report_md(dataset, summary, labels), encoding="utf-8")
    docs_dir = root / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "index.html").write_text(build_html(dataset, summary, labels), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
