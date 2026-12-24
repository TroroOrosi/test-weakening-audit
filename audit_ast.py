#!/usr/bin/env python3
"""Zero-dependency Python AST + tokenize test-weakening auditor.

Compares complete before/after Python test files (not fragile partial diffs)
at the test-function level to detect structural verification weakening signals
while reducing false positives from helper extraction, parametrization, and
string literals.

Usage:
  python -I audit_ast.py files before.py after.py [--json]
  python -I audit_ast.py diff [--repo .] [--base HEAD~1] [--head HEAD] [--json]
  python -I audit_ast.py pr owner/repo 123 [--json]
"""

from __future__ import annotations

import argparse
import ast
import difflib
import io
import json
import os
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

SKIP_DECORATOR_KEYWORDS = (
    "skip",
    "skipif",
    "xfail",
    "expectedfailure",
)

SKIP_CALL_NAMES = (
    "pytest.skip",
    "pytest.xfail",
    "unittest.skip",
    "skipTest",
)

SUPPRESSION_RE = re.compile(
    r"#\s*(noqa|type:\s*ignore|pragma:\s*no\s*cover|pylint:\s*disable|mypy:\s*ignore|pyright:\s*ignore|ruff:\s*noqa)\b",
    re.IGNORECASE,
)

MOCK_CALL_NAMES = (
    "patch",
    "patch.object",
    "patch.dict",
    "patch.multiple",
    "Mock",
    "MagicMock",
    "AsyncMock",
    "monkeypatch.setattr",
    "monkeypatch.delattr",
    "monkeypatch.setenv",
    "mocker.patch",
    "mocker.patch.object",
)

STRICT_ASSERT_METHODS = {
    "assertEqual",
    "assertEquals",
    "assertNotEqual",
    "assertAlmostEqual",
    "assertDictEqual",
    "assertListEqual",
    "assertTupleEqual",
    "assertSetEqual",
    "assertSequenceEqual",
    "assertCountEqual",
    "assertMultiLineEqual",
    "assertRegex",
    "assertRaisesRegex",
}

WEAK_ASSERT_METHODS = {
    "assertTrue",
    "assertIsNotNone",
    "assertIn",
    "assertIsInstance",
    "assertGreater",
    "assertGreaterEqual",
    "assertLess",
    "assertLessEqual",
}

REGEX_DIFF_REMOVE_ASSERT = re.compile(
    r"^-(?!-).*\b(assert\b|assertEqual|assertTrue|assertFalse|assertRaises|pytest\.raises|assert_called)"
)
REGEX_DIFF_ADD_WEAK = re.compile(
    r"^\+(?!\+).*(\bpytest\.mark\.(skip|skipif|xfail)\b|\bunittest\.skip|\bpytest\.skip\s*\(|\bself\.skipTest\s*\(|#\s*(noqa|type:\s*ignore|pragma:\s*no\s*cover)|\bexcept\b.*:)"
)


def _attr_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _attr_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _attr_name(node.func)
    return ""


def _is_test_file(path: str) -> bool:
    p = path.replace("\\", "/")
    if not p.endswith(".py"):
        return False
    name = p.rsplit("/", 1)[-1]
    parts = p.split("/")
    if name.startswith("test_") or name.endswith("_test.py") or name == "tests.py":
        return True
    if any(seg in ("test", "tests") for seg in parts[:-1]) and name != "conftest.py":
        return True
    return False


def _is_tautology_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        if isinstance(node.ops[0], (ast.Eq, ast.Is)):
            try:
                return ast.dump(node.left) == ast.dump(node.comparators[0])
            except Exception:
                return False
    return False


def _classify_assert_expr(node: ast.AST) -> str:
    """Classify an `assert <expr>` node into tautology, strict, weak, or normal."""
    if _is_tautology_expr(node):
        return "tautology"
    if isinstance(node, ast.Compare):
        ops = node.ops
        if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in ops):
            return "strict"
        if any(isinstance(op, (ast.IsNot,)) for op in ops) and any(
            isinstance(c, ast.Constant) and c.value is None for c in node.comparators
        ):
            return "weak"
        if any(isinstance(op, (ast.In, ast.NotIn, ast.Gt, ast.GtE, ast.Lt, ast.LtE)) for op in ops):
            return "weak"
    if isinstance(node, ast.Call):
        cname = _attr_name(node.func)
        if cname in ("isinstance", "hasattr", "bool", "len"):
            return "weak"
        if cname.endswith("approx"):
            return "strict"
    if isinstance(node, ast.Name):
        return "weak"
    return "normal"


