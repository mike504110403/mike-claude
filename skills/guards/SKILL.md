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
| `hooks/branch_policy_guard.py` | 使用者層 | `Bash\|Monitor` | 公司 repo 分支鐵則提醒；壞 payload、判不出一律放行，不是安全邊界 |

managed 守衛連同 `hooks/approval.py`、`hooks/push_command.py`、`hooks/prod_targets.json`、`hooks/branch_policy.json`、`bin/gate-evidence`、`bin/push-plan`、`bin/verify-run`（以 `bin/install-guards` 的 `GUARD_FILES` 為準）由 root 擁有的 `/Library/Application Support/ClaudeCode/guards` 執行；`onFailure: block`，bypass 與 `disableAllHooks` 關不掉。

## deny、ask 與多段指令

- **bypass 下只有 deny 擋得住**：hook 回 `ask` 在 bypassPermissions 下自動放行，只是提示。高風險動作一律 deny，reason 第二行是下一步：可直接複製的 `請 Mike 在輸入框執行：! <指令>`（多段指令只附違規那一段：它前面的前提段落——`cd`、`export`／`source`／`set -a`／賦值、build 等——由大腦併進交給 Mike 的那條指令，環境類一定要併，大腦先跑帶不進 Mike 的 shell；後面的段落等 Mike 跑完並確認成功後，再依原順序由大腦逐段跑；heredoc、超長、切不開不附），或 `請大腦先…`；Mike 以 `!` 執行的指令不經 hook，內容由大腦把關。可核准的 deny 在 reason 最後另附核准題目（見下方「問卷核准」）。
- 仍為 ask：`reset --hard`、遞迴刪除、`git checkout --`／`restore`（主 checkout 內為 deny）、nginx 操作與系統 nginx 路徑的 Edit／Write。
- **判不出目標只在可能碰到主 checkout 時擋**（「repo 判不出」「寫入目標判不出」）：payload cwd 未知、在 `~/.claude` 之下或是它的 linked worktree、字面有 `.claude`／`$HOME`／`~`、或位置類參數（`-C`、cd、pushd、`--git-dir`、`--work-tree`、`GIT_DIR` 類、`env -C`、`sudo -D`、`uv --directory`）含命令替換、glob、大括號、`cd -`、popd、未展開的變數 → 照擋。唯一可展開的是同一條指令頂層、無條件、只出現一次的字面絕對路徑賦值（`W=/abs/path; git -C $W …`），展開後也不得落在 `~/.claude` 或其 linked worktree。判不出 repo 的 merge 一律照擋。切不開而含 git 的字面：每個 git 子命令都在唯讀白名單（status、log、diff、show、rev-parse、ls-files、blame、describe、無參數或 `--list` 的 branch）且沒有 push、設定注入、exec 字樣才放行。
- **migration 只擋真正執行的形狀**：migration 工具與包一層（`migrate`、`alembic`、`docker exec`、`make migrate`、`npm run` 等）、帶 migrate 子命令或旗標的程式、shell 跑路徑含 migrat 的腳本、SQL 客戶端讀入含 migrat 的檔案／重導向／heredoc、非唯讀且含 migrat 的 `-e`／`-c`。唯讀 SQL 只在輸出不接管線、或下游全是純文字消費者（head、tail、grep、sort、uniq、wc、cut、column、jq、less、無重導向的 cat）時放行。

## 硬擋（不可核准）

`rm -rf`（含 `-R`、`--recursive --force` 組合）、force push、`git add .`、`git branch -D`、`git clean -f`、`git stash` 變更、裸 `npx`、`git worktree remove --force`。去引號、剝殼後的字照判。**包一層（npm script、make、sh）hook 看不進**——間接執行前先讀 script；刪除用精確路徑、加檔逐一指定。

## ~/.claude 主 checkout 白名單

- `~/.claude` 主 checkout（`rev-parse --show-toplevel` 是 `~/.claude`；在 `~/.claude` 之下判不出也算；repo 判不出依上方「判不出目標」判定；linked worktree 不算）的 git 子命令白名單：`status`、`log`、`diff`、`show`、`blame`、`ls-files`、`rev-parse`、`ls-remote`、`merge-base`、`cat-file`、`for-each-ref`、`rev-list`、`ls-tree`、`grep`、`reflog`、`show-ref`、`describe`、`shortlog`、`check-ignore` 等唯讀類加 `commit`、`add`、`update-index`、`hash-object`、`worktree`、`branch`、`fetch`、`config`，`push` 交給 push 閘門；`branch` 帶 `-f`／`-m`／`-M`／`-c`／`-C`／`-u`／`--force`／`--move`／`--copy`／`--set-upstream-to`／`--unset-upstream`／`--edit-description` 也擋。（白名單外可否核准見下方「可核准」）

