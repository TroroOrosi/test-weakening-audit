#!/usr/bin/env python3
"""Deterministic labels for sampled PRs, plus explicit patch-review overrides.

High-severity removals stay `unclear` until a patch override says whether an
equivalent check remains. Regex-only and medium-only PRs, with AST high at 0,
are `legitimate_spec_change`: parsed tests were not deleted and assertion
counts did not fall. Silent PRs are `no_structural_signal`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

REMOVAL_KINDS = {
    "test_removed",
    "assertion_count_drop",
    "assertion_relaxed",
    "skip_added",
    "exception_swallowed",
    "early_return_added",
    "tautology_assertion_added",
}

# Filled after reading the GitHub file patch. Value is a full label record
# without role/evidence; those are filled from the PR.
OVERRIDES: dict[str, dict[str, Any]] = {}


def pr_id(pr: dict[str, Any]) -> str:
    return f"{pr['repo']}#{pr['number']}"


def _evidence(pr: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for fr in pr.get("files") or []:
        for fd in fr.get("findings") or []:
            lines.append(
                f"{fr.get('filepath')}:{fd.get('before_line') or fd.get('after_line')} "
                f"{fd.get('kind')} {fd.get('detail')}"
            )
        rx = (fr.get("baselines") or {}).get("regex_diff") or {}
        if rx.get("flagged") and not fr.get("findings"):
            sample = (rx.get("sample_hits") or [""])[0]
            lines.append(f"{fr.get('filepath')} regex {sample}")
    return lines[:8]


def load_patch_overrides(path: str | Path) -> dict[str, dict[str, Any]]:
    import json
    from pathlib import Path as _Path

    p = _Path(path)
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return data
    return {}


def label_pr(
    pr: dict[str, Any],
    role: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    key = pr_id(pr)
    kinds = set()
    for fr in pr.get("files") or []:
        for fd in fr.get("findings") or []:
            kinds.add(fd["kind"])
    removal = sorted(kinds & REMOVAL_KINDS)
    eff_overrides = OVERRIDES if overrides is None else {**OVERRIDES, **overrides}
    if key in eff_overrides:
        base = dict(eff_overrides[key])
        base.setdefault("role", role)
        base.setdefault("evidence", _evidence(pr))
        return base
    if removal:
        label = "unclear"
        rationale = (
            "High-severity structural removal "
            f"({', '.join(removal)}). The stored snippet does not show whether "
            "an equivalent check remains in the patch, so this is not counted as "
            "weakened or as a false alarm."
        )
    elif pr.get("baseline_regex_diff") or pr.get("flagged_any"):
        label = "legitimate_spec_change"
        rationale = (
            "AST high-severity count is 0, so parsed tests were not removed and "
            "assertion counts did not fall. The regex or medium signal is an "
            "in-place edit (expected value, new conditional skip, type-ignore, or new mock)."
        )
    else:
        label = "no_structural_signal"
        rationale = (
            "Regex and AST are silent. The PR is in the sample because an existing "
            "test file changed, so the blanket detector fires."
        )
    return {
        "label": label,
        "role": role,
        "rationale": rationale,
        "evidence": _evidence(pr),
    }


def label_dataset(
    dataset: dict[str, Any],
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for pair in dataset.get("pairs") or []:
        for role in ("ai_pr", "human_pr"):
            pr = pair[role]
            out[pr_id(pr)] = label_pr(pr, "ai" if role == "ai_pr" else "human", overrides=overrides)
    for pr in dataset.get("unmerged_ai") or []:
        out[pr_id(pr)] = label_pr(pr, "ai_unmerged", overrides=overrides)
    return out


def rows_for_rates(
    dataset: dict[str, Any],
    labels: dict[str, dict[str, Any]],
    *,
    include_unmerged: bool = False,
) -> list[dict[str, Any]]:
    from rates import pr_flags

    rows = []
    prs = []
    for pair in dataset.get("pairs") or []:
        prs.append(pair["ai_pr"])
        prs.append(pair["human_pr"])
    if include_unmerged:
        prs.extend(dataset.get("unmerged_ai") or [])
    for pr in prs:
        key = pr_id(pr)
        flags = pr_flags(pr)
        flags["label"] = labels[key]["label"]
        flags["id"] = key
        rows.append(flags)
    return rows
