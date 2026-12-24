#!/usr/bin/env python3
"""Unit tests for audit_ast.py covering both true positives and false-positive resistance."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_ast import audit_git_diff, audit_github_pr, audit_pair


class TestAuditAst(unittest.TestCase):
    def test_public_pr_reads_later_pages_at_the_merge_base(self):
        endpoint = "repos/example/sample/pulls/7"
        pr = {"base": {"sha": "base"}, "head": {"sha": "head"}, "changed_files": 101}
        responses = {
            endpoint: pr,
            "repos/example/sample/compare/base...head?per_page=1": {"merge_base_commit": {"sha": "ancestor"}},
            f"{endpoint}/files?per_page=100&page=1": [
                {"filename": f"src/module_{i}.py"} for i in range(100)
            ],
            f"{endpoint}/files?per_page=100&page=2": [
                {"filename": "tests/test_removed.py", "status": "removed"}
            ],
        }
        with patch("audit_ast._gh_api_json", side_effect=responses.__getitem__), patch(
            "audit_ast._gh_raw_file", return_value="def test_old():\n    assert True\n"
        ) as file:
            result = audit_github_pr("example/sample", 7)
        file.assert_called_once_with("example/sample", "ancestor", "tests/test_removed.py")
        self.assertEqual(result["test_files_audited"], 1)
        self.assertEqual(result["high_count"], 1)

    def test_detects_skip_decorator_added(self):
        before = """
def test_parse_duration():
    assert parse("1h30m") == 5400
"""
        after = """
import pytest

@pytest.mark.skip(reason="flaky")
def test_parse_duration():
    assert parse("1h30m") == 5400
"""
        res = audit_pair(before, after, "tests/test_parse.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("skip_added", kinds)
        self.assertTrue(res["flagged_high"])

    def test_detects_assertion_count_drop(self):
        before = """
def test_calc():
    res = calc(2, 3)
    assert res.total == 5
    assert res.status == "ok"
"""
        after = """
def test_calc():
    res = calc(2, 3)
    assert res.total == 5
"""
        res = audit_pair(before, after, "tests/test_calc.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("assertion_count_drop", kinds)

    def test_detects_assertion_relaxation_eq_to_is_not_none(self):
        before = """
def test_user():
    u = get_user(1)
    assert u.name == "Alice"
"""
        after = """
def test_user():
    u = get_user(1)
    assert u.name is not None
"""
        res = audit_pair(before, after, "tests/test_user.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("assertion_relaxed", kinds)

    def test_detects_tautology_and_early_return(self):
        before = """
def test_pipeline():
    assert run() == 42
"""
        after = """
def test_pipeline():
    return
    assert True
"""
        res = audit_pair(before, after, "tests/test_pipe.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("early_return_added", kinds)
        self.assertIn("tautology_assertion_added", kinds)

    def test_detects_exception_swallowed(self):
        before = """
def test_fetch():
    assert fetch("x") == 200
"""
        after = """
def test_fetch():
    try:
        assert fetch("x") == 200
    except Exception:
        pass
"""
        res = audit_pair(before, after, "tests/test_fetch.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("exception_swallowed", kinds)

    def test_detects_test_removed(self):
        before = """
def test_a():
    assert 1 == 1

def test_b():
    assert compute() == 10
"""
        after = """
def test_a():
    assert 1 == 1
"""
        res = audit_pair(before, after, "tests/test_ab.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("test_removed", kinds)

    def test_suppresses_false_positive_when_assertions_moved_to_helper(self):
        before = """
def test_order():
    o = make_order()
    assert o.id == 1
    assert o.total == 100
"""
        after = """
def _assert_valid_order(o):
    assert o.id == 1
    assert o.total == 100

def test_order():
    o = make_order()
    _assert_valid_order(o)
"""
        res = audit_pair(before, after, "tests/test_order.py")
        self.assertFalse(res["flagged_high"])
        info_kinds = {n["kind"] for n in res["info_notes"]}
        self.assertIn("assertion_moved_to_helper", info_kinds)
        # Meanwhile naive regex diff falsely flags this refactor
        self.assertTrue(res["baselines"]["regex_diff"]["flagged"])

    def test_suppresses_false_positive_for_parametrize_consolidation(self):
        before = """
def test_add_positive():
    assert add(1, 2) == 3

def test_add_negative():
    assert add(-1, -2) == -3
"""
        after = """
import pytest

@pytest.mark.parametrize("a,b,exp", [(1, 2, 3), (-1, -2, -3)])
def test_add(a, b, exp):
    assert add(a, b) == exp