## 可核准（問卷或 Mike `!`）

- 正式路徑的 push（證據齊且快照一致）；上線 tag 與刪非正式遠端分支（恰為 `git -C <絕對路徑> push <remote> refs/tags/<名>:refs/tags/<名>` 或 `… push <remote> --delete <名>`）。
- 合併 MR：恰為 `[cd <tok> && ]glab mr merge <MR 編號或分支> --auto-merge=false --yes`（`-y` 亦可、旗標順序不拘；缺任一旗標、其他旗標、`-R`、賦值、轉交、巢狀不可核准）。
- DB migration 執行（核准不綁檔案內容，問之前先貼檔名與摘要）、`gate-evidence waive`、`release-flow` 的執行（`-h`、`status`、`--dry-run` 除外）。
- Edit／Write／NotebookEdit 寫入 `~/.claude` 受保護路徑（`state/`、`bin/install-guards`、`settings.json`、`settings.local.json`）。
- 主 checkout：`merge --ff-only` 改到受保護檔、不覆蓋受保護檔的 `reset --hard`／`revert`／`restore`／`checkout -- <paths>`、有紀錄的單段 `merge --no-ff`。
- remote_access_guard：整條是可選 `cd <tok> && ` 加不帶 `-` 選項的 `ssh <已登記 VM> <args…>`，且使用者 ssh 設定相對系統設定只多白名單 key。

其餘一律不可核准，只能 Mike `!`：push 證據缺／無法判定、非正式路徑的 tag 當 src、`remove_source_branch`、合併缺 verify-run 紀錄、主 checkout 白名單外的其他 git、Bash 寫入受保護路徑或對話紀錄、寫入目標判不出、git 設定注入與會執行的字串、glab 白名單外（CI 日誌只放行 `[cd <repo> && ]glab ci trace <_mr 結尾的 job 名> --pipeline-id=<編號>`，job 名含 deploy／rollback／release／publish 與其他旗標、轉交照擋）、DB 客戶端、scp／rsync／sftp、超長指令、題目超過 2000 字元、hook 例外。一個呼叫有一項不可核准，整個不可核准。Bash／Monitor 另需合文法白名單（`hooks/approval.py` 的 `simple_command`：可選 `cd <tok> && ` 加一段只含 `[A-Za-z0-9_./:@=+,~-]` token 的簡單指令，不帶賦值與轉交指令）。

## 證據閘門

- **合併前 verify-run**：任何 repo 合到受保護分支而 `verify-run` 紀錄缺 → deny、不可核准，先在 feature worktree 補 `verify-run --record`；只認 `[cd X &&] git [-C X] merge [--ff-only|--no-ff|--no-edit|-m <msg>]... <branch>`。
- **push 前 gate-evidence**：非正式路徑（恰為 `[cd <tok> && ]git -C <絕對路徑> push <remote> <src>:<dst>`、dst 不命中 `hooks/prod_targets.json`）只跑 `gate-evidence check`，證據齊放行、缺或判不出 deny 不可核准；其他形狀走正式路徑，reason 附證據判定，照 /push 處理。只是字面提到 push 不擋。

## 問卷核准

可核准的 deny 在 reason 最後附核准題目（第一行 `核准碼 <12 hex>：要放行下列動作嗎？`）。

- 大腦用 AskUserQuestion **原封不動**問：一題、單選、header `核准`，選項 `放行`（description `執行上列動作`）與 `不放行`（description `不執行`），不帶 preview 等額外欄位。
- Mike 選放行後 10 分鐘內**原樣重跑同一個工具呼叫**：整個 tool_input（含 `description`、`timeout`、`run_in_background`）與 cwd 一字不差；改一個字核准碼就對不上。
- 多支守衛各附題目就逐一問、全放行才重跑；任一支沒附題目＝不可核准。
- 核准只認 Mike 親手在主 session 作答，**不得代答**：大腦不得經 subagent、pty、桌面自動化、`t3_pending_request` 或寫對話紀錄代答。每份核准每支守衛只用一次。

## 部署與救援

