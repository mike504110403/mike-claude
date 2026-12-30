---
name: guards
description: ~/.claude 守衛（bash_guard／file_guard／remote_access_guard／answer_guard 與使用者層 branch_policy_guard）的規則：硬擋、可核准、主 checkout 白名單、證據閘門、問卷核准、OS 層部署與救援、已接受殘留。被 deny 而 reason 不足以判斷、要部署或重裝系統層守衛、hook 全擋要救援、改任何 hook、守衛程式或其規則時載入。
---

# /guards — 守衛規則

判定細節以各守衛檔頭 docstring 為準；本檔列分類、處置與被外部引用的原文。push 時大腦該跑的指令與順序只看 /push。

## 守衛清單

| 守衛 | 層 | matcher | 管什麼 |
| --- | --- | --- | --- |
| `hooks/bash_guard.py` | managed | `Bash\|Monitor` | 硬擋、push 閘門、合併閘門、主 checkout git、受保護路徑寫入、migration、git 設定注入、glab |
| `hooks/remote_access_guard.py` | managed | `Bash\|Monitor` | DB 客戶端連非本機、ssh／scp／rsync 連登記 VM 或判不出的主機 |
| `hooks/file_guard.py` | managed | `Edit\|Write\|MultiEdit\|NotebookEdit` | 受保護路徑（`PROTECTED_NAMES`）與對話紀錄的寫入 |
| `hooks/answer_guard.py` | managed | `mcp__.*__(t3_pending_request(_respond)?\|tool_call)` | 擋代答核准題 |
| `hooks/codex_guard.py` | Codex managed | `Bash\|apply_patch\|mcp__.*` | 把 Codex 的呼叫轉給上列守衛；ask、判不出、守衛故障一律 deny，沒有問卷核准 |
| `hooks/branch_policy_guard.py` | 使用者層 | `Bash\|Monitor` | 公司 repo 分支鐵則提醒（含彩票需求的站別與起點，讀 `needs/<slug>.md` 的「站別：」）；壞 payload、判不出一律放行，不是安全邊界 |

managed 守衛連同 `hooks/approval.py`、`hooks/push_command.py`、`hooks/prod_targets.json`、`hooks/branch_policy.json`、`bin/gate-evidence`、`bin/push-plan`、`bin/verify-run`（以 `bin/install-guards` 的 `GUARD_FILES` 為準）由 root 擁有的 `/Library/Application Support/ClaudeCode/guards` 執行；`onFailure: block`，bypass 與 `disableAllHooks` 關不掉。Codex 由 `/etc/codex/requirements.toml` 掛同一套（install-guards codex 產生）。

## deny、ask 與多段指令

- **bypass 下只有 deny 擋得住**：hook 回 `ask` 在 bypassPermissions 下自動放行，只是提示。高風險動作一律 deny，reason 第二行是下一步：可直接複製的 `請 Mike 在輸入框執行：! <指令>`（多段指令只附違規那一段：它前面的前提段落——`cd`、`export`／`source`／`set -a`／賦值、build 等——由大腦併進交給 Mike 的那條指令，環境類一定要併，大腦先跑帶不進 Mike 的 shell；後面的段落等 Mike 跑完並確認成功後，再依原順序由大腦逐段跑；heredoc、超長、切不開不附），或 `請大腦先…`；Mike 以 `!` 執行的指令不經 hook，內容由大腦把關。可核准的 deny 在 reason 最後另附核准題目（見下方「問卷核准」）。
- 仍為 ask：`reset --hard`、遞迴刪除、`git checkout --`／`restore`（主 checkout 內為 deny）、nginx 操作與系統 nginx 路徑的 Edit／Write。
- **判不出目標只在可能碰到主 checkout 時擋**（「repo 判不出」「寫入目標判不出」）：payload cwd 未知、在 `~/.claude` 之下或是它的 linked worktree，或位置類參數（`-C`、cd、pushd、`--git-dir`、`--work-tree`、`GIT_DIR` 類、`env -C`、`sudo -D`、`uv --directory`）含命令替換、glob、大括號、`cd -`、popd、判不出的變數 → 照擋。可展開的變數：頂層的字面絕對路徑賦值與 `for x in <字面字>`，所有可能值都不落在 `~/.claude` 或其 linked worktree 才放行；函式參數、`if` 裡才賦值、`+=`、`sh -c` 內的照擋。字面提到 `.claude`／`$HOME`／`~` 只在有 eval、source、trap、alias、xargs、`find -exec` 或切不開時算。判不出 repo 的 merge 一律照擋。切不開而含 git 的字面：每個 git 子命令都在唯讀白名單（status、log、diff、show、rev-parse、ls-files、blame、describe、無參數或 `--list` 的 branch）且沒有 push、設定注入、exec 字樣才放行。
- **migration 只擋真正執行的形狀**：migration 工具與包一層（`migrate`、`alembic`、`docker exec`、`make migrate`、`npm run` 等）、帶 migrate 子命令或旗標的程式、shell 跑路徑含 migrat 的腳本、SQL 客戶端讀入含 migrat 的檔案／重導向／heredoc、非唯讀且含 migrat 的 `-e`／`-c`。餵給 Python 的 heredoc 只有整條指令每一段都在白名單（`only_moves_text`：讀檔、改檔、控制流程、檢查程式碼、證明過不能執行程式的 Python）時才當資料。唯讀 SQL 只在輸出不接管線、或下游全是純文字消費者（head、tail、grep、tr、jq、無重導向的 cat 等，清單見 `TEXT_CONSUMERS`）時放行。

