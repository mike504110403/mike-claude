# 守衛已接受殘留

/guards 的附檔。

## 已接受殘留

- (a) Mike 貼的 `/usr/bin/sudo` 經過 shell，agent 可寫的啟動檔與 `~/.claude/shell-snapshots` 能以同名 zsh 函式劫持絕對路徑指令。
- (b) 守衛走 PATH 找 `git`（bash_guard 與其叫起的 gate-evidence、verify-run，push-plan），可寫的 PATH 目錄放假 git 可影響判定。
- (c) 守衛讀的環境變數（`HOME`、`GATE_EVIDENCE_DIR`、`DIFF_SURFACE_STATE`、`VERIFY_RUN_CHECKS`、`VERIFY_RUN_EVIDENCE`）與 evidence／state 可偽造；`REMOTE_HOSTS_FILE` 由 managed drop-in 的 env 釘成空字串。
- (d) remote_access_guard 對壞 payload 放行。
- (e) CLT python 沒有 hardened runtime，`DYLD_*` 若傳進 hook 環境可注入（未驗證是否傳入）。
- (f) Mike 看完 diff 到貼上 root 指令之間 staging 可被改；drop-in 先 rm 後 cp，cp 失敗時**完全沒有守衛**；`remote-hosts.json` 同理。
- (g) Claude Code 本體、`~/.zshrc` 的 `claude` 函式都是 mike 可寫，可讓下一個 session 不載入或繞過 managed hooks。
- (h) 對話紀錄檔是 mike 可寫，agent 若繞過 Bash 寫入偵測仍可偽造核准——對話紀錄保護屬提高門檻、非隔離。
- (i) 能以 mike 身分執行程式的 agent 可經 pty 或桌面自動化操作互動式 session 的介面代答，產生的作答與真人無從區分；直接呼叫 T3 本機 API 或其 MCP HTTP 端點、以巢狀 claude 自架 stdio host 代答同屬此類，不受本機 managed hook 管轄的 thread（Cursor、Antigravity 等其他 provider，linked environment 上未裝守衛的機器）也仍可用 `t3_pending_request` 代答
- (j) 2026-12-02 Mike 裁示「只有生產環境要問」：`hooks/`、`bin/`（`install-guards` 除外）、`checks/`、`evidence/`、`.git/hooks` 與全域 git 設定檔不擋，系統層守衛的關卡只剩部署前看 install-guards diff。
- (k) bash_guard 已知漏抓（全文見檔頭）：shell 啟動檔 export 的 CDPATH、大小寫內建命令（`git STATUS`）在不裝 dashed 內建的 git 上可能走到 alias、同一條指令先寫 git 設定（alias、include、remote）或改變 includeIf 條件再執行、`git --bare <子命令>` 讀 cwd 的 config、zsh glob 拼出的子命令在引號拼接（`pu''(s)h`）、續行、巢狀 shell（`zsh -c`、`eval`、反引號、`"$(…)"`、`<(…)`、heredoc）或數字範圍（`p<->`）裡未被辨識（刻意構造，與本項其他 shell 繞法同類）；刻意構造的 shell 繞法不在防護範圍——守衛防手滑、提高門檻，不防對抗性 agent（代表例：HOME 改寫後的 `~`／cd、source／eval／`. /dev/stdin` 動態 cd、`$'…'` 寫入目標、動態組名的 CDPATH、換名或 symlink 的 git 執行檔、sandbox-exec／taskpolicy 包裝、`$'rm'` 硬擋、同一條指令內先寫 gitfile 或 worktree 管理檔再操作 git、bisect reset／rebase --continue 經改寫的狀態檔；已知誤擋：GIT_SSH_COMMAND 帶 ssh 選項、core.hooksPath）
- (l) hook 判定與執行之間的 TOCTOU：背景改 `.git/config`（pushurl、insteadOf）、背景 fetch 改寫主 checkout `merge --ff-only` 的 ref。
- (m) `settings.json` 註冊的 PostToolUse hook、`checks/` 設定與 launchd `com.mike.rules-ttl` 會以 mike 身分自動執行可寫的程式。
- (n) 刪 `checks/<key>/verify.json` 讓合併閘門不適用，直接寫 `evidence/` 可偽造證據——正式 push 仍需核准，影響有限。
- (o) b0cd5ba 起既有、不在本次範圍的漏抓：外部 repo 設 `core.worktree` 指向 `~/.claude`；`checkout-index --prefix`、`merge-file`、`bundle create`、`apply --directory` 寫入任意路徑；`gh repo sync`、`gh api` 改遠端 ref；`git worktree move` 的目的端不算寫入目標（只能在受保護目錄下新增目錄，無法覆蓋既有檔）。
- (p) 判不出目標只在可能碰到主 checkout 時擋：cwd 在 `~/.claude` 外時，經 shell 啟動檔、`source`、變數組出的 cd（`C=cd; $C …`）、改寫 `HOME` 間接換到主 checkout 的動作看不到；`${x:=…}` 改過的變數仍照字面賦值展開；單行 `function f { …; }` 的內文看不到。
- (q) migration 只擋真正執行的形狀：含空白的字當文字不拆字（shell 與直譯器的腳本運算元除外）、容器 CLI 不認得的轉交形狀、不經 subprocess 的 inline code（`db.upgrade()`）、用 python 改完程式碼再 `go run`／`go test`／`npm run dev` 時自動套用的看不到。
- (r) Codex：`write_stdin` 不經 hook，除了常見的直接開 shell 會擋，換身分、多工器、容器或 ssh 內的 shell 與其他從 stdin 讀指令執行的程式看不到；JS REPL 只擋 `child_process`、`/.claude`、`nginx` 字面，拼字串擋不到；`exec_command` 的 `shell` 參數不在 payload；其他使用者層 hook 回 `updatedInput` 會在判定後改寫指令；審查角色沒有唯讀沙箱。