- 部署（`~/.claude` 主 checkout 合併後、本需求改到守衛清單檔案時必做，見 /feature-flow 階段四第 5 步）：大腦跑 `/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B ~/.claude/bin/install-guards stage --commit <rev>`（`<rev>` 是合併後主 checkout 的 HEAD，先正規化成完整 hash；以 CLT git 的 `cat-file` 逐一取 commit → tree → blob 並自行重算 object hash 比對，不讀工作樹）→ 把 diff 貼給 Mike → 請 Mike 在終端機（Terminal.app）貼輸出最後一行的 root 指令（`!` 模式沒有 tty，sudo 讀不到密碼；指令只含 `/usr/bin/sudo` 加 `/bin/mkdir`、`/bin/rm`、`/bin/cp -RP`、`/bin/ln`：寫 `managed-settings.d` 的 drop-in 前一律 `rm -f`，root 永不透過既有 symlink 寫檔；要複製版本目錄時一律先 `rm -Rf` 它，同一條指令重貼也從空目錄開始）→ 大腦跑 `/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B ~/.claude/bin/install-guards status --commit <hash>` 必為 `UP-TO-DATE <hash>` → 生效實測：大腦用 **Monitor 工具**送 `git push --force /nonexistent/x HEAD:probe`，必須被 deny（使用者層沒有守衛 matcher 涵蓋 Monitor，被擋才證明 managed 守衛生效；force push 硬擋、守衛不在時也推不出去）；另在新 session 以 `CLAUDE_CODE_SHELL_PREFIX=<一支 exit 0 的暫存腳本> ~/.nvm/versions/node/v20.20.0/bin/claude -p --output-format stream-json < <探針 prompt 檔>` 啟動做同一探針（直接叫 nvm 的 claude 執行檔，繞過 `claude` 函式轉去 claude-teams；探針 prompt 寫在暫存檔由 stdin 餵入，啟動指令字面不含探針指令，免得這條指令本身先被 bash_guard 擋下），必須仍被 deny——通過判準是從 stream-json 的 tool_result 確認含 bash_guard 的 deny reason「硬擋：force push」，不看模型自述；結果不符 → 停下回報，不清 feature 分支。root 指令中途失敗或 status 為 STALE → 先請 Mike 在終端機貼總開關，再重新 stage 修復。status 以 lstat 嚴格比對：`guards` 正好指向 `versions/<hash>`、版本目錄是真目錄、樹內沒有 symlink 與特殊檔、檔案集合（守衛清單加該版 drop-in）一致且內容相同（不可讀的檔判「不可讀」）、容器目錄與版本樹屬 root、group／other 不可寫、可讀可執行（drop-in 可讀），`managed-settings.d` 的 drop-in 同樣檢查。drop-in 的判準是目前這支 installer 的 `MANAGED_HOOKS`：rollback 到舊版後，對舊版 status 可能 STALE，屬預期。
- install-guards 不以 root 執行（euid 0 直接 exit 2）；root 只執行它印出的 `/usr/bin/sudo` 系統指令，不執行 repo 裡的程式。但這些指令由 Mike 的 shell 解讀，sudo 本身受下列殘留 (a) 影響。
- VM 清單：Mike 維護 `~/.config/mike-guards/remote-hosts.json` → 大腦跑 `install-guards hosts` → Mike 在終端機（Terminal.app）貼 root 指令 → `status` 最後一行必為 `hosts: UP-TO-DATE`。
- hook 例外、壞 payload、逾時（bash_guard 7 秒）→ deny，reason 附救援指令。救援：repo 端壞了 → Mike `! git -C ~/.claude log -3` 檢視後以 `git -C ~/.claude revert <hash>` 回退（bash_guard 還能判定時可問卷核准，否則 Mike `!`），再走上列部署重新 stage 安裝；系統層守衛壞了 → 大腦跑 `/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B ~/.claude/bin/install-guards rollback`（依安裝順序，即 `versions/` 目錄 ctime，切回目前指向版之前最近的一版，該版自帶的 drop-in 一起切回），請 Mike 在終端機（Terminal.app）貼上它印出的指令；hook 全擋時 Mike 在終端機（Terminal.app）貼總開關 `/usr/bin/sudo /bin/rm "/Library/Application Support/ClaudeCode/managed-settings.d/50-mike-guards.json"; /usr/bin/sudo -k`，刪除後仍被擋就重開 session；總開關移除後**完全沒有守衛**（使用者層已不掛同名 hook），修好後立刻重新部署——此狀態下使用者層 SessionStart 的 `guards_alive.py` 會於 session 開頭警告。使用者層 `settings.json` 其餘 hook 語法錯誤、被 timeout 殺掉接不住，改 hook 後必跑測試。

## 已接受殘留