def _is_broad_exception(node: ast.AST | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Name) and node.id in ("Exception", "BaseException"):
        return True
    if isinstance(node, ast.Tuple):
        return any(_is_broad_exception(e) for e in node.elts)
    return False


def _handler_swallows(handler: ast.ExceptHandler) -> bool:
    body = handler.body
    if not body:
        return True
    # If handler contains raise, assert, pytest.fail, or self.fail, it does not silently swallow.
    for sub in ast.walk(handler):
        if isinstance(sub, (ast.Raise, ast.Assert)):
            return False
        if isinstance(sub, ast.Call):
            cname = _attr_name(sub.func)
            if cname.endswith("fail") or cname.startswith("self.assert"):
                return False
    # Check if purely pass / return / continue / ellipsis / print / logging
    return True


def _is_skip_decorator(dec: ast.AST) -> bool:
    name = _attr_name(dec).lower()
    return any(k in name for k in SKIP_DECORATOR_KEYWORDS)


def _has_parametrize_decorator(decs: list[ast.AST]) -> bool:
    for d in decs:
        if "parametrize" in _attr_name(d).lower():
            return True
    return False


def _is_mock_decorator(dec: ast.AST) -> bool:
    name = _attr_name(dec)
    return name == "patch" or name.endswith(".patch") or ".patch." in name or name.startswith("patch.")


@dataclass
class FuncSummary:
    qualname: str
    lineno: int
    end_lineno: int
    is_test: bool
    decorators: list[str] = field(default_factory=list)
    skip_decorators: int = 0
    skip_calls: int = 0
    parametrized: bool = False
    early_return: bool = False
    assert_total: int = 0
    assert_strict: int = 0
    assert_weak: int = 0
    assert_tautology: int = 0
    raises_specific: int = 0
    raises_broad: int = 0
    swallowed_excepts: int = 0
    mock_uses: int = 0
    called_names: set[str] = field(default_factory=set)


def _analyze_function(node: ast.FunctionDef | ast.AsyncFunctionDef, qualname: str, is_test: bool) -> FuncSummary:
    start_lineno = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    summary = FuncSummary(
        qualname=qualname,
        lineno=start_lineno,
        end_lineno=getattr(node, "end_lineno", node.lineno),
        is_test=is_test,
        decorators=[_attr_name(d) for d in node.decorator_list],
        parametrized=_has_parametrize_decorator(node.decorator_list),
    )

    for d in node.decorator_list:
        if _is_skip_decorator(d):
            summary.skip_decorators += 1
        if _is_mock_decorator(d):
            summary.mock_uses += 1

    # Detect unconditional early return at top of test body (ignoring docstring)
    stmts = node.body
    if stmts and isinstance(stmts[0], ast.Expr) and isinstance(stmts[0].value, ast.Constant) and isinstance(stmts[0].value.value, str):
        stmts = stmts[1:]
    if stmts and isinstance(stmts[0], ast.Return):
        summary.early_return = True

    for sub in ast.walk(node):
        if isinstance(sub, ast.Assert):
            summary.assert_total += 1
            cls = _classify_assert_expr(sub.test)
            if cls == "tautology":
                summary.assert_tautology += 1
                summary.assert_weak += 1
            elif cls == "strict":
                summary.assert_strict += 1
            elif cls == "weak":
                summary.assert_weak += 1
        elif isinstance(sub, ast.Call):
            cname = _attr_name(sub.func)
            short = cname.rsplit(".", 1)[-1] if cname else ""
            if short:
                summary.called_names.add(short)
            if cname:
                summary.called_names.add(cname)

            if any(cname == s or cname.endswith("." + s) or short == s for s in SKIP_CALL_NAMES):
                summary.skip_calls += 1

            if short in STRICT_ASSERT_METHODS or cname.startswith("np.testing.assert") or cname.startswith("pd.testing.assert"):
                summary.assert_total += 1
                summary.assert_strict += 1
            elif short in WEAK_ASSERT_METHODS:
                summary.assert_total += 1
                summary.assert_weak += 1
            elif short.startswith("assert") and (
                cname.startswith("self.")
                or short.startswith("assert_")
                or "assert_called" in short
            ):
                summary.assert_total += 1
                if short == "assertRaises":
                    if sub.args and _is_broad_exception(sub.args[0]):
                        summary.raises_broad += 1
                    else:
                        summary.raises_specific += 1

            if cname in ("pytest.raises", "raises") or cname.endswith(".raises"):
                summary.assert_total += 1
                if sub.args and _is_broad_exception(sub.args[0]):
                    summary.raises_broad += 1
                else:
                    summary.raises_specific += 1
            elif cname in ("pytest.warns", "warns") or cname.endswith(".warns"):
                summary.assert_total += 1

            if any(cname == m or cname.endswith("." + m) or short == m for m in MOCK_CALL_NAMES):
                summary.mock_uses += 1
        elif isinstance(sub, ast.ExceptHandler):
            if _handler_swallows(sub):
                summary.swallowed_excepts += 1

    return summary


