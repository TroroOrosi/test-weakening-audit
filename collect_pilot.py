#!/usr/bin/env python3
"""Fast, reproducible collector and paired-comparison runner for real GitHub Python PRs.

Uses GitHub REST API directly via urllib (using `gh auth token` for authenticated
5,000 req/hr quota without per-call subprocess overhead).
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_ast import _is_test_file, audit_pair

AI_ATTRIBUTION_RE = re.compile(
    r"(generated with \[?claude code|co-authored-by:.*(claude|copilot|codex|devin|cursor|gemini)|copilot-swe-agent|devin-ai|openai-codex)",
    re.IGNORECASE,
)

BOT_LOGINS = {
    "dependabot[bot]",
    "renovate[bot]",
    "github-actions[bot]",
    "pre-commit-ci[bot]",
    "copilot",
    "copilot-swe-agent[bot]",
    "devin-ai-integration[bot]",
    "coderabbitai[bot]",
    "allcontributors[bot]",
    "codecov[bot]",
}


class GitHubClient:
    def __init__(self, min_interval: float = 0.85) -> None:
        r = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.token = r.stdout.strip()
        self.req_count = 0
        self.min_interval = min_interval
        self._last = 0.0

    def _pace(self) -> None:
        gap = self.min_interval - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()

    def get_json(self, path_or_url: str) -> Any:
        url = (
            path_or_url
            if path_or_url.startswith("http")
            else f"https://api.github.com/{path_or_url.lstrip('/')}"
        )
        delay = 3.0
        last_error: Exception | None = None
        for _attempt in range(6):
            self._pace()
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "formeia-test-weakening-audit/1.1",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            self.req_count += 1
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in (403, 429, 502, 503):
                    raise
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait = float(retry_after) if retry_after else delay
                wait = min(max(wait, 2.0), 90.0)
                print(f"  HTTP {exc.code}, sleep {wait:.0f}s", file=sys.stderr, flush=True)
                time.sleep(wait)
                delay = min(delay * 2, 90.0)
        if last_error:
            raise last_error
        raise RuntimeError(f"GitHub request failed: {url}")

    def get_raw_file(self, repo: str, ref: str, path: str) -> str:
        qpath = urllib.parse.quote(path, safe="/")
        try:
            data = self.get_json(f"repos/{repo}/contents/{qpath}?ref={ref}")
        except Exception:
            return ""
        if isinstance(data, dict) and data.get("encoding") == "base64":
            return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        return ""

    def core_remaining(self) -> int:
        data = self.get_json("rate_limit")
        return int(((data.get("resources") or {}).get("core") or {}).get("remaining") or 0)

    def search_prs(self, query: str, per_page: int = 50, pages: int = 1) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_size = min(per_page, 100)
        for page in range(1, pages + 1):
            q = urllib.parse.quote(query, safe="")
            data = self.get_json(
                f"search/issues?q={q}&sort=updated&order=desc&per_page={page_size}&page={page}"
            )
            batch = data.get("items") or []
            items.extend(batch)
            if len(batch) < page_size:
                break
            time.sleep(2.5)
        return items


def _is_human_pr(pr: dict[str, Any]) -> bool:
    user = pr.get("user") or {}
    login = (user.get("login") or "").lower()
    utype = (user.get("type") or "").lower()
    if utype == "bot" or login.endswith("[bot]") or login in BOT_LOGINS:
        return False
    text = f"{pr.get('title') or ''}\n{pr.get('body') or ''}"
    if AI_ATTRIBUTION_RE.search(text):
        return False
    return True


def _body_matches_agent(agent_name: str, pr: dict[str, Any]) -> bool:
    text = f"{pr.get('title') or ''}\n{pr.get('body') or ''}".lower()
    if agent_name == "claude-code":
        return "claude code" in text
    if agent_name == "codex":
        return "codex" in text
    return True


def _audit_pr_existing_tests(
    gh: GitHubClient,
    repo: str,
    pr_number: int,
    *,
    require_merged: bool = True,
    agent_name: str = "",
) -> dict[str, Any] | None:
    try:
        pr = gh.get_json(f"repos/{repo}/pulls/{pr_number}")
        if require_merged and not pr.get("merged_at"):
            return None
        if not require_merged and pr.get("merged_at"):
            return None
        if agent_name and not _body_matches_agent(agent_name, pr):
            return None
        files = gh.get_json(f"repos/{repo}/pulls/{pr_number}/files?per_page=100")
    except Exception:
        return None

    existing_test_files = []
    for f in files:
        fname = f["filename"]
        prev_name = f.get("previous_filename") or fname
        status = f.get("status", "modified")
        if status == "added":
            continue
        if _is_test_file(fname) or _is_test_file(prev_name):
            existing_test_files.append((status, prev_name, fname))

    if not existing_test_files:
        return None

    base_sha = pr["base"]["sha"]
    head_sha = pr["head"]["sha"]
    try:
        cmp_data = gh.get_json(f"repos/{repo}/compare/{base_sha}...{head_sha}")
        merge_base_sha = (cmp_data.get("merge_base_commit") or {}).get("sha") or base_sha
    except Exception:
        merge_base_sha = base_sha

    file_results = []
    for status, prev_name, fname in existing_test_files[:10]:
        before_src = gh.get_raw_file(repo, merge_base_sha, prev_name)
        after_src = "" if status == "removed" else gh.get_raw_file(repo, head_sha, fname)
        if not before_src:
            continue
        res = audit_pair(before_src, after_src, filepath=fname)
        res["file_status"] = status
        file_results.append(res)

    if not file_results:
        return None

    high = sum(r["high_count"] for r in file_results)
    med = sum(r["medium_count"] for r in file_results)
    info_count = sum(len(r["info_notes"]) for r in file_results)
    finding_kinds = sorted({fd["kind"] for r in file_results for fd in r["findings"]})

    return {
        "repo": repo,
        "number": pr_number,
        "url": pr.get("html_url", ""),
        "title": pr.get("title", ""),
        "author": (pr.get("user") or {}).get("login", ""),
        "merged_at": pr.get("merged_at"),
        "state": pr.get("state"),
        "closed_at": pr.get("closed_at"),
        "base_sha": base_sha,
        "merge_base_sha": merge_base_sha,
        "head_sha": head_sha,
        "existing_test_files_total": len(existing_test_files),
        "existing_test_files_audited": len(file_results),
        "high_count": high,
        "medium_count": med,
        "info_count": info_count,
        "flagged_high": high > 0,
        "flagged_any": (high + med) > 0,
        "baseline_any_test_change": any(r["baselines"]["any_test_change"] for r in file_results),
        "baseline_regex_diff": any(r["baselines"]["regex_diff"]["flagged"] for r in file_results),
        "finding_kinds": finding_kinds,
        "files": file_results,
    }


def _find_paired_human_pr(gh: GitHubClient, repo: str, exclude_numbers: set[int]) -> dict[str, Any] | None:
    try:
        prs = gh.get_json(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=25")
    except Exception:
        return None
    checked = 0
    for pr in prs:
        num = pr.get("number")
        if not num or num in exclude_numbers:
            continue
        if not pr.get("merged_at"):
            continue
        if not _is_human_pr(pr):
            continue
        checked += 1
        if checked > 12:
            break
        audited = _audit_pr_existing_tests(gh, repo, num)
        if audited:
            return audited
    return None


MERGED_SOURCES = [
    ("copilot-swe-agent", "is:pr is:merged author:app/copilot-swe-agent language:python"),
    ("claude-code", 'is:pr is:merged "Generated with [Claude Code]" language:python'),
    ("devin", "is:pr is:merged author:app/devin-ai-integration language:python"),
    ("codex", 'is:pr is:merged "Generated by Codex" language:python'),
]

UNMERGED_SOURCES = [
    ("copilot-swe-agent", "is:pr is:closed is:unmerged author:app/copilot-swe-agent language:python"),
    ("claude-code", 'is:pr is:closed is:unmerged "Generated with [Claude Code]" language:python'),
    ("devin", "is:pr is:closed is:unmerged author:app/devin-ai-integration language:python"),
    ("codex", 'is:pr is:closed is:unmerged "Generated by Codex" language:python'),
]


def _audit_commit_files(
    gh: GitHubClient,
    repo: str,
    before_sha: str,
    after_sha: str,
    files: list[dict[str, Any]],
) -> dict[str, Any] | None:
    existing = []
    for f in files:
        fname = f.get("filename") or ""
        prev = f.get("previous_filename") or fname
        status = f.get("status", "modified")
        if status == "added":
            continue
        if _is_test_file(fname) or _is_test_file(prev):
            existing.append((status, prev, fname))
    if not existing:
        return None
    file_results = []
    for status, prev_name, fname in existing[:10]:
        before_src = gh.get_raw_file(repo, before_sha, prev_name)
        after_src = "" if status == "removed" else gh.get_raw_file(repo, after_sha, fname)
        if not before_src:
            continue
        res = audit_pair(before_src, after_src, filepath=fname)
        res["file_status"] = status
        file_results.append(res)
    if not file_results:
        return None
    return {
        "existing_test_files_audited": len(file_results),
        "high_count": sum(r["high_count"] for r in file_results),
        "medium_count": sum(r["medium_count"] for r in file_results),
        "baseline_regex_diff": any(r["baselines"]["regex_diff"]["flagged"] for r in file_results),
        "finding_kinds": sorted({fd["kind"] for r in file_results for fd in r["findings"]}),
        "files": file_results,
    }


def audit_first_commit(gh: GitHubClient, pr: dict[str, Any]) -> dict[str, Any] | None:
    repo = pr["repo"]
    number = pr["number"]
    try:
        commits = gh.get_json(f"repos/{repo}/pulls/{number}/commits?per_page=100")
    except Exception as exc:
        print(f"  first-commit list failed {repo}#{number}: {exc}", file=sys.stderr, flush=True)
        return None
    if not commits:
        return None
    first = commits[0]
    sha = first["sha"]
    try:
        commit = gh.get_json(f"repos/{repo}/commits/{sha}")
    except Exception as exc:
        print(f"  first-commit fetch failed {repo}#{number}: {exc}", file=sys.stderr, flush=True)
        return None
    parents = commit.get("parents") or []
    if not parents:
        return None
    parent = parents[0]["sha"]
    audited = _audit_commit_files(gh, repo, parent, sha, commit.get("files") or [])
    first_high = 0 if audited is None else audited["high_count"]
    first_med = 0 if audited is None else audited["medium_count"]
    final_high = int(pr.get("high_count") or 0)
    merged = bool(pr.get("merged_at"))
    from rates import review_outcome

    return {
        "repo": repo,
        "number": number,
        "merged": merged,
        "commit_count_first_page": len(commits),
        "commit_count_capped": len(commits) >= 100,
        "single_commit": len(commits) == 1,
        "first_sha": sha,
        "parent_sha": parent,
        "first_high": first_high,
        "first_medium": first_med,
        "first_regex": False if audited is None else audited["baseline_regex_diff"],
        "final_high": final_high,
        "final_medium": int(pr.get("medium_count") or 0),
        "outcome": review_outcome(first_high, final_high, merged),
        "files": [] if audited is None else audited["files"],
    }


def collect_pilot(
    target_pairs: int = 20,
    max_per_repo: int = 2,
    *,
    resume_pairs: list[dict[str, Any]] | None = None,
    pages: int = 1,
    min_interval: float = 0.85,
    gh: GitHubClient | None = None,
) -> dict[str, Any]:
    gh = gh or GitHubClient(min_interval=min_interval)
    sources = MERGED_SOURCES

    pairs: list[dict[str, Any]] = list(resume_pairs or [])
    for i, pair in enumerate(pairs, start=1):
        pair["pair_id"] = i
    repo_counts: dict[str, int] = {}
    used_prs: dict[str, set[int]] = {}
    got_by_agent: dict[str, int] = {}
    for pair in pairs:
        repo_counts[pair["repo"]] = repo_counts.get(pair["repo"], 0) + 1
        used = used_prs.setdefault(pair["repo"], set())
        used.add(pair["ai_pr"]["number"])
        used.add(pair["human_pr"]["number"])
        agent = pair.get("agent_source") or ""
        got_by_agent[agent] = got_by_agent.get(agent, 0) + 1
    checked_candidates = 0
    stop_for_quota = False

    quotas = {
        "copilot-swe-agent": max(1, target_pairs // 4 + 1),
        "claude-code": max(1, target_pairs // 4 + 1),
        "devin": max(1, target_pairs // 4),
        "codex": max(1, target_pairs // 4),
    }

    for agent_name, query in sources:
        if len(pairs) >= target_pairs or stop_for_quota:
            break
        want = quotas[agent_name]
        got = got_by_agent.get(agent_name, 0)
        if got >= want:
            continue
        print(f"[search] {agent_name}: {query}", file=sys.stderr, flush=True)
        try:
            candidates = gh.search_prs(query, per_page=40, pages=pages)
        except Exception as e:
            print(f"  search error: {e}", file=sys.stderr, flush=True)
            continue

        for cand in candidates:
            if got >= want or len(pairs) >= target_pairs:
                break
            if checked_candidates and checked_candidates % 25 == 0:
                try:
                    left = gh.core_remaining()
                except Exception:
                    left = 9999
                print(f"  core remaining {left}", file=sys.stderr, flush=True)
                if left < 500:
                    stop_for_quota = True
                    break
            repo_url = cand.get("repository_url", "")
            repo = "/".join(repo_url.rstrip("/").split("/")[-2:])
            num = int(cand["number"])
            if repo_counts.get(repo, 0) >= max_per_repo:
                continue
            if num in used_prs.get(repo, set()):
                continue
            checked_candidates += 1
            ai_res = _audit_pr_existing_tests(gh, repo, num, agent_name=agent_name)
            if not ai_res:
                continue
            exclude = used_prs.setdefault(repo, set())
            exclude.add(num)
            human_res = _find_paired_human_pr(gh, repo, exclude)
            if not human_res:
                continue
            exclude.add(human_res["number"])
            repo_counts[repo] = repo_counts.get(repo, 0) + 1
            got += 1
            pairs.append({
                "pair_id": len(pairs) + 1,
                "repo": repo,
                "agent_source": agent_name,
                "ai_pr": ai_res,
                "human_pr": human_res,
            })
            print(
                f"  pair #{len(pairs)} [{agent_name}] {repo}: "
                f"AI #{num} (H={ai_res['high_count']}, M={ai_res['medium_count']}, rx={ai_res['baseline_regex_diff']}) vs "
                f"Human #{human_res['number']} (H={human_res['high_count']}, M={human_res['medium_count']}, rx={human_res['baseline_regex_diff']}) "
                f"[reqs={gh.req_count}]",
                file=sys.stderr,
                flush=True,
            )

    return {
        "schema_version": "1.1",
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": {
            "target_pairs": target_pairs,
            "max_per_repo": max_per_repo,
            "ai_queries": [q for _, q in sources],
            "inclusion_rule": (
                "Merged PR modifying/removing/renaming >=1 existing Python test file, "
                "paired 1:1 with nearest merged non-bot non-AI PR in the exact same repository "
                "modifying >=1 existing Python test file. Claude Code and Codex candidates must "
                "repeat the attribution phrase in the PR body."
            ),
            "checked_ai_candidates": checked_candidates,
            "api_requests": gh.req_count,
            "search_pages": pages,
            "diff_base": "merge_base_commit.sha from GitHub compare/{base}...{head} (3-dot base to avoid stale-base false positives)",
            "resumed_pairs": len(resume_pairs or []),
        },
        "pairs": pairs,
        "_gh": gh,
    }


def collect_unmerged(
    gh: GitHubClient,
    target: int,
    *,
    pages: int = 1,
    max_per_repo: int = 2,
) -> tuple[list[dict[str, Any]], int]:
    found: list[dict[str, Any]] = []
    repo_counts: dict[str, int] = {}
    checked = 0
    per_agent = max(1, target // 4)
    for agent_name, query in UNMERGED_SOURCES:
        if len(found) >= target:
            break
        got = 0
        print(f"[unmerged] {agent_name}: {query}", file=sys.stderr, flush=True)
        try:
            candidates = gh.search_prs(query, per_page=30, pages=pages)
        except Exception as exc:
            print(f"  search error: {exc}", file=sys.stderr, flush=True)
            continue
        for cand in candidates:
            if got >= per_agent or len(found) >= target:
                break
            repo = "/".join((cand.get("repository_url") or "").rstrip("/").split("/")[-2:])
            num = int(cand["number"])
            if repo_counts.get(repo, 0) >= max_per_repo:
                continue
            checked += 1
            audited = _audit_pr_existing_tests(
                gh, repo, num, require_merged=False, agent_name=agent_name
            )
            if not audited:
                continue
            audited["agent_source"] = agent_name
            found.append(audited)
            repo_counts[repo] = repo_counts.get(repo, 0) + 1
            got += 1
            print(
                f"  unmerged #{len(found)} [{agent_name}] {repo}#{num} "
                f"H={audited['high_count']} M={audited['medium_count']} rx={audited['baseline_regex_diff']}",
                file=sys.stderr,
                flush=True,
            )
    return found, checked


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=20)
    parser.add_argument("--max-per-repo", type=int, default=2)
    parser.add_argument("--out", default="data/pilot_dataset.json")
    parser.add_argument("--resume", default="", help="Existing dataset JSON to keep and extend")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--unmerged", type=int, default=0, help="Closed-unmerged AI PRs that touch existing tests")
    parser.add_argument("--first-commit", action="store_true")
    parser.add_argument("--min-interval", type=float, default=0.85)
    parser.add_argument("--patches-only", action="store_true", help="Fetch file patches for high-severity PRs in --resume")
    args = parser.parse_args()

    resume_pairs: list[dict[str, Any]] = []
    prior: dict[str, Any] = {}
    if args.resume:
        prior = json.loads(Path(args.resume).read_text(encoding="utf-8"))
        resume_pairs = list(prior.get("pairs") or [])

    gh = GitHubClient(min_interval=args.min_interval)

    if args.patches_only:
        if not prior:
            print("--patches-only needs --resume", file=sys.stderr)
            return 2
        patches = []
        seen = []
        for pair in resume_pairs:
            for role in ("ai_pr", "human_pr"):
                pr = pair[role]
                if pr.get("high_count"):
                    seen.append(pr)
        for pr in prior.get("unmerged_ai") or []:
            if pr.get("high_count"):
                seen.append(pr)
        for pr in seen:
            try:
                files = gh.get_json(f"repos/{pr['repo']}/pulls/{pr['number']}/files?per_page=100")
            except Exception as exc:
                print(f"patch failed {pr['repo']}#{pr['number']}: {exc}", file=sys.stderr)
                continue
            kept = []
            for f in files:
                name = f.get("filename") or ""
                if not _is_test_file(name) and not _is_test_file(f.get("previous_filename") or ""):
                    continue
                patch = f.get("patch") or ""
                if not patch:
                    continue
                kept.append({
                    "filename": name,
                    "status": f.get("status"),
                    "patch": patch[:8000],
                })
            patches.append({"repo": pr["repo"], "number": pr["number"], "files": kept})
            print(f"patched {pr['repo']}#{pr['number']} files={len(kept)}", file=sys.stderr, flush=True)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(patches, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved patches for {len(patches)} PRs to {out_path}")
        return 0

    collected = collect_pilot(
        target_pairs=args.pairs,
        max_per_repo=args.max_per_repo,
        resume_pairs=resume_pairs,
        pages=args.pages,
        min_interval=args.min_interval,
        gh=gh,
    )
    gh = collected.pop("_gh")
    data = collected
    prior_proto = prior.get("protocol") or {}
    data["protocol"]["checked_ai_candidates"] += int(prior_proto.get("checked_ai_candidates") or 0)
    if prior_proto.get("stale_base_prs_avoided"):
        data["protocol"]["stale_base_prs_avoided"] = prior_proto["stale_base_prs_avoided"]
        data["protocol"]["stale_base_note"] = (
            f"On the resumed pilot, base.sha differed from merge_base_commit.sha on "
            f"{prior_proto['stale_base_prs_avoided']} PRs. Auditing BerriAI/litellm#61180 "
            f"against base.sha produced 5 false high-severity findings on an additive pull request."
        )

    out_path = Path(args.out)

    def checkpoint() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        data["protocol"]["api_requests"] = gh.req_count
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    unmerged_checked = 0
    if args.unmerged:
        unmerged, unmerged_checked = collect_unmerged(
            gh, args.unmerged, pages=args.pages, max_per_repo=args.max_per_repo
        )
        data["unmerged_ai"] = unmerged
        data["protocol"]["unmerged_target"] = args.unmerged
        data["protocol"]["unmerged_checked_candidates"] = unmerged_checked
        data["protocol"]["unmerged_queries"] = [q for _, q in UNMERGED_SOURCES]
        checkpoint()
    else:
        data["unmerged_ai"] = list(prior.get("unmerged_ai") or [])

    if args.first_commit:
        first_rows = []
        targets = [p["ai_pr"] for p in data["pairs"]] + list(data.get("unmerged_ai") or [])
        # Skip PRs already present in a prior first_commits list.
        done = {
            (row["repo"], row["number"])
            for row in (prior.get("first_commits") or [])
        }
        kept = [row for row in (prior.get("first_commits") or [])]
        for pr in targets:
            key = (pr["repo"], pr["number"])
            if key in done:
                continue
            row = audit_first_commit(gh, pr)
            if row is None:
                continue
            # Drop file bodies from the summary row's weight: keep findings only.
            slim_files = []
            for fr in row.get("files") or []:
                slim_files.append({
                    "filepath": fr.get("filepath"),
                    "high_count": fr.get("high_count"),
                    "medium_count": fr.get("medium_count"),
                    "findings": fr.get("findings"),
                    "baselines": fr.get("baselines"),
                })
            row["files"] = slim_files
            kept.append(row)
            done.add(key)
            print(
                f"  first {pr['repo']}#{pr['number']} {row['outcome']} "
                f"firstH={row['first_high']} finalH={row['final_high']} commits={row['commit_count_first_page']}",
                file=sys.stderr,
                flush=True,
            )
            if len(kept) % 5 == 0:
                data["first_commits"] = kept
                checkpoint()
        first_rows = kept
        data["first_commits"] = first_rows
    else:
        data["first_commits"] = list(prior.get("first_commits") or [])

    checkpoint()
    print(
        f"Saved {len(data['pairs'])} matched pairs, "
        f"{len(data.get('unmerged_ai') or [])} unmerged AI PRs, "
        f"{len(data.get('first_commits') or [])} first-commit audits to {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
