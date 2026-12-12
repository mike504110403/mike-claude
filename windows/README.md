# windows/ — PC（Windows 11 原生）版

規則（`CLAUDE.md`、`skills/`、`agents/`）兩邊共用；**腳本與程式一律分流**：本目錄是 PC 專用副本，原則與 Mac 版相同，Mac 版（repo 根目錄）不受影響。改其中一邊時，另一邊要不要跟，逐案判斷。

不走 WSL、不用 tmux（2026-10-11 Mike 裁示）。主環境是 T3 Code（2026-12-12 起）：Claude Code 由 T3 啟動，吃 `~/.claude` 的 settings.json、hooks、skills、agents 與 CLAUDE.md；瀏覽器、工作區、通知都由 T3 處理。WezTerm 降為選配，只在直接開 claude CLI 時才用。

在 T3 裡不會生效、只有 CLI 才用到的設定：`statusLine`（含 `statusline*.sh`、`statuslines/`）、`tui`、`theme`、`remoteControlAtStartup`、`inputNeededNotifEnabled`、`agentPushNotifEnabled`。這些設定保留，切回 CLI 時還能用，在 T3 裡不影響行為。

守衛是簡版，不跟 Mac 版同步（2026-12-01 Mike 裁示）：Mac 的 managed 守衛、問卷核准、主 checkout 白名單、verify-run 合併閘門、remote_access_guard、reviewer_gate 這裡都沒有，只有 bash_guard／file_guard／send_guard 三支簡版。

## 安裝（落地到 `~\.claude`）

前提：T3 Code、Claude Code 原生版、Git for Windows（Git Bash）；WezTerm 只有要用 CLI 時才需要。依賴用 winget 補：

```powershell
winget install -e --id Python.Python.3.12
winget install -e --id OpenJS.NodeJS.LTS
winget install -e --id jqlang.jq
winget install -e --id DEVCOM.JetBrainsMonoNerdFont
```

**winget 裝完先關掉終端重開**（PATH 才吃得到新裝的 python／jq；沒重開的話 `python` 會打到 Store stub），再開 Git Bash 執行（`$R` = 本 repo checkout；既有 `settings.json` 先備份，**不要動 `.credentials.json`**）：

```bash
R=~/src/mike-claude; C=~/.claude
cp $C/settings.json $C/settings.json.bak-$(date +%Y%m%d%H%M%S)
cp -R $R/skills/. $C/skills/ && cp -R $R/agents $C/
{ cat $R/windows/CLAUDE.pc-header.md; echo; cat $R/CLAUDE.md; } > $C/CLAUDE.md
cp $R/windows/settings.json $R/windows/statusline.sh $R/windows/statusline-dispatch.sh $C/
cp -R $R/windows/hooks $R/windows/bin $R/windows/statuslines $C/
# 共用 skill 改名或封存後，~/.claude/skills 會留下舊目錄；只搬已退役的那幾個到備份夾，不刪、也不碰其他 skill
B=$C/skills-retired-$(date +%Y%m%d%H%M%S)
for s in quick solo feature mega bug ship $(ls $R/skills-archive); do [ -d $R/skills/$s ] && continue; [ -d $C/skills/$s ] && mkdir -p $B && mv $C/skills/$s $B/; done
# 選配：要用 claude CLI 時才放 WezTerm 設定
# cp $R/windows/wezterm.lua ~/.wezterm.lua
python -m venv $C/pdf-env && $C/pdf-env/Scripts/python -m pip install pymupdf4llm
```

寫死的路徑：`hooks/bash_guard.py` 讀 `D:/src/mike-claude/hooks/prod_targets.json`（repo checkout 換位置要改，讀不到時所有 push 都會被擋）。寫死帳號名 `User` 的地方（帳號不同要改）：`settings.json`（hook、statusline 路徑）、`bin/pdf2md` 第 1 行 shebang。

`bin/mutate` 只支援從 Git Bash 執行：PowerShell 的 PATH 沒有 sed／patch／diff，跑到變異項目會失敗。

驗證：

```bash
python ~/.claude/hooks/test_bash_guard.py      # ALL PASS
bash ~/.claude/bin/lint-rules                  # PASS
bash ~/.claude/bin/tests/test_mutate_batch.sh  # 0 FAIL（i2 一項 SKIP）
bash ~/.claude/bin/tests/test_diff_surface.sh  # FAIL: 0（在 repo 跑 SKIP 3；部署後 SKIP 4，多的是 gate-evidence 對拍）
```

### 選配：CC 以管理員執行（離座可操作，2026-10-12 Mike 裁示 UAC 方案 A）

> **T3 下不適用**：這個方案只會把 WezTerm 裡開的 claude CLI 提成管理員。T3 啟動的 Claude Code 會繼承 T3 的權限；T3 以一般使用者執行時，系統權限動作照常跳 UAC。2026-12-12 檢查時排程工作 `WezTerm-Admin` 不存在，沒有裝過。