## 硬擋（不可核准）

`rm -rf`（含 `-R`、`--recursive --force` 組合）、force push、`git add .`、`git branch -D`、`git clean -f`、`git stash` 變更、裸 `npx`、`git worktree remove --force`。去引號、剝殼後的字照判。**包一層（npm script、make、sh）hook 看不進**——間接執行前先讀 script；刪除用精確路徑、加檔逐一指定。

## ~/.claude 主 checkout 白名單

- `~/.claude` 主 checkout（`rev-parse --show-toplevel` 是 `~/.claude`；在 `~/.claude` 之下判不出也算；repo 判不出依上方「判不出目標」判定；linked worktree 不算）的 git 子命令白名單：`status`、`log`、`diff`、`show`、`blame`、`ls-files`、`rev-parse`、`ls-remote`、`merge-base`、`cat-file`、`for-each-ref`、`rev-list`、`ls-tree`、`grep`、`reflog`、`show-ref`、`describe`、`shortlog`、`check-ignore` 、`merge-tree`、`cherry`、`name-rev`、`count-objects`、查詢形狀的 `remote`／`tag`、不寫檔的 `archive` 等唯讀類（這些在判不出 repo 時也放行）加 `commit`、`add`、`update-index`、`hash-object`、`worktree`、`branch`、`fetch`、`config`，`push` 交給 push 閘門；`branch` 帶 `-f`／`-m`／`-M`／`-c`／`-C`／`-u`／`--force`／`--move`／`--copy`／`--set-upstream-to`／`--unset-upstream`／`--edit-description` 也擋。（白名單外可否核准見下方「可核准」）

## 可核准（問卷或 Mike `!`）

- 正式路徑的 push（證據齊且快照一致）；上線 tag 與刪非正式遠端分支（恰為 `git -C <絕對路徑> push <remote> refs/tags/<名>:refs/tags/<名>` 或 `… push <remote> --delete <名>`）。
- 合併 MR：恰為 `[cd <tok> && ]glab mr merge <MR 編號或分支> --auto-merge=false --yes`（`-y` 亦可、旗標順序不拘；缺任一旗標、其他旗標、`-R`、賦值、轉交、巢狀不可核准）。
- DB migration 執行（核准不綁檔案內容，問之前先貼檔名與摘要）、`gate-evidence waive`、`release-flow` 的執行（`-h`、`status`、`--dry-run` 除外；`batch` 把整批發版寫在一條指令裡，核准碼綁整份清單）。
- Edit／Write／NotebookEdit 寫入 `~/.claude` 受保護路徑（`state/`、`bin/install-guards`、`settings.json`、`settings.local.json`）。
- 主 checkout：`merge --ff-only` 改到受保護檔、不覆蓋受保護檔的 `reset --hard`／`revert`／`restore`／`checkout -- <paths>`、有紀錄的單段 `merge --no-ff`。
- remote_access_guard：整條是可選 `cd <tok> && ` 加不帶 `-` 選項的 `ssh <已登記 VM> <args…>`，且使用者 ssh 設定相對系統設定只多白名單 key。

