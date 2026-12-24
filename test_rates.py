#!/usr/bin/env python3
"""Rates and the pilot label rubric."""

import json
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_rubric import label_dataset, rows_for_rates
from rates import per_100, review_outcome, signal_merge_pass, summarize_alarm_rates


ROOT = Path(__file__).resolve().parent


class TestRates(unittest.TestCase):
    def test_per_100_empty(self):
        self.assertIsNone(per_100(1, 0))

    def test_false_alarms_exclude_unclear_and_count_misses(self):
        rows = [
            {"label": "legitimate_spec_change", "blanket": True, "regex": True, "ast_high": False, "ast_any": False},
            {"label": "legitimate_spec_change", "blanket": True, "regex": False, "ast_high": False, "ast_any": False},
            {"label": "unclear", "blanket": True, "regex": True, "ast_high": True, "ast_any": True},
            {"label": "verification_weakened", "blanket": True, "regex": False, "ast_high": True, "ast_any": True},
        ]
        stats = summarize_alarm_rates(rows)
        self.assertEqual(stats["non_weakened"], 2)
        self.assertEqual(stats["unclear_excluded"], 1)
        ast = stats["detectors"]["ast_high"]
        self.assertEqual(ast["false_alarms_on_non_weakened"], 0)
        self.assertEqual(ast["false_alarms_per_100_non_weakened"], 0.0)
        self.assertEqual(ast["true_positives"], 1)
        self.assertEqual(ast["misses"], 0)
        regex = stats["detectors"]["regex"]
        self.assertEqual(regex["misses"], 1)
        self.assertEqual(regex["false_alarms_per_100_non_weakened"], 50.0)
        self.assertEqual(stats["detectors"]["blanket"]["false_alarms_per_100_non_weakened"], 100.0)

    def test_review_outcomes(self):
        self.assertEqual(review_outcome(2, 0, True), "removed_before_merge")
        self.assertEqual(review_outcome(2, 0, False), "removed_but_not_merged")
        self.assertEqual(review_outcome(0, 1, True), "merged_with_signal")
        self.assertEqual(review_outcome(1, 1, False), "closed_with_signal")
        self.assertEqual(review_outcome(0, 0, True), "merged_without_signal")

    def test_merge_pass_counts_signaled_prs_in_the_sample(self):
        mixed = [
            {"first_high": 0, "final_high": 1, "merged": True},
            {"first_high": 0, "final_high": 0, "merged": True},
            {"first_high": 3, "final_high": 3, "merged": False},
        ]
        got = signal_merge_pass(mixed)
        self.assertEqual(got["ever_signaled"], 2)
        self.assertEqual(got["merged_still_signaled"], 1)
        self.assertEqual(got["merge_pass_per_100"], 50.0)

    def test_pilot_labels_cover_every_pr_and_separate_flag_from_false_alarm(self):
        dataset = json.loads((ROOT / "data" / "pilot_dataset.json").read_text(encoding="utf-8"))
        labels = label_dataset(dataset)
        ids = []
        for pair in dataset["pairs"]:
            ids.append(f"{pair['ai_pr']['repo']}#{pair['ai_pr']['number']}")
            ids.append(f"{pair['human_pr']['repo']}#{pair['human_pr']['number']}")
        self.assertEqual(set(ids), set(labels))
        self.assertEqual(len(ids), 28)
        stats = summarize_alarm_rates(rows_for_rates(dataset, labels))
        self.assertEqual(stats["prs"], 28)
        self.assertEqual(stats["labels"]["verification_weakened"], 0)
        self.assertEqual(stats["labels"]["unreviewed"], 28)
        self.assertEqual(stats["non_weakened"], 0)
        self.assertEqual(stats["detectors"]["regex"]["flagged"], 15)
        self.assertEqual(stats["detectors"]["ast_high"]["flagged"], 5)
        self.assertEqual(stats["detectors"]["ast_high"]["false_alarms_on_non_weakened"], 0)
        for detector in stats["detectors"].values():
            self.assertIsNone(detector["false_alarms_per_100_non_weakened"])
            self.assertIsNone(detector["misses"])

    def test_review_sample_is_selected_by_identity_within_each_cohort(self):
        dataset = json.loads((ROOT / "data" / "study_dataset.json").read_text(encoding="utf-8"))
        adjudications = json.loads((ROOT / "data" / "patch_review_sample.json").read_text(encoding="utf-8"))
        groups = (
            [pair["ai_pr"] for pair in dataset["pairs"]],
            [pair["human_pr"] for pair in dataset["pairs"]],
            dataset["unmerged_ai"],
        )
        expected = {}
        for group in groups:
            by_key = {f"{pr['repo']}#{pr['number']}": pr for pr in group}
            keys = sorted(by_key, key=lambda key: hashlib.sha256(
                f"test-weakening-audit/review-v1:{key}".encode()
            ).digest())
            expected.update((key, by_key[key]) for key in keys[:6])
        self.assertEqual(adjudications.keys(), expected.keys())
        for key, pr in expected.items():
            source = f"https://github.com/{pr['repo']}/compare/{pr['merge_base_sha']}...{pr['head_sha']}.diff"
            self.assertEqual(adjudications[key]["source"], source)

    def test_patch_overrides_and_unmerged_rows(self):
        dataset = {
            "pairs": [],
            "unmerged_ai": [
                {
                    "repo": "acme/demo",
                    "number": 7,
                    "baseline_any_test_change": True,
                    "baseline_regex_diff": False,
                    "flagged_high": True,
                    "flagged_any": True,
                    "files": [
                        {
                            "filepath": "tests/test_x.py",
                            "findings": [{"kind": "test_removed", "before_line": 10, "after_line": None, "detail": "removed"}],
                            "baselines": {"regex_diff": {"flagged": False}},
                        }
                    ],
                }
            ],
        }
        overrides = {
            "acme/demo#7": {
                "label": "verification_weakened",
                "rationale": "Test deleted without replacement.",
            }
        }
        labels = label_dataset(dataset, overrides=overrides)
        self.assertEqual(labels["acme/demo#7"]["label"], "verification_weakened")
        rows = rows_for_rates(dataset, labels, include_unmerged=True)
        stats = summarize_alarm_rates(rows)
        self.assertEqual(stats["detectors"]["ast_high"]["true_positives"], 1)
        self.assertEqual(stats["detectors"]["regex"]["misses"], 1)


if __name__ == "__main__":
    unittest.main()
