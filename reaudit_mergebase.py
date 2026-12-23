#!/usr/bin/env python3
"""Re-audit the exact same 14 matched pairs using merge_base_sha (3-dot base)."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect_pilot import GitHubClient, _audit_pr_existing_tests

data_path = Path(__file__).resolve().parent / "data" / "pilot_dataset.json"
old = json.loads(data_path.read_text(encoding="utf-8"))
gh = GitHubClient()

new_pairs = []
stale_base_count = 0
for p in old["pairs"]:
    repo = p["repo"]
    ai_num = p["ai_pr"]["number"]
    hu_num = p["human_pr"]["number"]
    ai_res = _audit_pr_existing_tests(gh, repo, ai_num)
    hu_res = _audit_pr_existing_tests(gh, repo, hu_num)
    if not ai_res or not hu_res:
        print(f"SKIP {repo} #{ai_num}/#{hu_num}")
        continue
    if ai_res["base_sha"] != ai_res["merge_base_sha"]:
        stale_base_count += 1
    if hu_res["base_sha"] != hu_res["merge_base_sha"]:
        stale_base_count += 1
    new_pairs.append({
        "pair_id": len(new_pairs) + 1,
        "repo": repo,
        "agent_source": p["agent_source"],
        "ai_pr": ai_res,
        "human_pr": hu_res,
    })
    print(
        f"Pair #{len(new_pairs)} {repo}: "
        f"AI #{ai_num} (H={ai_res['high_count']}, M={ai_res['medium_count']}, rx={ai_res['baseline_regex_diff']}, stale={ai_res['base_sha']!=ai_res['merge_base_sha']}) vs "
        f"Hu #{hu_num} (H={hu_res['high_count']}, M={hu_res['medium_count']}, rx={hu_res['baseline_regex_diff']}, stale={hu_res['base_sha']!=hu_res['merge_base_sha']})"
    )

old["collected_at_utc"] = datetime.now(timezone.utc).isoformat()
old["protocol"]["diff_base"] = "merge_base_commit.sha from GitHub compare/{base}...{head} (3-dot base to avoid stale-base false positives)"
old["protocol"]["stale_base_prs_avoided"] = stale_base_count
old["pairs"] = new_pairs
data_path.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"DONE: {len(new_pairs)} pairs, stale_base_prs={stale_base_count}, reqs={gh.req_count}")
