#!/usr/bin/env python3
"""Re-apply the current auditor to files already sampled, using stored SHAs.

    python -I reaudit_dataset.py data/pilot_dataset.json data/study_dataset.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_ast import audit_pair
from collect_pilot import GitHubClient


def _refresh_pr(gh: GitHubClient, pr: dict) -> None:
    refreshed = []
    for fr in pr.get("files") or []:
        path = fr.get("filepath") or ""
        status = fr.get("file_status") or "modified"
        before = gh.get_raw_file(pr["repo"], pr["merge_base_sha"], path)
        after = "" if status == "removed" else gh.get_raw_file(pr["repo"], pr["head_sha"], path)
        if not before:
            refreshed.append(fr)
            print(f"  keep {pr['repo']}#{pr['number']} {path} (before unavailable)", file=sys.stderr)
            continue
        res = audit_pair(before, after, filepath=path)
        res["file_status"] = status
        refreshed.append(res)
    pr["files"] = refreshed
    pr["high_count"] = sum(r.get("high_count") or 0 for r in refreshed)
    pr["medium_count"] = sum(r.get("medium_count") or 0 for r in refreshed)
    pr["info_count"] = sum(len(r.get("info_notes") or []) for r in refreshed)
    pr["flagged_high"] = pr["high_count"] > 0
    pr["flagged_any"] = any(r.get("flagged_any") for r in refreshed)
    pr["baseline_regex_diff"] = any(
        ((r.get("baselines") or {}).get("regex_diff") or {}).get("flagged") for r in refreshed
    )
    pr["baseline_any_test_change"] = any(
        (r.get("baselines") or {}).get("any_test_change") for r in refreshed
    )
    pr["finding_kinds"] = sorted({
        fd["kind"] for r in refreshed for fd in (r.get("findings") or [])
    })


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    data = json.loads(src.read_text(encoding="utf-8"))
    gh = GitHubClient(min_interval=0.8)
    prs = []
    for pair in data.get("pairs") or []:
        prs.append(pair["ai_pr"])
        prs.append(pair["human_pr"])
    prs.extend(data.get("unmerged_ai") or [])
    for i, pr in enumerate(prs, start=1):
        print(f"[{i}/{len(prs)}] {pr['repo']}#{pr['number']}", file=sys.stderr, flush=True)
        _refresh_pr(gh, pr)
        if i % 4 == 0:
            dst.parent.mkdir(parents=True, exist_ok=True)
            data["protocol"]["reaudited"] = True
            data["protocol"]["api_requests_reaudit"] = gh.req_count
            dst.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    data["protocol"]["reaudited"] = True
    data["protocol"]["auditor"] = "complete-file AST + tokenize, with test_renamed suppression"
    data["protocol"]["api_requests_reaudit"] = gh.req_count
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Re-audited {len(prs)} PRs ({gh.req_count} API requests) -> {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
