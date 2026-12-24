#!/usr/bin/env python3
"""Patch-review labels with detector evidence for each sampled PR."""

from __future__ import annotations

from pathlib import Path
from typing import Any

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
    if overrides and key in overrides:
        base = dict(overrides[key])
        base.setdefault("role", role)
        base.setdefault("evidence", _evidence(pr))
        return base
    return {
        "label": "unreviewed",
        "role": role,
        "rationale": "No patch adjudication is available.",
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
