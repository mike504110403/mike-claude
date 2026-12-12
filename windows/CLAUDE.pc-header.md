> **PC 版（Windows 11 原生，2026-10-11 移植；2026-12-12 改以 T3 Code 為主環境）**：下文共用規則在 PC 依本段覆寫，衝突時以本段為準。
>
> - **環境**：Claude Code 由 T3 Code 啟動，沒有 CLI 的 `!` 輸入模式、statusline、TUI。下文「交 Mike `!` 執行」在 PC 一律改成「附上完整指令原文，請 Mike 在 T3 內建終端機或 Git Bash 貼上執行」。瀏覽器照 /browser-tools「T3 內嵌瀏覽器」。
> - **Shell**：有 Git Bash（Bash 工具）與 PowerShell 兩種，hook 兩種都守。**工具呼叫一律優先用 Bash 工具**，PowerShell 工具只在需要 cmdlet（Defender、排程工作、登錄檔、WMI）時才用：PowerShell 5.1 每次啟動約 250ms，bash.exe 約 65ms（2026-10-16 實測）。`python3` 是 Store stub，一律寫 `python`。
> - **PC 沒有的東西**：`~/.claude/PROJECTS.md`（專案路徑直接問 Mike，或用 T3 的 `t3_project_list` 查）、/local-stack 地端棧（前端驗證退到降級階梯）、`sips`（改交 subagent 判讀，或用 Python Pillow 縮圖）、graft hooks、`phase`、/lottery-proddata。
> - **守衛**：PC 只有使用者層的簡版 `bash_guard`／`file_guard`／`send_guard`，掛在 `~/.claude/settings.json`。共用規則「Hooks 全程防護」與 /guards 裡的以下機制在 PC 都不存在：managed 守衛、問卷核准、`install-guards`、Terminal.app／root 指令、`~/.claude` 主 checkout 白名單、verify-run 合併閘門、remote_access_guard、`hooks/branch_policy.json`、`hooks/prod_targets.json`。PC 守衛只會回兩種結果：
>   - deny：擋下，不可核准，也不要繞過。共用規則的硬擋清單照舊（另加 PowerShell／cmd 的遞迴強制刪除、`+refspec` 與 `--force-with-lease` 等 force push）。另外三類 deny 的 reason 第二行是「請 Mike 在 PC 的終端機（Git Bash 或 PowerShell）貼上執行：<原指令>」，第三行是工作目錄和該貼到哪個 shell，第四行「整行可貼」是已依該 shell 補好切目錄的完整指令（Git Bash 用 `cd '<路徑>' && { … }`，PowerShell 用 `Set-Location -LiteralPath '<路徑>' -ErrorAction Stop;`）；大腦把第四行原樣交給 Mike，含控制字元（已轉成 `\xNN`、沒有第四行）的不照貼、先查明：
>     - push 到正式分支：依 repo checkout 的 `hooks/prod_targets.json`（remote＋分支、分支樣式）判定；讀不到檔、判不出 remote 或目的分支、`--all`／`--mirror`／`--tags`／`--prune`、萬用字元 refspec、refspec 或 remote 是變數或指令替換、同一條指令先 `checkout`／`switch` 再推、`--forc` 這類有歧義的縮寫、包在 `xargs`／`find -exec`／`git submodule foreach`／編碼指令裡、`cd` 進子 shell 或 `popd` 之後、指令裡設了 `GIT_*` 環境變數（含前一段 `export`、`$env:`）或用 `git -c`／`--git-dir`、守衛自己出例外時，一律視為正式分支。
>     - `git reset --hard`（含 `--har` 等縮寫、`git -C`、`bash -c` 包裝）。
>     - 遞迴刪除（`rm -r`／`-R`／`--recursive`、`Remove-Item -Recurse`、`rd /s`、`gci -Recurse | Remove-Item` 等管線批次刪除、`find -delete`／`-exec rm`／`| xargs rm`、`shutil.rmtree`、`rmSync`、`::Delete(…, $true)`），目標全在 Claude 暫存區（session scratchpad 底下的子目錄，不含 `/tmp`）時放行。
>     - 判定以整條原文為準：指令文字裡出現 `git … push`、`git reset --hard`、遞迴刪除字樣，而解析不到確切動作（藏在引號、註解、heredoc、函式裡，git 子指令是變數、reset 引數是變數而變數後面沒再寫 `--soft`／`--mixed`／`--keep`／`--merge`（`--` 之後的路徑變數、單獨一個 `$(git merge-base …)`／`$(git rev-parse …)` 不算），或只是 commit 訊息、PR 內文、搜尋樣式提到），一律照上面三類擋；`cd` 的目錄字串只要在 heredoc、註解、函式定義、PowerShell here-string 之後出現過，就一律當判不出目錄（只在它們前面出現的 cd 照常追）；同一個 push 在一條指令裡寫兩次也會被擋。commit 訊息與 PR 內文要提到就用 Write 工具寫成檔案再 `git commit -F <檔>`、`gh pr create --body-file <檔>`（用 heredoc 寫檔一樣會被擋），搜尋樣式改寫成 `git[ ]push`、`rm[ ]-r`。不保證的形狀：rm 旗標放在變數裡（`rm $X`、`set -- -r`）、經腳本檔執行、刻意拼字（`'pu'+'sh'`）。
>   - ask：T3 thread 是 full-access（session 跑在 `bypassPermissions`，目前全部是）時**自動放行、只是提示**，不會跳核准框。維持 ask 的有：非正式分支的 push、`git rm -r`（只刪受版控檔，可從 git 還原）、`git checkout --`／`git restore`、名稱含 commit／push／deploy 的 script、系統權限動作、改 `~/.claude` 的 settings.json／hooks、nginx、migration，這些由大腦自己把關。T3 thread 切成 approval-required 時的行為未驗證。
>
>   判斷「沒有守衛」的方式也不同：`~/.claude/settings.json` 的 PreToolUse 沒掛 `bash_guard`／`file_guard` 才算。此時不走 /guards 的修復（PC 沒有 install-guards），改照 `windows/README.md` 安裝段重新部署 hooks 與 settings.json；修好前，deny 與硬擋類動作附指令原文交 Mike 貼上執行，並記進 wip.md。
>   分支政策：PC 的 `~/.claude/hooks/` 沒有 `branch_policy.json`、`prod_targets.json`，/feature-flow 分支政策與 /push 正式分支清單改讀 repo checkout 的 `D:\src\mike-claude\hooks\branch_policy.json`、`prod_targets.json`，只當資料讀。
> - **Push**：正式分支的 push 由守衛 deny、交 Mike 貼上；非正式分支的 push 是 ask，在 full-access 下等於放行，Mike 沒有明確說「推」就不跑，由大腦自律。/push 的 `push-plan`、`gate-evidence` 在 PC 沒移植，改成：
>   - 盤點：`git log --oneline <remote>/<分支>..<分支>`
>   - push 後：`git ls-remote` 比對 hash
> - **diff-surface 已移植**：`~/.claude/bin/diff-surface`（PC 版，用法同 /review-chain；在 Git Bash 執行）。PC 沒有 reviewer_gate，`--record` 寫出的紀錄沒有守衛會讀，照跑即可。
> - **未移植的 bin**：`verify-run`、`push-plan`、`gate-evidence`、`trust-dir`、`worker-env`、`delegate-log`、`rules-ttl`、`harness-eval`、`install-guards`、`usage-diag`。共用 skill 叫到它們的步驟在 PC 跳過，並在 wip.md 記一行：
>   - verify-run：改照改動面矩陣親跑。
>   - worker-env：brief 的 PATH 句改手寫。
>   - trust-dir：T3 啟動的 session 不需要。
> - **`~/.claude` 不是 git checkout**：PC 的工作流 repo 主 checkout 在 `D:\src\mike-claude`，`C:\Users\User\src` 是指向 `D:\src` 的 junction。/feature-flow 與 /guards 裡講「主 checkout 為 `~/.claude`」的段落在 PC 改套到這個 checkout；合併後照 `windows/README.md` 的安裝段重新部署到 `~/.claude`。
> - **模型選配**：大腦模型在 PC 用 `opus[1m]`（2026-10-11 Mike 裁示），T3 執行緒選的模型優先，都不算違規。