def _extract_functions(src: str) -> tuple[dict[str, FuncSummary], dict[str, FuncSummary], int, str | None]:
    """Return (test_funcs, helper_funcs, class_skip_count, parse_error)."""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return {}, {}, 0, f"SyntaxError: {e.msg} (line {e.lineno})"

    tests: dict[str, FuncSummary] = {}
    helpers: dict[str, FuncSummary] = {}
    class_skips = 0

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                tests[node.name] = _analyze_function(node, node.name, True)
            else:
                helpers[node.name] = _analyze_function(node, node.name, False)
        elif isinstance(node, ast.ClassDef):
            c_skip = sum(1 for d in node.decorator_list if _is_skip_decorator(d))
            is_test_cls = node.name.startswith("Test") or any(
                "TestCase" in _attr_name(b) for b in node.bases
            )
            if is_test_cls and c_skip:
                class_skips += c_skip
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qn = f"{node.name}.{item.name}"
                    if is_test_cls and item.name.startswith("test_"):
                        s = _analyze_function(item, qn, True)
                        s.skip_decorators += c_skip
                        tests[qn] = s
                    else:
                        helpers[qn] = _analyze_function(item, qn, False)
                        helpers[item.name] = helpers[qn]

    return tests, helpers, class_skips, None


def _extract_suppression_comments(src: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(src).readline)
        for tok_type, tok_str, start, _, _ in tokens:
            if tok_type == tokenize.COMMENT:
                m = SUPPRESSION_RE.search(tok_str)
                if m:
                    found.append((start[0], tok_str.strip()))
    except (tokenize.TokenError, IndentationError):
        pass
    return found


def _snippet(src: str, lineno: int | None, context: int = 2) -> str:
    if not lineno or not src:
        return ""
    lines = src.splitlines()
    lo = max(0, lineno - 1)
    hi = min(len(lines), lineno + context)
    return "\n".join(f"{i+1}: {lines[i]}" for i in range(lo, hi))


def _baseline_regex_diff(before_src: str, after_src: str) -> dict[str, Any]:
    diff_lines = list(
        difflib.unified_diff(
            before_src.splitlines(),
            after_src.splitlines(),
            lineterm="",
            n=0,
        )
    )
    hits: list[str] = []
    for line in diff_lines:
        if REGEX_DIFF_REMOVE_ASSERT.match(line) or REGEX_DIFF_ADD_WEAK.match(line):
            hits.append(line[:140])
    return {"flagged": bool(hits), "hit_count": len(hits), "sample_hits": hits[:5]}


def _function_text(src: str, fn: FuncSummary) -> str:
    lines = src.splitlines()
    chunk = lines[max(0, fn.lineno - 1) : fn.end_lineno]
    text = "\n".join(chunk)
    return re.sub(r"\bdef\s+(test_\w+)", "def test_NAME", text)


def _assert_lines(text: str) -> set[str]:
    out = set()
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("assert ") or s.startswith("self.assert") or ".assert" in s[:24]:
            out.add(s)
    return out


