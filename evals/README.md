# evals：harness-eval 案例目錄

`bin/harness-eval` 把同一任務 × 某種 harness 變體重跑 N 次，量隱藏驗收、改動落點、成本。案例放 `evals/cases/<case>/`（目錄名＝JSONL 的 case 欄）。
`cases/` 下的案例含專案細節，刻意不進版控（`.gitignore` 不加白名單）；進版控的只有本檔與 `cases/.gitkeep`（以 `git add -f` 加入）。

```
<case>/
  case.json
  heldout/                    驗收測試檔，路徑相對 repo 根；工人跑完後才複製進 clone 覆蓋
  variants/<name>/
    prompt.md                 任務 prompt（brief 全文），走 stdin 餵給 claude -p
    args.json                 {"args": ["--permission-mode", "bypassPermissions", "--model", "haiku"]}
```

## case.json

| 欄位 | 必填 | 說明 |
| --- | --- | --- |
| `repo` | 是 | 本機 git repo 絕對路徑，只讀 |
| `base` | 是 | 起點 commit |
| `reference` | 是 | 參考解 commit；參考改動檔集合＝`git diff --name-only --no-renames base reference` |
| `accept` | 是 | 驗收指令（`bash -c`，cwd 為 clone）；exit 0＝過 |
| `max_budget_usd` | 否 | 傳給 `--max-budget-usd`，預設 5 |
| `timeout_s` | 否 | claude 整體逾時，預設 1800；到時殺整個 process group |
| `accept_timeout_s` | 否 | accept 逾時，預設 600 |

三個數值欄位須為正數。參考集合與每次 run 的改動檔集合都扣掉 heldout 檔。

## args.json

- 字串 `{variant_dir}` 展開成該變體目錄絕對路徑（例：`--append-system-prompt-file {variant_dir}/rules.md`）。
- 必須明寫權限模式：`--permission-mode X`、`--permission-mode=X` 或 `--dangerously-skip-permissions`，沒寫就拒跑（exit 2）。headless 無人核准，所以不預設補。
- 不得帶 `--max-budget-usd`（任一形式），預算只看 `case.json`。
- `bypassPermissions`／`--dangerously-skip-permissions` 下，ask 型守衛會被自動放行，只有 deny 擋得住；claude 仍載入使用者層 settings 與 hooks，要隔離就加 `--settings`、`--setting-sources`。

## 一次 run

1. 先驗證：案例、變體、claude 執行檔；prompt 含原 repo 或其任一 worktree 路徑（含 `~/`、`$HOME/`、`${HOME}/` 寫法）就拒跑（exit 2）。失敗時不建 clone。
2. `$TMPDIR` 下 `git init`、`git -c protocol.version=2 fetch --no-tags <repo> <base>`、checkout `FETCH_HEAD`（detached）、刪 FETCH_HEAD；reflog 只含 base 的 checkout。拋棄式 repo 只含 `base` 及其祖先的 objects（取不到參考解），沒有 remote 與 ref，`.git` 內也無原 repo 路徑。
3. cwd＝clone 跑 `claude -p --output-format json --max-budget-usd …`。
4. 記錄改動檔（相對 base，含未 commit 與未追蹤）→ 複製 heldout → 跑 `accept`。
5. 追加一行 JSONL（`~/.claude/metrics/harness-eval.jsonl`，`$HARNESS_EVAL_LOG` 或 `--out` 覆寫）。
6. clone 不刪，路徑記在 JSONL 的 `clone_path`，留給系統清。

原 repo 防護：每次 run 前後比對 refs 與其 object、`stash list`、`.git/config`、各 worktree 的 HEAD 與 branch，以及主 checkout 與各 worktree 的工作區內容：已修改與未追蹤檔比 sha256，ignored 檔因量可能很大只比大小與 mtime。有差異 → 該行 `repo_touched: true`、`repo_diff` 附摘要、中止後續 run、exit 3。

中斷（Ctrl-C、SIGTERM、任何例外）寫一行 `aborted` 為例外名稱、帶 `clone_path` 的 JSONL，這種行不進 report。`repo_touched` 為真時，不論結束方式都把 `repo_diff` 印到 stderr。

程序清理：claude 與 accept 結束後（逾時、中斷、正常皆然）殺掉 claude 的 process group、其子孫樹裡出現的各 process group，以及 cwd 在 clone 下的程序（只單殺，不波及其 group）。`ps`／`lsof` 缺或逾時則該行 `reap_degraded: true`；中斷行為 null（未知）。
限制：收不到 Bash 工具在 clone 外起的背景孤兒（`cd /tmp; cmd &` 後 shell 結束者）、docker 容器、launchd 服務、雙 fork 或 setsid 後 cwd 離開 clone 者；run 進行中不要在 clone 內開 shell 或編輯器，會被殺；評測期間原 repo 不要有 dev server 或 IDE 寫 ignored 檔，否則會誤判 `repo_touched`，`repo` 建議指向專供評測的 clone。

## JSONL 欄位

`case variant run ts argv prompt_sha256 harness_rev harness_dirty harness_diff_sha256`（`~/.claude` 的 HEAD、`git status` 是否非空、`git diff HEAD` 雜湊，不含未追蹤檔內容；路徑可用 `$HARNESS_EVAL_HARNESS_REPO` 覆寫，不是 git repo 則三欄皆 null）`aborted clone_path accept_pass accept_exit accept_timed_out changed_files reference_files jaccard_ref`（參考集合扣 heldout 後為空時為 null，report 不納入平均）`claude_exit timed_out result_subtype is_error budget_exceeded models cost_usd usage num_turns claude_duration_s stderr_tail`（輸出非 JSON 時的 stderr 尾段，≤2KB）`wall_s reap_degraded repo_diff repo_touched`

## 指令

`bin/harness-eval run evals/cases/<case> --variant <name> --runs 5`

`bin/harness-eval report`