UAC 視窗在安全桌面，CC 與手機都按不到。改成登入即以最高權限開 WezTerm，系統權限動作（安裝軟體、HKLM、系統 PATH、服務、帳號、防火牆、憑證、系統目錄、排程工作、防護設定等）由 `bash_guard` 的 `SYSTEM_ADMIN` 規則在 CC 內 ask；改 `~/.claude` 的 settings.json／hooks 也會 ask。

**代價（security review 2026-10-12，Mike 裁示接受才裝）**：
- CC 全程是管理員，hook 是唯一防線；先寫 `.ps1` 再執行之類「包一層」的指令 hook 看不進。
- 本帳號的 UAC 實質弱化：提權 WezTerm 已改讀管理員專用設定（`C:\ProgramData\wezterm-admin\wezterm.lua`）、shell 加 `-NoProfile`、工作只有管理員能 `/run`，但 claude 執行檔與 `~/.claude` 仍在使用者可寫目錄——任何以你身分執行的非提權程式改了它們，下次登入就以管理員執行。

```powershell
# 管理員 PowerShell 執行一次（跳一次 UAC）；改了 ~/.wezterm.lua 後要重跑才會同步到管理員設定
powershell -ExecutionPolicy Bypass -File $HOME\src\mike-claude\windows\admin-wezterm.ps1
schtasks /run /tn WezTerm-Admin   # 同一個管理員 PowerShell 裡跑，立刻開一個管理員 WezTerm
```

確認：管理員 WezTerm 裡跑 `net session`，不報「存取被拒」即是管理員。

## 與 Mac 版的差異

