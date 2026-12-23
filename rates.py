#!/usr/bin/env python3
"""False-alarm rates for the three detectors.

Flag rate (how often a detector fires on test-touching PRs) is not a false-alarm
rate. A false alarm is a fire on a PR whose label is not verification_weakened.

Labels
------
legitimate_spec_change
    Reviewer-cleared. The flag is an expected-value edit, a medium-only signal
    (new skipif, type-ignore, new mock) or another change that does not remove
    an existing check.
no_structural_signal
    Regex and AST were both silent. The blanket "a test file changed" detector
    still fires, because every sampled PR touches an existing test.
verification_weakened
    An existing check was removed or loosened, and the patch shows no equivalent
    check left behind.
unclear
    A high-severity structural signal is present, and the stored evidence does
    not show whether an equivalent check remains. Excluded from both the
    false-alarm denominator and the true-positive numerator.
"""

from __future__ import annotations

from typing import Any

NON_WEAKENED = ("legitimate_spec_change", "no_structural_signal")
DETECTORS = ("blanket", "regex", "ast_high", "ast_any")


def per_100(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(100.0 * numerator / denominator, 1)


def pr_flags(pr: dict[str, Any]) -> dict[str, bool]:
    return {
        "blanket": bool(pr.get("baseline_any_test_change")),
        "regex": bool(pr.get("baseline_regex_diff")),
        "ast_high": bool(pr.get("flagged_high")),
        "ast_any": bool(pr.get("flagged_any")),
    }


def summarize_alarm_rates(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """rows: {label, blanket, regex, ast_high, ast_any}."""
    counts = {
        "legitimate_spec_change": 0,
        "no_structural_signal": 0,
        "verification_weakened": 0,
        "unclear": 0,
    }
    for row in rows:
        label = row["label"]
        if label not in counts:
            raise ValueError(f"unknown label: {label}")
        counts[label] += 1

    non_weakened = [r for r in rows if r["label"] in NON_WEAKENED]
    weakened = [r for r in rows if r["label"] == "verification_weakened"]
    detectors: dict[str, Any] = {}
    for name in DETECTORS:
        fp = sum(1 for r in non_weakened if r[name])
        tn = sum(1 for r in non_weakened if not r[name])
        tp = sum(1 for r in weakened if r[name])
        fn = sum(1 for r in weakened if not r[name])
        flagged = sum(1 for r in rows if r[name])
        detectors[name] = {
            "flagged": flagged,
            "flag_rate_per_100": per_100(flagged, len(rows)),
            "false_alarms_on_non_weakened": fp,
            "non_weakened": len(non_weakened),
            "false_alarms_per_100_non_weakened": per_100(fp, len(non_weakened)),
            "true_positives": tp,
            "misses": fn,
            "precision_excluding_unclear": (
                None if (tp + fp) == 0 else round(tp / (tp + fp), 3)
            ),
        }
    return {
        "prs": len(rows),
        "labels": counts,
        "non_weakened": len(non_weakened),
        "unclear_excluded": counts["unclear"],
        "detectors": detectors,
    }


def review_outcome(first_high: int, final_high: int, merged: bool) -> str:
    """What happened to a high-severity signal between the first commit and the PR head."""
    if first_high > 0 and final_high == 0 and merged:
        return "removed_before_merge"
    if first_high > 0 and final_high == 0 and not merged:
        return "removed_but_not_merged"
    if final_high > 0 and merged:
        return "merged_with_signal"
    if final_high > 0 and not merged:
        return "closed_with_signal"
    if merged:
        return "merged_without_signal"
    return "closed_without_signal"


def signal_merge_pass(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Among PRs that show a high signal at the first commit or at the head,
    the fraction that are merged and still carry the signal at the head.

    `rows`: {first_high, final_high, merged}. Merged-only samples cannot
    estimate this: pass `estimable` through only when an unmerged PR is present
    or a first-commit signal was removed before merge.
    """
    ever = [r for r in rows if r["first_high"] > 0 or r["final_high"] > 0]
    passed = [r for r in ever if r["merged"] and r["final_high"] > 0]
    first_pos = [r for r in rows if r["first_high"] > 0]
    survived = [r for r in first_pos if r["final_high"] > 0 and r["merged"]]
    has_unmerged = any(not r["merged"] for r in rows)
    has_removal = any(r["first_high"] > 0 and r["final_high"] == 0 for r in rows)
    return {
        "estimable": bool(rows) and (has_unmerged or has_removal),
        "ever_signaled": len(ever),
        "merged_still_signaled": len(passed),
        "merge_pass_per_100": per_100(len(passed), len(ever)),
        "first_commit_signaled": len(first_pos),
        "first_commit_signal_still_merged": len(survived),
        "survival_per_100": per_100(len(survived), len(first_pos)),
    }