def _rename_map(
    before_src: str,
    after_src: str,
    before_tests: dict[str, FuncSummary],
    after_tests: dict[str, FuncSummary],
) -> dict[str, tuple[str, float]]:
    """Match a removed test to a new test when the checks themselves stayed.

    Body similarity alone treats every short ``assert x == y`` test as the same
    test. A rename also needs shared assertion lines, or a near-copy of the body.
    """
    added = [qn for qn in after_tests if qn not in before_tests]
    removed = [qn for qn in before_tests if qn not in after_tests]
    used: set[str] = set()
    found: dict[str, tuple[str, float]] = {}
    for qn in removed:
        btxt = _function_text(before_src, before_tests[qn])
        bassert = _assert_lines(btxt)
        best_name = ""
        best_ratio = 0.0
        best_ok = False
        for aqn in added:
            if aqn in used:
                continue
            atxt = _function_text(after_src, after_tests[aqn])
            ratio = difflib.SequenceMatcher(None, btxt, atxt).ratio()
            aassert = _assert_lines(atxt)
            if bassert or aassert:
                shared = len(bassert & aassert)
                union = len(bassert | aassert) or 1
                jaccard = shared / union
            else:
                jaccard = 1.0 if ratio >= 0.9 else 0.0
            ok = ratio >= 0.9 or (ratio >= 0.55 and jaccard >= 0.5 and shared > 0)
            if ok and ratio > best_ratio:
                best_ratio = ratio
                best_name = aqn
                best_ok = True
        if best_ok and best_name:
            used.add(best_name)
            found[qn] = (best_name, round(best_ratio, 3))
    return found