| 檔案 | 差異 | 原因 |
|---|---|---|
| `settings.json` | hook 指令用 `python` + 絕對路徑；bash_guard matcher 加 `PowerShell`；statusline 用 Git Bash 完整路徑；`env.PYTHONUTF8=1` | `python3` 在 Windows 是 Store stub；`bash` 會打到 `System32\bash.exe`（WSL stub）；Python 預設 cp950 |
| `settings.json` | model `opus[1m]` | Mike 2026-10-11 裁示（見 `CLAUDE.pc-header.md`） |
| `settings.json` | 拿掉 claude-pet、cmux、graft hook；拿掉 gitkraken／swift-lsp／gopls-lsp plugin 與 marketplace；allow 拿掉未移植工具（`phase`、`trust-dir`、graft 4 條）；`python3` allow 改 `python`；拿掉空的 `footerLinksRegexes` | 工具或路徑在 PC 不存在 |
| `settings.json` | 保留 `autoUpdatesChannel: "latest"`、`enabledPlugins`（telegram 關閉）、`switchModelsOnFlag: false` | PC 本機原本就有，收進 repo 才不會在重新部署時被洗掉 |
| `hooks/bash_guard.py` | 加 `Remove-Item -Recurse -Force`（含縮寫）、`rd/del /s /q`（含 `/s/q` 連寫、引號包住）硬擋（只遞迴不強制的寫法見下一列 2026-12-12 改 deny）；rm 旗標不分大小寫、認長旗標與縮寫（`-fR`、`--recursive --force`）；`SYSTEM_ADMIN` 系統權限動作詢問（安裝軟體與安裝檔、HKLM／HKCR／HKU、系統 PATH、服務、帳號、防火牆、根憑證、系統目錄寫入、排程工作、防護與開機設定）；改 `~/.claude` settings.json／hooks 詢問 | PowerShell 工具也要守；詢問不能蓋掉 stash／clean／npx 的硬擋；CC 以管理員執行時 UAC 不把關（Mac 版 rm 漏擋未修，見 ledger） |
| `hooks/file_guard.py` | migrations 路徑也認 `\`；系統目錄（`C:\Windows`、`Program Files`、`ProgramData`）與 `~/.claude` settings.json／hooks 詢問 | Windows 路徑；CC 以管理員執行時 hosts 等系統檔無 UAC 把關 |
| `hooks/format_on_save.py` | 用 `shutil.which` 完整路徑叫 formatter | prettier／npx 是 `.cmd` shim，裸名稱叫不起來且錯誤被吞 |
| `hooks/report_clause.py` | stdout 強制 UTF-8；條款文字與 Mac 版相同（有 SendMessage 用它，沒有則最終回覆就是報告） | 預設 cp950，中文條款送到 Claude 變亂碼 |
| `hooks/bash_guard.py`（2026-12-12） | 正式分支 push、`reset --hard`、遞迴刪除由 ask 改 deny，reason 第二行請 Mike 貼到終端機；push 改成分段解析（`cd`、`git -C`、shell／PowerShell／cmd 包裝、URL remote），查 git 的 remote URL 與目的分支後比對 repo checkout 的 `hooks/prod_targets.json`（路徑可用環境變數 `PC_GUARD_PROD_TARGETS` 覆寫），判不出一律當正式；原文出現 push／reset --hard／遞迴刪除字樣而解析不到確切動作也擋（commit 訊息、搜尋樣式提到也算，改用 -F 檔案或改寫樣式）；`find -delete` 與 `rmtree` 類 API 併入遞迴刪除；暫存區例外不再含 `/tmp`；`git rm -r` 維持 ask；守衛例外時一律 deny | T3 的 session 跑在 bypassPermissions，ask 自動放行等於沒擋 |
| `hooks/test_bash_guard.py` | 路徑相對本檔、`sys.executable`、失敗時 exit 1；加 PowerShell／cmd 案例、review 回歸案例，另補 force push／stash／npx 等 Mac 版沒測的既有規則 | Mac 版寫死 `/Users/mike` 路徑；PC 新規則要有探針 |
| `statusline.sh` | `bc` 改 `awk`；jq 合併成一次呼叫（約 1s → 0.5s） | Git Bash 無 `bc`；Windows 開 process 貴 |
| `bin/pdf2md` | shebang 指 `pdf-env/Scripts/python.exe`；stdout 強制 UTF-8 | venv 結構與 cp950 |
| `bin/lint-rules` | memory 索引掃描所有 `projects/*/memory`；`python`；跳過 `skills/synced` | T3 依專案目錄開 session，每個專案各有一份 memory；`skills/synced` 是內建 skills 同步快取，不是 skill |
| `bin/mutate` | 偵測 GNU sed（`sed -i` 不帶 `''`）；`python` | Git Bash 是 GNU sed |
| `bin/mutate-batch.py` | 找 Git Bash（排除 WSL stub，找不到明確報錯）；Windows 用 `taskkill /T /F` 收行程樹；GNU sed 偵測；清單檔內 `/c/...` 路徑經 `cygpath` 轉換；cygpath／sed 不在 PATH 時不崩 | WSL stub、無 `killpg`、MSYS 路徑、從 PowerShell 呼叫 |
| `bin/diff-surface` | shebang 用 `python`；migration／nginx 判定（`sensitive_classes`）內嵌，不載入 gate-evidence；stdout／stderr 強制 UTF-8；toplevel 與紀錄路徑一律用 `/` | PC 沒移植 gate-evidence；cp950；Windows 的 realpath 與 os.path.join 會產生 `\`，跟 git 給的路徑對不上 |
| `bin/tests/test_diff_surface.sh` | `python3` 改 `python -X utf8`；暫存路徑經 `cygpath -m`；替身 gate-evidence 案改成驗內嵌判定；權限位元兩案與最壞情況紀錄大小段 SKIP | Store stub 與 `-I` 忽略 PYTHONUTF8；NTFS 沒有 POSIX 權限；最壞情況 fixture 超過 MAX_PATH，PC 也沒有 reviewer_gate |
| `bin/tests/` | i2 的 exit 斷言在 Windows SKIP；dogfood 清單移除 3 條 POSIX 訊號變異、M-shell-not-bash 改守 WSL stub | MSYS 送不了 SIGINT 給原生行程。已知缺口：`_kill_group` 的 taskkill 分支無測試守 |
| `wezterm.lua` | 新增（選配） | 主環境改 T3 Code 後只給 claude CLI 用；配色與字型對齊 Mac 舊的 Ghostty 設定（Mac 已拿掉 cmux） |
| `CLAUDE.pc-header.md` | 覆寫共用規則在 PC 不成立的部分：沒有 `!` 模式、守衛只有簡版（沒有問卷核准、install-guards）、未移植的 bin 怎麼替代、`~/.claude` 不是 git checkout | 共用檔不改，PC 差異集中在這一份 |

沒帶的 Mac 工具：`phase`、`ccbar`、`trust-dir`、`usage-diag`、`verify-run`、`push-plan`、`gate-evidence`、`worker-env`、`delegate-log`、`rules-ttl`、`harness-eval`、`install-guards`、`bin/checks/`；hooks 部分是 remote_access_guard、reviewer_gate、write_checks、branch_policy 等 managed 守衛，以及 claude-pet、graft hooks、`tmux.conf`。共用 skill 叫到這些工具時，替代做法寫在 `CLAUDE.pc-header.md`。

PC 本機曾有一套沒進 repo 的 wmux 整合：`settings.json` 的 wmux-hook 與 `hooks/wmux_autoname.py`。改用 T3 後已經用不到。照安裝段重新部署時，只有 settings.json 的 hook 接線會被覆蓋（舊版可以從 `settings.json.bak-*` 找回）；`cp -R` 不清舊檔，所以 `hooks/wmux_autoname.py`、`bin/apply-wmux-cmux-prefs.ps1`、舊部署的 `bin/phase` 會殘留但沒人呼叫，要清可以手動搬走。

`.gitattributes` 讓本目錄一律 LF——Git for Windows 預設 `core.autocrlf=true`，CRLF 會讓 shebang 失效。