其餘一律不可核准，只能 Mike `!`：push 證據缺／無法判定、非正式路徑的 tag 當 src、`remove_source_branch`、合併缺 verify-run 紀錄、主 checkout 白名單外的其他 git、Bash 寫入受保護路徑或對話紀錄、寫入目標判不出、git 設定注入與會執行的字串、glab 白名單外（CI 日誌只放行 `[cd <repo> && ]glab ci trace <_mr 結尾的 job 名> --pipeline-id=<編號>`，job 名含 deploy／rollback／release／publish 與其他旗標、轉交照擋）、DB 客戶端、scp／rsync／sftp、超長指令（8192 字元）、題目超過 2000 字元、hook 例外。一個呼叫有一項不可核准，整個不可核准。Bash／Monitor 另需合文法白名單（`hooks/approval.py` 的 `simple_command`：可選 `cd <tok> && ` 加一段只含 `[A-Za-z0-9_./:@=+,~-]` token 的簡單指令，不帶賦值與轉交指令）。

## 證據閘門

- **合併前 verify-run**：任何 repo 合到受保護分支而 `verify-run` 紀錄缺 → deny、不可核准，先在 feature worktree 補 `verify-run --record`；verify.json 有 `e2e_paths` 且分支改到，缺 `e2e-run` 紀錄同樣 deny；只認 `[cd X &&] git [-C X] merge [--ff-only|--no-ff|--no-edit|-m <msg>]... <branch>`。會產生 merge commit 的：在公司 repo 測試站（`hooks/branch_policy.json` 的 `test`，含 `sites` 各站的）放行，由下一條把關；其他受保護分支 ask。預設測試線在受保護清單時，其他站的測試線同樣受保護，不必逐個寫進 verify.json。
- **push 前 gate-evidence**：非正式路徑（恰為 `[cd <tok> && ]git -C <絕對路徑> push <remote> <src>:<dst>`、dst 不命中 `hooks/prod_targets.json`）跑 `gate-evidence check`，dst 是公司 repo 測試站時另要求 src 有 `verify-run` 通過紀錄（沒有 verify.json 的 repo 不檢查），`branch_policy.json` 該 repo 有 `regression` 的（彩票前後台）再要求該回歸組的 `e2e-run` 紀錄（這時沒有 verify.json 也算缺）；都齊放行、缺或判不出 deny 不可核准；其他形狀走正式路徑（目的端是測試站時同樣要紀錄，缺了不可核准），reason 附證據判定，照 /push 處理。只是字面提到 push 不擋。

## 問卷核准

可核准的 deny 在 reason 最後附核准題目（第一行 `核准碼 <12 hex>：要放行下列動作嗎？`）。

- 大腦用 AskUserQuestion **原封不動**問：一題、單選、header `核准`，選項 `放行`（description `執行上列動作`）與 `不放行`（description `不執行`），不帶 preview 等額外欄位。
- Mike 選放行後 10 分鐘內**原樣重跑同一個工具呼叫**：整個 tool_input（含 `description`、`timeout`、`run_in_background`）與 cwd 一字不差；改一個字核准碼就對不上。
- 多支守衛各附題目就逐一問、全放行才重跑；任一支沒附題目＝不可核准。
- 核准只認 Mike 親手在主 session 作答，**不得代答**：大腦不得經 subagent、pty、桌面自動化、`t3_pending_request` 或寫對話紀錄代答。每份核准每支守衛只用一次。

## 附檔

- 部署、重裝、更新 VM 清單、救援、hook 全擋；查守衛狀態、`install-guards status` 報 STALE／NOT-INSTALLED、session 開頭警告守衛異常 → 動手前先讀 `~/.claude/skills/guards/deploy.md`（「部署與救援」）。
- 改任何 hook（守衛或使用者層）→ 改完必跑該 hook 的測試；守衛檔合併後照 `deploy.md` 部署。
- 改守衛程式或規則、審守衛改動、判斷某個漏抓是否已接受 → 先讀 `~/.claude/skills/guards/residuals.md`（「已接受殘留」）。