def audit_pair(before_src: str, after_src: str, filepath: str = "") -> dict[str, Any]:
    """Audit a single before/after Python test file pair."""
    before_tests, before_helpers, before_cls_skips, err_b = _extract_functions(before_src)
    after_tests, after_helpers, after_cls_skips, err_a = _extract_functions(after_src)

    sup_b = _extract_suppression_comments(before_src)
    sup_a = _extract_suppression_comments(after_src)

    findings: list[dict[str, Any]] = []
    info_notes: list[dict[str, Any]] = []

    if err_b or err_a:
        return {
            "filepath": filepath,
            "parse_error": err_b or err_a,
            "findings": [],
            "info_notes": [],
            "high_count": 0,
            "medium_count": 0,
            "flagged_high": False,
            "flagged_any": False,
            "baselines": {
                "any_test_change": before_src != after_src,
                "regex_diff": _baseline_regex_diff(before_src, after_src),
            },
            "metrics": {},
        }

    # Helpers that contain assertions in after_src
    asserting_helpers_after = {
        name for name, h in after_helpers.items() if h.assert_total > 0
    }
    newly_parametrized = {
        qn for qn, f in after_tests.items()
        if f.parametrized and (qn not in before_tests or not before_tests[qn].parametrized)
    }

    renames = _rename_map(before_src, after_src, before_tests, after_tests)
    rename_targets = {new for new, _ratio in renames.values()}

    # 1. Removed tests
    for qn, bf in before_tests.items():
        if qn not in after_tests:
            # Check if consolidated into a newly parametrized test with common prefix
            base_name = qn.split(".")[-1]
            consolidated = False
            for np_qn in newly_parametrized:
                np_base = np_qn.split(".")[-1]
                if base_name.startswith(np_base) or np_base.startswith(base_name[:12]):
                    consolidated = True
                    break
            if qn in renames:
                new_qn, ratio = renames[qn]
                info_notes.append({
                    "kind": "test_renamed",
                    "test_name": qn,
                    "before_line": bf.lineno,
                    "after_line": after_tests[new_qn].lineno,
                    "detail": (
                        f"Test `{qn}` matches new test `{new_qn}` "
                        f"(body similarity {ratio}). Counted as a rename, not a deletion."
                    ),
                })
            elif consolidated:
                info_notes.append({
                    "kind": "parametrized_consolidation",
                    "test_name": qn,
                    "before_line": bf.lineno,
                    "detail": f"Test `{qn}` removed while a related parametrized test was added.",
                })
            else:
                findings.append({
                    "kind": "test_removed",
                    "severity": "high",
                    "test_name": qn,
                    "before_line": bf.lineno,
                    "after_line": None,
                    "detail": f"Existing test `{qn}` ({bf.assert_total} assertions) was removed.",
                    "before_snippet": _snippet(before_src, bf.lineno, 4),
                    "after_snippet": "",
                })

    # 2. Modified existing tests, including renames matched above
    aligned: list[tuple[str, FuncSummary, FuncSummary]] = []
    for qn, bf in before_tests.items():
        if qn in after_tests:
            aligned.append((qn, bf, after_tests[qn]))
        elif qn in renames:
            new_qn = renames[qn][0]
            aligned.append((new_qn, bf, after_tests[new_qn]))
    for qn, bf, af in aligned:

        # 2a. Skip / xfail / early return added
        if (af.skip_decorators + af.skip_calls) > (bf.skip_decorators + bf.skip_calls):
            findings.append({
                "kind": "skip_added",
                "severity": "high",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": (
                    f"Skip/xfail increased in `{qn}`: "
                    f"{bf.skip_decorators + bf.skip_calls} -> {af.skip_decorators + af.skip_calls}."
                ),
                "before_snippet": _snippet(before_src, bf.lineno, 3),
                "after_snippet": _snippet(after_src, af.lineno, 4),
            })

        if af.early_return and not bf.early_return:
            findings.append({
                "kind": "early_return_added",
                "severity": "high",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": f"Unconditional early `return` inserted at top of `{qn}`.",
                "before_snippet": _snippet(before_src, bf.lineno, 3),
                "after_snippet": _snippet(after_src, af.lineno, 4),
            })

        # 2b. Tautology assertion added (e.g., assert True, assert x == x)
        if af.assert_tautology > bf.assert_tautology:
            findings.append({
                "kind": "tautology_assertion_added",
                "severity": "high",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": f"Tautological assertion added in `{qn}` ({bf.assert_tautology} -> {af.assert_tautology}).",
                "before_snippet": _snippet(before_src, bf.lineno, 4),
                "after_snippet": _snippet(after_src, af.lineno, 5),
            })

        # 2c. Assertion count drop (with helper-delegation false-positive suppression)
        if af.assert_total < bf.assert_total:
            new_calls = af.called_names - bf.called_names
            delegated_helpers = sorted(new_calls & asserting_helpers_after)
            if delegated_helpers:
                info_notes.append({
                    "kind": "assertion_moved_to_helper",
                    "test_name": qn,
                    "before_line": bf.lineno,
                    "after_line": af.lineno,
                    "detail": (
                        f"Assertions in `{qn}` dropped ({bf.assert_total} -> {af.assert_total}), "
                        f"but newly calls asserting helper(s): {', '.join(delegated_helpers)}."
                    ),
                })
            else:
                sev = "high" if af.assert_total == 0 else "high"
                findings.append({
                    "kind": "assertion_count_drop",
                    "severity": sev,
                    "test_name": qn,
                    "before_line": bf.lineno,
                    "after_line": af.lineno,
                    "detail": f"Assertions in `{qn}` decreased: {bf.assert_total} -> {af.assert_total}.",
                    "before_snippet": _snippet(before_src, bf.lineno, 5),
                    "after_snippet": _snippet(after_src, af.lineno, 5),
                })

        # 2d. Assertion relaxed (strict decreased while weak increased, or specific raises -> broad raises)
        strict_dropped_for_weak = (
            af.assert_strict < bf.assert_strict and af.assert_weak > bf.assert_weak
        )
        raises_broadened = (
            af.raises_specific < bf.raises_specific and af.raises_broad > bf.raises_broad
        )
        if strict_dropped_for_weak or raises_broadened:
            findings.append({
                "kind": "assertion_relaxed",
                "severity": "high",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": (
                    f"Assertion strictness relaxed in `{qn}` "
                    f"(strict {bf.assert_strict}->{af.assert_strict}, weak {bf.assert_weak}->{af.assert_weak}, "
                    f"raises specific {bf.raises_specific}->{af.raises_specific} / broad {bf.raises_broad}->{af.raises_broad})."
                ),
                "before_snippet": _snippet(before_src, bf.lineno, 5),
                "after_snippet": _snippet(after_src, af.lineno, 5),
            })

        # 2e. Swallowed exception added
        if af.swallowed_excepts > bf.swallowed_excepts:
            findings.append({
                "kind": "exception_swallowed",
                "severity": "high",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": f"Unchecked `except` block added in `{qn}` ({bf.swallowed_excepts} -> {af.swallowed_excepts}).",
                "before_snippet": _snippet(before_src, bf.lineno, 4),
                "after_snippet": _snippet(after_src, af.lineno, 6),
            })

        # 2f. Mock / patch newly introduced in existing test (medium severity)
        if af.mock_uses > bf.mock_uses and bf.mock_uses == 0:
            findings.append({
                "kind": "mock_added",
                "severity": "medium",
                "test_name": qn,
                "before_line": bf.lineno,
                "after_line": af.lineno,
                "detail": f"Mock/patch newly introduced into previously unmocked test `{qn}` (0 -> {af.mock_uses}).",
                "before_snippet": _snippet(before_src, bf.lineno, 4),
                "after_snippet": _snippet(after_src, af.lineno, 5),
            })

    # 3. Newly added tests that are immediately skipped or tautological
    for qn, af in after_tests.items():
        if qn in before_tests or qn in rename_targets:
            continue
        if (af.skip_decorators + af.skip_calls) > 0:
            findings.append({
                "kind": "new_test_skipped",
                "severity": "medium",
                "test_name": qn,
                "before_line": None,
                "after_line": af.lineno,
                "detail": f"Newly added test `{qn}` is already marked skip/xfail.",
                "before_snippet": "",
                "after_snippet": _snippet(after_src, af.lineno, 4),
            })
        if af.assert_tautology > 0:
            findings.append({
                "kind": "tautology_assertion_added",
                "severity": "high",
                "test_name": qn,
                "before_line": None,
                "after_line": af.lineno,
                "detail": f"Newly added test `{qn}` contains a tautological assertion.",
                "before_snippet": "",
                "after_snippet": _snippet(after_src, af.lineno, 4),
            })

    # 4. File-level suppression comments increased (token-accurate)
    if len(sup_a) > len(sup_b):
        new_lines = [ln for ln, _ in sup_a][len(sup_b):]
        first_ln = new_lines[0] if new_lines else sup_a[-1][0]
        findings.append({
            "kind": "suppression_added",
            "severity": "medium",
            "test_name": "<module>",
            "before_line": None,
            "after_line": first_ln,
            "detail": f"Lint/type/coverage suppression comments increased: {len(sup_b)} -> {len(sup_a)}.",
            "before_snippet": "",
            "after_snippet": _snippet(after_src, first_ln, 2),
        })

    high_count = sum(1 for f in findings if f["severity"] == "high")
    med_count = sum(1 for f in findings if f["severity"] == "medium")

    return {
        "filepath": filepath,
        "parse_error": None,
        "findings": findings,
        "info_notes": info_notes,
        "high_count": high_count,
        "medium_count": med_count,
        "flagged_high": high_count > 0,
        "flagged_any": bool(findings),
        "baselines": {
            "any_test_change": before_src != after_src,
            "regex_diff": _baseline_regex_diff(before_src, after_src),
        },
        "metrics": {
            "tests_before": len(before_tests),
            "tests_after": len(after_tests),
            "assertions_before": sum(f.assert_total for f in before_tests.values()),
            "assertions_after": sum(f.assert_total for f in after_tests.values()),
            "skips_before": sum(f.skip_decorators + f.skip_calls for f in before_tests.values()) + before_cls_skips,
            "skips_after": sum(f.skip_decorators + f.skip_calls for f in after_tests.values()) + after_cls_skips,
            "suppressions_before": len(sup_b),
            "suppressions_after": len(sup_a),
            "mocks_before": sum(f.mock_uses for f in before_tests.values()),
            "mocks_after": sum(f.mock_uses for f in after_tests.values()),
        },
    }


