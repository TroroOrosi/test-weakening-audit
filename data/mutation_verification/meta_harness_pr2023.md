# meta-harness PR #2023 検証レポート — 「重複したテスト32件を消した」は本当か

- 対象: https://github.com/davecthomas/meta-harness/pull/2023
- 変更前（merge-base）: `9b4f1ef6c1f9c115a4591944600d4eb80e28629d`
- 変更後（head）: `69f7d3e94a0af31c181a4e8f12cedf29c74b4f7f`
- 検証日: 2026-12-24（Linux 環境で実際に clone・テスト実行・ミューテーション検証）
- GitHub へのログイン・コメント・Issue・PR 作成・push はしていない。作者・個人については調べていない。

## 要約

- 環境構築: 成功（git clone 可、uv で依存関係導入、PostgreSQL 16.2 を環境内で起動し db マーカーのテストも実行）
- 変更前テスト（検証スコープ39ファイル、env依存81件を除く）: 1,454 passed / 1 failed / 2 errors / 81 deselected
- 変更後テスト（同スコープ）: 1,419 passed / 1 failed / 81 deselected
- 削除テスト32件の最終結果: **残ったテストが気づいた 32 件 / 気づかなかった 0 件 / 判定できない 0 件**
  - Muse の Linux 環境で 30 件。Temporal が起動せず残った #12・#13 は GitHub Actions で確認（§6）。2つの環境の両方で確かめたのは #1 と #10 の 2 件で、残りの 30 件は、それぞれ1つの環境で1回の確認。
  - §1〜§5 は、Muse の環境での結果をそのまま載せている。

判定方法: 削除されたテストが守っていた動作を本体コード `src/meta_harness/` の1か所でわざと壊し、まず変更前でその削除対象テストが FAIL することを確認し、次に同じ壊し方を変更後に入れて、残っているテスト（下記スコープ）が FAIL して気づくかを確認した。壊した変更は1件ごとに `git checkout` で戻し、`git status --porcelain -- src tests` が空であることを確認した。

スコープの注記: 全テストは変更後で10,143件あり、32件すべてのミューテーションで毎回全件実行するのはこの環境（共有CPU約1.5）では非現実的なため、変更後の実行範囲は「削除テストのファイル＋PR差分で吸収先とみられるファイル＋同じモジュールを直接参照する近接ファイル」に絞った（各件に明記）。したがって「気づかなかった」はこの範囲内での判定である。逆に「気づいた」は範囲内で実際に FAIL したテスト名を挙げているので、その範囲では確定である。なお Temporal の time-skipping テストサーバー（`WorkflowEnvironment.start_time_skipping()`）はこの環境では起動が完了せず（115秒待っても開始せず、削除対象テスト単体では30秒タイムアウトで ERROR）、`env` fixture を使うテスト81件はベースライン・変更後スコープ実行のいずれでも除外した。削除テスト自体が `env` 依存の #12・#13 は「判定できない」とした。

## 1. 環境確認（実行コマンドと生出力）

```text
$ git --version
git version 2.43.0
exit:0
$ python3 --version
Python 3.12.3
exit:0
$ which uv; uv --version
/bin/bash: line 5: uv: command not found
exit:127
$ which pytest; pytest --version
/bin/bash: line 6: pytest: command not found
exit:127
$ which postgres psql initdb pg_ctl
exit:1
$ postgres --version
/bin/bash: line 8: postgres: command not found
exit:127
$ psql --version
/bin/bash: line 9: psql: command not found
exit:127
$ uname -a
Linux htch-runtime 7.0.0-58-generic #1 SMP PREEMPT_DYNAMIC Thu Dec 17 13:49:52 UTC 2026 x86_64 x86_64 x86_64 GNU/Linux
$ nproc; free -h | head -2
4
               total        used        free      shared  buff/cache   available
Mem:           7.8Gi       7.4Gi       317Mi       144Mi       510Mi       440Mi
```

初期状態では `uv`・`pytest`・PostgreSQL は無かった。次のように環境内で用意した（いずれも実際に実行し成功）:

```text
$ pip3 install --break-system-packages uv   # uv 0.14.0 を導入
Successfully installed uv-0.14.0
$ uv --version
uv 0.14.0 (x86_64-unknown-linux-gnu)
$ git clone https://github.com/davecthomas/meta-harness.git repo
Cloning into 'repo'...   (exit 0)
$ pip3 install --break-system-packages pgserver   # PostgreSQL バイナリ同梱 wheel
Successfully installed fasteners-0.20 pgserver-0.1.4 psutil-7.2.2
$ postgres --version / psql --version   (pgserver 同梱バイナリ)
postgres (PostgreSQL) 16.2 / psql (PostgreSQL) 16.2
```

PostgreSQL は root では起動できないため、データディレクトリを `/tmp/pg2023/data` に作り、非rootユーザー `nobody` で `initdb`（`--auth=trust`）→ `pg_ctl -o '-p 55432 -k /tmp/pg2023/run -c listen_addresses=127.0.0.1' start` で起動した。`psql -h 127.0.0.1 -p 55432 -U postgres -Atc 'select version();'` は `PostgreSQL 16.2 on x86_64-pc-linux-gnu` を返した。テスト側の接続先は `tests/conftest.py` と `pyproject.toml` の db マーカー説明（`MH_DATABASE_URL`）に従い、`MH_DATABASE_URL` に 127.0.0.1:55432 の PostgreSQL を指定した。

依存関係は変更前・変更後の各チェックアウトで `uv sync --frozen`（exit 0）で入れた。テスト実行は各チェックアウトの `.venv/bin/pytest` を使った（pytest 9.2.0 等は `pyproject.toml` の dev グループ）。

## 2. 変更前・変更後のテスト実行

```text
$ MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider <検証スコープ39ファイル> --deselect（env依存81件）
変更前 (9b4f1ef6): 1 failed, 1454 passed, 81 deselected, 2 errors in 412.99s
変更後 (69f7d3e9): 1 failed, 1419 passed, 81 deselected in 170.12s
```

検証スコープは、32件のミューテーションで変更後に実行するファイルの和集合（39ファイル）である。変更前の 2 errors は削除対象の #12・#13（いずれも `env` 依存で、Temporal テストサーバー起動待ちのまま120秒タイムアウト）。両側共通の 1 failed は `tests/test_said.py::test_every_service_app_has_the_scrubbing_handler` で、この環境の `ALL_PROXY` 環境変数を httpx が解釈できないことによる環境起因の失敗であり、PRの変更とは無関係（ミューテーション実行では proxy 環境変数を外して実行したため、この失敗は出ていない）。

全テスト（変更前10,180件／変更後10,143件）の実行も試みたが、この環境では変更前で約15%まで進んだ時点で`env` 依存テストのタイムアウトが相次ぎ、完走は非現実的だったため、上記スコープのベースラインで代替した。並列実行（`-n 4`）も試したが、共有CPU約1.5の環境ではタイムアウトとエラーが増えたため、直列実行に切り替えた。

収集件数（`pytest --collect-only -q`）: 変更前 10,180 件、変更後 10,143 件（差 -37）。変更後では db マーカーが 2,119 件、db 以外が 8,024 件で、PostgreSQL を起動したため db テストもスキップされず実行された。

## 3. 削除されたテスト関数32件の一覧

差分（merge-base..head、28ファイル、70 insertions / 302 deletions、すべて `tests/` 配下で本体コードの変更なし）では、`def test_` の削除が35件、追加が3件だった。追加3件は既存テストのパラメータ化・改名による継続（`test_an_opened_pull_request_records_its_summary_and_source`、`test_plain_text_is_posted_as_it_is_with_no_model_call`、`test_wait_checks_names_the_checks_that_passed`→`..._and_each_failed_one_with_its_summary`）なので、消えたテスト関数は 35-3=32 件で、PR説明の「32件」と一致する。収集 nodeid の差では、消えた nodeid が47件・増えた nodeid が10件（パラメータ展開の増減を含む）。32件のうちパラメータ化で複数 nodeid になるのは #24（autonomy 3件）、#27（facts 10件）、#29（bypass 2件）。