- (a) Mike 貼的 `/usr/bin/sudo` 經過 shell，agent 可寫的啟動檔與 `~/.claude/shell-snapshots` 能以同名 zsh 函式劫持絕對路徑指令。
- (b) 守衛走 PATH 找 `git`（bash_guard 與其叫起的 gate-evidence、verify-run，push-plan），可寫的 PATH 目錄放假 git 可影響判定。
- (c) 守衛讀的環境變數（`HOME`、`GATE_EVIDENCE_DIR`、`DIFF_SURFACE_STATE`、`VERIFY_RUN_CHECKS`、`VERIFY_RUN_EVIDENCE`）與 evidence／state 可偽造；`REMOTE_HOSTS_FILE` 由 managed drop-in 的 env 釘成空字串。
- (d) remote_access_guard 對壞 payload 放行。
- (e) CLT python 沒有 hardened runtime，`DYLD_*` 若傳進 hook 環境可注入（未驗證是否傳入）。
- (f) Mike 看完 diff 到貼上 root 指令之間 staging 可被改；drop-in 先 rm 後 cp，cp 失敗時**完全沒有守衛**；`remote-hosts.json` 同理。
- (g) Claude Code 本體、`~/.zshrc` 的 `claude` 函式都是 mike 可寫，可讓下一個 session 不載入或繞過 managed hooks。
- (h) 對話紀錄檔是 mike 可寫，agent 若繞過 Bash 寫入偵測仍可偽造核准——對話紀錄保護屬提高門檻、非隔離。
- (i) 能以 mike 身分執行程式的 agent 可經 pty 或桌面自動化操作互動式 session 的介面代答，產生的作答與真人無從區分；直接呼叫 T3 本機 API 或其 MCP HTTP 端點、以巢狀 claude 自架 stdio host 代答同屬此類，不受本機 managed hook 管轄的 thread（Codex、Cursor、Antigravity 等其他 provider，linked environment 上未裝守衛的機器）也仍可用 `t3_pending_request` 代答
- (j) 2026-12-02 Mike 裁示「只有生產環境要問」：`hooks/`、`bin/`（`install-guards` 除外）、`checks/`、`evidence/`、`.git/hooks` 與全域 git 設定檔不擋，系統層守衛的關卡只剩部署前看 install-guards diff。
- (k) bash_guard 已知漏抓（全文見檔頭）：shell 啟動檔 export 的 CDPATH、大小寫內建命令（`git STATUS`）在不裝 dashed 內建的 git 上可能走到 alias、同一條指令先寫 git 設定（alias、include、remote）或改變 includeIf 條件再執行、`git --bare <子命令>` 讀 cwd 的 config、zsh glob 拼出的子命令在引號拼接（`pu''(s)h`）、續行、巢狀 shell（`zsh -c`、`eval`、反引號、`"$(…)"`、`<(…)`、heredoc）或數字範圍（`p<->`）裡未被辨識（刻意構造，與本項其他 shell 繞法同類）；刻意構造的 shell 繞法不在防護範圍——守衛防手滑、提高門檻，不防對抗性 agent（代表例：HOME 改寫後的 `~`／cd、source／eval／`. /dev/stdin` 動態 cd、`$'…'` 寫入目標、動態組名的 CDPATH、換名或 symlink 的 git 執行檔、sandbox-exec／taskpolicy 包裝、`$'rm'` 硬擋、同一條指令內先寫 gitfile 或 worktree 管理檔再操作 git、bisect reset／rebase --continue 經改寫的狀態檔；已知誤擋：GIT_SSH_COMMAND 帶 ssh 選項、core.hooksPath）
- (l) hook 判定與執行之間的 TOCTOU：背景改 `.git/config`（pushurl、insteadOf）、背景 fetch 改寫主 checkout `merge --ff-only` 的 ref。
- (m) `settings.json` 註冊的 PostToolUse hook、`checks/` 設定與 launchd `com.mike.rules-ttl` 會以 mike 身分自動執行可寫的程式。
- (n) 刪 `checks/<key>/verify.json` 讓合併閘門不適用，直接寫 `evidence/` 可偽造證據——正式 push 仍需核准，影響有限。
- (o) b0cd5ba 起既有、不在本次範圍的漏抓：外部 repo 設 `core.worktree` 指向 `~/.claude`；`checkout-index --prefix`、`merge-file`、`bundle create`、`apply --directory` 寫入任意路徑；`gh repo sync`、`gh api` 改遠端 ref；`git worktree move` 的目的端不算寫入目標（只能在受保護目錄下新增目錄，無法覆蓋既有檔）。
- (p) 判不出目標只在可能碰到主 checkout 時擋：cwd 在 `~/.claude` 外且字面無提示時，經 shell 啟動檔、`source`、函式間接換到主 checkout 的動作看不到。
- (q) migration 只擋真正執行的形狀：含空白的字當文字不拆字（shell 與直譯器的腳本運算元除外）、容器 CLI 不認得的轉交形狀、不經 subprocess 的 inline code（`db.upgrade()`）看不到。