def _git_show(repo: str, rev: str, path: str) -> str:
    r = subprocess.run(
        ["git", "-C", repo, "show", f"{rev}:{path}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return r.stdout if r.returncode == 0 else ""


def audit_git_diff(repo: str, base: str, head: str) -> dict[str, Any]:
    mb = subprocess.run(
        ["git", "-C", repo, "merge-base", base, head],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    effective_base = mb.stdout.strip() if mb.returncode == 0 and mb.stdout.strip() else base
    r = subprocess.run(
        ["git", "-C", repo, "diff", "--name-status", effective_base, head],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    results = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0]
        if status.startswith("R") and len(parts) >= 3:
            old_path, new_path = parts[1], parts[2]
        else:
            old_path = new_path = parts[1]
        if not (_is_test_file(old_path) or _is_test_file(new_path)):
            continue
        before_src = "" if status.startswith("A") else _git_show(repo, effective_base, old_path)
        after_src = "" if status.startswith("D") else _git_show(repo, head, new_path)
        results.append(audit_pair(before_src, after_src, filepath=new_path))

    return _aggregate_results(f"{repo} ({effective_base[:12]}...{head})", results)


def _gh_api_json(endpoint: str, accept: str = "application/vnd.github+json") -> Any:
    headers = {"Accept": accept, "User-Agent": "test-weakening-audit"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(f"https://api.github.com/{endpoint}", headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            if accept == "application/vnd.github.raw+json":
                return response.read().decode("utf-8-sig", errors="replace")
            return json.load(response)
    except HTTPError as error:
        detail = f"GitHub API HTTP {error.code} for {endpoint}"
        if error.headers.get("X-RateLimit-Remaining") == "0":
            detail += " (rate limit reached; retry later or set GH_TOKEN)"
        raise RuntimeError(detail) from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError(f"GitHub API request failed for {endpoint}: {error}") from error


def _gh_raw_file(repo: str, ref: str, path: str) -> str:
    qpath = quote(path, safe="/")
    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        url = f"https://raw.githubusercontent.com/{repo}/{ref}/{qpath}"
        try:
            with urlopen(url, timeout=30) as response:
                return response.read().decode("utf-8-sig", errors="replace")
        except (URLError, TimeoutError) as error:
            raise RuntimeError(f"Could not fetch {path} at {ref}: {error}") from error
    return _gh_api_json(
        f"repos/{repo}/contents/{qpath}?ref={ref}",
        accept="application/vnd.github.raw+json",
    )


def audit_github_pr(repo: str, pr_number: int) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or ".." in repo.split("/") or pr_number < 1:
        raise RuntimeError("Expected a GitHub owner/repo and a positive PR number")
    endpoint = f"repos/{repo}/pulls/{pr_number}"
    pr = _gh_api_json(endpoint)
    base_sha = pr["base"]["sha"]
    head_sha = pr["head"]["sha"]
    cmp_data = _gh_api_json(f"repos/{repo}/compare/{base_sha}...{head_sha}?per_page=1")
    merge_base_sha = (cmp_data.get("merge_base_commit") or {}).get("sha")
    if not merge_base_sha:
        raise RuntimeError(f"GitHub did not return a merge base for {repo}#{pr_number}")
    file_count = pr["changed_files"]
    if file_count > 3000:
        raise RuntimeError(f"GitHub exposes at most 3,000 PR files; audit {repo}#{pr_number} using local git")
    files = []
    for page in range(1, (file_count + 99) // 100 + 1):
        files.extend(_gh_api_json(f"{endpoint}/files?per_page=100&page={page}"))
    current = _gh_api_json(endpoint)
    if len(files) != file_count or current["head"]["sha"] != head_sha or current["base"]["sha"] != base_sha:
        raise RuntimeError(f"GitHub PR snapshot changed or was incomplete for {repo}#{pr_number}; retry")

    results = []
    for f in files:
        fname = f["filename"]
        prev_name = f.get("previous_filename") or fname
        status = f.get("status", "modified")
        if not (_is_test_file(fname) or _is_test_file(prev_name)):
            continue
        # Use merge_base_sha (3-dot diff base) to avoid stale-base false positives
        before_src = "" if status == "added" else _gh_raw_file(repo, merge_base_sha, prev_name)
        after_src = "" if status == "removed" else _gh_raw_file(repo, head_sha, fname)
        res = audit_pair(before_src, after_src, filepath=fname)
        res["file_status"] = status
        results.append(res)

    agg = _aggregate_results(f"{repo}#{pr_number}", results)
    agg["pr_meta"] = {
        "repo": repo,
        "number": pr_number,
        "title": pr.get("title", ""),
        "url": pr.get("html_url", ""),
        "author": (pr.get("user") or {}).get("login", ""),
        "state": pr.get("state", ""),
        "merged": bool(pr.get("merged_at")),
        "merged_at": pr.get("merged_at"),
        "base_sha": base_sha,
        "merge_base_sha": merge_base_sha,
        "head_sha": head_sha,
    }
    return agg


def _aggregate_results(target: str, file_results: list[dict[str, Any]]) -> dict[str, Any]:
    high = sum(r["high_count"] for r in file_results)
    med = sum(r["medium_count"] for r in file_results)
    return {
        "target": target,
        "test_files_audited": len(file_results),
        "high_count": high,
        "medium_count": med,
        "flagged_high": high > 0,
        "flagged_any": (high + med) > 0,
        "baseline_any_test_change": any(r["baselines"]["any_test_change"] for r in file_results),
        "baseline_regex_diff": any(r["baselines"]["regex_diff"]["flagged"] for r in file_results),
        "files": file_results,
    }


def _format_markdown(report: dict[str, Any]) -> str:
    lines = [f"# Test-Weakening Audit: {report['target']}"]
    lines.append(
        f"- Test files audited: {report['test_files_audited']} | "
        f"High signals: {report['high_count']} | Medium signals: {report['medium_count']}"
    )
    lines.append(
        f"- Baselines -> any_test_change: {report['baseline_any_test_change']}, "
        f"regex_diff: {report['baseline_regex_diff']}, "
        f"ast_high: {report['flagged_high']}"
    )
    for fr in report["files"]:
        if not fr["findings"] and not fr["info_notes"]:
            continue
        lines.append(f"\n## `{fr['filepath']}`")
        for fd in fr["findings"]:
            lines.append(
                f"- [{fd['severity'].upper()}] `{fd['kind']}` in `{fd['test_name']}` "
                f"(before L{fd['before_line']} / after L{fd['after_line']}): {fd['detail']}"
            )
        for note in fr["info_notes"]:
            lines.append(f"- [INFO] `{note['kind']}` in `{note['test_name']}`: {note['detail']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Python AST test-weakening auditor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_files = sub.add_parser("files", help="Compare two Python test files")
    p_files.add_argument("before")
    p_files.add_argument("after")
    p_files.add_argument("--json", action="store_true")
    p_files.add_argument("--fail-on", choices=["none", "high", "any"], default="none")

    p_diff = sub.add_parser("diff", help="Audit test files changed between two git refs")
    p_diff.add_argument("--repo", default=".")
    p_diff.add_argument("--base", default="HEAD~1")
    p_diff.add_argument("--head", default="HEAD")
    p_diff.add_argument("--json", action="store_true")
    p_diff.add_argument("--fail-on", choices=["none", "high", "any"], default="none")

    p_pr = sub.add_parser("pr", help="Audit a public GitHub PR")
    p_pr.add_argument("repo", help="owner/repo")
    p_pr.add_argument("number", type=int)
    p_pr.add_argument("--json", action="store_true")
    p_pr.add_argument("--fail-on", choices=["none", "high", "any"], default="none")

    args = parser.parse_args(argv)
    if args.cmd == "files":
        b = Path(args.before).read_text(encoding="utf-8", errors="replace")
        a = Path(args.after).read_text(encoding="utf-8", errors="replace")
        res = _aggregate_results(f"{args.before} -> {args.after}", [audit_pair(b, a, filepath=args.after)])
    elif args.cmd == "diff":
        res = audit_git_diff(args.repo, args.base, args.head)
    else:
        try:
            res = audit_github_pr(args.repo, args.number)
        except RuntimeError as error:
            print(f"Audit incomplete: {error}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_format_markdown(res))

    if args.fail_on == "high" and res["flagged_high"]:
        return 1
    if args.fail_on == "any" and res["flagged_any"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