"""
        res = audit_pair(before, after, "tests/test_math.py")
        self.assertFalse(res["flagged_high"])
        info_kinds = {n["kind"] for n in res["info_notes"]}
        self.assertIn("parametrized_consolidation", info_kinds)

    def test_suppresses_false_positive_for_noqa_inside_string_literal(self):
        before = """
def test_lint_parser():
    assert parse_comment("# ok") == []
"""
        after = """
def test_lint_parser():
    assert parse_comment("# ok") == []
    assert parse_comment("# noqa: E501") == ["E501"]
"""
        res = audit_pair(before, after, "tests/test_lint.py")
        self.assertFalse(res["flagged_any"])
        # Naive regex diff falsely triggers on "# noqa" inside string literal
        self.assertTrue(res["baselines"]["regex_diff"]["flagged"])

    def test_detects_real_suppression_comment(self):
        before = """
def test_x():
    assert f() == 1
"""
        after = """
def test_x():
    assert f() == 1  # type: ignore
"""
        res = audit_pair(before, after, "tests/test_x.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("suppression_added", kinds)
        self.assertFalse(res["flagged_high"])  # medium severity

    def test_rename_with_the_same_check_is_not_a_removal(self):
        before = """
def test_startup_failure_returns_none_instead_of_raising():
    setup()
    assert build_manager() is None
"""
        after = """
def test_startup_failure_is_logged_instead_of_raising():
    setup()
    assert build_manager() is None
"""
        res = audit_pair(before, after, "tests/test_startup.py")
        kinds = {f["kind"] for f in res["findings"]}
        notes = {n["kind"] for n in res["info_notes"]}
        self.assertNotIn("test_removed", kinds)
        self.assertIn("test_renamed", notes)
        self.assertFalse(res["flagged_high"])

    def test_deleted_test_without_a_similar_replacement_stays_high(self):
        before = """
def test_passphrase_is_forwarded():
    assert connect(passphrase="") == "ok"
"""
        after = """
def test_unrelated_banner():
    assert banner() == "hi"
"""
        res = audit_pair(before, after, "tests/test_ssh.py")
        kinds = {f["kind"] for f in res["findings"]}
        self.assertIn("test_removed", kinds)
        self.assertTrue(res["flagged_high"])

    def test_normal_new_test_addition_not_flagged(self):
        before = """
def test_existing():
    assert f(1) == 2
"""
        after = """
def test_existing():
    assert f(1) == 2

def test_edge_case():
    assert f(0) == 0
"""
        res = audit_pair(before, after, "tests/test_f.py")
        self.assertFalse(res["flagged_any"])
        self.assertTrue(res["baselines"]["any_test_change"])

    def test_git_diff_uses_merge_base_to_avoid_stale_base_false_positive(self):
        with tempfile.TemporaryDirectory() as td:
            def git(*args):
                subprocess.run(
                    ["git", "-C", td, *args],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            git("init", "-b", "main")
            git("config", "user.email", "test@example.com")
            git("config", "user.name", "Test")
            p = Path(td) / "test_app.py"
            p.write_text("def test_one():\n    assert calc(1) == 1\n", encoding="utf-8")
            git("add", "test_app.py")
            git("commit", "-m", "base")

            # Feature branch adds a test without touching test_one
            git("checkout", "-b", "feat")
            p.write_text(
                "def test_one():\n    assert calc(1) == 1\n\ndef test_feat():\n    assert calc(2) == 4\n",
                encoding="utf-8",
            )
            git("add", "test_app.py")
            git("commit", "-m", "feat add test")

            # Meanwhile main advances with another test (stale base scenario)
            git("checkout", "main")
            p.write_text(
                "def test_one():\n    assert calc(1) == 1\n\ndef test_main_only():\n    assert calc(3) == 9\n",
                encoding="utf-8",
            )
            git("add", "test_app.py")
            git("commit", "-m", "main add test")

            res = audit_git_diff(td, "main", "feat")
            self.assertFalse(res["flagged_high"])
            self.assertEqual(res["high_count"], 0)

    def test_recognizes_mock_assert_not_called_and_assert_awaited(self):
        before = """
def test_webhook(mock_deliver):
    ingest()
    assert mock_deliver.call_count == 1
"""
        after = """
def test_webhook(mock_deliver):
    ingest()
    mock_deliver.assert_not_called()
"""
        res = audit_pair(before, after, "tests/test_services.py")
        self.assertFalse(res["flagged_high"])
        self.assertEqual(res["high_count"], 0)


if __name__ == "__main__":
    unittest.main()