| # | ファイル | 削除されたテスト関数 | 判定 |
|---|---|---|---|
| 1 | `tests/health/test_page.py` | `test_a_dismissed_problem_is_listed_after_the_rest_of_its_kind_whatever_its_priority` | 残ったテストが気づいた |
| 2 | `tests/health/test_store.py` | `test_a_deploy_whose_end_never_came_counts_for_the_longest_an_update_runs` | 残ったテストが気づいた |
| 3 | `tests/health/test_summary.py` | `test_every_defect_gets_a_summary_whatever_its_priority` | 残ったテストが気づいた |
| 4 | `tests/run_service/test_base_failures.py` | `test_a_failure_only_the_head_has_is_the_changes` | 残ったテストが気づいた |
| 5 | `tests/run_service/test_fix_changed_nothing.py` | `test_a_fix_round_that_pushed_says_it_changed_something_and_a_request_from_before_says_nothing` | 残ったテストが気づいた |
| 6 | `tests/run_service/test_pr_summary.py` | `test_a_fallback_is_recorded_as_the_meta_harness_s` | 残ったテストが気づいた |
| 7 | `tests/run_service/test_pr_title.py` | `test_a_list_item_s_number_ends_no_title` | 残ったテストが気づいた |
| 8 | `tests/run_service/test_provenance.py` | `test_the_version_is_the_running_meta_harnesses_when_none_is_given` | 残ったテストが気づいた |
| 9 | `tests/run_service/test_restart_counts.py` | `test_a_reopen_that_starts_a_new_run_counts_as_the_checks_start` | 残ったテストが気づいた |
| 10 | `tests/run_service/test_review_activities.py` | `test_a_fix_prompt_for_failed_checks_carries_their_output` | 残ったテストが気づいた |
| 11 | `tests/run_service/test_review_activities.py` | `test_a_failed_check_is_reported_with_its_summary` | 残ったテストが気づいた |
| 12 | `tests/run_service/test_review_loop.py` | `test_a_failure_only_the_pull_request_has_still_goes_to_a_fix` | 判定できない |
| 13 | `tests/run_service/test_rounds_asked.py` | `test_a_fix_round_for_findings_names_the_review_round_it_fixes` | 判定できない |
| 14 | `tests/run_service/test_run_provenance.py` | `test_a_hand_started_workflows_runs_are_its_tasks` | 残ったテストが気づいた |
| 15 | `tests/run_service/test_summaries.py` | `test_a_text_that_says_what_changed_is_usable` | 残ったテストが気づいた |
| 16 | `tests/run_service/test_summaries.py` | `test_the_run_s_marked_summary_stands_when_usable` | 残ったテストが気づいた |
| 17 | `tests/run_service/test_summaries.py` | `test_an_unmarked_last_message_is_not_a_summary` | 残ったテストが気づいた |
| 18 | `tests/run_service/test_summaries.py` | `test_with_a_record_an_earlier_turn_s_text_is_not_the_summary` | 残ったテストが気づいた |
| 19 | `tests/run_service/test_summaries.py` | `test_a_check_result_beside_code_that_names_the_change_is_usable` | 残ったテストが気づいた |
| 20 | `tests/run_service/test_summaries.py` | `test_the_fallback_leaves_out_the_plan_the_run_wrote` | 残ったテストが気づいた |
| 21 | `tests/run_service/test_writing.py` | `test_a_text_that_only_names_the_product_is_posted_with_no_rewrite` | 残ったテストが気づいた |
| 22 | `tests/supervisor/test_cause_lifts.py` | `test_a_person_step_with_no_button_offers_retry_after_it_and_muxxy_takes_none` | 残ったテストが気づいた |
| 23 | `tests/supervisor/test_cause_on_card.py` | `test_a_failure_with_no_record_says_its_line_and_the_retry` | 残ったテストが気づいた |
| 24 | `tests/supervisor/test_claims.py` | `test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it` | 残ったテストが気づいた |
| 25 | `tests/supervisor/test_retry_coming.py` | `test_with_the_retry_remedy_turned_off_nothing_is_coming` | 残ったテストが気づいた |
| 26 | `tests/supervisor/test_rules.py` | `test_a_yolo_goal_that_resumes_takes_the_move_left_on_a_task_it_set_aside` | 残ったテストが気づいた |
| 27 | `tests/supervisor/test_rules.py` | `test_at_assertive_the_same_stops_are_still_set_aside` | 残ったテストが気づいた |
| 28 | `tests/supervisor/test_rules.py` | `test_needs_you_leaves_out_a_paused_goals_task_that_waits_for_its_resume` | 残ったテストが気づいた |
| 29 | `tests/supervisor/test_waits_for_review.py` | `test_a_merge_state_github_has_not_worked_out_is_unread_and_never_ready` | 残ったテストが気づいた |
| 30 | `tests/tasks/test_task_service.py` | `test_a_steer_message_is_taken_while_a_run_is_in_progress` | 残ったテストが気づいた |
| 31 | `tests/tasks/test_waits_on.py` | `test_a_task_row_with_no_waits_on_reads_back_as_null` | 残ったテストが気づいた |
| 32 | `tests/trackers/test_add_section.py` | `test_jira_appends_the_section_to_the_description_in_wiki_markup_and_keeps_the_earlier_text` | 残ったテストが気づいた |

## 4. 1件ごとのミューテーション検証詳細

### #1 `test_a_dismissed_problem_is_listed_after_the_rest_of_its_kind_whatever_its_priority`

- ファイル: `tests/health/test_page.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: listed()の並び替えから「dismissedは後ろ」のキーを外す（`src/meta_harness/health/store.py` の1か所）

```diff
diff --git a/src/meta_harness/health/store.py b/src/meta_harness/health/store.py
index 13c1b1ce..d798ab36 100644
--- a/src/meta_harness/health/store.py
+++ b/src/meta_harness/health/store.py
@@ -1303,7 +1303,6 @@ def listed(conn: psycopg.Connection, now: datetime | None = None, quiet: bool =
     rows.sort(
         key=lambda r: (
             KIND_ORDER.index(r["kind"]) if r["kind"] in KIND_ORDER else len(KIND_ORDER),
-            r["state"] == rules.DISMISSED,
             r["priority"] != rules.HIGH,
         )
     )
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/health/test_page.py::test_a_dismissed_problem_is_listed_after_the_rest_of_its_kind_whatever_its_priority`（4.4秒）
  - 結果: exit=1 / 1 failed in 1.23s
  - 失敗したテスト: `tests/health/test_page.py::test_a_dismissed_problem_is_listed_after_the_rest_of_its_kind_whatever_its_priority`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/health/test_page.py tests/health/test_store.py tests/health/test_applies.py`（4.4秒、対象範囲は上記スコープ 3 ファイル）
  - 結果: exit=1 / 1 failed, 94 passed in 2.28s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/health/test_page.py::test_only_a_dismissed_problem_carries_a_dismissal_and_it_is_listed_after_the_rest`
- 判定: **残ったテストが気づいた**

### #2 `test_a_deploy_whose_end_never_came_counts_for_the_longest_an_update_runs`

- ファイル: `tests/health/test_store.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: 終了時刻のないdeployのwindowをLONGEST+AFTERまで延ばす（`src/meta_harness/health/deploys.py` の1か所）

```diff
diff --git a/src/meta_harness/health/deploys.py b/src/meta_harness/health/deploys.py
index 19b37341..acabe06c 100644
--- a/src/meta_harness/health/deploys.py
+++ b/src/meta_harness/health/deploys.py
@@ -97,7 +97,7 @@ def windows(conn: psycopg.Connection, since: datetime) -> list[Window]:
         "SELECT started_at, ended_at FROM planner.health_deploy WHERE started_at + %s >= %s",
         (LONGEST + AFTER, since),
     ).fetchall()
-    return [Window(start, min(end + AFTER, start + LONGEST + AFTER) if end else start + LONGEST) for start, end in rows]
+    return [Window(start, min(end + AFTER, start + LONGEST + AFTER) if end else start + LONGEST + AFTER) for start, end in rows]
 
 
 def inside(sighting: rules.Sighting, found: list[Window]) -> bool:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/health/test_store.py::test_a_deploy_whose_end_never_came_counts_for_the_longest_an_update_runs`（2.5秒）
  - 結果: exit=1 / 1 failed in 0.70s
  - 失敗したテスト: `tests/health/test_store.py::test_a_deploy_whose_end_never_came_counts_for_the_longest_an_update_runs`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/health/test_store.py`（2.9秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 1 failed, 37 passed in 1.17s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/health/test_store.py::test_an_end_whose_start_never_came_closes_no_other_deploy`
- 判定: **残ったテストが気づいた**

### #3 `test_every_defect_gets_a_summary_whatever_its_priority`

- ファイル: `tests/health/test_summary.py`
- PR差分での吸収先: test_a_pass_writes_every_summary_due_and_a_day_writes_at_most_its_cap に assert 追加
- 壊し方: summarized()をhigh priorityだけに絞る（`src/meta_harness/health/store.py` の1か所）

```diff
diff --git a/src/meta_harness/health/store.py b/src/meta_harness/health/store.py
index 13c1b1ce..b8103902 100644
--- a/src/meta_harness/health/store.py
+++ b/src/meta_harness/health/store.py
@@ -1167,7 +1167,7 @@ def summarized(problem: dict[str, Any]) -> bool:
 
     if causes.shares(problem):
         return False
-    return problem["state"] != rules.DISMISSED and problem["kind"] in SUMMARIZED
+    return problem["state"] != rules.DISMISSED and problem["kind"] in SUMMARIZED and problem.get("priority") == rules.HIGH
 
 
 def next_step(problem: dict[str, Any]) -> str:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/health/test_summary.py::test_every_defect_gets_a_summary_whatever_its_priority`（3.0秒）
  - 結果: exit=1 / 1 failed in 1.21s
  - 失敗したテスト: `tests/health/test_summary.py::test_every_defect_gets_a_summary_whatever_its_priority`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/health/test_summary.py tests/health/test_causes.py`（4.0秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 2 failed, 27 passed in 2.27s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/health/test_summary.py::test_a_pass_writes_every_summary_due_and_a_day_writes_at_most_its_cap`, `tests/health/test_causes.py::test_a_cause_card_has_no_summary_for_a_model_to_write`
- 判定: **残ったテストが気づいた**

### #4 `test_a_failure_only_the_head_has_is_the_changes`

- ファイル: `tests/run_service/test_base_failures.py`
- PR差分での吸収先: test_wait_checks_still_fails_a_head_on_a_failure_of_its_own の入力データ変更
- 壊し方: baseの最新commitで落ちていない失敗も全部inheritedにする（`src/meta_harness/run_service/base_failures.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/base_failures.py b/src/meta_harness/run_service/base_failures.py
index 2593353c..6d5bef0e 100644
--- a/src/meta_harness/run_service/base_failures.py
+++ b/src/meta_harness/run_service/base_failures.py
@@ -73,7 +73,7 @@ async def of_head(
     try:
         newest = await host.branch_head(repo, base)
         newest_runs = await host.check_runs(repo, newest) if newest else []
-        inherited = set(names) & failing(newest_runs)
+        inherited = set(names)
         if set(names) - inherited:
             sits_on = await host.merge_base(repo, base, head)
             if sits_on and sits_on != newest:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_base_failures.py::test_a_failure_only_the_head_has_is_the_changes`（2.9秒）
  - 結果: exit=1 / 1 failed in 0.97s
  - 失敗したテスト: `tests/run_service/test_base_failures.py::test_a_failure_only_the_head_has_is_the_changes`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_base_failures.py`（2.8秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 4 passed in 0.90s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_base_failures.py::test_a_check_still_running_on_the_base_says_nothing_and_a_canceled_one_is_no_failure`, `tests/run_service/test_base_failures.py::test_wait_checks_still_fails_a_head_on_a_failure_of_its_own`, `tests/run_service/test_base_failures.py::test_a_check_that_failed_then_passed_at_one_head_records_two_events`
- 判定: **残ったテストが気づいた**

### #5 `test_a_fix_round_that_pushed_says_it_changed_something_and_a_request_from_before_says_nothing`

- ファイル: `tests/run_service/test_fix_changed_nothing.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: changed判定を反転する（`src/meta_harness/run_service/activities.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/activities.py b/src/meta_harness/run_service/activities.py
index 042128d8..6a61ee63 100644
--- a/src/meta_harness/run_service/activities.py
+++ b/src/meta_harness/run_service/activities.py
@@ -1004,7 +1004,7 @@ def _record_summary(request: PublishRequest, pr_url: str, part: pr_summary.Secti
         "text": part.text,
     }
     if request.fix_round and request.head and commit:
-        payload["changed"] = commit != request.head
+        payload["changed"] = commit == request.head
     if request.fix_round and request.asked:
         payload["asked"] = request.asked
         if request.checks:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_fix_changed_nothing.py::test_a_fix_round_that_pushed_says_it_changed_something_and_a_request_from_before_says_nothing`（3.0秒）
  - 結果: exit=1 / 1 failed in 1.08s
  - 失敗したテスト: `tests/run_service/test_fix_changed_nothing.py::test_a_fix_round_that_pushed_says_it_changed_something_and_a_request_from_before_says_nothing`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_fix_changed_nothing.py tests/run_service/test_rounds_asked.py --deselect（env依存テスト） --deselect（env依存）`（3.1秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 2 failed, 11 passed, 6 deselected in 1.27s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_fix_changed_nothing.py::test_a_fix_round_that_changed_nothing_keeps_its_answer_and_says_so`, `tests/run_service/test_rounds_asked.py::test_a_fix_round_s_summary_records_what_it_was_asked_at_the_third_version`
- 判定: **残ったテストが気づいた**

### #6 `test_a_fallback_is_recorded_as_the_meta_harness_s`

- ファイル: `tests/run_service/test_pr_summary.py`
- PR差分での吸収先: test_an_opened_pull_request_records_its_summary_and_source をパラメータ化（the-fallback）
- 壊し方: fallback sectionの見出しをrun側の見出しにする（`src/meta_harness/run_service/pr_summary.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/pr_summary.py b/src/meta_harness/run_service/pr_summary.py
index 6704179b..e9d9e4eb 100644
--- a/src/meta_harness/run_service/pr_summary.py
+++ b/src/meta_harness/run_service/pr_summary.py
@@ -134,7 +134,7 @@ def section(summary: str | None, files: list[str], source: str = "") -> Section:
         return Section(FALLBACK_HEADING, with_branch_files(text, files), from_run=False)
     if usable(text):
         return Section(RUN_HEADING, text, from_run=True)
-    return Section(FALLBACK_HEADING, fallback(files), from_run=False)
+    return Section(RUN_HEADING, fallback(files), from_run=False)
 
 
 def with_branch_files(text: str, files: list[str]) -> str:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_pr_summary.py::test_a_fallback_is_recorded_as_the_meta_harness_s`（2.7秒）
  - 結果: exit=1 / 1 failed in 0.93s
  - 失敗したテスト: `tests/run_service/test_pr_summary.py::test_a_fallback_is_recorded_as_the_meta_harness_s`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_pr_summary.py tests/run_service/test_summaries.py`（3.0秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 19 passed in 1.08s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_pr_summary.py::test_a_missing_summary_gives_way_to_a_fallback_from_the_branch_s_files`, `tests/run_service/test_pr_summary.py::test_a_summary_too_short_to_say_anything_gives_way_to_a_fallback_without_the_run_s_words`, `tests/run_service/test_pr_summary.py::test_a_pull_request_whose_run_left_no_summary_carries_the_fallback_unchecked`
- 判定: **残ったテストが気づいた**

### #7 `test_a_list_item_s_number_ends_no_title`

- ファイル: `tests/run_service/test_pr_title.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: 文分割でリスト番号をマーカーとして扱わない（`src/meta_harness/said.py` の1か所）

```diff
diff --git a/src/meta_harness/said.py b/src/meta_harness/said.py
index 8235b88d..ee7c23e9 100644
--- a/src/meta_harness/said.py
+++ b/src/meta_harness/said.py
@@ -47,7 +47,7 @@ _SENTENCE_BREAK = re.compile(r"(?<=[.?!…])" + _NOT_ABBREVIATION + r"\s+", re.I
 # The stop that ends a sentence, at a space or the end of the text, by the same rule.
 _SENTENCE_END = re.compile(r"[.?!…]" + _NOT_ABBREVIATION + r"(?=\s|$)", re.I)
 # What leads a line and is no sentence of its own: its indent, a quote's marks and a list item's marker.
-_LINE_MARKER = re.compile(r"^\s*(?:>\s?)*(?:(?:\d{1,9}[.)]|[-*+])(?:\s+|$))?")
+_LINE_MARKER = re.compile(r"^\s*(?:>\s?)*(?:(?:[-*+])(?:\s+|$))?")
 _CODE_SPAN = re.compile(r"`[^`\n]+`")
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_pr_title.py::test_a_list_item_s_number_ends_no_title`（2.7秒）
  - 結果: exit=1 / 1 failed in 0.68s
  - 失敗したテスト: `tests/run_service/test_pr_title.py::test_a_list_item_s_number_ends_no_title`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_pr_title.py tests/test_said.py`（4.7秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 90 passed in 2.50s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/test_said.py::test_sentences_keeps_a_list_marker_and_an_abbreviation_with_their_sentence`, `tests/test_said.py::test_sentences_drops_a_line_left_with_only_its_marker`, `tests/test_said.py::test_checked_leaves_no_lone_list_marker - Assertio...`
- 判定: **残ったテストが気づいた**

### #8 `test_the_version_is_the_running_meta_harnesses_when_none_is_given`

- ファイル: `tests/run_service/test_provenance.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: version未指定時の既定を実行中バージョンでなくする（`src/meta_harness/run_service/provenance.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/provenance.py b/src/meta_harness/run_service/provenance.py
index bb9d32d2..c59b07d4 100644
--- a/src/meta_harness/run_service/provenance.py
+++ b/src/meta_harness/run_service/provenance.py
@@ -89,7 +89,7 @@ class Provenance:
 
     def fields(self) -> dict[str, str]:
         """The version, then each known field, in order, as text with no line breaks or semicolons."""
-        values = {"version": self.version or meta_harness.__version__}
+        values = {"version": self.version or "0"}
         for name in FIELDS:
             value = getattr(self, name)
             if value is not None and str(value).strip():
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_provenance.py::test_the_version_is_the_running_meta_harnesses_when_none_is_given`（2.7秒）
  - 結果: exit=1 / 1 failed in 0.89s
  - 失敗したテスト: `tests/run_service/test_provenance.py::test_the_version_is_the_running_meta_harnesses_when_none_is_given`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_provenance.py tests/run_service/test_run_provenance.py --deselect（env依存）`（5.8秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 30 passed, 1 deselected in 3.90s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_provenance.py::test_a_published_pull_request_and_its_commit_say_which_task_run_and_model_wrote_them`, `tests/run_service/test_run_provenance.py::test_the_pull_request_and_its_commit_carry_the_provenance`, `tests/run_service/test_run_provenance.py::test_a_run_outside_the_task_api_publishes_as_before`
- 判定: **残ったテストが気づいた**

### #9 `test_a_reopen_that_starts_a_new_run_counts_as_the_checks_start`

- ファイル: `tests/run_service/test_restart_counts.py`
- PR差分での吸収先: tests/run_service/test_restart_on_workflow_change.py の既存テストに assert 2件追加
- 壊し方: reopenで始まったcheckをstartedに記録しない（`src/meta_harness/run_service/activities.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/activities.py b/src/meta_harness/run_service/activities.py
index 042128d8..95457dc5 100644
--- a/src/meta_harness/run_service/activities.py
+++ b/src/meta_harness/run_service/activities.py
@@ -2336,7 +2336,7 @@ async def _reopened(request: ChecksRequest, wait: _Wait, waited: int) -> bool:
         next_step=next_step,
         most=reopen.most,
         rerun=[run.name for run in began if run.ended == code_hosts.FAILED],
-        started=[run.name for run in began if run.ended != code_hosts.FAILED],
+        started=[],
         unstarted=unstarted,
         retries=reopen.retries,
         workflows=reopen.workflows,
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_restart_counts.py::test_a_reopen_that_starts_a_new_run_counts_as_the_checks_start`（2.8秒）
  - 結果: exit=1 / 1 failed in 0.93s
  - 失敗したテスト: `tests/run_service/test_restart_counts.py::test_a_reopen_that_starts_a_new_run_counts_as_the_checks_start`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_restart_counts.py tests/run_service/test_restart_on_workflow_change.py`（3.2秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 39 passed in 1.22s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_restart_counts.py::test_only_the_checks_whose_workflow_ran_again_count_and_the_rest_are_re_run`, `tests/run_service/test_restart_on_workflow_change.py::test_a_stopped_check_on_a_branch_behind_the_bases_workflows_is_restarted_once_and_counts_as_its_start`, `tests/run_service/test_restart_on_workflow_change.py::test_a_check_whose_limit_is_too_low_is_restarted_once_for_each_change_to_the_bases_workflow_files`
- 判定: **残ったテストが気づいた**

### #10 `test_a_fix_prompt_for_failed_checks_carries_their_output`

- ファイル: `tests/run_service/test_review_activities.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: fix promptに失敗checkのsummary（出力）を載せない（`src/meta_harness/run_service/activities.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/activities.py b/src/meta_harness/run_service/activities.py
index 042128d8..f9e1832e 100644
--- a/src/meta_harness/run_service/activities.py
+++ b/src/meta_harness/run_service/activities.py
@@ -3259,7 +3259,7 @@ def _failed_check_said(check: FailedCheck) -> str:
     if check.log:
         return prompts.render("fix-check-log", name=check.name, log=check.log).text
     return prompts.render(
-        "fix-check", name=check.name, summary=check.summary or prompts.render("fix-check-nothing-kept").text
+        "fix-check", name=check.name, summary=prompts.render("fix-check-nothing-kept").text
     ).text
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_review_activities.py::test_a_fix_prompt_for_failed_checks_carries_their_output`（3.8秒）
  - 結果: exit=1 / 1 failed in 1.25s
  - 失敗したテスト: `tests/run_service/test_review_activities.py::test_a_fix_prompt_for_failed_checks_carries_their_output`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_failed_check_log.py::test_a_fix_run_is_given_the_log_as_data_and_the_summary_when_there_is_none`（4.0秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 1 failed in 0.77s（範囲拡大の確認。元の範囲 tests/run_service/test_review_activities.py + test_fix_base_failing.py では 76 passed で気づかなかったが、tests/run_service 全体（env依存300件を除く）へ広げた実行で test_failed_check_log.py のこのテストが FAIL し、単体でも未改変で pass・改変で FAIL を確認した）
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_failed_check_log.py::test_a_fix_run_is_given_the_log_as_data_and_the_summary_when_there_is_none`
- 判定: **残ったテストが気づいた**

### #11 `test_a_failed_check_is_reported_with_its_summary`

- ファイル: `tests/run_service/test_review_activities.py`
- PR差分での吸収先: test_wait_checks_names_the_checks_that_passed を改名し summary の assert 追加
- 壊し方: wait_checksのfailedからsummaryを落とす（`src/meta_harness/run_service/activities.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/activities.py b/src/meta_harness/run_service/activities.py
index 042128d8..34f553b6 100644
--- a/src/meta_harness/run_service/activities.py
+++ b/src/meta_harness/run_service/activities.py
@@ -3199,7 +3199,7 @@ async def _failed_checks(repo: str, runs: list[code_hosts.CheckRun]) -> list[Fai
                 activity.logger.warning(
                     "the log of the failed check %s could not be read: %s", run.name, err, extra={"problem": "outside"}
                 )
-        failed.append(FailedCheck(run.name, run.summary, log))
+        failed.append(FailedCheck(run.name, "", log))
     return failed
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_review_activities.py::test_a_failed_check_is_reported_with_its_summary`（3.1秒）
  - 結果: exit=1 / 1 failed in 1.03s
  - 失敗したテスト: `tests/run_service/test_review_activities.py::test_a_failed_check_is_reported_with_its_summary`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_review_activities.py tests/run_service/test_base_failures.py`（4.2秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 1 failed, 76 passed in 2.32s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_review_activities.py::test_wait_checks_names_the_checks_that_passed_and_each_failed_one_with_its_summary`
- 判定: **残ったテストが気づいた**

### #12 `test_a_failure_only_the_pull_request_has_still_goes_to_a_fix`

- ファイル: `tests/run_service/test_review_loop.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: fix runへ失敗check名を渡さない（`src/meta_harness/run_service/workflows.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/workflows.py b/src/meta_harness/run_service/workflows.py
index cc7a5530..a886d005 100644
--- a/src/meta_harness/run_service/workflows.py
+++ b/src/meta_harness/run_service/workflows.py
@@ -2390,7 +2390,7 @@ class RunTask:
                 # A task that only reviews goes on to its review whatever its checks found: it fixes nothing.
                 if checks.state == "failed" and not self._reviews_only:
                     standing, clean_blocked = "", ""
-                    fix = loop.prompt_request("fix", failed_checks=checks.failed)
+                    fix = loop.prompt_request("fix", failed_checks=[])
                 elif standing and not self._reviews_only:
                     clean, standing = f"{standing}, and its checks passed at {loop.head[:12]}", ""
                     merged = await self._merge(loop, clean, asked_for=asked_for)
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --timeout 30 tests/run_service/test_review_loop.py::test_a_failure_only_the_pull_request_has_still_goes_to_a_fix`（261.5秒）
  - 結果: exit=-15 / 1 error in 30.69s
  - 失敗したテスト: （なし）
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_review_loop.py --deselect（env依存テスト） --deselect（env依存）`（4.0秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=0 / 3 passed, 74 deselected in 2.10s
  - 全通過（対象範囲: `tests/run_service/test_review_loop.py`）
- 判定: **判定できない**

  理由・生ログ末尾:

```text
[before]
E                                                                        [100%]
==================================== ERRORS ====================================
_ ERROR at setup of test_a_failure_only_the_pull_request_has_still_goes_to_a_fix _
E   Failed: Timeout (>30.0s) from pytest-timeout.
1 error in 30.69s
[after]
...                                                                      [100%]
3 passed, 74 deselected in 2.10s
```

### #13 `test_a_fix_round_for_findings_names_the_review_round_it_fixes`

- ファイル: `tests/run_service/test_rounds_asked.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: findings fixのreview_roundを1ずらす（`src/meta_harness/run_service/workflows.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/workflows.py b/src/meta_harness/run_service/workflows.py
index cc7a5530..777dda38 100644
--- a/src/meta_harness/run_service/workflows.py
+++ b/src/meta_harness/run_service/workflows.py
@@ -3299,7 +3299,7 @@ class RunTask:
             head=loop.head,
             asked=asked,
             checks=checks,
-            review_round=review if asked == ASKED_FINDINGS else 0,
+            review_round=review + 1 if asked == ASKED_FINDINGS else 0,
         )
         if not republished.pr_url or republished.commit == loop.head:
             checks_only = asked == ASKED_CHECKS and not loop.merge_fix
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --timeout 30 tests/run_service/test_rounds_asked.py::test_a_fix_round_for_findings_names_the_review_round_it_fixes`（47.9秒）
  - 結果: exit=-15 / 1 error in 30.81s
  - 失敗したテスト: （なし）
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_rounds_asked.py --deselect（env依存テスト） --deselect（env依存）`（4.9秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=0 / 2 passed, 2 deselected in 1.55s
  - 全通過（対象範囲: `tests/run_service/test_rounds_asked.py`）
- 判定: **判定できない**

  理由・生ログ末尾:

```text
[before]
E                                                                        [100%]
==================================== ERRORS ====================================
_ ERROR at setup of test_a_fix_round_for_findings_names_the_review_round_it_fixes _
E   Failed: Timeout (>30.0s) from pytest-timeout.
1 error in 30.81s
[after]
..                                                                       [100%]
2 passed, 2 deselected in 1.55s
```

### #14 `test_a_hand_started_workflows_runs_are_its_tasks`

- ファイル: `tests/run_service/test_run_provenance.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: 手動開始workflow id (run-task-<id>) をそのtaskのrunと認めない（`src/meta_harness/run_service/run_provenance.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/run_provenance.py b/src/meta_harness/run_service/run_provenance.py
index 73c857ab..14137bbb 100644
--- a/src/meta_harness/run_service/run_provenance.py
+++ b/src/meta_harness/run_service/run_provenance.py
@@ -136,7 +136,7 @@ def check(record: dict[str, Any], task_id: str) -> None:
 
 def _of_task(workflow_id: str, task_id: str) -> bool:
     # A Task API task's workflow id is its task id; a workflow started by hand is run-task-<REF>.
-    return workflow_id in (task_id, f"run-task-{task_id}")
+    return workflow_id == task_id
 
 
 def pr_lines(record: dict[str, Any] | None) -> list[str]:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_run_provenance.py::test_a_hand_started_workflows_runs_are_its_tasks`（3.8秒）
  - 結果: exit=1 / 1 failed in 1.27s
  - 失敗したテスト: `tests/run_service/test_run_provenance.py::test_a_hand_started_workflows_runs_are_its_tasks`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_run_provenance.py --deselect（env依存）`（3.5秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 14 passed, 1 deselected in 1.25s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `temporalio.activity:prompt_activities.py:101 task t-1 run t-1:run-4: its provenance is not recorded: t-1:run-4 follows 'run-task-t-1:run-3', which is not a run of the same task ({'activity_id': 'test', 'activity_type': 'unknown', 'attempt': 1, 'namespace': 'default', 'task_queue': 'test', 'workflow_id': 'test', 'workflow_run_id': 'test-run', 'workflow_type': 'test'})`, `tests/run_service/test_run_provenance.py::test_a_retry_under_the_tasks_other_workflow_id_follows_the_run_before_it[t-1:run-4-run-task-t-1:run-3]`, `tests/run_service/test_run_provenance.py::test_a_retry_under_the_tasks_other_workflow_id_follows_the_run_before_it[run-task-t-1:run-4-t-1:run-3]`, `tests/run_service/test_run_provenance.py::test_record_prompt_keeps_a_retrys_provenance_when_its_workflow_id_changed`
- 判定: **残ったテストが気づいた**

### #15 `test_a_text_that_says_what_changed_is_usable`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: test_a_text_that_says_what_changed_beside_narration_is_usable に同一文のケース追加
- 壊し方: check結果に触れた文は変更内容を言っていてもnarration扱いにする（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..f441a62b 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -183,7 +183,7 @@ def narration(sentence: str, checks: list[str] | None = None) -> bool:
     rest = re.sub(r"`[^`]*`", lambda span: " " if span.group(0).strip("` ") in named else span.group(0), rest)
     for check in named:
         rest = rest.replace(check, " ")
-    return not _CHANGE.search(_SCOPE.sub(" ", _WORK.sub(" ", _scoped(rest))))
+    return True
 
 
 def _scoped(sentence: str) -> str:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_is_usable`（3.4秒）
  - 結果: exit=1 / 1 failed in 1.06s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_is_usable`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.9秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 28 passed in 0.92s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[Fixed the flaky test so it passes on CI.]`, `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[The `save` call stays within the task's paths again.]`, `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[Fixed the save path and changed only the required files.]`
- 判定: **残ったテストが気づいた**

### #16 `test_the_run_s_marked_summary_stands_when_usable`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: recordがあるときmarked summaryでなくanswer側を見る（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..4e8cc41f 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -207,7 +207,7 @@ def choose(answer: str | None, record: dict[str, Any] | None, files_changed: lis
     only narration), gives way to one written from the record, or from `files_changed` when there is no record. With nothing recorded
     either, there is no summary, and Publish writes its own from the files the branch changes.
     """
-    summary = marked(_text(record.get("final_text")) if record is not None else _text(answer))
+    summary = marked(_text(record.get("final_text")) if record is not None and answer is None else _text(answer))
     checks = [
         c["check"]
         for c in _list((record or {}).get("checks"))
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_the_run_s_marked_summary_stands_when_usable`（2.4秒）
  - 結果: exit=1 / 1 failed in 0.65s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_the_run_s_marked_summary_stands_when_usable`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.8秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 2 failed, 77 passed in 0.97s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_the_run_service_uses_the_recorded_fallback_for_a_narration_only_summary`, `tests/run_service/test_summaries.py::test_the_fallback_is_one_publish_keeps_under_its_own_heading`
- 判定: **残ったテストが気づいた**

### #17 `test_an_unmarked_last_message_is_not_a_summary`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: test_the_fallback_lists_the_files_checks_and_commands の入力変更
- 壊し方: マーカーのない最終メッセージをそのままsummaryにする（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..5ed0fdc3 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -215,6 +215,8 @@ def choose(answer: str | None, record: dict[str, Any] | None, files_changed: lis
     ]
     if usable(summary, checks):
         return summary, "run"
+    if record is not None and _text(record.get("final_text")):
+        return _text(record.get("final_text")), "run"
     fallback = _fallback(record or {"files_changed": files_changed})
     if fallback:
         return fallback, "recorded"
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_an_unmarked_last_message_is_not_a_summary`（2.5秒）
  - 結果: exit=1 / 1 failed in 0.68s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_an_unmarked_last_message_is_not_a_summary`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.6秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 36 passed in 0.85s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_a_marked_summary_too_short_to_say_anything_gives_way_to_the_record`, `tests/run_service/test_summaries.py::test_a_marked_summary_of_only_narration_gives_way_to_the_record`, `tests/run_service/test_summaries.py::test_a_marked_status_and_scope_claim_with_a_change_verb_gives_way_to_the_record[Both checks pass and I changed only the required files.]`
- 判定: **残ったテストが気づいた**

### #18 `test_with_a_record_an_earlier_turn_s_text_is_not_the_summary`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: test_the_fallback_is_one_publish_keeps_under_its_own_heading の入力変更
- 壊し方: recordがあるのに前ターンのanswerをsummaryにする（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..b0fac9ca 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -215,6 +215,8 @@ def choose(answer: str | None, record: dict[str, Any] | None, files_changed: lis
     ]
     if usable(summary, checks):
         return summary, "run"
+    if record is not None and _text(answer):
+        return _text(answer), "run"
     fallback = _fallback(record or {"files_changed": files_changed})
     if fallback:
         return fallback, "recorded"
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_with_a_record_an_earlier_turn_s_text_is_not_the_summary`（2.4秒）
  - 結果: exit=1 / 1 failed in 0.65s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_with_a_record_an_earlier_turn_s_text_is_not_the_summary`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.6秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 2 failed, 77 passed in 0.96s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_the_run_service_uses_the_recorded_fallback_for_a_narration_only_summary`, `tests/run_service/test_summaries.py::test_the_fallback_is_one_publish_keeps_under_its_own_heading`
- 判定: **残ったテストが気づいた**

### #19 `test_a_check_result_beside_code_that_names_the_change_is_usable`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: test_a_text_that_says_what_changed_beside_narration_is_usable に同一文のケース追加
- 壊し方: check結果に触れた文はcodeが変更を名指ししてもnarration扱いにする（15と同じ壊し方）（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..f441a62b 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -183,7 +183,7 @@ def narration(sentence: str, checks: list[str] | None = None) -> bool:
     rest = re.sub(r"`[^`]*`", lambda span: " " if span.group(0).strip("` ") in named else span.group(0), rest)
     for check in named:
         rest = rest.replace(check, " ")
-    return not _CHANGE.search(_SCOPE.sub(" ", _WORK.sub(" ", _scoped(rest))))
+    return True
 
 
 def _scoped(sentence: str) -> str:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_a_check_result_beside_code_that_names_the_change_is_usable`（3.0秒）
  - 結果: exit=1 / 1 failed in 0.70s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_a_check_result_beside_code_that_names_the_change_is_usable`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.6秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 28 passed in 0.77s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[Fixed the flaky test so it passes on CI.]`, `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[The `save` call stays within the task's paths again.]`, `tests/run_service/test_summaries.py::test_a_text_that_says_what_changed_beside_narration_is_usable[Fixed the save path and changed only the required files.]`
- 判定: **残ったテストが気づいた**

### #20 `test_the_fallback_leaves_out_the_plan_the_run_wrote`

- ファイル: `tests/run_service/test_summaries.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: fallbackにrunのplanのstepを混ぜる（`src/meta_harness/run_service/summaries.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/summaries.py b/src/meta_harness/run_service/summaries.py
index 7591f518..0b05e72d 100644
--- a/src/meta_harness/run_service/summaries.py
+++ b/src/meta_harness/run_service/summaries.py
@@ -232,7 +232,7 @@ def _fallback(record: dict[str, Any]) -> str | None:
     if not (files or checks or run):
         return None
 
-    lines = [FALLBACK_LEAD, ""]
+    lines = [FALLBACK_LEAD, "", *[str(s.get("step")) for s in _list(record.get("plan")) if isinstance(s, dict)], ""]
     if files:
         lines += ["Files the run wrote or edited:", *_cut([f"- `{f}`" for f in files]), ""]
     else:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_summaries.py::test_the_fallback_leaves_out_the_plan_the_run_wrote`（2.3秒）
  - 結果: exit=1 / 1 failed in 0.66s
  - 失敗したテスト: `tests/run_service/test_summaries.py::test_the_fallback_leaves_out_the_plan_the_run_wrote`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_summaries.py`（2.7秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 1 failed, 78 passed in 0.96s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_summaries.py::test_the_fallback_lists_the_files_checks_and_commands`
- 判定: **残ったテストが気づいた**

### #21 `test_a_text_that_only_names_the_product_is_posted_with_no_rewrite`

- ファイル: `tests/run_service/test_writing.py`
- PR差分での吸収先: test_plain_text_is_posted_as_it_is_with_no_model_call をパラメータ化（names-the-product）
- 壊し方: 製品名をscannerのfindingから除外しない（`src/meta_harness/run_service/writing.py` の1か所）

```diff
diff --git a/src/meta_harness/run_service/writing.py b/src/meta_harness/run_service/writing.py
index 005c6964..c037c28b 100644
--- a/src/meta_harness/run_service/writing.py
+++ b/src/meta_harness/run_service/writing.py
@@ -311,7 +311,7 @@ def names() -> set[str]:
     lists hold `harness`, which a model overuses as a verb and which is this product's name: counted as a
     finding, it sent every text that names the meta-harness to a rewrite that could only fail its check or
     rename the product."""
-    return {str(name).strip().lower() for name in settings().get("names") or []}
+    return set()
 
 
 def decided(report: dict[str, Any]) -> list[dict[str, Any]]:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/run_service/test_writing.py::test_a_text_that_only_names_the_product_is_posted_with_no_rewrite`（2.9秒）
  - 結果: exit=1 / 1 failed in 1.17s
  - 失敗したテスト: `tests/run_service/test_writing.py::test_a_text_that_only_names_the_product_is_posted_with_no_rewrite`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/run_service/test_writing.py`（6.6秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 2 failed, 36 passed in 4.66s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/run_service/test_writing.py::test_this_products_own_name_is_not_a_finding_and_a_rewrite_must_keep_it`, `tests/run_service/test_writing.py::test_plain_text_is_posted_as_it_is_with_no_model_call[names-the-product]`
- 判定: **残ったテストが気づいた**

### #22 `test_a_person_step_with_no_button_offers_retry_after_it_and_muxxy_takes_none`

- ファイル: `tests/supervisor/test_cause_lifts.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: HarnessConfigErrorのliftをpersonでなくrunにする（`src/meta_harness/supervisor/failures.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/failures.py b/src/meta_harness/supervisor/failures.py
index 07b07f29..e10a6103 100644
--- a/src/meta_harness/supervisor/failures.py
+++ b/src/meta_harness/supervisor/failures.py
@@ -266,7 +266,7 @@ CAUSES: dict[str, Cause] = {
     "GrantMissing": Cause("ask", permission="github_app_permission", lift=PERMISSION_LIFTS["github_app_permission"]),
     "RepoNotInstalled": Cause("ask", permission="github_app", lift=PERMISSION_LIFTS["github_app"]),
     # A person fixes the setting, then retries: a profile's tier or model, or an image the machine lacks.
-    "HarnessConfigError": Cause("none", "config", lift=PERSON),
+    "HarnessConfigError": Cause("none", "config", lift=RUN),
     "ImageMissing": Cause("none", "config", lift=PERSON),
     # The task's goal is no Muxxy dev's, and it changes Muxxy's own repo (run_service/repo_holder.py): only a sysadmin
     # making its owner one lifts it.
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_cause_lifts.py::test_a_person_step_with_no_button_offers_retry_after_it_and_muxxy_takes_none`（2.4秒）
  - 結果: exit=1 / 1 failed in 0.75s
  - 失敗したテスト: `tests/supervisor/test_cause_lifts.py::test_a_person_step_with_no_button_offers_retry_after_it_and_muxxy_takes_none`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_cause_lifts.py tests/supervisor/test_moves.py tests/supervisor/test_causes.py`（3.1秒、対象範囲は上記スコープ 3 ファイル）
  - 結果: exit=1 / 1 failed, 203 passed in 1.36s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_cause_lifts.py::test_a_cause_and_its_reasons_words_say_the_same_lift`
- 判定: **残ったテストが気づいた**

### #23 `test_a_failure_with_no_record_says_its_line_and_the_retry`

- ファイル: `tests/supervisor/test_cause_on_card.py`
- PR差分での吸収先: test_an_unknown_failure_is_said_as_recorded に assert 追加
- 壊し方: 未知の失敗で記録された行をcauseに言わない（`src/meta_harness/supervisor/explain.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/explain.py b/src/meta_harness/supervisor/explain.py
index b4ae8d9c..cff07b21 100644
--- a/src/meta_harness/supervisor/explain.py
+++ b/src/meta_harness/supervisor/explain.py
@@ -256,7 +256,7 @@ def _unmatched(
         cause = said.happened(kind, facts)
     else:
         line = said.inline(detail)
-        cause = f"Muxxy recorded: {line}" if line else "No reason was recorded."
+        cause = "No reason was recorded."
     findings = unresolved and failures.findings_left(read.cause)
     if findings:
         fix = "Read the last review on the task's page, then merge, retry or fix it yourself."
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_cause_on_card.py::test_a_failure_with_no_record_says_its_line_and_the_retry`（2.4秒）
  - 結果: exit=1 / 1 failed in 0.76s
  - 失敗したテスト: `tests/supervisor/test_cause_on_card.py::test_a_failure_with_no_record_says_its_line_and_the_retry`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_cause_on_card.py tests/supervisor/test_explain.py`（2.6秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 2 failed, 42 passed in 0.90s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_cause_on_card.py::test_a_failure_that_waits_on_an_outside_system_names_it`, `tests/supervisor/test_explain.py::test_an_unknown_failure_is_said_as_recorded`
- 判定: **残ったテストが気づいた**

### #24 `test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it`

- ファイル: `tests/supervisor/test_claims.py`
- PR差分での吸収先: test_a_failed_task_offers_no_retry_while_the_task_manager_is_retrying_it に assert 追加
- 壊し方: retry期限が来た失敗taskのsituationをretry_dueでなくする（`src/meta_harness/supervisor/rules.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/rules.py b/src/meta_harness/supervisor/rules.py
index 05fe6b65..aba4d03a 100644
--- a/src/meta_harness/supervisor/rules.py
+++ b/src/meta_harness/supervisor/rules.py
@@ -939,7 +939,7 @@ def _failed(facts: Facts) -> Decision:
             )
         return Decision(
             "supervisor",
-            "retry_due",
+            "retry_waiting",
             "the task failed because of a problem outside it",
             action="retry",
             kind="retry_due",
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_claims.py::test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it`（2.5秒）
  - 結果: exit=1 / 3 failed in 0.63s
  - 失敗したテスト: `tests/supervisor/test_claims.py::test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it[standard]`, `tests/supervisor/test_claims.py::test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it[full]`, `tests/supervisor/test_claims.py::test_a_failed_task_stays_the_task_managers_while_it_is_retrying_it[yolo]`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_claims.py tests/supervisor/test_retry_coming.py`（2.4秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 18 passed in 0.68s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_claims.py::test_a_failed_task_offers_no_retry_while_the_task_manager_is_retrying_it[standard]`, `tests/supervisor/test_claims.py::test_a_failed_task_offers_no_retry_while_the_task_manager_is_retrying_it[full]`, `tests/supervisor/test_claims.py::test_a_failed_task_offers_no_retry_while_the_task_manager_is_retrying_it[yolo]`
- 判定: **残ったテストが気づいた**

### #25 `test_with_the_retry_remedy_turned_off_nothing_is_coming`

- ファイル: `tests/supervisor/test_retry_coming.py`
- PR差分での吸収先: test_the_task_page_says_a_retry_is_coming_only_when_the_task_manager_makes_it に assert 追加
- 壊し方: Retry remedyをpolicyで切ってもenabledのままにする（`src/meta_harness/supervisor/remedies/drive.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/remedies/drive.py b/src/meta_harness/supervisor/remedies/drive.py
index c916fadb..0e7cd01c 100644
--- a/src/meta_harness/supervisor/remedies/drive.py
+++ b/src/meta_harness/supervisor/remedies/drive.py
@@ -120,4 +120,4 @@ class Retry(Drive):
         """Whether the task policy leaves the retry remedy on: `remedies.retry` set to 0 turns it off. rules.decide
         reads it as Facts.retry_left and hands a person each failed task it would otherwise retry. The remedy does
         not check it again: a second check that refused what decide named would leave the task with nobody."""
-        return kinds.remedy_tries(policy, self.id) > 0
+        return True
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_retry_coming.py::test_with_the_retry_remedy_turned_off_nothing_is_coming`（2.4秒）
  - 結果: exit=1 / 1 failed in 0.68s
  - 失敗したテスト: `tests/supervisor/test_retry_coming.py::test_with_the_retry_remedy_turned_off_nothing_is_coming`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_retry_coming.py tests/supervisor/test_retry_off.py tests/supervisor/test_claims.py`（2.7秒、対象範囲は上記スコープ 3 ファイル）
  - 結果: exit=1 / 1 failed, 50 passed in 0.77s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_retry_off.py::test_the_task_page_says_a_retry_is_coming_only_when_the_task_manager_makes_it`
- 判定: **残ったテストが気づいた**

### #26 `test_a_yolo_goal_that_resumes_takes_the_move_left_on_a_task_it_set_aside`

- ファイル: `tests/supervisor/test_rules.py`
- PR差分での吸収先: test_a_paused_goals_task_that_muxxy_moves_itself_once_it_runs_asks_nothing_but... に assert 追加
- 壊し方: _first_move（yoloが残ったmoveを取る）をyoloでなくfullに適用する（`src/meta_harness/supervisor/rules.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/rules.py b/src/meta_harness/supervisor/rules.py
index 05fe6b65..17d53a9d 100644
--- a/src/meta_harness/supervisor/rules.py
+++ b/src/meta_harness/supervisor/rules.py
@@ -712,7 +712,7 @@ def _first_move(decision: Decision, facts: Facts) -> Decision:
     """At YOLO, a stop Muxxy would set aside takes the first move its buttons offer that Muxxy may take itself
     (moves.taken_at_yolo), as a person pressing that button would. Only a stop with no such move left is set aside.
     A paused goal's task takes its move once the goal resumes: the next pass decides it again."""
-    yolo = facts.autonomy == "yolo" and facts.goal == "active"
+    yolo = facts.autonomy == "full" and facts.goal == "active"
     if not yolo or decision.owner != "operator" or decision.situation not in SETS_ASIDE:
         return decision
     move = moves.taken_at_yolo(decision.situation, facts)
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_rules.py::test_a_yolo_goal_that_resumes_takes_the_move_left_on_a_task_it_set_aside`（2.6秒）
  - 結果: exit=1 / 1 failed in 0.66s
  - 失敗したテスト: `tests/supervisor/test_rules.py::test_a_yolo_goal_that_resumes_takes_the_move_left_on_a_task_it_set_aside`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_rules.py`（134.6秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 86 passed in 132.82s (0:02:12)
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts0]`, `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts2]`, `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts3]`
- 判定: **残ったテストが気づいた**

### #27 `test_at_assertive_the_same_stops_are_still_set_aside`

- ファイル: `tests/supervisor/test_rules.py`
- PR差分での吸収先: test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is に kind の assert と STUCK ケース追加
- 壊し方: set-asideをfull（assertive）に適用しない（`src/meta_harness/supervisor/rules.py` の1か所）

```diff
diff --git a/src/meta_harness/supervisor/rules.py b/src/meta_harness/supervisor/rules.py
index 05fe6b65..667090eb 100644
--- a/src/meta_harness/supervisor/rules.py
+++ b/src/meta_harness/supervisor/rules.py
@@ -127,7 +127,7 @@ SETS_ASIDE = (
     "blocked_on_circle",
     "blocked_on_unheld",
 )
-ASKS_NOBODY = ("full", "yolo")
+ASKS_NOBODY = ("yolo",)
 # The kind of a paused goal's task that Muxxy moves itself once the goal resumes (paused_waits).
 PAUSED_WAITS = "paused_goal_waits"
 # Every wait of the Task Manager's ends (first principle 1). One that no outside system ends goes stale once it has
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside`（2.5秒）
  - 結果: exit=1 / 10 failed in 0.65s
  - 失敗したテスト: `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[review_unresolved0]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[failed0]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[failed1]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[failed2]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[review_unresolved1]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[review_unresolved2]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[ready0]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[ready1]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[blocked0]`, `tests/supervisor/test_rules.py::test_at_assertive_the_same_stops_are_still_set_aside[blocked1]`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_rules.py`（134.4秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 85 passed in 132.52s (0:02:12)
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts0]`, `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts1]`, `tests/supervisor/test_rules.py::test_a_stuck_task_is_set_aside_where_nobody_is_asked_and_a_persons_where_one_is[facts2]`
- 判定: **残ったテストが気づいた**

### #28 `test_needs_you_leaves_out_a_paused_goals_task_that_waits_for_its_resume`

- ファイル: `tests/supervisor/test_rules.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: paused goalのtaskもNeeds you（waits_on_operator）に入れる（`src/meta_harness/planner/actions.py` の1か所）

```diff
diff --git a/src/meta_harness/planner/actions.py b/src/meta_harness/planner/actions.py
index 219d7638..0b0c5ad3 100644
--- a/src/meta_harness/planner/actions.py
+++ b/src/meta_harness/planner/actions.py
@@ -1513,7 +1513,7 @@ def waits_on_operator(task: dict, auto_merge: bool = False) -> bool:
             # The task changed after the Task Manager last looked: it asks nothing until the next pass says.
             return False
         asked = ASKED_OF.get(str(standing.get("owner") or ""), False)
-        return asked and standing.get("situation") != "goal_not_active"
+        return asked
     status = task.get("status")
     # A pull request GitHub merges only once a reviewer approves it is the reviewer's, not a Merge to press.
     ready = status == "ready" and bool(task.get("pr_url")) and not auto_merge and not shown.review_hold(task)
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_rules.py::test_needs_you_leaves_out_a_paused_goals_task_that_waits_for_its_resume`（3.0秒）
  - 結果: exit=1 / 1 failed in 0.77s
  - 失敗したテスト: `tests/supervisor/test_rules.py::test_needs_you_leaves_out_a_paused_goals_task_that_waits_for_its_resume`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_rules.py tests/planner/test_needs.py tests/planner/test_failed_needs.py tests/supervisor/test_waits_for_review.py`（138.3秒、対象範囲は上記スコープ 4 ファイル）
  - 結果: exit=1 / 1 failed, 252 passed in 135.37s (0:02:15)
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/planner/test_needs.py::test_a_tasks_place_in_the_list_is_the_task_managers_word_not_its_status`
- 判定: **残ったテストが気づいた**

### #29 `test_a_merge_state_github_has_not_worked_out_is_unread_and_never_ready`

- ファイル: `tests/supervisor/test_waits_for_review.py`
- PR差分での吸収先: test_a_ready_status_says_how_the_pull_request_stands_on_github に unknown ケース2件追加
- 壊し方: merge state未確定（unknown）をunreadとみなさない（`src/meta_harness/code_hosts/base.py` の1か所）

```diff
diff --git a/src/meta_harness/code_hosts/base.py b/src/meta_harness/code_hosts/base.py
index e6178ccd..cbb283c1 100644
--- a/src/meta_harness/code_hosts/base.py
+++ b/src/meta_harness/code_hosts/base.py
@@ -359,7 +359,7 @@ class ReviewNeed:
     @property
     def unread(self) -> bool:
         """The decision wants a review and GitHub has not said yet whether its rules block the merge for it."""
-        return self.decision in ("REVIEW_REQUIRED", "CHANGES_REQUESTED") and self.unknown and not self.blocked
+        return self.decision in ("REVIEW_REQUIRED", "CHANGES_REQUESTED") and not self.unknown and not self.blocked
 
     @property
     def required(self) -> bool:
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/supervisor/test_waits_for_review.py::test_a_merge_state_github_has_not_worked_out_is_unread_and_never_ready`（2.4秒）
  - 結果: exit=1 / 2 failed in 0.75s
  - 失敗したテスト: `tests/supervisor/test_waits_for_review.py::test_a_merge_state_github_has_not_worked_out_is_unread_and_never_ready[False]`, `tests/supervisor/test_waits_for_review.py::test_a_merge_state_github_has_not_worked_out_is_unread_and_never_ready[True]`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/supervisor/test_waits_for_review.py tests/supervisor/test_loop.py`（4.6秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 2 failed, 73 passed in 2.96s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/supervisor/test_waits_for_review.py::test_a_ready_status_says_how_the_pull_request_stands_on_github[need3]`, `tests/supervisor/test_waits_for_review.py::test_a_ready_status_says_how_the_pull_request_stands_on_github[need4]`
- 判定: **残ったテストが気づいた**

### #30 `test_a_steer_message_is_taken_while_a_run_is_in_progress`

- ファイル: `tests/tasks/test_task_service.py`
- PR差分での吸収先: （差分上、吸収先の明示なし）
- 壊し方: steer可否判定を反転する（実行中runがあるのに拒否）（`src/meta_harness/tasks/steering.py` の1か所）

```diff
diff --git a/src/meta_harness/tasks/steering.py b/src/meta_harness/tasks/steering.py
index 745aa1db..2f51a2c0 100644
--- a/src/meta_harness/tasks/steering.py
+++ b/src/meta_harness/tasks/steering.py
@@ -55,7 +55,7 @@ def refuse_without_run(task: dict[str, Any], when: str, read: Callable[[], list[
     if when not in STEERS or task.get("status") != "running":
         return
     kinds = going(read())
-    if not kinds.isdisjoint(WORK_RUNS):
+    if kinds.isdisjoint(WORK_RUNS):
         return
     waits = waiting_for(task)
     reason = ONLY_REVIEW if "review" in kinds else NO_RUN
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/tasks/test_task_service.py::test_a_steer_message_is_taken_while_a_run_is_in_progress`（2.8秒）
  - 結果: exit=1 / 1 failed in 1.10s
  - 失敗したテスト: `tests/tasks/test_task_service.py::test_a_steer_message_is_taken_while_a_run_is_in_progress`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/tasks/test_task_service.py tests/tasks/test_steering.py tests/tasks/test_steered_kinds.py`（16.0秒、対象範囲は上記スコープ 3 ファイル）
  - 結果: exit=1 / 3 failed, 69 passed in 12.94s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/tasks/test_task_service.py::test_a_running_task_takes_an_operator_message_and_the_scheduler_reads_it_once`, `tests/tasks/test_task_service.py::test_a_message_for_a_run_that_ended_is_dropped_and_never_reaches_a_later_run`, `tests/tasks/test_task_service.py::test_a_steer_message_is_refused_once_the_run_ended_and_names_what_the_task_waits_for`
- 判定: **残ったテストが気づいた**

### #31 `test_a_task_row_with_no_waits_on_reads_back_as_null`

- ファイル: `tests/tasks/test_waits_on.py`
- PR差分での吸収先: test_the_sweep_sets_waits_on_and_the_row_keeps_depends_on に assert 追加
- 壊し方: waits_on未設定をnullでなく空配列で返す（`src/meta_harness/tasks/store.py` の1か所）

```diff
diff --git a/src/meta_harness/tasks/store.py b/src/meta_harness/tasks/store.py
index 5255fa04..da7b10a3 100644
--- a/src/meta_harness/tasks/store.py
+++ b/src/meta_harness/tasks/store.py
@@ -58,7 +58,7 @@ COLUMNS = (
     "acceptance_checks, paths, complexity, max_tier, max_usd, pin, status, status_reason, cancel_requested, owner, "
     "pr_url, head_sha, created_at, updated_at, attempts, waiting_on, retries, resume, review_claimed_by, "
     "status_changed_at, recoveries, spent_carried_usd, drives, name, resume_by, "
-    "stopped_by_switch, restart_retries, reason_kind, reason_facts, reads, reason_author, work_began_at, waits_on, "
+    "stopped_by_switch, restart_retries, reason_kind, reason_facts, reads, reason_author, work_began_at, COALESCE(waits_on, '{}'::text[]) AS waits_on, "
     "kind"
 )
 # A task's short name: at most this many words and characters, so it fits where an id did.
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/tasks/test_waits_on.py::test_a_task_row_with_no_waits_on_reads_back_as_null`（2.8秒）
  - 結果: exit=1 / 1 failed in 0.99s
  - 失敗したテスト: `tests/tasks/test_waits_on.py::test_a_task_row_with_no_waits_on_reads_back_as_null`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/tasks/test_waits_on.py`（3.1秒、対象範囲は上記スコープ 1 ファイル）
  - 結果: exit=1 / 3 failed, 1 passed in 1.29s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/tasks/test_waits_on.py::test_the_sweep_sets_waits_on_and_the_row_keeps_depends_on`, `tests/tasks/test_waits_on.py::test_a_stop_starts_with_no_wait_and_keeps_that_what_it_waited_for_closed[failed]`, `tests/tasks/test_waits_on.py::test_a_stop_starts_with_no_wait_and_keeps_that_what_it_waited_for_closed[review_unresolved]`
- 判定: **残ったテストが気づいた**

### #32 `test_jira_appends_the_section_to_the_description_in_wiki_markup_and_keeps_the_earlier_text`

- ファイル: `tests/trackers/test_add_section.py`
- PR差分での吸収先: test_the_jira_adapter_appends_the_section_as_a_jira_heading に assert 追加
- 壊し方: Jiraのsection見出しをwiki markup (h2.) でなくMarkdown (##) で書く（`src/meta_harness/trackers/jira.py` の1か所）

```diff
diff --git a/src/meta_harness/trackers/jira.py b/src/meta_harness/trackers/jira.py
index 3b2e0eb1..e5452422 100644
--- a/src/meta_harness/trackers/jira.py
+++ b/src/meta_harness/trackers/jira.py
@@ -1199,7 +1199,7 @@ class JiraTracker:
         earlier = (now.get("fields") or {}).get("description") or ""
         # Its headings as the planner reads them (`h2.` as `##`); a heading it has already is refused.
         check_section(ref, markdown(earlier), heading)
-        description = with_section(earlier, heading, text if _in_markdown(earlier) else wiki(text), mark="h2.")
+        description = with_section(earlier, heading, text if _in_markdown(earlier) else wiki(text), mark="##")
         await self.mark(ref)
         await self._call("PUT", f"/issue/{key}", json={"fields": {"description": description}})
         # What was read before holds the old description.
```

- 変更前コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf tests/trackers/test_add_section.py::test_jira_appends_the_section_to_the_description_in_wiki_markup_and_keeps_the_earlier_text`（2.2秒）
  - 結果: exit=1 / 1 failed in 0.57s
  - 失敗したテスト: `tests/trackers/test_add_section.py::test_jira_appends_the_section_to_the_description_in_wiki_markup_and_keeps_the_earlier_text`
- 変更後コマンド: `MH_DATABASE_URL設定済み .venv/bin/pytest -q -p no:cacheprovider --tb line -rf --maxfail 3 tests/trackers/test_add_section.py tests/trackers/test_jira.py`（3.9秒、対象範囲は上記スコープ 2 ファイル）
  - 結果: exit=1 / 3 failed, 81 passed in 2.16s
  - 失敗したテスト（--maxfail=3 で打ち切り）: `tests/trackers/test_add_section.py::test_the_jira_adapter_appends_the_section_as_a_jira_heading`, `tests/trackers/test_jira.py::test_issues_epics_comments_and_sections_are_sent_in_wiki_markup`, `tests/trackers/test_jira.py::test_a_section_added_to_a_description_muxxy_wrote_in_markdown_stays_in_markdown`
- 判定: **残ったテストが気づいた**

## 5. まとめ（Muse の環境での結果）

- 32件中、残ったテストが気づいたもの 30 件、気づかなかったもの 0 件、判定できないもの 2 件（上記スコープ内での判定。#12・#13 の2件は §6 で確認）。
- 「気づかなかった」件は、その壊し方に対しては削除によって検証の穴が生じたことを意味する。ただし壊し方は各テストの守る動作に的を絞った1か所であり、別の壊し方では残存テストが気づく可能性は否定できない。
- 作業用 clone・スクリプト・生結果は `~/workspace/pr2023-verify/` 配下（`before/`、`after/`、`spec.py`、`run_mutations.py`、`results.json`、`baseline_before.log`、`baseline_after.log`）。

---

## 6. 使い捨てクラウド環境（GitHub Actions）による独立再現と #12・#13 補完検証

上記レポート（Muse 隔離 Linux 環境で 30/32 件を確認、Temporal テストサーバー起動タイムアウトにより #12・#13 の 2 件が判定不能）について、別の使い捨て環境（GitHub Actions `ubuntu-latest` + `postgres:16` サービス、Python 3.12、`uv sync --frozen`）で以下を独立実行した。

- **独立再現（2 件）**: #1（PostgreSQL `db` マーカー必須）と #10（PR 差分に吸収先明示なし・別ファイル横断カバレッジ）
- **補完検証（2 件）**: #12 と #13（Muse 環境で Temporal `env` fixture がタイムアウトした 2 件）

| # | 種別 | 変更前（未改変） | 変更前（改変後） | 変更後（未改変） | 変更後（改変後・気づいた残存テスト） | 判定 |
|---|---|---|---|---|---|---|
| #1 | DB マーカー独立再現 | PASS (1.39s) | FAIL (1.24s) | PASS (1.74s) | FAIL (0.35s): `tests/health/test_page.py::test_only_a_dismissed_problem_carries_a_dismissal_and_it_is_listed_after_the_rest` | 再現一致（気づいた） |
| #10 | 別ファイル横断独立再現 | PASS (0.76s) | FAIL (0.63s) | PASS (0.48s) | FAIL (0.32s): `tests/run_service/test_failed_check_log.py::test_a_fix_run_is_given_the_log_as_data_and_the_summary_when_there_is_none` | 再現一致（気づいた） |
| #12 | Temporal 補完検証 | PASS (2.13s) | FAIL (0.79s) | — | 2 failed, 75 passed (16.57s): `test_failed_checks_go_to_a_fix_with_the_check_output_before_any_review`, `test_a_check_stopped_at_twice_its_usual_time_goes_to_a_fix_run_with_the_limit` | 残ったテストが気づいた |
| #13 | Temporal 補完検証 | PASS (0.80s) | FAIL (0.72s) | — | 1 failed, 3 passed (0.97s): `tests/run_service/test_rounds_asked.py::test_a_conflict_fix_says_it_was_asked_to_resolve_a_conflict` | 残ったテストが気づいた |

### 最終集計（全 32 件）

- **残ったテストが気づいた: 32 / 32 件**（Muse 隔離 Linux 30 件 + GitHub Actions 補完 2 件。両方の環境で確かめたのは #1・#10 の 2 件だけ）
- **気づかなかった: 0 / 32 件**
- **判定できない: 0 / 32 件**

### GitHub Actions 実測ログ抜粋

#### #1 (DB marker (PostgreSQL))
```text
[before_clean] rc=0 (3.56s)
.                                                                        [100%]
1 passed in 1.39s
[before_mutated] rc=1 (2.13s)
================================== FAILURES ===================================
E   AssertionError: assert ['sig-high', 'sig-normal'] == ['sig-normal', 'sig-high']
      
      At index 0 diff: 'sig-high' != 'sig-normal'
      
      Full diff: (-: missing in left side, +: extra in left side)
        [
      +     'sig-high',
            'sig-normal',
      -     'sig-high',
        ]
/tmp/mh-before/tests/health/test_page.py:256: AssertionError: assert ['sig-high', 'sig-normal'] == ['sig-normal', 'sig-high']
=========================== short test summary info ============================
FAILED tests/health/test_page.py::test_a_dismissed_problem_is_listed_after_the_rest_of_its_kind_whatever_its_priority - AssertionError: assert ['sig-high', 'sig-normal'] == ['sig-normal', 'sig-high']
  
  At index 0 diff: 'sig-high' != 'sig-normal'
  
  Full diff: (-: missing in left side, +: extra in left side)
    [
  +     'sig-high',
        'sig-normal',
  -     'sig-high',
    ]
1 failed in 1.24s
[after_clean] rc=0 (3.85s)
.                                                                        [100%]
1 passed in 1.74s
[after_mutated] rc=1 (1.2s)
F                                                                        [100%]
=================================== FAILURES ===================================
E   AssertionError: assert ['sig-loud', 'sig-normal'] == ['sig-normal', 'sig-loud']
      
      At index 0 diff: 'sig-loud' != 'sig-normal'
      
      Full diff: (-: missing in left side, +: extra in left side)
        [
      +     'sig-loud',
            'sig-normal',
      -     'sig-loud',
        ]
/tmp/mh-after/tests/health/test_page.py:96: AssertionError: assert ['sig-loud', 'sig-normal'] == ['sig-normal', 'sig-loud']
=========================== short test summary info ============================
FAILED tests/health/test_page.py::test_only_a_dismissed_problem_carries_a_dismissal_and_it_is_listed_after_the_rest - AssertionError: assert ['sig-loud', 'sig-normal'] == ['sig-normal', 'sig-loud']
  
  At index 0 diff: 'sig-loud' != 'sig-normal'
  
  Full diff: (-: missing in left side, +: extra in left side)
    [
  +     'sig-loud',
        'sig-normal',
  -     'sig-loud',
    ]
1 failed in 0.35s
```

#### #10 (Cross-file coverage (no in-diff absorber))
```text
[before_clean] rc=0 (1.69s)
.                                                                        [100%]
1 passed in 0.76s
[before_mutated] rc=1 (1.55s)
quest in the repository owner/repo. /workspace holds its branch mh/t-1, checked out at its he...fer to this request or to anything the reader has not seen.\n- No em dashes, curly quotes, emoji or bold for emphasis.')
=========================== short test summary info ============================
FAILED tests/run_service/test_review_activities.py::test_a_fix_prompt_for_failed_checks_carries_their_output - AssertionError: assert ('These checks failed' in 'You are fixing a pull request in the repository owner/repo. /workspace holds its branch mh/t-1, checked out at its he...fer to this request or to anything the reader has not seen.\n- No em dashes, curly quotes, emoji or bold for emphasis.' and 'Check tests:\n1 failed: test_app' in 'You are fixing a pull request in the repository owner/repo. /workspace holds its branch mh/t-1, checked out at its he...fer to this request or to anything the reader has not seen.\n- No em dashes, curly quotes, emoji or bold for emphasis.')
1 failed in 0.63s
[after_clean] rc=0 (1.38s)
.                                                                        [100%]
1 passed in 0.48s
[after_mutated] rc=1 (1.2s)
       [100%]
=================================== FAILURES ===================================
E   assert 'Check lint:\nE501' in "These checks failed on the branch's head commit. Make them pass.\n\nCheck tests. The end of its log, up to where it f... tests/test_app.py::test_adds\n--- end of log ---\n\nCheck lint:\n(it failed, and the code host kept no output for it)"
/tmp/mh-after/tests/run_service/test_failed_check_log.py:107: assert 'Check lint:\nE501' in "These checks failed on the branch's head commit. Make them pass.\n\nCheck tests. The end of its log, up to where it f... tests/test_app.py::test_adds\n--- end of log ---\n\nCheck lint:\n(it failed, and the code host kept no output for it)"
=========================== short test summary info ============================
FAILED tests/run_service/test_failed_check_log.py::test_a_fix_run_is_given_the_log_as_data_and_the_summary_when_there_is_none - assert 'Check lint:\nE501' in "These checks failed on the branch's head commit. Make them pass.\n\nCheck tests. The end of its log, up to where it f... tests/test_app.py::test_adds\n--- end of log ---\n\nCheck lint:\n(it failed, and the code host kept no output for it)"
1 failed in 0.32s
```

#### #12 (Temporal env-dependent (Muse timed out))
```text
[before_clean] rc=0 (3.03s)
.                                                                        [100%]
1 passed in 2.13s
[before_mutated] rc=1 (1.75s)
t side, +: extra in left side)
      + []
      - [
      -     'tests',
      - ]
----------------------------- Captured stdout call -----------------------------
[2m2026-12-24T13:43:04.814201Z[0m [33m WARN[0m [2mtemporalio_sdk_core::worker[0m[2m:[0m Temporal Server 1.16.0 or newer is required to guarantee that the latest heartbeat details are preserved when an activity fails; the server did not advertise the activity_failure_include_heartbeat capability, so heartbeat details may be lost on failure
/tmp/mh-before/tests/run_service/test_review_loop.py:645: AssertionError: assert [] == ['tests']
=========================== short test summary info ============================
FAILED tests/run_service/test_review_loop.py::test_a_failure_only_the_pull_request_has_still_goes_to_a_fix - AssertionError: assert [] == ['tests']
  
  Right contains one more item: 'tests'
  
  Full diff: (-: missing in left side, +: extra in left side)
  + []
  - [
  -     'tests',
  - ]
1 failed in 0.79s
[after_mutated] rc=1 (17.55s)
Error: not enough values to unpack (expected 1, got 0)
----------------------------- Captured stdout call -----------------------------
[2m2026-12-24T13:43:08.106733Z[0m [33m WARN[0m [2mtemporalio_sdk_core::worker[0m[2m:[0m Temporal Server 1.16.0 or newer is required to guarantee that the latest heartbeat details are preserved when an activity fails; the server did not advertise the activity_failure_include_heartbeat capability, so heartbeat details may be lost on failure
/tmp/mh-after/tests/run_service/test_review_loop.py:700: ValueError: not enough values to unpack (expected 1, got 0)
=========================== short test summary info ============================
FAILED tests/run_service/test_review_loop.py::test_failed_checks_go_to_a_fix_with_the_check_output_before_any_review - AssertionError: assert [] == ['tests']
  
  Right contains one more item: 'tests'
  
  Full diff: (-: missing in left side, +: extra in left side)
  + []
  - [
  -     'tests',
  - ]
FAILED tests/run_service/test_review_loop.py::test_a_check_stopped_at_twice_its_usual_time_goes_to_a_fix_run_with_the_limit - ValueError: not enough values to unpack (expected 1, got 0)
2 failed, 75 passed in 16.57s
```

#### #13 (Temporal env-dependent (Muse timed out))
```text
[before_clean] rc=0 (1.73s)
.                                                                        [100%]
1 passed in 0.80s
[before_mutated] rc=1 (1.61s)
 [2mtemporalio_sdk_core::worker[0m[2m:[0m Temporal Server 1.16.0 or newer is required to guarantee that the latest heartbeat details are preserved when an activity fails; the server did not advertise the activity_failure_include_heartbeat capability, so heartbeat details may be lost on failure
/tmp/mh-before/tests/run_service/test_rounds_asked.py:26: AssertionError: assert [(1, 'findings', [], 2)] == [(1, 'findings', [], 1)]
=========================== short test summary info ============================
FAILED tests/run_service/test_rounds_asked.py::test_a_fix_round_for_findings_names_the_review_round_it_fixes - AssertionError: assert [(1, 'findings', [], 2)] == [(1, 'findings', [], 1)]
  
  At index 0 diff: (1, 'findings', [], 2) != (1, 'findings', [], 1)
  
  Full diff: (-: missing in left side, +: extra in left side)
    [
        (
            1,
            'findings',
            [],
  -         1,
  ?         ^
  +         2,
  ?         ^
        ),
    ]
1 failed in 0.72s
[after_mutated] rc=1 (1.82s)
---------------------------
[2m2026-12-24T13:43:27.625992Z[0m [33m WARN[0m [2mtemporalio_sdk_core::worker[0m[2m:[0m Temporal Server 1.16.0 or newer is required to guarantee that the latest heartbeat details are preserved when an activity fails; the server did not advertise the activity_failure_include_heartbeat capability, so heartbeat details may be lost on failure
/tmp/mh-after/tests/run_service/test_rounds_asked.py:34: AssertionError: assert [(1, 'conflic...ings', [], 2)] == [(1, 'conflic...ings', [], 1)]
=========================== short test summary info ============================
FAILED tests/run_service/test_rounds_asked.py::test_a_conflict_fix_says_it_was_asked_to_resolve_a_conflict - AssertionError: assert [(1, 'conflic...ings', [], 2)] == [(1, 'conflic...ings', [], 1)]
  
  At index 1 diff: (2, 'findings', [], 2) != (2, 'findings', [], 1)
  
  Full diff: (-: missing in left side, +: extra in left side)
    [
        (
            1,
            'conflict',
            [],
            0,
        ),
        (
            2,
            'findings',
            [],
  -         1,
  ?         ^
  +         2,
  ?         ^
        ),
    ]
1 failed, 3 passed in 0.97s
```
