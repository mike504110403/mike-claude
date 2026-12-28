#!/usr/bin/env python3
r"""PreToolUse hook（Bash）：硬擋危險命令；高風險動作 deny 並附下一步；nginx 與既有警示 ask。
bypassPermissions 下 ask 會被自動放行、只是提示，擋得住的只有 deny；Mike 在輸入框以 `! <指令>` 執行的指令不經 hook。
防的是自然寫出的高風險指令；刻意繞過（字串拼接、變數間接、同指令建 symlink 等）另走 OS 層，不在本 hook 範圍。

deny reason 一律由 file_guard.deny_reason 產生並跳脫控制字元：第一行說明擋什麼，第二行是下一步——`請 Mike 在輸入框執行：
! <指令>`（單段、無換行附原指令；多段只附違規那一段，其餘段不只是 cd 時註明未判定；heredoc、轉交、切不開、超長不附），
或 `請大腦先…`（push 證據未齊時）。依賴工作目錄的指令前面補 `cd <cwd> && `，以 `cd /絕對路徑` 開頭的不補。
hook 例外、壞 payload、逾 TIME_LIMIT 秒 → deny 附 file_guard.RESCUE。

問卷核准（流程與核對規則見 approval.py）：下列 deny 類別全部跑完、收齊命中後才決定。命中全部可核准時，reason 最後附核准題目
（含每個 deny 標題與寫入目標的 realpath），對話紀錄裡有 Mike 親答的有效核准就不再 deny，其後的 ask 照舊；任一命中不可核准就照
第一個 deny 原文、不附題目。整條指令不合 approval.simple_command 的文法（可選 `cd <tok> && ` 加一段只由安全字元組成、
不以賦值或 env 開頭的簡單指令），或解析後任何段帶賦值、任何 token 的 basename 是 FORWARDERS 的包裝指令，一律不可核准。可核准：
gate-evidence waive、release-flow 執行、正式路徑的 push 證據齊且組得出快照 push 指令、migration（核准不綁定 migration 檔內容）、主 checkout 的
merge --ff-only 改到受保護檔、主 checkout 的可核准形狀（見 3a）、上線 tag／刪非正式遠端分支、glab mr merge 精確形狀（見 3c）。不可核准：硬擋、超長、Bash 寫入受保護
路徑（題目看不到寫入內容）、寫入對話紀錄、主 checkout 白名單外的其他 git、glab 白名單外、合併閘門缺紀錄、非正式分支的 push
證據缺或無法判定、src 是 tag 的非正式 push、帶 merge_request.remove_source_branch 的 push、寫入目標判不出
（變數、glob、inline 程式）、例外與逾時。
寫入對話紀錄（~/.claude/projects 下的 .jsonl，核准的來源）與第 5 類同形判定（TRANSCRIPT_WRITES），第二行固定為
file_guard.TRANSCRIPT_NEXT_STEP。

解析：main 開頭解析一次（Parsed）。先依引號狀態去掉 `#` 註解，再以 shlex 切 token，以 `;`、`&&`、`|`、換行、括號
切段並逐段追 `cd`／`pushd`／`popd`／`chdir`（cd_target 判不出的：`popd`、`cd -`、`[+-]N`、兩個以上運算元、含變數、
glob 或大括號、`~` 的特殊形式、指令提到 CDPATH／cdable_vars 時的裸相對路徑、轉交指令之後的 cd；只認小寫 builtin 寫法，
`CD`、`/usr/bin/cd` 不換目錄）。工作目錄（settle_segments）：只有頂層、之前全以 `&&` 串接、整條沒有頂層以外 cd 的段收斂成
單一 cwd；其餘段的 cwds 是「payload cwd ∪ 整條指令任何地方 cd 的目標」，判不出的放 None。引號外緊貼在字後面的 `(`
（zsh 群組、glob qualifier、extglob）→ 整條改看字面。export／`declare -x`／`set -a` 後的裸賦值與 `env -S` 字串裡的
賦值併進 git 段。走 PATH 的指令名（git、轉交指令、WRITERS、直譯器等，含 zsh 的 `=git`）與 git 子命令不分大小寫比對
（macOS 檔案系統不分大小寫）；`git-<子命令>` 直接執行也算 git。段首的 shell 保留字（RESERVED_HEADS）、賦值
與轉交指令（FORWARDERS：sudo、env、timeout、xargs、ssh 等，以及 npx、pnpm／yarn／npm exec、bun／deno run、uv／poetry
run、bundle exec、dotenv、op／doppler／infisical／railway run、aws-vault／direnv exec 等 launcher；依選項 arity 剝掉，
`env -C`／`sudo -D`／`uv --directory` 更新工作目錄；zsh 的 `noglob`／`nocorrect`／`-`、`xcrun`、`arch`、`script`
也算）剝掉。`sh -c`、`eval`、`echo …`／`cat <<E` 餵給從 stdin
讀指令的 shell、餵給 shell 的 heredoc、ssh／watch 轉交的字串、`find` 的每個 `-exec` 子句（引號外跳脫或加引號的 `;`、`(`、`)` 先換成佔位字，find 整段不斷），以及原始指令裡會被執行的
`$(…)` 與反引號（依引號狀態抽取：單引號內與跳脫的不算，雙引號內照算）遞迴展開；超過 NESTING_DEPTH 層或切不開的內層
改看字面。轉交執行的段（runs_here=False：find 的 `-exec` 子句、xargs／ssh／watch 之後的指令與其巢狀內層）在多段指令裡
命中時不附可複製指令；整條單段、無換行時照附原指令。`~`、`$HOME` 一律展開。

deny 類別（排在既有 ask 之前；寫入與 migration 兩類在單純唯讀指令免判）：
1. 超過 MAX_CMD 字元（只當資料的 heredoc 內文不計，見 effective_length；總長上限 MAX_FED_CMD）：不解析；同時含 `git`、`push`，或含 TOO_LONG_KEYWORDS，或 payload cwd 在 ~/.claude 之下（含本身）且含
   `git` 或相對的受保護名稱 → deny。
2. `gate-evidence waive`：剝殼後指令頭（直譯器則取第一個引數）basename 符合 `gate-evid*` 且接 `waive`。
「可能碰到主 checkout」（may_reach_main_checkout）：payload cwd 未知、在 ~/.claude 之下或是它的 linked worktree（往上找到的
.git 目錄或 gitfile 指向 ~/.claude/.git 之下，gitfile 讀不到也算）、提到 CDPATH、切不開的內層含 cd 或 `-C`、cd 目標判不出
（cd_target 為 None：`cd -`、popd、glob 等），或位置類參數（LOCATOR_OPTIONS：`-C`、`--git-dir`、`--work-tree`、GIT_DIR 類
賦值、轉交指令換目錄選項如 `env -C`、`sudo -D`、`uv --directory`）與 cd 運算元展開後不是 LITERAL_PATH（含命令替換、反引號、
glob、大括號、未展開的變數）、或解析出的任一目錄可能碰到主 checkout。變數（variable_values）展開成所有可能值：頂層只有賦值的段
給的絕對路徑，與頂層 `for x in …` 的字面字；使用前要一定已綁定（前面只隔 `;`／換行的賦值，或人在迴圈本體裡），任何一次綁定判不出、
`+=`、巢狀段裡用到的都不展開。字面含 MAIN_CHECKOUT_TEXT（`.claude` 但不是 `.claude-` 開頭的 sibling、`$HOME`、字首的 `~`、
ClaudeCode）只在整條或內層切不開、或有段會換掉本 shell 目錄而看不到（relocates_unseen：eval、source、trap、alias、xargs、
`find -exec`、字串腳本）時算；變數展開到 ~/.claude 的上層目錄也算可能碰到；判不出的寫入目標自己含這些字也照擋。
3. 切不開的字面含 git（OPAQUE_GIT）→ deny、不可核准，除非不會碰到主 checkout、字面不含 push 與 OPAQUE_GIT_HAZARD（設定
   注入、exec 類字樣），且每個 git 之後（略過全域選項）的子命令都在 OPAQUE_GIT_READONLY 或是無參數／`--list` 的 branch；
   git 後接 `-`、`/` 等其他字元（dashed 形式、路徑）、git 之後沒有子命令、唯讀子命令帶 `-o`／`--output` 也擋。
3a. ~/.claude 主 checkout（rev-parse --show-toplevel 是 ~/.claude；在 ~/.claude 之下但判不出也算；repo 判不出且可能碰到
   主 checkout 也算，merge 不論是否可能碰到主 checkout 都算；linked worktree 不算）的 git：子命令不在 MAIN_CHECKOUT_ALLOWED（push 交給 push 閘門）或 branch 帶 BRANCH_MOVES／
   BRANCH_MOVE_SHORT → deny。可核准的形狀（overwrite_scope）：`reset --hard [<rev>]`、`revert [--no-edit] <rev>`、
   `restore [--staged|-S|--worktree|-W|--source=<rev>]… [--] <paths>`、`checkout [<rev>] -- <paths>`（<rev> 不以 `-` 開頭、
   不是範圍；<paths> 非空、不含 glob 字元、不以 `:` 開頭；git 不帶 `-C` 以外的全域選項），且對該 repo 跑唯讀
   plumbing（protected_overwrites）證明不覆蓋 PROTECTED_NAMES：(a) `diff-tree -r HEAD <rev> [-- <paths>]`、revert 為
   `diff-tree -r --root <rev>`；(b) reset --hard 整棵、checkout／restore 限 <paths> 的 `diff-index HEAD` 與
   `diff-index --cached HEAD`（未 commit 改動；同範圍 `ls-files -v` 列到受保護檔設了 assume-unchanged → 判不出）。命中 →
   不可核准、headline 寫命中的檔；git 失敗或判不出 → 不可核准、headline 寫判不出。其餘不可核准，repo 判不出也不可核准。
   merge 只放行單段 `git -C <主checkout 根目錄> merge --ff-only <ref>`（沒有 `cd`
   前綴；子目錄或其他帶 `--ff-only` 的形狀 → deny、不可核准）：合併閘門沒過 → deny、不可核准；<ref> 是完整 40／64 位 hex（merge 當 object id，
   不看同名 ref）、`rev-parse --symbolic-full-name <ref>` 不是 refs/heads／refs/remotes 下的分支（FETCH_HEAD 等 *_HEAD、
   hash、tag、解析失敗；`merge FETCH_HEAD` 會合併每一行）、`<ref>^{commit}` 與 `<解析後的 ref>^{commit}` 不同或解析失敗
   → deny、不可核准；`git diff-tree -r --name-only -z --no-renames HEAD <ref 的 commit>`（plumbing，不吃 diff.relative 等
   設定）任一路徑 casefold 後等於 PROTECTED_NAMES 或在其下 → deny、可核准（檔案系統不分大小寫，`Settings.Json` 會寫進
   settings.json）；diff-tree 失敗 → deny、不可核准。以上不依賴合併閘門：verify.json 不存在時照樣判。
   單段 `git -C <主checkout 根目錄> merge --no-ff [--no-edit] [-m <msg>] <ref>`（沒有 `cd`、沒有其他選項）→ deny；合併閘門的
   紀錄判定（recorded_merge_verdict）為證據齊、<ref> 過上段的 ref 檢查且解析為 refs/heads 下的本地分支、diff-tree 判得出
   → 可核准（改到受保護檔時 headline 註明）；任一不成立 → 不可核准。其他 merge 形狀一律不可核准。
3b. git 的設定注入與會執行的字串（任何 repo，不可核准，git_hazard）：`-c`（含 clone 的 `-c`）的鍵不在 SAFE_CONFIG_KEY、
   任何 `--config-env`、git 段（含 export 併入的）帶 GIT_CONFIG_*／HOME／XDG_CONFIG_HOME 賦值 → CONFIG_INJECTION；
   EXEC_STRING_OPTIONS、rebase／difftool -x、clone／ls-remote -u、grep -O、submodule foreach、bisect run、filter-branch 的
   filter、clone／init --template，與 GIT_EXEC_ENV（任何段）、PAGER／EDITOR／VISUAL（git 段）的賦值或 export（值恰為
   空字串、true、:、cat 除外）→ GIT_EXEC_DENIAL；`git config` 寫入的鍵不在 SAFE_CONFIG_KEY（長選項依唯一前綴展開，認不得的
   當判不出）→ CONFIG_UNSAFE_KEY。
3c. glab（任何段，head_of 剝殼後是 glab）：只放行 GLAB_READS（`mr view|list|diff`、`ci status|view|list`、`repo view`）、
   不帶 GLAB_SHOW_TOKEN（`-t`、含 t 的短選項群、`--show-token[=…]`）的 `auth status`、恰為 `ci trace <job> --pipeline-id=<編號>`
   （<job> fullmatch GLAB_TRACE_JOB＝`_mr` 結尾且不含 deploy／rollback／release／publish；段須在本 shell 跑；數字 job id、URL、
   省略 job 一律擋。只憑命名約定分辨，`_mr` job 必須自己覆寫全域 before_script：那裡有 `set -x` 與部署金鑰）的唯讀日誌，與 `mr create`：每個字都要是
   GLAB_MR_CREATE_SWITCHES 或 GLAB_MR_CREATE_VALUED（值寫在 `=` 後或下一個字，下一個字一律當值），且開關裡有
   `--push=false`（glab 預設會先 push 目前分支）；`mr update <目標> <旗標…>`：<目標> 恰一個、緊接 update、fullmatch
   GLAB_MR_UPDATE_TARGET（MR 編號或分支名，不以 `-` 開頭；省略時 glab 取目前分支，主 checkout 會作用到錯的 MR），
   旗標至少一個、只能是 `--draft`、`--ready`、`--reviewer=Ray`／`--reviewer Ray`，不重複、`--draft` 與 `--ready` 不並存。
   mr create、mr update 與 ci trace 的段賦值（含 `+=`）與 export 只能是 GLAB_MR_ASSIGNS。
   `mr merge <目標> --auto-merge=false --yes|-y`（段非巢狀且 runs_here，<目標> 同 mr update 規則、緊接 merge，
   之後恰為這兩個旗標、順序不拘；不帶 --auto-merge=false 時 pipeline 未完成只會排程自動合併）→ GLAB_MERGE_HEADLINE、
   可核准（多段、export 由 approval 文法、段賦值與轉交由 conclude 降為不可核准）。
   其餘（其他形狀的 mr merge、mr accept／approve、其他 mr update、任何 api、release、
   ci run／trigger／retry、job play、子命令前帶選項、mr create 的 --auto-merge／--push／--recover／--remove-source-branch
   等）與切不開的字面含 glab（OPAQUE_GLAB）→ GLAB_DENIAL、不可核准。
   只是字面提到（commit 訊息、grep 引數、echo）不算。
3d. release-flow（段頭、或直譯器的第一個運算元，basename 以 fnmatch 命中 release-flow）：放行只認精確形狀——段非巢狀且
   runs_here、release-flow 之後的全部字 fullmatch RELEASE_FLOW_LITERAL_ARG，且第一個 `--` 前有字等於 `-h`／`--help`／
   `--dry-run`，或 `args[0]` 非選項且下一個字（至多跳過一個 `--`）是 `status`；其餘 → RELEASE_FLOW_HEADLINE、可核准。
   直譯器的任一字、redirect 目標、inline 程式、餵入的 heredoc 含 release-flow（script 字本身不是時），與切不開的字面在
   引號外或命令替換內含 release-flow → 同標題（切不開者不可核准）。
4. push：git（含轉交）子命令是 push、`git subtree push`、`gh repo create --push`、段首是 `$…`／反引號且接 push（切不開時
   字面同時含 git 與 push）、send-pack、http-push、remote-*（含直接執行 `git-remote-*`）、for-each-repo、git alias、help.autocorrect →
   跑 push 閘門。repo 內任何 git alias 一律當 push（不解析值、不可核准），要用 alias 請改寫成原指令。除 push 與
   `gh repo create --push` 外一律判不出目的端，下一步請改用 `git -C <主checkout> push <remote> <hash>:<分支>` 或 Mike `!`。
   子命令（casefold）不完全符合 `[a-z0-9][a-z0-9._-]*`（含 `$`、反引號、glob、zsh 括號分組等）→ 當 push。子命令（casefold）不在 GIT_BUILTINS（只收 Xcode git 2.50 與 CLT git 2.39 都列為
   builtin 者）時：命令列 `-c alias.<子命令>=…` → 當 push；否則以 `git -C <repo>` 跑 ALIAS_LOOKUP（不限 scope，吃 include.path
   與全域設定）讀一次：該名稱有 alias（不論 PATH 上有沒有同名外掛）→ 當 push；不是已安裝外掛（PATH 上有 `git-<子命令>`；
   整條指令改寫 PATH 或 git 段經轉交指令包裝時不認）且 help.autocorrect 設成 AUTOCORRECT_OFF 以外的值 → 當 push；
   repo 判不出、git 失敗或逾時 → 當 push。
   只有一個 push、整條以 `&&` 串接、至多開頭一個 cd、push 前沒有移動 HEAD 的 git 時才判得出目標（repo 取 GitCall），
   否則 deny、標無法判定。
   非正式路徑只認整條指令恰為 `[cd <tok> && ]git -C /<路徑> push <remote> <src>:<dst>`（/push 與 push-plan 印出的形狀，
   合 approval.simple_command 的文法；可夾 push option，見下），且 remote 是名稱、`remote.<remote>.url` 有設、`remote.<remote>.mirror` 沒設，
   dst 是單純分支名（不以 refs/、heads/、-、/ 開頭，不含 `..`、`//`，不是 HEAD）、不是同名 tag、casefold 後不 fnmatch
   prod_targets.json 的 branch_patterns，也不 fnmatch remotes 裡 key 的 path（`host/` 之後）與任一 push URL 的 path 整段相等
   的值（同 path 的 key 分支清單合併）——push URL 取自 `git remote get-url --push --all`（已套用 pushurl、insteadOf、
   pushInsteadOf），只比 path 不比 host（ssh Host 別名、IP、別的網域都會命中）。URL 只認白名單文法（NETWORK_URL、SCP_URL：
   每段 `[A-Za-z0-9_.-]+`、非 `.`／`..`、無空段）與本機絕對路徑／`file:///`（GIT_REPO_SUFFIXES 每個候選 realpath 後都當身分，
   任一候選是檔案＝gitfile → 正式）；整串含 URL_FORBIDDEN → 正式。身分一律 casefold、去結尾 `.git` 與 `/`（repo_identity）。
   branch_patterns 命中就判正式、不呼叫 git。remote.<remote>.url／pushurl 的值含控制字元、push.recurseSubmodules 或
   submodule.recurse 有設且值不是 no／false（不分大小寫）、push.pushOption 有設（任何值）→ 正式（與 remote.* 同一次
   `git config --get-regexp` 讀出）。
   prod_targets.json 只從本檔所在目錄讀，缺檔、讀不到或格式錯、任何 git 呼叫失敗、URL 不合文法 → 正式。非正式路徑跑測試站閘門與 gate-evidence：都過 → 不擋，任一缺或無法判定 → deny、不可核准（逾時或預算用完時下一步是稍後重跑）。
   測試站閘門（test_site_phase，正式路徑也跑，缺或無法判定就不可核准）：branch_policy.json（只從本檔所在目錄讀）有 key 的 path 等於任一 push URL 的 path、且 `test` 等於
   目的分支（不分大小寫）才檢查，`verify-run --check-record --repo <repo> --ref <src>` exit 0 或 3（repo 沒有 verify.json）→ 過，
   1 → 缺，其他或對照表讀不到、格式錯 → 無法判定。該 key 有 `regression`（e2e 回歸組目錄名）→ 加帶 `--regression <名>`，
   3 與 4（這個 tree 沒有該組的 e2e-run 通過或 waive 紀錄）→ 缺。其餘一律走正式路徑：證據齊且快照一致附快照的 hash 指令
   給 Mike 並可核准（指令不帶 push option）；快照後分支前進請大腦先回報差異；沒快照或無法判定請大腦先盤點；其餘請大腦先補證據。
   push option（without_push_options，push_target 與 nonprod_shape 共用）：只按位置剝 `-o <v>`（v 是緊接其後的那一個字）
   與 `--push-option=<v>` 這一個字，v 須 fullmatch MERGE_REQUEST_OPTION（`merge_request.create`、
   `merge_request.target=<單純分支名>`）；其他值、`--push-option <v>`、`-o<v>` 不剝，留下 `-` 開頭的字 → 判不出目標。
   剝完不影響 dst 的正式判定與 gate-evidence。push 的任一引數含 `merge_request.remove_source_branch` → 先於其他判定
   deny、不可核准，下一步請大腦不帶它重跑（刪遠端分支由負責人處理）。
   非正式路徑的 src：`rev-parse --symbolic-full-name <src>` 落在 refs/tags/、`cat-file -t <src>` 是 tag、
   `refs/tags/<src>` 存在、前者印空字串而 src 不是指向 commit 的 4～40 位小寫 hex，或任一失敗（逾時、src 不存在）
   → deny、不可核准、下一步交 Mike `!`、reason 附原因（git 依 src 推斷 dst 種類，`refs/tags/x:rel` 會在遠端建 tag）；
   正式路徑照舊。
   上線 tag 與刪遠端分支（owner_release_push，remote 是不以 `-` 開頭的名稱）：整條恰為 `[cd <tok> && ]git -C /<路徑> push <remote>
   refs/tags/<名>:refs/tags/<名>` 或 `… push <remote> --delete <名>`（只一個名、沒有其他選項）→ 先於證據判定 deny、可核准，
   下一步交 Mike `!` 原指令或問卷核准（12-10 起發版由負責人統一做）；核准後直接放行。`--delete <名>` 另以非正式路徑的
   目標判定（nonprod_target：prod_targets.json、push config、push URL、同名 tag）核對 remote＋名：是正式分支、名不是單純
   分支名或判不出 → deny、不可核准、交 Mike `!`。tag 形狀不呼叫 git、不讀 prod_targets.json。其他 tag／刪除形狀照上段判定。
   只是字面提到（commit 訊息、grep 引數、heredoc 內文）不算。
5. 寫入受保護路徑（file_guard.protected_kind：~/.claude 的 PROTECTED_NAMES）：
   重導向目標（含 `>&` 檔名）、
   WRITERS 表各指令的目的端（cp／install／mv／ln 另算「目的端是目錄時每個來源落下的位置」，來源結尾帶 `/` 時落在目的端
   本身；rmdir 與 `rm -r` 當整棵目錄）、`sed -i`／`gsed -i`／`perl -i`、git 的 `--output`、archive、clone 與 worktree add 目標、GIT_TRACE*
   與 GOBIN 指到的路徑、pip 的 `--target`。寫入的 `git config` 的目標：`-f`／GIT_CONFIG → 該檔；`--global` →
   GIT_CONFIG_FILES；GIT_COMMON_DIR → `<值>/config`；預設／`--local`／`--worktree` → repo 的 git common dir 下的 config
   （linked worktree 回到主 repo）；`--system` 或判不出 → deny（CONFIG_UNDETERMINED）。整棵目錄的寫入（遞迴複製、mv、
   解壓、patch、ln）目標是受保護根的上層也算。相對路徑對該段每個可能的工作目錄解析；大括號照 shell 展開後逐一判。
   判不出且可能碰到主 checkout，或字面命中受保護名稱（PROTECTED_COMPONENT、`.jsonl`）→ deny（UNDETERMINED_WRITE，下一步請大腦改用字面路徑重寫）：大括號展不開（超過 BRACE_LIMIT 個、字太長、認不得
   的範圍）、`~` 的特殊形式、工作目錄判不出的相對路徑。含變數或反引號的目標：路徑含受保護名稱，或變數前的固定前綴可能落在受保護根下
   才算。glob 不展開，逐層 fnmatch 受保護根（`*` 不配 `.` 開頭）。python／perl／ruby／node 的 `-c`／`-e`
   與餵給它們的 heredoc、awk 程式：提到受保護路徑（或同時含 `.claude` 與受保護名稱）且有寫入字樣即算。切不開 →
   有寫入字樣且提到受保護路徑即算；沒提到時可能碰到主 checkout 才算判不出。讀檔與執行受保護路徑下的程式不算寫入。
6. migration（R16）：只擋真正執行 migration 的形狀。容器包一層（docker／podman `exec|run`、`compose exec|run`、
   `kubectl exec`（`--` 之後，或不帶 `--` 時 pod 之後），選項照 CONTAINER_VALUED 等表剝）以容器內的指令（有 `--entrypoint`
   時是 entrypoint 加其後的字）當段再判，容器內的程式字串另起 parse 再判；run 的映像名／服務名與 `--entrypoint` 的值照拆字判
   （exec 的容器名不看）；容器內指令頭不是 shell、SQL 客戶端、直譯器或含 `/` 的路徑時（含選項表未列的帶值選項讓位置錯開），
   整段每個字（含有空白的字）照拆字判。重導向
   寫進同條指令之後會執行的 script，且該段或餵入的 heredoc 帶 migration 字樣 → 算。
   豁免（migration_exempt）：唯讀、檢視（含容器 CLI 的 CONTAINER_VIEWS 等子命令）、輸出文字、編輯、檔案操作、cd、diff、
   不帶覆寫設定的 git、不帶 `-exec` 類旗標的 go 工具鏈、測試或檢查的執行（make／just 要每個 target 都是測試形狀；
   PRELOAD_OPTIONS 的值與要執行的檔案照判）、GATE_CLIS 的 record／check（waive 照第 2 類）。只有賦值的段，或賦值是執行類
   環境變數（EXEC_ENVIRONMENT）、帶 migration 套用語意時不豁免。
   不豁免的段：指令頭以外含空白的字是文字資料、不拆字（指令頭含 `$`／反引號時全看）；但它切開後第一個字是 PROSE_RUNNERS、
   含 `/`，或字裡有 `&&`、`||`、`;`、`|` 時，當成指令另起 parse 再判。巢狀展開（命令替換等）裡的段字面含 supabase 變更子命令
   也算；其餘字與賦值的名稱／值取 basename、
   以英數以外的字元拆字命中 MIGRATION_TOKENS 即算，測試檔形狀（TEST_FILE）不算，`test-`／`check-`／`lint-` 前綴去掉後
   只剩 migration 名詞且同段沒有套用動詞也不算。
   指令頭含變數時，該變數在整條指令裡的賦值也照拆字判。shell／eval／source／直譯器跑的腳本（第一個運算元；shell 帶
   `-c` 類旗標、直譯器帶 `-c`／`-e` 時不看）與 stdin 重導向來源：檔名照拆字判，目錄含 migrat 也算（測試檔形狀除外）。inline code（`python -c`
   等）、awk 程式與餵進直譯器的 heredoc：含 MIGRATION_TOOL_IN_CODE（alembic、flyway、goose、`db:migrate`、
   `call_command('migrate'`、`migrate(`、`.migrate.<名>(` 等）、supabase 變更字樣，或同時提到 migrat 且有執行程式字樣（CODE_RUNS_PROGRAMS）才算。
   SQL 客戶端（psql／mysql／mariadb）：沒有 inline SQL、inline SQL 有以 source、`\.`、`\i`、`\ir`、`\include` 開頭的句子、
   有 `<` 重導向、任一管線收件者不豁免（輸出會被執行）、該段在巢狀
   展開裡（輸出可能被命令替換接走），或它的管線下游有任一段不是 TEXT_CONSUMERS（head、tail、grep、sort、uniq、wc、cut、
   column、jq、less、cat；不得帶賦值、轉交、寫檔重導向，cat 不得有任何重導向，sort 不得帶 `-o`）→ 整條指令
   各段的字、工作目錄、切不開的內層、會判定的 heredoc 內文含 migrat 即算；否則只看非唯讀的 `-e`／`-c` 值：含 migrat，或
   含 `$`／反引號且整條字面含 migrat 才算。唯讀＝以 `;` 切開的每句都以 SELECT／SHOW／DESCRIBE／DESC／EXPLAIN／WITH 開頭、
   EXPLAIN 類不接 `(` 也不帶 ANALYZE／ANALYSE、WITH 不帶寫入動詞（CTE_MODIFIES），且整個值不含反斜線、整字 source／INTO、
   `$`、反引號（mysql、mariadb 另加換行與整字 delimiter）；選項不在白名單（SQL_CLIENT_OPTIONS、SQL_LONG_*）→ 視同沒有
   inline SQL。supabase 以管線為單位看 `db push|reset|pull`、`migration up|down|repair|squash`（`db pull --declarative`
   除外），整條管線都豁免且不帶命令替換才不看。餵進豁免指令且輸出不被執行的 heredoc 不看，其他 heredoc 照字樣判；切不開與
   超過深度的內層看整段字面。豁免判錯的代價是誤擋（Mike `!`），不是放行。
heredoc：分隔字加引號、或內文沒有 `$(`／反引號，且內文只流進 git（`git commit -F - <<EOF`、`git commit -m "$(cat <<'EOF'`）
時內文不進判定；其他 heredoc 內文照算。收件者取剝殼後的指令頭；`cat <<E` 的結果被 shell、eval、source、`.` 執行時
內文當巢狀指令。`$(` 內另起引號上下文。

時間預算：子行程共用一條 deadline（模組載入時起算 GATE_BUDGET 秒），每個子行程 timeout＝min(3, 剩餘)（非正式路徑的 gate-evidence 例外，取剩餘減 1 秒），剩餘不足
MIN_SLICE 秒就無法判定。進 reason 的子行程輸出一律跳脫控制字元，例外訊息截到 ERROR_LIMIT 字。

合併閘門（任何 repo，含 ~/.claude 主 checkout，後者另受 3a 約束）：只認 `[cd <path> &&] git [-C <path>] merge [--ff-only|--no-ff|--no-edit|-m <msg>]...
<branch>`（不帶 `-c` 等覆寫）。形狀對但 repo 無法判定或不是目錄、operand 不是恰好一個或是 `-` → ask。<branch> 去掉
refs/heads/、heads/ 前綴後須是本地分支，否則放行。`verify-run --check-record --repo <repo> --ref refs/heads/<branch> --into HEAD`：
exit 3（無設定）放行；目前分支不在它印的 PROTECTED 清單放行；1（缺驗收紀錄）、4（改到畫面而缺 e2e 紀錄）deny；其他非 0 → ask；0 但 operand 解析到的 commit 不是
refs/heads/<branch> → ask；0 且會產生 merge commit（帶 --no-ff，或沒帶 --ff-only 且 HEAD 不是
<branch> 的祖先）→ 目前分支是 origin 的測試站（is_test_site）就放行，合併結果由推送時的測試站閘門把關；不是或判不出 → ask；其餘放行。
已知漏抓：非單純形式的 merge、--squash、remote-tracking ref 或 hash 當 <branch>、超長指令、git pull、rebase、reset、
branch -f、checkout -B、cherry-pick、update-ref、`git fetch . x:dev`。

push 閘門判定順序（正式路徑）：測試站閘門、gate-evidence、push-plan，任一階段判缺就是「證據缺」。
1. gate-evidence check（每個 src ref）：exit 1 且有輸出 → 證據缺；例外記為無法判定（附原因行），仍跑 push-plan。
2. push-plan（每個 refspec；沒指定 remote → 無法判定）：目的端 HEAD 解析成目前分支、去掉 refs/heads/；其他 refs/ 或
   tag → 無法判定；沒有 refs/remotes/<remote>/<分支> → 無法判定；src 等於 remote 追蹤分支 → 跳過；stage: mvp → 跳過；
   目的端沒有本地分支或改名推送 → 沒快照就證據缺、有快照則無法判定並列出會推的 commit；其餘跑 `push-plan check
   --no-fetch --remote --src`：0 → 待推清單併入 reason；1 → 證據缺（快照後分支前進）；2 且「找不到快照」→ 證據缺；
   其他 → 無法判定。
3. 兩階段都沒判缺 → 有無法判定就「無法判定」，否則「證據齊」。

已知漏抓：git alias 以外的包一層（script、alias、函式）、xargs 餵入的目標、直譯器或 script 檔案內的寫入與 push、
symlink 以外的間接（hard link、bind mount）、同一條指令先建 symlink 再經它寫入或操作 git、
heredoc 解析變體（註解內的 `<<`、半引號分隔字）、`supabase db $CMD` 與 `s$(echo upa)base db push`、
`echo push | xargs supabase db`、docker／kubectl exec 轉交（migration 以外的判定看不進容器）、含空白且不像指令的字當資料
不拆字、不經 subprocess 的 inline migration（`db.upgrade()`）、`python3 -m py_compile` 寫 `__pycache__`、
shell 啟動檔或 snapshot 裡 export 的 CDPATH（指令字面看不到）、zsh `setopt autocd` 後以目錄名換目錄、inline 程式在工作
目錄判不出時只看字面、大小寫內建命令（`git STATUS`）在不裝 dashed 內建的 git 上可能走到 alias、同一條指令先寫 git 設定
（alias、include、remote）或改變 includeIf 條件再執行、`git --bare <子命令>` 讀 cwd 的 config 而 hook 讀 `<cwd>/.git/config`、
zsh glob 拼出的子命令在引號拼接、續行、巢狀 shell（zsh -c、eval、反引號、"$(…)"、<(…)、heredoc）或數字範圍（`p<->`）裡未被辨識；非正式 push
只比對本地同名 tag（遠端同名 tag 不看）；mr create 帶值旗標以空格分開時，值以 - 開頭一律擋（不依賴 glab 是否吞字），
值本身是 glab 未列入的帶值旗標則判定與實際不符；
glab 經變數、命令替換當指令頭（`$(which glab) mr merge`）；
外部 repo 的 core.worktree 指向 ~/.claude、checkout-index --prefix／merge-file／bundle create／apply --directory 寫任意路徑、
gh repo sync／gh api 改遠端 ref；hook 判定後、執行前的 TOCTOU（背景改
.git/config 改變 push 目標、背景 fetch 改寫主 checkout merge 的 ref）。
刻意構造的 shell 繞法不在防護範圍：守衛防手滑、提高門檻，不防對抗性 agent。代表例：HOME 改寫後的 `~`／cd、
source／eval／`. /dev/stdin` 動態 cd、`$'…'` 寫入目標、動態組名的 CDPATH、換名或 symlink 的 git 執行檔、
sandbox-exec／taskpolicy 包裝、`$'rm'` 硬擋、同一條指令內先寫 gitfile 或 worktree 管理檔再操作 git、bisect reset／
rebase --continue 經改寫的狀態檔；另有已知誤擋：GIT_SSH_COMMAND 帶 ssh 選項、core.hooksPath。
未涵蓋的 migration 工具：`prisma db push`、`typeorm migration:run`、`diesel migration run`、`dbmate up`。"""
import ast
import enum
import fnmatch
import functools
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import warnings
from typing import Callable, NamedTuple, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from file_guard import (CLAUDE_HOME, PROTECTED_DENIAL, PROTECTED_NAMES, RESCUE, RESCUE_COMMAND, TRANSCRIPT_DENIAL,
                            TRANSCRIPT_NEXT_STEP, TRANSCRIPT_SUFFIX, TRANSCRIPTS_ROOT, ProtectedRoot, deny_reason,
                            existing_ancestors, mike_runs, protected_kind, protected_roots, respond, same_location,
                            textually_under, under_root, writes_transcript)
    from approval import SIMPLE_COMMAND, Denial, one_line, printable, settle, simple_command
    from push_command import push_command
except Exception as import_error:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"bash_guard 無法載入 file_guard（{type(import_error).__name__}）\n"
                                    "請 Mike 在輸入框執行：! git -C ~/.claude log -3\n"
                                    "hook 壞了：repo 端檢視後以 `! git -C ~/.claude revert <hash>` 回退，再由大腦跑 "
                                    "`/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B "
                                    "~/.claude/bin/install-guards stage --commit <hash>` 重新安裝；系統層守衛壞了：大腦跑 "
                                    "`/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B "
                                    "~/.claude/bin/install-guards rollback`，請 Mike 在終端機（Terminal.app）"
                                    "貼上它印出的指令；hook 全擋時 Mike 在終端機貼總開關 `/usr/bin/sudo /bin/rm "
                                    "\"/Library/Application Support/ClaudeCode/managed-settings.d/50-mike-guards.json\"; "
                                    "/usr/bin/sudo -k`，刪除後仍被擋就重開 session；總開關移除後完全沒有守衛，"
                                    "修好後立刻重新部署"}}))
    sys.exit(0)

SP = r"(?:\s|\\\n)+"
VAL = r"""(?:[^\s"']|"[^"\n]*"|'[^'\n]*')+"""
VAL_OPTS = r"(?:-C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source)"
WORD_END = r"""(?=[\s;&|)<>'"\\`$]|$)"""
GIT_GLOBAL = rf"(?:{SP}{VAL_OPTS}{SP}{VAL}|{SP}(?!{VAL_OPTS}(?:\s|\\\n|$))--?[A-Za-z][\w-]*(?:={VAL})?){{0,8}}"
GIT_WORD = r"\b(?i:git)"
PUSH_RE = GIT_WORD + GIT_GLOBAL + SP + "push" + WORD_END
FORCE_RE = PUSH_RE + r"(?:[^;&|\n]|\\\n)*(?:\s--force(?:-with-lease)?\b|\s-[A-Za-z0-9]*f[A-Za-z0-9]*" + WORD_END + r"|\s\+\S)"
MAX_CMD = 8192
MAX_FED_CMD = 65536
NESTING_DEPTH = 3
MAX_SUBSTITUTION_NESTING = 64
TIME_LIMIT = 7
PUSH_HEADLINE = "Push 閘門：正式分支或判不出目的端的 push 由 Mike 執行或問卷核准（{}）"
NONPROD_PUSH_HEADLINE = "Push 閘門：非正式分支的 push 證據未齊（{}）"
PROD_TARGETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prod_targets.json")
BRANCH_POLICY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "branch_policy.json")
TAG_PREFIX = "refs/tags/"
HEX_OBJECT = re.compile(r"[0-9a-f]{4,40}")
DELETE_FLAG = "--delete"
OWNER_RELEASES = "12-10 起發版由負責人統一做，tag／刪遠端分支不由大腦執行"
OWNER_RELEASE_HEADLINE = "上線 tag／刪遠端分支：12-10 起發版由負責人統一做，問卷核准或 Mike `!`"
PROD_DELETE_HEADLINE = "刪遠端正式分支（或判不出是不是正式分支）：一律由 Mike 執行"
TAG_SOURCE_DENIAL = "非正式分支 push 的來源是 tag 或判不出是不是 tag：" + OWNER_RELEASES
PUSH_OPTION_FLAG = "--push-option="
MERGE_REQUEST_OPTION = re.compile(r"merge_request\.(?:create|target=(?P<target>.*))")
REMOVE_SOURCE_BRANCH = "merge_request.remove_source_branch"
REMOVE_SOURCE_BRANCH_DENIAL = f"push option {REMOVE_SOURCE_BRANCH} 不放行：12-10 起刪遠端分支由負責人處理"
REMOVE_SOURCE_BRANCH_NEXT_STEP = f"請大腦改成不帶 {REMOVE_SOURCE_BRANCH} 重跑；Mike 不必執行"
NONPROD_REMOTE = re.compile(r"[A-Za-z0-9._-]+")
NONPROD_BRANCH = re.compile(r"[A-Za-z0-9._/-]+")
URL_FORBIDDEN = re.compile(r"::|[%?#\\\s\x00-\x1f\x7f]")
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
PUSH_CONFIG = r"^(remote\.|push\.recursesubmodules$|submodule\.recurse$|push\.pushoption$)"
PUSH_OPTION_CONFIG = "push.pushoption"
SUBMODULE_RECURSION = frozenset({"push.recursesubmodules", "submodule.recurse"})
RECURSION_OFF = frozenset({"no", "false"})
URL_PATH = r"(?P<path>[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)/?"
NETWORK_URL = re.compile(r"(?i:https?|ssh|git)://(?:[A-Za-z0-9._-]+@)?[A-Za-z0-9.-]+(?::\d+)?/" + URL_PATH)
SCP_URL = re.compile(r"(?:[A-Za-z0-9._-]+@)?[A-Za-z0-9.-]+:" + URL_PATH)
LOCAL_URL = re.compile(r"(?:file://)?(?P<path>/.*)", re.DOTALL)
GIT_REPO_SUFFIXES = ("/.git", "", ".git/.git", ".git")
NON_SIMPLE_PUSH = "非單純形式的 push，閘門未驗證據"
GLAB_DENIAL = "glab 白名單外的子命令（核准 MR、寫入 API、觸發 CI、發版、非精確形狀的 mr merge 等）或切不開的 glab，一律不由大腦執行"
GLAB_NEXT_STEP = "合 MR 改用 `cd <repo> && glab mr merge <MR> --auto-merge=false --yes` 走問卷核准；讀 MR 驗收日誌只認 `glab ci trace <_mr 結尾的 job 名> --pipeline-id=<編號>`；其餘由負責人在 GitLab 操作"
GLAB_READS = frozenset({("mr", "view"), ("mr", "list"), ("mr", "diff"), ("ci", "status"), ("ci", "view"), ("ci", "list"),
                        ("repo", "view")})
GLAB_AUTH_STATUS = ("auth", "status")
GLAB_CI_TRACE = ("ci", "trace")
GLAB_TRACE_JOB = re.compile(r"(?![a-z0-9_]*(?:deploy|rollback|release|publish))[a-z][a-z0-9_]*_mr")
GLAB_TRACE_PIPELINE = re.compile(r"--pipeline-id=[1-9][0-9]*")
GLAB_SHOW_TOKEN = re.compile(r"--show-token(?:=.*)?|-[A-Za-z]*t.*", re.DOTALL)
GLAB_MR_CREATE = ("mr", "create")
GLAB_NO_PUSH = "--push=false"
GLAB_MR_CREATE_VALUED = frozenset({"--title", "-t", "--description", "-d", "--source-branch", "-s", "--target-branch", "-b",
                                   "--label", "-l", "--assignee", "-a", "--reviewer", "--related-issue", "--milestone", "-m"})
GLAB_MR_CREATE_SWITCHES = frozenset({GLAB_NO_PUSH, "--fill", "--fill-commit-body", "--yes", "-y", "--draft",
                                     "--squash-before-merge"})
GLAB_MR_UPDATE = ("mr", "update")
GLAB_MR_UPDATE_TARGET = re.compile(r"(?!-)[A-Za-z0-9._/-]+")
GLAB_REVIEWER = "--reviewer"
GLAB_DRAFT_TOGGLES = frozenset({"--draft", "--ready"})
GLAB_MR_UPDATE_FLAGS = GLAB_DRAFT_TOGGLES | {f"{GLAB_REVIEWER}=Ray"}
GLAB_MR_ASSIGNS = frozenset({"GITLAB_HOST"})
GLAB_MR_MERGE = ("mr", "merge")
GLAB_NO_AUTO_MERGE = "--auto-merge=false"
GLAB_YES = frozenset({"--yes", "-y"})
GLAB_MERGE_HEADLINE = "合併 MR（glab mr merge）會把 MR 合進目標分支，大腦執行前須 Mike 問卷核准或 Mike `!`"
OPAQUE_GLAB = re.compile(r"(?<![\w-])glab(?!\w)", re.IGNORECASE)
INDIRECT_PUSH = "send-pack、http-push、remote-*、subtree push、git alias 或 help.autocorrect 可能執行的 push，閘門判不出目的端"
REWRITE_AS_PUSH = "請改用 `git -C <主checkout> push <remote> <hash>:<分支>` 形狀，或 Mike `!`"
SNAPSHOT_FIRST = "請大腦先執行：{}（盤點並回報 Mike 後再判定；Mike 不必執行）"
REPORT_DIFF_FIRST = "請大腦先把差異回報 Mike，經同意後才重跑 push-plan snapshot；Mike 不必執行"
EVIDENCE_FIRST = ("請大腦先補證據（依下列閘門說明跑 gate-evidence record，或親跑 ~/.claude/bin/gate-evidence check 確認）"
                  "後再判定；Mike 不必執行")
RECORD_FIRST = "請大腦先在要推的版本上跑完整驗收（依下列閘門說明），通過後原樣重跑；Mike 不必執行"
GATE_TIMEOUT_RETRY = ("閘門子行程逾時（多半是機器忙），請大腦稍後以單獨一條指令原樣重跑（不要加 sleep 等前綴）；連續逾時就親跑 `~/.claude/bin/gate-evidence check` "
                      "量耗時並回報 Mike；Mike 不必執行")
MIKE_REVIEW = "hook 未逐段判定此指令，不附可複製指令：請 Mike 檢視原指令後自行以 `!` 執行"
PARTIAL_NOTE = "（上列只是違規的那一段；其餘段未判定）"
WAIVE_DENIAL = "gate-evidence waive 是略過閘門，一律由 Mike 執行"
RELEASE_FLOW_HEADLINE = "公司發版工具 release-flow：會合併 MR、推 release 分支、打 tag 並推送，大腦執行前須 Mike 問卷核准或 Mike `!`"
RELEASE_FLOW = "release-flow"
RELEASE_FLOW_READONLY_FLAGS = frozenset({"-h", "--help", "--dry-run"})
RELEASE_FLOW_LITERAL_ARG = re.compile(r"[A-Za-z0-9_@%+=:,./~-]+")
OPAQUE_RELEASE_FLOW = re.compile(r"(?<![\w.-])release-flow(?![\w.-])", re.IGNORECASE)
MIGRATION_DENIAL = "全域規則：DB migration 一律由 Mike 執行"
REWRITE_LITERALLY = "請大腦改用絕對路徑（git 用絕對路徑的 -C）或 cd <字面路徑> && 重寫後再跑；Mike 不必執行"
TOO_LONG_HEADLINE = "超長指令（超過 {} 字元）命中 deny 類別關鍵字「{}」，hook 無法判定"
CRASH_HEADLINE = "bash_guard 無法判定（{}）"
TIMEOUT_HEADLINE = "bash_guard 逾時（超過 {} 秒）"
BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
GATE = os.path.join(BIN, "gate-evidence")
PUSH_PLAN = os.path.join(BIN, "push-plan")
VERIFY_RUN = os.path.join(BIN, "verify-run")
GATE_BUDGET = 6  # 秒，一次 hook 呼叫的所有子行程共用；settings.json 與 managed drop-in（bin/install-guards）的 hook timeout 都是 10 秒
CLI_TIMEOUT = 3
MIN_SLICE = 0.5
UNCAPPED_RESERVE = 1
MODULE_START = time.monotonic()
MERGE_FLAGS = {"--ff-only", "--no-ff", "--no-edit"}
MERGE_REF_RE = re.compile(r"[A-Za-z0-9._/+@-]+")
MERGE_UNDECIDED = "合併閘門無法判定，請人工確認"
MAIN_CHECKOUT_ALLOWED = frozenset({"commit", "add", "update-index", "hash-object", "worktree", "branch", "fetch", "log",
                                   "status", "diff", "show", "blame", "ls-files", "rev-parse", "ls-remote", "merge-base",
                                   "cat-file", "for-each-ref", "config", "rev-list", "ls-tree", "grep", "reflog",
                                   "show-ref", "describe", "shortlog", "check-ignore"})
READS_REPO_ONLY = frozenset({"merge-tree", "cherry", "name-rev", "count-objects"})
TAG_LIST_MODE = re.compile(r"-l|--list|-n\d*|--(?:contains|no-contains|merged|no-merged|points-at)(?:=.*)?", re.DOTALL)
TAG_LIST_OPTION = re.compile(TAG_LIST_MODE.pattern + r"|-i|--(?:sort|format|column|no-column|ignore-case)(?:=.*)?", re.DOTALL)
ARCHIVE_OUTPUT = re.compile(r"-[A-Za-z0-9]*o")
MAIN_CHECKOUT_HEADLINE = "主 checkout（{}）的 git {}：{}，{}"
MIKE_ONLY = "一律由 Mike 執行"
APPROVAL_OR_MIKE = "問卷核准或 Mike `!`"
HARD_RESET = "--hard"
FF_ONLY = "--ff-only"
NO_FF = "--no-ff"
NO_EDIT = "--no-edit"
NO_FF_OPTIONS = frozenset({NO_FF, NO_EDIT})
MERGE_MESSAGE = "-m"
RESTORE_FLAGS = frozenset({"--staged", "-S", "--worktree", "-W"})
RESTORE_SOURCE = "--source="
PATHS_SEPARATOR = "--"
PATHSPEC_MAGIC = re.compile(r"^:|[*?\[]")
REVISION_RANGE = re.compile(r"\.\.|^\^|\^[!@-]")
OVERWRITES_PROTECTED = "會覆蓋 {}"
OVERWRITE_UNDECIDED = "判不出是否覆蓋受保護檔（{}）"
HIDDEN_CHANGES = "{} 設了 assume-unchanged，看不出有沒有未提交改動"
WHOLE_TREE = ":/"
UNRESOLVED_REPO_HEADLINE = "repo 判不出（可能是主 checkout）的 git {}：{}"
MAIN_MERGE_HEADLINE = "主 checkout（{}）的 merge {}：{}"
NO_FF_APPROVABLE = "會產生沒有 verify-run 驗證的 merge commit，問卷核准或 Mike `!`"
NO_FF_GATE = "合併閘門沒過（{}）"
MAIN_MERGE_TOUCHES = f"會改到 {'／'.join(PROTECTED_NAMES)}，由 Mike 執行或問卷核准"
MAIN_MERGE_NOT_BRANCH = "{} 不是分支（{}；{}）"
RESOLVED_AS = "解析為「{}」"
FULL_OBJECT_ID = "完整 hex 會被 merge 當成 object id"
MAIN_MERGE_DIVERGES = "{} 與 {} 解析出不同的 commit"
OBJECT_ID = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
VERIFY_FIRST = "請大腦先在 feature worktree 跑 `verify-run --repo <wt> --record` 補紀錄後重跑；Mike 不必執行"
BRANCH_MOVES = ("--force", "--move", "--copy", "--set-upstream-to", "--unset-upstream", "--edit-description")
BRANCH_MOVE_SHORT = re.compile(r"-[A-Za-z]*[fmMcCu][A-Za-z]*")
EXEC_ENVIRONMENT = re.compile(r"GIT_CONFIG\w*|GIT_EDITOR|GIT_SEQUENCE_EDITOR|GIT_EXTERNAL_DIFF|GIT_SSH\w*|GIT_EXEC_PATH|"
                              r"NODE_OPTIONS|BASH_ENV|ENV|PYTEST_ADDOPTS|PYTHONSTARTUP|RUBYOPT|PERL5OPT|LD_PRELOAD|"
                              r"DYLD_INSERT_LIBRARIES|"
                              r"GIT_PAGER|GIT_ASKPASS|PAGER|EDITOR|VISUAL")
GIT_TRACE = re.compile(r"GIT_TRACE\w*")
HEAD_MOVING = frozenset({"commit", "switch", "checkout", "merge", "rebase", "pull", "reset", "am", "cherry-pick",
                         "revert", "stash", "update-ref"})
RESERVED_HEADS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{"})
CD_HEADS = frozenset({"cd", "pushd", "popd", "chdir"})
CD_OPTION = re.compile(r"-[LPeq@s]+")
DIRECTORY_STACK = re.compile(r"[+-]\d+")
CONFIG_WRITES = frozenset({"--add", "--replace-all", "--edit", "-e", "--rename-section", "--remove-section"})
CONFIG_WRITE_ACTIONS = frozenset({"set", "unset", "rename-section", "remove-section", "edit"})
CONFIG_READ_ACTIONS = frozenset({"get", "list"})
CONFIG_LISTS = frozenset({"-l", "--list"})
CONFIG_VALUE_OPTIONS = frozenset({"-f", "--file", "--blob", "--type", "--default", "--comment", "--value", "--url"})
GIT_CONFIG_FILES = (os.path.expanduser("~/.gitconfig"), os.path.expanduser("~/.config/git/config"))
CONFIG_UNDETERMINED = "git config 寫入目標判不出（--system、repo 判不出或找不到 git 目錄）"
CONFIG_INJECTION = ("git 臨時設定可執行任意指令（`-c` 只放行安全白名單鍵；`--config-env`、GIT_CONFIG_GLOBAL／SYSTEM／COUNT／"
                    "KEY_*／VALUE_*／PARAMETERS 一律擋），一律由 Mike 執行")
SAFE_CONFIG_KEY = re.compile(r"(?:color|advice|log|status)\..+|core\.(?:quotepath|abbrev|safecrlf|autocrlf|filemode)|"
                             r"user\.(?:name|email)|format\.pretty|diff\.(?:noprefix|renames)|merge\.(?:conflictstyle|ff)|"
                             r"init\.defaultbranch|pull\.(?:rebase|ff)|push\.default|gc\.auto|maintenance\.auto|"
                             r"protocol\.version|(?:commit|tag)\.gpgsign|rebase\.(?:autosquash|autostash)|fetch\.prune",
                             re.IGNORECASE)
CONFIG_UNSAFE_KEY = "git config 寫入的鍵不在安全白名單（能執行指令或改 git 行為），一律由 Mike 執行"
CONFIG_LONG_OPTIONS = ("--global", "--system", "--local", "--worktree", "--file", "--blob", "--get", "--get-all",
                       "--get-regexp", "--get-urlmatch", "--replace-all", "--add", "--unset", "--unset-all",
                       "--rename-section", "--remove-section", "--list", "--edit", "--get-color", "--get-colorbool",
                       "--type", "--no-type", "--bool", "--int", "--bool-or-int", "--bool-or-str", "--path",
                       "--expiry-date", "--null", "--name-only", "--includes", "--no-includes", "--show-origin",
                       "--show-scope", "--default", "--fixed-value", "--value", "--comment", "--all", "--regexp",
                       "--url")
CONFIG_INJECTION_ENV = re.compile(r"GIT_CONFIG_(?:GLOBAL|SYSTEM|COUNT|PARAMETERS|KEY_\w+|VALUE_\w+)|HOME|XDG_CONFIG_HOME")
EXPORTERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
GIT_EXEC_DENIAL = "git 會執行此字串（exec 類選項或 GIT_SSH／PAGER／EDITOR 等環境變數），一律由 Mike 執行"
GIT_EXEC_ENV = re.compile(r"GIT_EXTERNAL_DIFF|GIT_SSH|GIT_SSH_COMMAND|GIT_PAGER|GIT_EDITOR|GIT_ASKPASS|SSH_ASKPASS|"
                          r"GIT_PROXY_COMMAND|GIT_SEQUENCE_EDITOR")
SHELL_EXEC_ENV = re.compile(r"PAGER|EDITOR|VISUAL")
SAFE_EXEC_VALUES = frozenset({"", "true", ":", "cat"})
EXEC_STRING_OPTIONS = ("--upload-pack", "--receive-pack", "--exec", "--extcmd", "--open-files-in-pager", "--to-cmd",
                       "--cc-cmd", "--header-cmd")
EXEC_STRING_SHORT = {"clone": "u", "ls-remote": "u", "rebase": "x", "difftool": "x", "grep": "O"}
EXEC_FILTER = re.compile(r"--(?:env|tree|index|parent|msg|commit|tag-name)-filter|--setup")
GIT_DASH = re.compile(r"git-([a-z][a-z0-9-]*)")
GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")
UNDETERMINED_WRITE = "寫入目標判不出（大括號展不開、工作目錄判不出或 ~ 的特殊形式）"
GLOB_PAREN_BEFORE = re.compile(r"[\w/.~*?\]@!+-]")
DYNAMIC_EXPORT = re.compile(r"\b(?:export|declare|typeset|readonly|local)\b[^;&|\n]*?\s[^\s=]*\$[^\s=]*=")
CD_WORD = re.compile(r"\b(?:cd|pushd|popd|chdir)\b")
MAIN_CHECKOUT_TEXT = re.compile(r"\.claude(?![\w-])|\$\{?HOME\b|(?:^|[\s=:'\"(])~|ClaudeCode", re.IGNORECASE)
VARIABLE_REFERENCE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
LITERAL_PATH = re.compile(r"[^$`{}*?\[\]()~]+")
VALUE_LIMIT = 64
REACHABLE_DIRECTORY_LIMIT = 256
EXPANSION_DEPTH = 3
LOOP_OPENERS = frozenset({"for", "select"})
CONDITIONAL_BLOCK = re.compile(r"\b(?:if|while|until|case|select|function|repeat|foreach)\b|[{(]")
VARIABLE_BINDERS = "select|read|getopts|mapfile|readarray|local|declare|typeset|export|readonly|unset"
CWD_CANDIDATE_LIMIT = 16
RM_RF_BLOCK = "硬擋：rm -rf 被全域規則禁止。請改用精確路徑逐一刪除，或請 Mike 手動執行。"
FORCE_PUSH_BLOCK = "硬擋：force push 被全域規則禁止。"
ADD_ALL_BLOCK = "硬擋：git add . / -A 被禁止，請逐一指定要加入的檔案。"
BRANCH_D_BLOCK = "硬擋：git branch -D 被禁止——分支未完全合併就先查明差在哪些 commit，清理只用 -d（/feature-flow）。"
WORKTREE_FORCE_BLOCK = "硬擋：git worktree remove --force 被禁止——先查明未 commit 改動是什麼再處置（/feature-flow）。"
CLEAN_BLOCK = "硬擋：git clean -f/-d/-x 會洗掉未 commit 與 untracked 改動。先 git status 查明，逐一處置。"
STASH_BLOCK = ("硬擋：git stash 變更操作被禁止（堆疊跨 worktree 共用，pop 會彈出別人的 WIP）。暫存改動用 cp 備份；取舊版用 "
               "git show <ref>:<path>；baseline 比對用 git diff <ref>。")
OPAQUE_GIT = re.compile(r"(?<![\w-])git(?!\w)", re.IGNORECASE)
OPAQUE_GIT_READONLY = frozenset({"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe"})
OPAQUE_GIT_VALUED_GLOBALS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix",
                                       "--config-env", "--list-cmds", "--exec-path"})
OPAQUE_GIT_DENIAL = "切不開的指令含 git（判不出目標 repo 與選項），一律由 Mike 執行"
CDPATH_EXEMPT = re.compile(r"[/~]|\$(?:HOME|\{HOME\})(?:/|$)|\.\.?(?:/|$)")
BRACE_LIMIT = 64
BRACE_WORD_LIMIT = 512
BRACE_SEQUENCE = re.compile(r"(-?\d+|.)\.\.(-?\d+|.)(?:\.\.(-?\d+))?", re.DOTALL)
TILDE_FORM = re.compile(r"~(?!/|$)")
ABSOLUTE_LEAD = re.compile(r"[/~$`]")
BRACE_DEPTH = {"{": 1, "}": -1}
GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"})
PUSH_SUBCOMMAND = re.compile(r"\$?push(?:\$.*)?", re.DOTALL)
PUSH_LIKE = frozenset({"push", "send-pack", "http-push", "for-each-repo"})
GIT_BUILTINS = frozenset("""
    add am annotate apply archive blame branch bugreport bundle cat-file check-attr check-ignore
    check-mailmap check-ref-format checkout checkout--worker checkout-index cherry cherry-pick clean clone column commit
    commit-graph commit-tree config count-objects credential credential-cache credential-cache--daemon credential-store
    describe diagnose diff diff-files diff-index diff-tree difftool fast-export fast-import fetch fetch-pack
    fmt-merge-msg for-each-ref for-each-repo format-patch fsck fsck-objects fsmonitor--daemon gc get-tar-commit-id grep
    hash-object help hook index-pack init init-db interpret-trailers log ls-files ls-remote ls-tree mailinfo mailsplit
    maintenance merge merge-base merge-file merge-index merge-ours merge-recursive merge-recursive-ours
    merge-recursive-theirs merge-subtree merge-tree mktag mktree multi-pack-index mv name-rev notes pack-objects
    pack-redundant pack-refs patch-id pickaxe prune prune-packed pull push range-diff read-tree rebase receive-pack
    reflog remote remote-ext remote-fd repack replace rerere reset restore rev-list rev-parse revert rm
    send-pack shortlog show show-branch show-index show-ref sparse-checkout stage stash status stripspace
    submodule--helper switch symbolic-ref tag unpack-file unpack-objects update-index update-ref update-server-info
    upload-archive upload-archive--writer upload-pack var verify-commit verify-pack verify-tag version whatchanged
    worktree write-tree
""".split())
ALIAS_LOOKUP = ("config", "-z", "--get-regexp", r"^(alias\..*|help\.autocorrect)$")
AUTOCORRECT_OFF = frozenset({"0", "false", "off", "no", "show", "never", "prompt"})
PATH_WORD = re.compile(r"\bpath\b", re.IGNORECASE)
UNEXPANDED_WORD = re.compile(r"[$`*?\[]")
PLAIN_SUBCOMMAND = re.compile(r"[a-z0-9][a-z0-9._-]*")
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
SCRIPT_EVALUATORS = SHELLS | {"eval", "source", "."}
INLINE_CODE_FLAGS = {"python": re.compile(r"-[A-Za-z]*c"), "perl": re.compile(r"-[A-Za-z]*[eE]"),
                     "ruby": re.compile(r"-[A-Za-z]*e"), "node": re.compile(r"-e|--eval|-p|--print")}
AWKS = frozenset({"awk", "gawk", "nawk", "mawk"})
AWK_VALUE_OPTIONS = frozenset({"-F", "-v", "-f"})
AWK_SYSTEM = re.compile(r"\bsystem\s*\(")
AWK_WRITE = re.compile(r">|" + AWK_SYSTEM.pattern)
FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
SUBSTITUTION_OPENER = re.compile(r"(?:\$\(|[<>]\(|`)$")
ESCAPED_SEMICOLON = "\x00semicolon\x00"
ESCAPED_PLACEHOLDERS = {";": ESCAPED_SEMICOLON, "(": "\x00open\x00", ")": "\x00close\x00"}
ESCAPED_SOURCE = {placeholder: "\\" + char for char, placeholder in ESCAPED_PLACEHOLDERS.items()}
ESCAPED_WORD = re.compile(r"(?:(?<=\s)|^)(\\[;()]|'[;()]'|\"[;()]\")(?=\s|$)")
FIND_NAME_TESTS = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename"})
IN_PLACE = {"sed": re.compile(r"-[A-Za-z]*[iI]|--in-place\b"), "gsed": re.compile(r"-[A-Za-z]*[iI]|--in-place\b"),
            "perl": re.compile(r"-[A-Za-z]*i")}
RECURSIVE = re.compile(r"-[A-Za-z]*[Rra][A-Za-z]*|--recursive|--archive")
RM_OPTIONS = re.compile(r"\b(?i:rm)((?:\s+-[^\s;&|()<>]*)+)")
COPY_VALUE_OPTIONS = frozenset({"-t", "--target-directory", "-S", "--suffix"})
RSYNC_VALUE_OPTIONS = frozenset({"-e", "--rsh", "-f", "--filter", "--exclude", "--include", "--exclude-from",
                                 "--include-from", "--files-from", "-T", "--temp-dir", "--log-file", "-B", "--block-size",
                                 "--chmod", "--chown", "-M", "--password-file"})
CLONE_VALUE_OPTIONS = frozenset({"-b", "--branch", "-o", "--origin", "--depth", "-c", "--config", "--reference",
                                 "--template", "-u", "--upload-pack", "-j", "--jobs", "--filter", "--separate-git-dir"})
WORKTREE_ADD_VALUE_OPTIONS = frozenset({"-b", "-B", "--reason"})
WRITE_IN_CODE = re.compile(r"open\s*\(|\.write|writeFile|appendFile|shutil\.|"
                           r"os\.(?:rename|replace|remove|unlink|chmod|symlink|link|truncate)\b|"
                           r"\.(?:unlink|rename|replace|chmod|touch|symlink_to)\s*\(")
PYTHON_READ = re.compile(r"""(?<![\w.])open\(\s*(?:'[^'\\\n]*'|"[^"\\\n]*"|\w+)"""
                         r"""(?:\s*,\s*(?:mode\s*=\s*)?(?:'r[bt]?'|"r[bt]?"))?"""
                         r"""(?:\s*,\s*encoding\s*=\s*(?:'[\w-]+'|"[\w-]+"))?\s*(?=\))""")
PYTHON_IMPORT = re.compile(r"\bfrom\s+([\w.]+)\s+import\b|\bimport\s+([^\n;]+)")
PYTHON_READING_MODULES = frozenset({"json", "sys", "re", "os", "os.path", "collections", "itertools", "functools", "glob", "pathlib",
                                    "datetime", "time", "hashlib", "math", "csv", "ast", "textwrap", "pprint", "difflib",
                                    "statistics", "string", "typing"})
INERT_HEADS = frozenset({"for", "done", "fi", "esac", "}", ")", "true", "false", ":", "set", "unset", "export", "local", "shift", "wait",
                         "sleep", "exit", "return", "break", "continue", "read", "date", "seq", "ps", "lsof", "curl", "tsc"})
STARTS_PROGRAMS = frozenset({"vim", "vi", "nvim", "nano", "emacs", "code", "subl", "open", "less", "more", "gsed"})
STARTS_PROGRAM_FLAGS = ("--pre", "--compress-program", "--use-compress-program")
INERT_GIT = frozenset({"status", "diff", "log", "show", "add", "commit", "merge", "fetch", "pull", "push", "checkout", "switch",
                       "restore", "reset", "worktree", "branch", "tag", "rev-parse", "rev-list", "ls-files", "ls-remote",
                       "ls-tree", "merge-base", "cat-file", "grep", "apply", "rm", "mv", "cherry-pick", "revert", "describe",
                       "for-each-ref", "blame", "shortlog", "remote", "stash", "check-ignore", "symbolic-ref"})
GIT_HOOK_PATH = re.compile(r"(?:^|/)(?:\.git/(?:hooks|config)|\.husky)(?:/|$)")
SWAPS_PROGRAMS = re.compile(r"\w*PATH|IFS|PS4|PROMPT_COMMAND|SHELL")
PYTHON_CHECK_MODULES = frozenset({"py_compile", "json.tool"})
PYTHON_EDITING_MODULES = PYTHON_READING_MODULES | {"io", "shutil", "unicodedata", "copy", "uuid", "base64", "argparse",
                                                   "tempfile", "dataclasses", "decimal", "enum"}
PYTHON_RUNNING_NAMES = frozenset({"exec", "eval", "compile", "getattr", "globals", "locals", "vars", "breakpoint"})
PYTHON_RUNNING_ATTRIBUTE = re.compile(r"system|popen|Popen|modules|builtins|_?(?:os|sys)|eval|exec\w*|(?:posix_)?spawn\w*|fork\w*")
PYTHON_PLAIN_DUNDERS = frozenset({"__file__", "__name__"})
OS_EDITING_ATTRIBUTES = frozenset({"path", "environ", "getcwd", "getenv", "listdir", "walk", "scandir", "stat", "sep", "fspath",
                                   "makedirs", "mkdir", "remove", "rename", "replace", "unlink", "linesep"})
PYTHON_MAY_WRITE = re.compile(
    r"\b(?:subprocess|system|popen|exec\w*|eval|spawn\w*|getattr|globals|locals|vars|__\w+__|pty|ctypes)\b|\bfrom\s+os\s+import\b|"
    r"\bos\.(?!(?:path|environ|getcwd|getenv|listdir|walk|scandir|stat|sep|fspath)\b)|\bopen\b(?!\s*\()|"
    r"\.(?:unlink|rename|touch|chmod|symlink_to|mkdir|rmdir|hardlink_to|link_to|lchmod|write_text|write_bytes)\b")
NAMES_RE = "|".join(re.escape(name) for name in PROTECTED_NAMES)
PROTECTED_TEXT = re.compile(rf"\.claude/+(?:{NAMES_RE})(?![\w.-])", re.IGNORECASE)
CLAUDE_ROOT_TEXT = re.compile(r"\.claude/*\.?(?=$|[\s\"';&|)`\\])")
PROTECTED_RELATIVE = re.compile(rf"(?<![\w./~$-])(?:{NAMES_RE})(?:/|(?![\w.-]))", re.IGNORECASE)
PROTECTED_COMPONENT = re.compile(rf"(?:^|/)(?:{NAMES_RE})(?:/|$)", re.IGNORECASE)
PROTECTED_WORD = re.compile(rf"(?<![\w.-])(?:{NAMES_RE})(?![\w-])", re.IGNORECASE)
TRANSCRIPT_TEXT = re.compile(r"\.claude/+projects(?![\w.-])", re.IGNORECASE)
PROJECTS_WORD = re.compile(r"(?<![\w.-])projects(?![\w-])", re.IGNORECASE)
PROJECTS_COMPONENT = re.compile(r"(?:^|/)projects(?:/|$)", re.IGNORECASE)
GUARD_NAME = "bash_guard"
TOO_LONG_KEYWORDS = re.compile(r"\.claude|waive|migrat|alembic|flyway|goose|supabase|psql|mysql|mariadb|glab|release-flow",
                               re.IGNORECASE)
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
ASSIGNMENT = re.compile(r"(?P<name>[A-Za-z_]\w*)\+?=(?P<value>.*)", re.DOTALL)
SAFE_WORD = re.compile(r"[\w@%+=:,./~${}-]+")
CD_ABSOLUTE = re.compile(r"\s*cd\s+['\"]?/")
SUBSTITUTION = re.compile(r"\$\s*\(|`")
ERROR_LIMIT = 200
LIST_LIMIT = 50
GO_TOOLCHAIN = frozenset({"test", "build", "vet"})
TEXT_COMMANDS = frozenset({"echo", "printf"})
SQL_CLIENTS = frozenset({"psql", "mysql", "mariadb"})


class SqlClientOptions(NamedTuple):
    inline: str
    inline_long: str
    inline_attached: str
    valued: str
    attached_only: str
    flags: str
    client_syntax: Optional[re.Pattern] = None


MYSQL_OPTIONS = SqlClientOptions("e", "--execute", "--execute=", valued="hPuDS", attached_only="p", flags="NBtAsqXU",
                                client_syntax=re.compile(r"[\r\n]|\bdelimiter\b", re.IGNORECASE))
SQL_CLIENT_OPTIONS = {
    "mysql": MYSQL_OPTIONS,
    "mariadb": MYSQL_OPTIONS,
    "psql": SqlClientOptions("c", "--command", "", valued="hpUdP", attached_only="", flags="tAsqXS"),
}
SQL_LONG_VALUED = frozenset({"--host", "--port", "--user", "--database", "--dbname", "--socket",
                             "--default-character-set"})
SQL_LONG_FLAGS = frozenset({"--batch", "--skip-column-names", "--tuples-only", "--no-align", "--silent", "--password"})
SQL_PASSWORD_ATTACHED = "--password="
CONTAINER_CLIS = frozenset({"docker", "podman"})
CONTAINER_VALUED = frozenset({"-e", "--env", "--env-file", "-u", "--user", "-w", "--workdir", "--detach-keys", "--index",
                              "-v", "--volume", "-p", "--publish", "--name", "--network", "--net", "--entrypoint", "-l",
                              "--label", "--mount", "--platform", "--add-host", "-m", "--memory", "--cpus", "-h",
                              "--hostname", "--pull", "--restart", "--log-driver", "--log-opt", "--cap-add", "--cap-drop",
                              "--device", "--dns", "--ulimit", "--tmpfs", "--link", "--expose", "--pid", "--ipc",
                              "--shm-size", "--runtime", "--gpus", "--group-add", "--security-opt", "--stop-signal",
                              "--cidfile"})
KUBECTL_VALUED = frozenset({"-c", "--container", "-n", "--namespace", "--context", "--kubeconfig"})
COMPOSE_VALUED = frozenset({"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile",
                            "--ansi", "--progress"})
CONTAINER_VIEWS = frozenset({"logs", "ps", "inspect", "images", "stats", "top", "port", "version", "info", "events",
                             "history"})
COMPOSE_VIEWS = frozenset({"logs", "ps", "config", "images", "top", "port", "version", "ls"})
KUBECTL_VIEWS = frozenset({"logs", "get", "describe", "top", "explain", "version", "api-resources", "cluster-info"})
E2E_MISSING_EXIT = 4
SHELL_OPERATOR = re.compile(r"&&|\|\||[<>]\(|&>{1,2}[|&]?|<>|<{1,3}&?|>{1,2}[&|]{0,2}|[();|&\n]")
PIPE_OPERATOR = re.compile(r"(?<!\|)\|(?!\|)")
READONLY_SQL_START = re.compile(r"(?:SELECT|SHOW|DESCRIBE|DESC|EXPLAIN|WITH)\b", re.IGNORECASE)
CTE_MODIFIES = re.compile(r"\b(?:INSERT|UPDATE|DELETE|MERGE|REPLACE|ALTER|CREATE|DROP|TRUNCATE|RENAME|GRANT|REVOKE|"
                          r"CALL|COPY|LOCK|SET)\b", re.IGNORECASE)
EXPLAIN_EXECUTES = re.compile(r"(?:DESCRIBE|DESC|EXPLAIN)\b(?:\s*\(|.*\bANALY[SZ]E\b)", re.IGNORECASE | re.DOTALL)
SQL_ESCAPES_READONLY = re.compile(r"\\|\bsource\b|\bINTO\b|[$`]", re.IGNORECASE)
CODE_RUNS_PROGRAMS = re.compile(r"subprocess|\bos\.(?:system|exec\w*|spawn\w*|popen)|\bpopen\b|\bpty\.spawn|"
                                r"child_process|\bexec(?:Sync|File\w*)?\s*\(|\bspawn(?:Sync)?\s*\(|\bsystem\s*\(|"
                                r"\.execute\w*\s*\(|\bcursor\b|\bconnect\s*\(|\bimport\b[^\n]*migrat|\bfrom\s+[\w.]*migrat|"
                                r"\brequire\s*\([^)]*migrat", re.IGNORECASE)
MIGRATION_TOOL_IN_CODE = re.compile(r"\b(?:alembic|flyway|goose|liquibase|dbmate|sqitch)\b|\bdb:migrate\b|"
                                    r"\bcall_command\s*\(\s*['\"]migrate|\bmigrate\s*\(|\.migrate\.\w+\s*\(",
                                    re.IGNORECASE)
SQL_FILE_INCLUDE = re.compile(r"(?:source\b|\\(?:\.|ir?\b|include(?:_relative)?\b))", re.IGNORECASE)
PROSE_RUNNERS = frozenset({"make", "npm", "pnpm", "yarn", "npx", "go", "php", "rails", "rake", "bundle", "python",
                           "python3", "node", "sh", "bash", "cd", "just", "task", "cargo", "uv", "poetry", "bun",
                           "deno", "prisma", "knex", "sequelize", "typeorm", "atlas", "sqlx", "diesel", "docker",
                           "kubectl", "psql", "mysql", "mariadb", "liquibase", "dbmate", "sqitch", "migrate"})
TEXT_CONSUMERS = frozenset({"head", "tail", "grep", "egrep", "fgrep", "sort", "uniq", "wc", "cut", "column", "jq",
                            "less", "cat", "tr", "nl", "tac", "rev"})
MIGRATION_TOKENS = frozenset({"migrate", "migrates", "migration", "migrations", "migrator", "alembic", "flyway", "goose"})
TEST_FILE = re.compile(r"test_[^/]*\.py|[^/]*_test\.go|[^/]*\.(?:test|spec)\.[^/]*|(?:\w+\.)*test_\w+", re.IGNORECASE)
CHECK_PREFIX = re.compile(r"(?:test|check|lint)-(.+)", re.IGNORECASE)
MIGRATION_VERBS = frozenset({"run", "apply", "up", "deploy", "commit"})
MIGRATION_NOUNS = frozenset({"migration", "migrations"})
TEST_FILTER_OPTIONS = frozenset({"-k", "-m", "-t", "-g", "--grep", "--filter", "--testNamePattern",
                                 "--test-name-pattern", "-C", "-f", "--directory", "--file", "--justfile"})
PRELOAD_OPTIONS = frozenset({"--require", "-r", "--import", "--loader", "--globalSetup", "--setupFiles", "--setup-files",
                             "-p"})
MAKE_VALUE_OPTIONS = frozenset({"-C", "-f", "--directory", "--file", "--makefile", "-j", "--jobs", "-I", "--justfile",
                                "--working-directory", "-d"})
MIGRATION_PATH = re.compile(r"(?<![A-Za-z])migrat", re.IGNORECASE)
GO_EXEC_FLAGS = ("-exec", "-toolexec", "-vettool")
SUPABASE_BIN = re.compile(r"supabase(@\S*)?(\.exe)?", re.IGNORECASE)
SUPABASE_DB_PUSH = re.compile(r"\bsupabase\b[^\n;&|]{0,200}\bdb\s+push\b", re.IGNORECASE)
SUPABASE_MUTATING = {("db", "push"), ("db", "reset"), ("db", "pull"),
                     ("migration", "up"), ("migration", "down"), ("migration", "repair"), ("migration", "squash")}

READONLY_CMDS = {"grep", "rg", "ls", "cat", "head", "tail", "wc", "pwd", "which", "stat"}
MIGRATION_EXEMPT_COMMANDS = {
    "讀檔": READONLY_CMDS | {"less", "more", "bat", "file", "du", "basename", "dirname", "realpath", "readlink", "jq",
                           "yq", "sort", "uniq", "cut", "tr", "column", "nl", "tac", "rev", "egrep", "fgrep", "zcat",
                           "zgrep", "journalctl"},
    "輸出文字": TEXT_COMMANDS,
    "編輯": frozenset({"vim", "vi", "nvim", "nano", "emacs", "code", "subl", "open", "sed", "gsed", "gofmt"}),
    "檔案操作": frozenset({"cp", "mv", "ln", "mkdir", "rmdir", "touch", "rm", "chmod", "chown", "find", "tree", "tee"}),
    "比對": frozenset({"diff", "cmp", "test", "["}),
    "換目錄": CD_HEADS,
}
MIGRATION_EXEMPT_HEADS = frozenset().union(*MIGRATION_EXEMPT_COMMANDS.values())


class TestForm(enum.Enum):
    ALWAYS = enum.auto()
    TEST_FLAG = enum.auto()
    TEST_SUBCOMMAND = enum.auto()
    TEST_TARGETS = enum.auto()


TEST_COMMANDS = {
    **{name: TestForm.ALWAYS for name in ("pytest", "vitest", "jest", "mocha")},
    "node": TestForm.TEST_FLAG,
    **{name: TestForm.TEST_SUBCOMMAND for name in ("npm", "pnpm", "yarn", "bun", "deno")},
    **{name: TestForm.TEST_TARGETS for name in ("make", "just")},
}
TEST_MODULES = frozenset({"pytest", "unittest"})
READONLY_GIT = {"status", "log", "diff", "show", "blame", "ls-files", "rev-parse", "add", "commit"}
READONLY_BAD_FLAGS = ("--pre", "--hostname-bin", "--output", "--ext-diff", "--exec", "--textconv",
                      "--edit", "--show-signature")
GATE_CLIS = {"gate-evidence", "~/.claude/bin/gate-evidence",
             os.path.join(os.path.expanduser("~"), ".claude/bin/gate-evidence")}


class Forwarder(NamedTuple):
    value_options: frozenset = frozenset()
    positionals: int = 0
    through_shell: bool = False
    command_flag: str = ""
    chdir_options: frozenset = frozenset()
    script_options: frozenset = frozenset()
    runs_here: bool = True
    subcommands: frozenset = frozenset()
    split_options: frozenset = frozenset()
    abbreviates: bool = False
    dash_is_option: bool = False


FORWARDERS = {
    "sudo": Forwarder(frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "--chdir", "-r", "-t", "-U", "-T"}),
                      chdir_options=frozenset({"-D", "--chdir"})),
    "env": Forwarder(frozenset({"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}),
                     chdir_options=frozenset({"-C", "--chdir"}), split_options=frozenset({"-S", "--split-string"}),
                     abbreviates=True, dash_is_option=True),
    "nice": Forwarder(frozenset({"-n", "--adjustment"})),
    "timeout": Forwarder(frozenset({"-s", "--signal", "-k", "--kill-after"}), positionals=1),
    "xargs": Forwarder(frozenset({"-I", "-J", "-n", "-L", "-P", "-s", "-d", "-E", "-a"}), runs_here=False),
    "flock": Forwarder(frozenset({"-w", "--timeout", "-E", "--conflict-exit-code"}), positionals=1, command_flag="-c"),
    "caffeinate": Forwarder(frozenset({"-t", "-w"})),
    "stdbuf": Forwarder(frozenset({"-i", "--input", "-o", "--output", "-e", "--error"})),
    "ssh": Forwarder(frozenset({"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p",
                                "-Q", "-R", "-S", "-W", "-w"}), positionals=1, through_shell=True, runs_here=False),
    "watch": Forwarder(frozenset({"-n", "--interval"}), through_shell=True, runs_here=False),
    "exec": Forwarder(frozenset({"-a"})),
    "npx": Forwarder(frozenset({"-p", "--package", "-c", "--call"}), script_options=frozenset({"-c", "--call"})),
    "bunx": Forwarder(),
    "pnpm": Forwarder(frozenset({"--filter", "-F", "-C", "--dir"}), chdir_options=frozenset({"-C", "--dir"}),
                      subcommands=frozenset({"exec", "dlx"})),
    "yarn": Forwarder(frozenset({"--cwd"}), chdir_options=frozenset({"--cwd"}), subcommands=frozenset({"exec", "dlx"})),
    "npm": Forwarder(frozenset({"--prefix", "-w", "--workspace"}), chdir_options=frozenset({"--prefix"}),
                     subcommands=frozenset({"exec", "x"})),
    "bun": Forwarder(frozenset({"--env-file", "--cwd"}), chdir_options=frozenset({"--cwd"}),
                     subcommands=frozenset({"run", "x"})),
    "deno": Forwarder(frozenset({"--config", "-c", "--env-file", "--import-map"}),
                      subcommands=frozenset({"run", "task", "x"})),
    "uv": Forwarder(frozenset({"--env-file", "--with", "--python", "-p", "--project", "--directory", "--package",
                               "--group", "--extra"}), chdir_options=frozenset({"--directory"}),
                    subcommands=frozenset({"run"})),
    "poetry": Forwarder(frozenset({"-C", "--directory"}), chdir_options=frozenset({"-C", "--directory"}),
                        subcommands=frozenset({"run"})),
    "pipenv": Forwarder(subcommands=frozenset({"run"})),
    "pdm": Forwarder(subcommands=frozenset({"run"})),
    "hatch": Forwarder(subcommands=frozenset({"run"})),
    "bundle": Forwarder(subcommands=frozenset({"exec"})),
    "dotenv": Forwarder(frozenset({"-e", "-f", "-c", "-v", "-p"})),
    "op": Forwarder(frozenset({"--env-file", "--account"}), subcommands=frozenset({"run"})),
    "doppler": Forwarder(frozenset({"-p", "--project", "-c", "--config", "--command"}),
                         script_options=frozenset({"--command"}), subcommands=frozenset({"run"})),
    "infisical": Forwarder(frozenset({"--env", "--path", "--projectId", "--command"}),
                           script_options=frozenset({"--command"}), subcommands=frozenset({"run"})),
    "aws-vault": Forwarder(frozenset({"-d", "--duration", "-t", "--mfa-token", "-r", "--region"}), positionals=1,
                           subcommands=frozenset({"exec"})),
    "direnv": Forwarder(positionals=1, subcommands=frozenset({"exec"})),
    "railway": Forwarder(frozenset({"-s", "--service", "-e", "--environment"}), subcommands=frozenset({"run"})),
    "command": Forwarder(),
    "nohup": Forwarder(),
    "time": Forwarder(),
    "builtin": Forwarder(),
    "noglob": Forwarder(),
    "nocorrect": Forwarder(),
    "coproc": Forwarder(),
    "repeat": Forwarder(positionals=1),
    "-": Forwarder(),
    "xcrun": Forwarder(frozenset({"-sdk", "--sdk", "-toolchain", "--toolchain"})),
    "arch": Forwarder(frozenset({"-arch", "-e", "-d"})),
    "script": Forwarder(frozenset({"-t"}), positionals=1),
}
LOCATOR_OPTIONS = frozenset({"-C", "--git-dir", "--work-tree", *GIT_LOCATION_ENV}).union(
    *(spec.chdir_options for spec in FORWARDERS.values()))
UNSEEN_RELOCATORS = frozenset({"eval", "source", ".", "trap", "alias"})
LOCATOR_TEXT = re.compile("|".join(map(re.escape, sorted(LOCATOR_OPTIONS))))
OPAQUE_GIT_HAZARD = re.compile("|".join([
    r"(?<![\w-])-[A-Za-z]*[cxuO]", r"--config-env", r"--exec-path", r"--template", r"\b(?:submodule|bisect|config|alias)\b",
    EXEC_ENVIRONMENT.pattern, CONFIG_INJECTION_ENV.pattern, GIT_EXEC_ENV.pattern, EXEC_FILTER.pattern,
    *map(re.escape, EXEC_STRING_OPTIONS)]))


class Evidence(enum.Enum):
    COMPLETE = "證據齊"
    MISSING = "證據缺"
    UNDECIDED = "無法判定"
    SKIPPED = "閘門不檢查"


class PlanCheck(enum.Enum):
    OK = enum.auto()
    CHANGED = enum.auto()
    NO_SNAPSHOT = enum.auto()
    ERROR = enum.auto()


class Finding(enum.Enum):
    CHANGED = enum.auto()
    NO_SNAPSHOT = enum.auto()
    UNKNOWN = enum.auto()
    NOTE = enum.auto()


class Breach(enum.Enum):
    SUBCOMMAND = "子命令不在白名單（見 /guards）"
    MERGE_SHAPE = "merge 只放行單段 `git -C <主checkout> merge --ff-only <分支>`"
    REF_MOVE = "會改主 repo 共用的 ref"


def on_timeout(signum, frame):
    deny(TIMEOUT_HEADLINE.format(TIME_LIMIT), mike_runs(RESCUE_COMMAND), RESCUE)


def decide(decision, reason):
    signal.setitimer(signal.ITIMER_REAL, 0)
    respond(decision, reason)


def allow():
    signal.setitimer(signal.ITIMER_REAL, 0)
    sys.exit(0)


def deny(headline, next_step, *details):
    decide("deny", deny_reason(headline, next_step, *details))


def is_punct(token):
    return bool(token) and set(token) <= set("();<>|&")


def shell_tokens(cmd, newline_separates=False):
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n" if newline_separates else True)
    if newline_separates:
        lexer.whitespace = " \t"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return None


class PlainCommand(NamedTuple):
    cd: Optional[str]
    tokens: list


def plain_tokens(cmd):
    """含 $、反引號、換行或 shlex 切不開回 None。"""
    if re.search(r"[$`\n]", cmd):
        return None
    tokens = shell_tokens(cmd)
    if tokens is None:
        return None
    if len(tokens) >= 3 and tokens[0] == "cd" and tokens[2] == "&&" and not is_punct(tokens[1]):
        return PlainCommand(tokens[1], tokens[3:])
    return PlainCommand(None, tokens)


class BudgetExhausted(Exception):
    pass


class Undetermined(Exception):
    pass


class NotMergeable(Exception):
    pass


class Budget:
    def __init__(self, seconds):
        self.deadline = MODULE_START + seconds
        self.merge_records = {}

    def timeout(self, cap=CLI_TIMEOUT):
        left = self.deadline - time.monotonic()
        if left < MIN_SLICE:
            raise BudgetExhausted(f"hook 時間預算剩 {max(left, 0):.2f} 秒")
        return max(MIN_SLICE, left - UNCAPPED_RESERVE) if cap is None else min(cap, left)


def run_cli(argv, budget, cap=CLI_TIMEOUT, **spawn):
    """以 bytes 讀再解碼：text=True 的 universal newlines 會把輸出裡的 \\r 變成換行，跳脫就來不及了。"""
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=budget.timeout(cap), **spawn)
    return subprocess.CompletedProcess(argv, p.returncode, p.stdout.decode("utf-8", "replace"),
                                       p.stderr.decode("utf-8", "replace"))


def cli_output(p):
    return "\n".join(printable(s.strip()) for s in (p.stdout, p.stderr) if s.strip())


def error_summary(exc):
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"子行程逾時（{exc.timeout:.1f} 秒）"
    return printable(f"{type(exc).__name__}: {exc}")[:ERROR_LIMIT]


def git_exit(repo, args, budget, meaning, **spawn):
    """meaning 把 git 的 exit code 對到回傳值；其他 exit code 是 git 錯誤，raise。"""
    p = run_cli(["git", "-C", repo, *args], budget, **spawn)
    if p.returncode not in meaning:
        raise RuntimeError(f"git {' '.join(args)} 失敗（exit {p.returncode}）：{p.stderr.strip()}")
    return meaning[p.returncode], p.stdout.strip()


def current_branch(repo, budget):
    return git_exit(repo, ["branch", "--show-current"], budget, {0: True})[1]


def ref_exists(repo, ref, budget):
    return git_exit(repo, ["show-ref", "--verify", "--quiet", ref], budget, {0: True, 1: False})[0]


def is_ancestor(repo, older, newer, budget):
    return git_exit(repo, ["merge-base", "--is-ancestor", older, newer], budget, {0: True, 1: False})[0]


def resolve_commit(repo, rev, budget):
    found, out = git_exit(repo, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"],
                          budget, {0: True, 1: False})
    return out if found else None


class MergeRequest(NamedTuple):
    repo: str
    operand: str
    branch: str
    ff_only: bool
    no_ff: bool


class MergeVerdict(NamedTuple):
    status: Evidence
    detail: str


class Decision(NamedTuple):
    decision: str
    reason: str


class MergeOperands(NamedTuple):
    flags: set
    operands: list


def merge_operands(tokens):
    """有清單外的旗標回 None。"""
    flags, operands, rest = set(), [], list(tokens)
    while rest:
        token = rest.pop(0)
        if token == "-m" and rest:
            rest.pop(0)
        elif token == "-":
            operands.append(token)
        elif token.startswith("-"):
            if token not in MERGE_FLAGS:
                return None
            flags.add(token)
        else:
            operands.append(token)
    return MergeOperands(flags, operands)


def local_branch_name(ref):
    for prefix in ("refs/heads/", "heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def merge_request(repo, tokens):
    """不是 `merge [--ff-only|--no-ff|--no-edit|-m <msg>]... <branch>` 回 None；形狀對但目標無法判定 raise Undetermined。"""
    parsed = merge_operands(tokens)
    if parsed is None:
        return None
    if not all(op == "-" or MERGE_REF_RE.fullmatch(op) for op in parsed.operands):
        return None
    if len(parsed.operands) != 1 or parsed.operands[0] == "-":
        raise Undetermined(f"merge 的 operand 須恰好一個分支，實際：{parsed.operands}")
    if repo is None or not os.path.isdir(repo):
        raise Undetermined(f"repo 路徑無法判定：{repo}")
    operand = parsed.operands[0]
    return MergeRequest(repo, operand, local_branch_name(operand), "--ff-only" in parsed.flags, "--no-ff" in parsed.flags)


def single_repo(call):
    return call.repos[0] if len(call.repos) == 1 and not call.unresolved else None


def simple_merge(parsed):
    call = leading_cd_then(parsed, "merge")
    return merge_request(single_repo(call), call.args) if call else None


def protected_branches(check_output):
    for line in check_output.splitlines():
        if line.startswith("PROTECTED "):
            return set(line[len("PROTECTED "):].split(","))
    return None


def merge_verdict(request, budget):
    verdict = recorded_merge_verdict(request, budget)
    if verdict.status is not Evidence.COMPLETE:
        return verdict
    cause = merge_commit_cause(request, budget)
    if cause is None or is_test_site(request.repo, "origin", current_branch(request.repo, budget), budget):
        return verdict
    return MergeVerdict(Evidence.UNDECIDED, f"{cause}，合併結果沒有經過 verify-run 驗證")


def merge_commit_cause(request, budget):
    if request.no_ff:
        return "--no-ff 會產生 merge commit"
    if not request.ff_only and not is_ancestor(request.repo, "HEAD", f"refs/heads/{request.branch}", budget):
        return f"{one_line(request.branch)} 不能 fast-forward，合併會產生 merge commit"
    return None


def recorded_merge_verdict(request, budget):
    key = request.repo, request.operand
    if key not in budget.merge_records:
        try:
            budget.merge_records[key] = probe_merge_record(request, budget)
        except Exception as exc:
            budget.merge_records[key] = MergeVerdict(Evidence.UNDECIDED, error_summary(exc))
    return budget.merge_records[key]


def probe_merge_record(request, budget):
    repo, branch = request.repo, request.branch
    if not ref_exists(repo, f"refs/heads/{branch}", budget):
        return MergeVerdict(Evidence.SKIPPED, f"{one_line(branch)} 不是本地分支")
    p = run_cli([sys.executable, "-I", VERIFY_RUN, "--check-record", "--repo", repo, "--ref", f"refs/heads/{branch}",
                 "--into", "HEAD"], budget)
    if p.returncode == 3:
        return MergeVerdict(Evidence.SKIPPED, "repo 沒有 verify-run 設定")
    protected = protected_branches(p.stdout)
    if protected is None:
        return MergeVerdict(Evidence.UNDECIDED, cli_output(p))
    if current_branch(repo, budget) not in protected:
        return MergeVerdict(Evidence.SKIPPED, "目前分支不在受保護清單")
    shown = one_line(branch)
    if p.returncode == 1:
        return MergeVerdict(Evidence.MISSING, f"合併閘門：{shown} 沒有 verify-run 通過紀錄（tree 須與 {shown} 相符）。"
                                              f"合併前先在 {shown} 的 worktree 跑 `verify-run --repo <wt> --record`")
    if p.returncode == E2E_MISSING_EXIT:
        return MergeVerdict(Evidence.MISSING, f"合併閘門：{shown} 改到畫面但沒有 e2e 紀錄（tree 須與 {shown} 相符）。合併前先在 {shown} 的 "
                                              "worktree 跑 `e2e-run --repo <wt> --spec <目錄> --base-url <地端>`；"
                                              "環境起不來才用 `e2e-run --repo <wt> --waive '<原因>'` 並在回報列出")
    if p.returncode != 0:
        return MergeVerdict(Evidence.UNDECIDED, cli_output(p))
    if resolve_commit(repo, request.operand, budget) != resolve_commit(repo, f"refs/heads/{branch}", budget):
        return MergeVerdict(Evidence.UNDECIDED,
                            f"refname 有歧義：{one_line(request.operand)} 解析到的 commit 不是 refs/heads/{shown}（同名 tag 等）")
    return MergeVerdict(Evidence.COMPLETE, f"{shown} 的 verify-run 紀錄與 tree 相符")


def merge_verdict_of(build_request, non_simple, budget):
    """build_request 回 None（非單純形式）時得到 non_simple；任何例外都落到無法判定。"""
    try:
        request = build_request()
        return merge_verdict(request, budget) if request else non_simple
    except Exception as exc:
        return MergeVerdict(Evidence.UNDECIDED, error_summary(exc))


def merge_gate(parsed, budget):
    verdict = merge_verdict_of(lambda: simple_merge(parsed), MergeVerdict(Evidence.SKIPPED, ""), budget)
    if verdict.status is Evidence.MISSING:
        return Decision("deny", verdict.detail)
    if verdict.status is Evidence.UNDECIDED:
        return Decision("ask", f"{MERGE_UNDECIDED}\n{verdict.detail}".rstrip())
    return None


class PushTarget(NamedTuple):
    repo: str
    remote: Optional[str]
    pairs: list


def push_target(parsed):
    """唯一一個 push、整條以 && 串接、至多開頭一個 cd、push 之前沒有移動 HEAD 的 git 才回傳 PushTarget。"""
    found = [(s, git_call(s)) for s in parsed.segments if git_call(s) and git_call(s).subcommand == "push"]
    if not parsed.parsable or len(found) != 1:
        return None
    segment, call = found[0]
    index = top_index(parsed, segment)
    repo = single_repo(call)
    if index is None or repo is None or call.overrides or segment.redirects or not and_chain(parsed, index):
        return None
    earlier = parsed.top[:index] + [s for s in parsed.segments if s.nested]
    if any(git_call(s) and git_call(s).subcommand in HEAD_MOVING for s in earlier):
        return None
    args = [t for t in without_push_options(call.args) if t not in ("-u", "--set-upstream")]
    if any(not t or t.startswith(("-", ":", "^")) or re.search(r"[$`]", t) for t in args):
        return None
    pairs = [(t.split(":", 1)[0], t.split(":", 1)[-1]) for t in args[1:]]
    return PushTarget(repo, args[0] if args else None, pairs)


def merge_request_option(value):
    found = MERGE_REQUEST_OPTION.fullmatch(value)
    return bool(found) and (found.group("target") is None or plain_branch(found.group("target")))


def without_push_options(args):
    kept, index = [], 0
    while index < len(args):
        word = args[index]
        if word == "-o" and index + 1 < len(args) and merge_request_option(args[index + 1]):
            index += 2
            continue
        if not (word.startswith(PUSH_OPTION_FLAG) and merge_request_option(word.removeprefix(PUSH_OPTION_FLAG))):
            kept.append(word)
        index += 1
    return kept


class NonprodShape(NamedTuple):
    repo: str
    remote: str
    src: str
    branch: str


class SingleGitC(NamedTuple):
    path: str
    args: list
    after_cd: bool


def single_git_c(cmd, subcommand):
    match = SIMPLE_COMMAND.fullmatch(cmd) if isinstance(cmd, str) else None
    words = match.group("words").split(" ") if match else None
    if not words or len(words) < 4 or words[:2] != ["git", "-C"] or words[3] != subcommand:
        return None
    return SingleGitC(words[2], words[4:], match.group("cd") is not None)


def nonprod_shape(cmd):
    """/push 與 push-plan 印出的形狀。"""
    found = single_git_c(cmd, "push")
    if not found or not found.path.startswith("/"):
        return None
    args = without_push_options(found.args)
    if len(args) != 2:
        return None
    remote, refspec = args
    src, colon, dst = refspec.partition(":")
    if not src or not colon or not NONPROD_REMOTE.fullmatch(remote) or not plain_branch(dst):
        return None
    return NonprodShape(found.path, remote, src, dst)


def plain_branch(name):
    return bool(NONPROD_BRANCH.fullmatch(name)) and name.casefold() != "head" and \
        not name.casefold().startswith(("refs/", "heads/", "-", "/")) and ".." not in name and "//" not in name


class ProdTargets(NamedTuple):
    branch_patterns: list
    remotes: dict


def is_string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def key_path(key):
    path = repo_identity(key.partition("/")[2])
    if not path:
        raise ValueError(f"對照表的 key 沒有 path：{key}")
    return path


def prod_targets():
    with open(PROD_TARGETS, encoding="utf-8") as f:
        data = json.load(f)
    patterns, remotes = data["branch_patterns"], data["remotes"]
    if not is_string_list(patterns) or not isinstance(remotes, dict) or not all(map(is_string_list, remotes.values())):
        raise ValueError(f"{PROD_TARGETS} 格式錯")
    merged = {}
    for key, branches in remotes.items():
        merged.setdefault(key_path(key), []).extend(branches)
    return ProdTargets(patterns, merged)


def repo_identity(path):
    return path.casefold().rstrip("/").removesuffix(".git").rstrip("/")


def network_path(url):
    found = NETWORK_URL.fullmatch(url) or SCP_URL.fullmatch(url)
    if not found or any(segment in (".", "..") for segment in found.group("path").split("/")):
        raise Undetermined(f"push URL 不合文法：{url}")
    return repo_identity(found.group("path"))


def local_paths(path):
    """git 對本機路徑依序試 GIT_REPO_SUFFIXES（enter_repo），遇到 gitfile 會跟著指向走。"""
    candidates = [path + suffix for suffix in GIT_REPO_SUFFIXES]
    if any(os.path.isfile(candidate) for candidate in candidates):
        raise Undetermined(f"push URL 指向 gitfile：{path}")
    return {repo_identity(os.path.realpath(candidate).lstrip("/")) for candidate in candidates}


def remote_paths(url):
    if URL_FORBIDDEN.search(url):
        raise Undetermined(f"push URL 不合文法：{url}")
    local = LOCAL_URL.fullmatch(url)
    paths = local_paths(local.group("path")) if local else {network_path(url)}
    if "" in paths:
        raise Undetermined(f"push URL 沒有 repo path：{url}")
    return paths


def push_urls(repo, remote, budget):
    p = run_cli(["git", "-C", repo, "remote", "get-url", "--push", "--all", remote], budget)
    urls = [line for line in p.stdout.split("\n") if line]
    if p.returncode != 0 or not urls:
        raise Undetermined(f"{remote} 讀不出 URL（get-url --push --all）：{p.stderr.strip()}")
    return urls


def push_paths(repo, remote, budget):
    return {path for url in push_urls(repo, remote, budget) for path in remote_paths(url)}


def test_site_policies(repo, remote, branch, budget):
    with open(BRANCH_POLICY, encoding="utf-8") as f:
        listed = [(key_path(key), policy["test"].casefold(), policy) for key, policy in json.load(f)["repos"].items()]
    paths = push_paths(repo, remote, budget)
    return [policy for path, test, policy in listed if path in paths and test == branch.casefold()]


def is_test_site(repo, remote, branch, budget):
    return bool(test_site_policies(repo, remote, branch, budget))


def matches_any(branch, patterns):
    return any(fnmatch.fnmatchcase(branch.casefold(), pattern.casefold()) for pattern in patterns)


def push_config_entries(repo, budget):
    _, out = git_exit(repo, ["config", "-z", "--get-regexp", PUSH_CONFIG], budget, {0: True, 1: False})
    return [(key, value) for key, _, value in (entry.partition("\n") for entry in out.split("\0") if entry)]


def remote_is_plain(entries, remote):
    keys = {key for key, _ in entries}
    urls = [value for key, value in entries if key in (f"remote.{remote}.url", f"remote.{remote}.pushurl")]
    return f"remote.{remote}.url" in keys and f"remote.{remote}.mirror" not in keys and \
        not any(CONTROL_CHARACTER.search(url) for url in urls)


def recurses_submodules(entries):
    return any(key in SUBMODULE_RECURSION and value.casefold() not in RECURSION_OFF for key, value in entries)


def push_config_is_plain(entries, remote):
    return remote_is_plain(entries, remote) and not recurses_submodules(entries) and \
        not any(key == PUSH_OPTION_CONFIG for key, _ in entries)


def nonprod_push(cmd, budget):
    shape = nonprod_shape(cmd)
    return shape is not None and nonprod_target(shape.repo, shape.remote, shape.branch, budget)


def nonprod_target(repo, remote, branch, budget):
    targets = prod_targets()
    if matches_any(branch, targets.branch_patterns):
        return False
    if not push_config_is_plain(push_config_entries(repo, budget), remote):
        return False
    listed = [pattern for path in push_paths(repo, remote, budget) for pattern in targets.remotes.get(path, [])]
    return not matches_any(branch, listed) and not ref_exists(repo, f"refs/tags/{branch}", budget)


def production_push(cmd, budget):
    try:
        return not nonprod_push(cmd, budget)
    except Exception:
        return True


def remote_name(word):
    return bool(NONPROD_REMOTE.fullmatch(word)) and not word.startswith("-")


class OwnerRelease(NamedTuple):
    repo: str
    remote: str
    deleted: Optional[str]


def owner_release_push(cmd):
    found = single_git_c(cmd, "push")
    if not found or not found.path.startswith("/") or not found.args or not remote_name(found.args[0]):
        return None
    remote, rest = found.args[0], found.args[1:]
    if len(rest) == 1:
        src, colon, dst = rest[0].partition(":")
        tag = bool(colon) and src == dst and src.startswith(TAG_PREFIX)
        return OwnerRelease(found.path, remote, None) if tag else None
    deletion = len(rest) == 2 and rest[0] == DELETE_FLAG
    return OwnerRelease(found.path, remote, rest[1]) if deletion else None


def deletes_production(release, budget):
    try:
        return not plain_branch(release.deleted) or \
            not nonprod_target(release.repo, release.remote, release.deleted, budget)
    except Exception:
        return True


def tag_source_reason(shape, budget):
    """`--symbolic-full-name` 對 commit hash、相對寫法（`HEAD~1`）與歧義名稱（tag 與 remote 同名）都印空字串。"""
    try:
        name = git_exit(shape.repo, ["rev-parse", "--symbolic-full-name", shape.src], budget, {0: True})[1]
        kind = git_exit(shape.repo, ["cat-file", "-t", "--end-of-options", shape.src], budget, {0: True})[1]
        named_tag = ref_exists(shape.repo, TAG_PREFIX + shape.src, budget)
    except Exception as exc:
        return error_summary(exc)
    if name.startswith(TAG_PREFIX) or kind == "tag" or named_tag:
        return f"{shape.src} 是 tag"
    if not name and not (HEX_OBJECT.fullmatch(shape.src) and kind == "commit"):
        return f"{shape.src} 解析不到唯一的分支名或 commit hash（歧義或相對寫法）"
    return None


def removes_source_branch(parsed):
    calls = [git_call(segment) for segment in parsed.segments]
    return any(REMOVE_SOURCE_BRANCH in arg for call in calls if call and call.subcommand == "push" for arg in call.args)


MVP_PROBE = """
import contextlib, importlib.machinery, importlib.util, io, sys
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("gate_evidence", sys.argv[1])
module = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate_evidence", loader))
with contextlib.redirect_stdout(io.StringIO()):
    loader.exec_module(module)
    mvp = module.is_mvp(module.open_repo(sys.argv[2]), sys.argv[3])
print("mvp" if mvp else "not-mvp")
"""


def is_mvp(repo, commit, budget):
    p = run_cli([sys.executable, "-I", "-c", MVP_PROBE, GATE, repo, commit], budget)
    verdict = p.stdout.strip()
    if p.returncode != 0 or verdict not in ("mvp", "not-mvp"):
        raise RuntimeError(f"stage: mvp 判定失敗（exit {p.returncode}）：{cli_output(p)}")
    return verdict == "mvp"


class PlanResult(NamedTuple):
    status: PlanCheck
    output: str


def push_plan_check(repo, remote, branch, src, budget):
    p = run_cli([sys.executable, "-I", PUSH_PLAN, "check", "--repo", repo, "--branch", branch, "--no-fetch",
                 "--remote", remote, "--src", src], budget)
    out = cli_output(p)
    if p.returncode == 0:
        return PlanResult(PlanCheck.OK, out)
    if p.returncode == 1:
        return PlanResult(PlanCheck.CHANGED, out)
    if p.returncode == 2 and "找不到快照" in out:
        return PlanResult(PlanCheck.NO_SNAPSHOT, out)
    return PlanResult(PlanCheck.ERROR, out)


class RefspecVerdict(NamedTuple):
    finding: Finding
    text: str


def snapshot_command(repo, branch):
    return f"push-plan snapshot --repo {shlex.quote(one_line(repo))} --branch {shlex.quote(one_line(branch))}"


def no_snapshot_denial(repo, branch):
    return RefspecVerdict(Finding.NO_SNAPSHOT, f"push 前先跑 `{snapshot_command(repo, branch)}`")


def push_plan_verdict(repo, remote, branch, src, budget):
    result = push_plan_check(repo, remote, branch, src, budget)
    if result.status is PlanCheck.OK:
        return RefspecVerdict(Finding.NOTE, result.output)
    if result.status is PlanCheck.CHANGED:
        return RefspecVerdict(Finding.CHANGED, f"push-plan：{one_line(branch)} 的待推內容與快照不一致：\n{result.output}\n"
                                               f"先把上列差異回報 Mike，經同意後才重跑 `{snapshot_command(repo, branch)}`")
    if result.status is PlanCheck.NO_SNAPSHOT:
        return no_snapshot_denial(repo, branch)
    return RefspecVerdict(Finding.UNKNOWN, f"push-plan 無法判定：\n{result.output}".rstrip())


def outgoing_commits(repo, tracking, src_commit, budget):
    if tracking is None:
        argv, header = ["--max-count=20", src_commit], "本次 src 起最多 20 筆 commit（remote 沒有這個分支，無法算差集）："
    else:
        argv, header = [f"--max-count={LIST_LIMIT + 1}", f"{tracking}..{src_commit}"], "本次會推的 commit："
    p = run_cli(["git", "-C", repo, "log", "--format=%h %s", *argv], budget)
    if p.returncode != 0:
        raise RuntimeError(f"git log 失敗：{p.stderr.strip()}")
    lines = cli_output(p).splitlines()
    more = [f"…（只列前 {LIST_LIMIT} 筆）"] if tracking is not None and len(lines) > LIST_LIMIT else []
    return "\n".join([header] + lines[:LIST_LIMIT] + more)


def unverifiable_push(repo, remote, branch, src_commit, tracking, reason, budget):
    if push_plan_check(repo, remote, branch, src_commit, budget).status is PlanCheck.NO_SNAPSHOT:
        return no_snapshot_denial(repo, branch)
    commits = outgoing_commits(repo, tracking, src_commit, budget)
    return RefspecVerdict(Finding.UNKNOWN, f"push-plan：{one_line(reason)}，無法比對快照\n{commits}")


def destination_branch(repo, dst, budget):
    branch = current_branch(repo, budget) if dst == "HEAD" else dst
    return branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else branch


def refspec_verdict(repo, remote, src, dst, budget):
    """沒有要推的或 stage: mvp 回 None（跳過）。"""
    branch = destination_branch(repo, dst, budget)
    if not branch or branch.startswith("refs/") or ref_exists(repo, f"refs/tags/{branch}", budget):
        return RefspecVerdict(Finding.UNKNOWN, f"push-plan：目的端 {one_line(dst)} 不是可比對的分支")
    tracking = resolve_commit(repo, f"refs/remotes/{remote}/{branch}", budget)
    if tracking is None:
        tracking_ref = one_line(f"refs/remotes/{remote}/{branch}")
        return RefspecVerdict(Finding.UNKNOWN, f"push-plan：沒有 {tracking_ref}（新分支或首推），無法比對快照")
    src_commit = resolve_commit(repo, src, budget)
    if src_commit == tracking:
        return None
    if src_commit is None:
        return push_plan_verdict(repo, remote, branch, src, budget)
    if is_mvp(repo, src_commit, budget):
        return None
    local = resolve_commit(repo, f"refs/heads/{branch}", budget)
    if local is None:
        return unverifiable_push(repo, remote, branch, src_commit, tracking, f"目的端沒有本地分支 {one_line(branch)}", budget)
    if src_commit != local:
        return unverifiable_push(repo, remote, branch, src_commit, tracking,
                                 f"改名推送（src {one_line(src)} 不是本地 {one_line(branch)}）", budget)
    return push_plan_verdict(repo, remote, branch, src_commit, budget)


class PhaseResult(NamedTuple):
    denial: Optional[str]
    notes: list
    unknown: bool
    blocked_by: Optional[Finding] = None
    timed_out: bool = False


def push_plan_phase(repo, remote, pairs, budget):
    """任何例外都落到 unknown。"""
    try:
        if remote is None:
            return PhaseResult(None, ["push-plan：沒指定 remote，無法比對快照"], True)
        notes, unknown = [], False
        for src, dst in pairs or [("HEAD", "HEAD")]:
            verdict = refspec_verdict(repo, remote, src, dst, budget)
            if verdict and verdict.finding in (Finding.CHANGED, Finding.NO_SNAPSHOT):
                return PhaseResult(verdict.text, notes, unknown, verdict.finding)
            notes += [verdict.text] if verdict else []
            unknown = unknown or bool(verdict and verdict.finding is Finding.UNKNOWN)
        return PhaseResult(None, notes, unknown)
    except Exception as exc:
        return PhaseResult(None, [f"push-plan 無法判定（{error_summary(exc)}）"], True)


def gate_evidence_phase(repo, remote, refs, budget, *, cap):
    """任何例外都落到 unknown。"""
    notes, unknown = [], False
    try:
        for ref in refs or [None]:
            argv = [sys.executable, "-I", GATE, "check", "--repo", repo] + (["--ref", ref] if ref else []) + \
                   (["--remote", remote] if remote else [])
            p = run_cli(argv, budget, cap=cap)
            out = p.stdout.strip()
            if p.returncode == 1 and out:
                return PhaseResult(out, notes, unknown)
            unknown = unknown or p.returncode != 0
            notes += [out] if out else []
    except Exception as exc:
        return PhaseResult(None, notes + [f"gate-evidence 無法判定（{error_summary(exc)}）"], True, timed_out=is_timeout(exc))
    return PhaseResult(None, notes, unknown)


class PushVerdict(NamedTuple):
    status: Evidence
    next_step: str
    lines: list
    approvable: bool = False
    headline: str = PUSH_HEADLINE


def is_timeout(exc):
    return isinstance(exc, (subprocess.TimeoutExpired, BudgetExhausted))


def test_site_record(repo, src, branch, policy, budget):
    """紀錄齊全回 None。policy 有 regression 才查回歸組，值不是字串會在組指令時丟例外。"""
    wanted = ["--regression", policy["regression"]] if "regression" in policy else []
    p = run_cli([sys.executable, "-I", VERIFY_RUN, "--check-record", "--repo", repo, "--ref", src, *wanted], budget)
    if p.returncode == 1:
        return PhaseResult(f"測試站閘門：{one_line(src)} 沒有 verify-run 通過紀錄，不能推到測試站 {one_line(branch)}。"
                           "在這個版本的乾淨 checkout（不能有未追蹤檔，否則印 NOT_RECORDED）跑 "
                           "`verify-run --repo <checkout> --record`", [], False)
    if p.returncode == E2E_MISSING_EXIT:
        return PhaseResult(f"測試站閘門：{one_line(src)} 沒有回歸組 {one_line(wanted[-1])} 的通過紀錄，不能推到測試站 {one_line(branch)}。"
                           f"在這個版本的乾淨 checkout 跑 `e2e-run --repo <checkout> --spec {one_line(wanted[-1])} --base-url <地端>`；"
                           "環境起不來才用 `e2e-run --repo <checkout> --waive '<原因>'` 並在回報列出", [], False)
    if p.returncode == 3 and wanted:
        return PhaseResult(f"測試站閘門：{one_line(branch)} 要求回歸組 {one_line(wanted[-1])}，但找不到這個 repo 的 verify.json"
                           "（key 取自主 checkout 資料夾名），查不了紀錄", [], False)
    if p.returncode not in (0, 3):
        return PhaseResult(None, [f"測試站閘門無法判定（verify-run exit {p.returncode}）：{cli_output(p)}"], True)
    return None


def test_site_phase(target, budget):
    """任何例外都落到 unknown。"""
    try:
        for src, dst in (target.pairs or [("HEAD", "HEAD")]) if target.remote else []:
            branch = destination_branch(target.repo, dst, budget)
            for policy in test_site_policies(target.repo, target.remote, branch, budget):
                result = test_site_record(target.repo, src, branch, policy, budget)
                if result:
                    return result
        return PhaseResult(None, [], False)
    except Exception as exc:
        return PhaseResult(None, [f"測試站閘門無法判定（{error_summary(exc)}）"], True, timed_out=is_timeout(exc))


def nonprod_verdict(evidence, record):
    phases = [evidence, record]
    denials = [phase.denial for phase in phases if phase.denial]
    if not denials and not any(phase.unknown for phase in phases):
        return None
    status = Evidence.MISSING if denials else Evidence.UNDECIDED
    if not denials and any(phase.timed_out for phase in phases):
        next_step = GATE_TIMEOUT_RETRY
    else:
        next_step = RECORD_FIRST if record.denial and not evidence.denial else EVIDENCE_FIRST
    return PushVerdict(status, next_step, denials + list(dict.fromkeys(evidence.notes + record.notes)),
                       headline=NONPROD_PUSH_HEADLINE)


def main_checkout_of(repo, budget):
    common = git_exit(repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"], budget, {0: True})[1]
    return os.path.dirname(common.rstrip("/"))


def snapshot_suggestion(repo, pairs, budget):
    placeholder = "~/.claude/bin/push-plan snapshot --repo <主checkout> --branch <分支>"
    if repo is None:
        return placeholder
    try:
        main = main_checkout_of(repo, budget)
        branches = [destination_branch(repo, dst, budget) for _, dst in pairs or [("HEAD", "HEAD")]]
    except Exception:
        return placeholder
    return " && ".join(f"~/.claude/bin/{snapshot_command(main, branch)}" for branch in dict.fromkeys(branches))


def snapshot_push_command(repo, remote, pairs, budget):
    """組不出來回 None。"""
    try:
        main = main_checkout_of(repo, budget)
        return " && ".join(push_command(main, one_line(remote), resolve_commit(repo, src, budget),
                                        one_line(destination_branch(repo, dst, budget)))
                           for src, dst in pairs or [("HEAD", "HEAD")])
    except Exception:
        return None


def push_gate(parsed, budget=None, forms=None):
    budget = budget or Budget(GATE_BUDGET)
    if PushForm.INDIRECT in (push_forms(parsed, budget) if forms is None else forms):
        return PushVerdict(Evidence.UNDECIDED, REWRITE_AS_PUSH, [INDIRECT_PUSH])
    if removes_source_branch(parsed):
        return refused_push(REMOVE_SOURCE_BRANCH_DENIAL, REMOVE_SOURCE_BRANCH_NEXT_STEP)
    release = owner_release_push(parsed.cmd)
    if release:
        mike_step = mike_runs(mike_command(parsed.cmd, parsed.cwd))
        if release.deleted is not None and deletes_production(release, budget):
            return refused_push(PROD_DELETE_HEADLINE, mike_step)
        return refused_push(OWNER_RELEASE_HEADLINE, mike_step, approvable=True)
    return refspec_push_gate(parsed, budget)


def refused_push(headline, next_step, *details, approvable=False):
    return PushVerdict(Evidence.SKIPPED, next_step, list(details), approvable, headline)


def refspec_push_gate(parsed, budget):
    try:
        target = push_target(parsed)
    except Exception:
        target = None
    if target is None:
        return PushVerdict(Evidence.UNDECIDED, SNAPSHOT_FIRST.format(snapshot_suggestion(None, [], budget)),
                           [NON_SIMPLE_PUSH])
    production = production_push(parsed.cmd, budget)
    tag_reason = None if production else tag_source_reason(nonprod_shape(parsed.cmd), budget)
    if tag_reason:
        return refused_push(TAG_SOURCE_DENIAL, mike_runs(mike_command(parsed.cmd, parsed.cwd)), tag_reason)
    record = test_site_phase(target, budget)
    evidence = gate_evidence_phase(target.repo, target.remote, [src for src, _ in target.pairs], budget,
                                   cap=CLI_TIMEOUT if production else None)
    if not production:
        return nonprod_verdict(evidence, record)
    plan = push_plan_phase(target.repo, target.remote, target.pairs, budget)
    denials = [d for d in (record.denial, evidence.denial, plan.denial) if d]
    status = Evidence.MISSING if denials else Evidence.UNDECIDED if record.unknown or evidence.unknown or plan.unknown \
        else Evidence.COMPLETE
    lines = denials + list(dict.fromkeys(record.notes + evidence.notes + plan.notes))
    if record.denial:
        return PushVerdict(status, RECORD_FIRST, lines)
    if status is Evidence.COMPLETE:
        command = snapshot_push_command(target.repo, target.remote, target.pairs, budget)
        if command:
            return PushVerdict(status, mike_runs(command), lines, True)
    if plan.blocked_by is Finding.CHANGED:
        return PushVerdict(status, REPORT_DIFF_FIRST, lines)
    if status is Evidence.COMPLETE or plan.blocked_by or plan.unknown:
        return PushVerdict(status, SNAPSHOT_FIRST.format(snapshot_suggestion(target.repo, target.pairs, budget)), lines)
    return PushVerdict(status, EVIDENCE_FIRST, lines)


def has_flag(args, flags):
    """args 含 flags 之一（含 =值 與 git 接受的縮寫，`--pretty` 不算 `--pre`）。裸 `--` 不算。"""
    names = [a.split("=", 1)[0] for a in args if a.startswith("--") and a != "--"]
    return any(f.startswith(n) for n in names for f in flags)


def adds_everything(args):
    return has_flag(args, ("--all", "--update", "--no-ignore-removal")) or \
        any(set(os.path.normpath(a).split("/")) <= {".", ".."} or re.match(r":|-[A-Za-z0-9]*[Au][A-Za-z0-9]*$", a) for a in args)


def readonly_segment(tokens):
    head, args = (tokens[0], tokens[1:]) if tokens else ("", [])
    if head == "git":
        args = args[2:] if args[:1] == ["-C"] else args
        opens_editor = args[:1] in (["add"], ["commit"]) and \
            any(re.fullmatch(r"-[A-Za-z0-9]*e[A-Za-z0-9]*", a) for a in args[1:])
        no_message = args[:1] == ["commit"] and not any(  # 只看 `--` 前；-cmain、-tmpl 的 m 是值不是旗標
            re.match(r"-[aiopqsvnz]*[mF]|--message|--file", a) for a in args[1:(args + ["--"]).index("--", 1)])
        return bool(args) and args[0] in READONLY_GIT and not opens_editor and not no_message and \
            not (args[0] == "add" and adds_everything(args[1:]))
    if head == "nginx":
        return args == ["-t"]
    return head in READONLY_CMDS or records_gate_evidence(tokens)


def records_gate_evidence(words):
    return bool(words) and words[0] in GATE_CLIS and words[1:2] in (["record"], ["check"])


def simple_readonly(cmd):
    """每一段都是唯讀指令才回 True；只用來免除寫入／migration 判定與 nginx 的 ask。
    黑名單看全部 token：引號裡的 `|` 與真管線切出來一樣，分段判定會被 `'|'` 騙過。"""
    try:
        if len(cmd) > MAX_CMD or re.search(r"[{}*?\[\]\\\r]", cmd):  # shell 會展開、shlex 不會
            return False
        if re.search(r"""['"]\||\|['"]|['"]~|~['"]|\s#""", cmd):  # 引號裡的 | 和 ~ 與真的切出來一樣；# 後是註解
            return False
        plain = plain_tokens(cmd)
        if plain is None or any(is_punct(t) and t != "|" for t in plain.tokens) or \
                has_flag(plain.tokens, READONLY_BAD_FLAGS):
            return False
        segments = [[]]
        for token in plain.tokens:
            segments.append([]) if token == "|" else segments[-1].append(token)
        return all(readonly_segment(s) for s in segments)
    except Exception:
        return False


def is_claude_home(cwd):
    return bool(cwd) and os.path.realpath(cwd) == os.path.realpath(CLAUDE_HOME)


def nested_tokens(cmd, depth=NESTING_DEPTH):
    tokens = shell_tokens(cmd)
    if tokens is None:
        return None
    expanded = []
    for token in tokens:
        if not re.search(r"\s", token):
            expanded.append(token)
            continue
        inner = nested_tokens(token, depth - 1) if depth else None
        if inner is None:
            return None
        expanded += inner
    return expanded


def unwrap_substitution(token):
    return re.sub(r"^[$(`\"']+|[)`\"']+$", "", re.sub(r"^\w+=", "", token))


def runs_in_order(args, first, second):
    return first in args and second in args[args.index(first) + 1:]


def supabase_mutates(cmd):
    tokens = nested_tokens(cmd)
    if tokens is None:
        return "supabase" in re.sub(r"[\"'\\]", "", cmd).lower()
    words = [unwrap_substitution(t).lower() for t in tokens]
    end = 0
    for start, word in enumerate(words):
        if start < end or not SUPABASE_BIN.fullmatch(os.path.basename(word)):
            continue
        end = next((i for i in range(start + 1, len(words)) if words[i] and set(words[i]) <= set(";&|")), len(words))
        segment = words[start + 1:end]
        args = [w for w in segment if w and not w.startswith("-") and not is_punct(w)]
        mutating = SUPABASE_MUTATING - ({("db", "pull")} if "--declarative" in segment else set())
        if any(runs_in_order(args, first, second) for first, second in mutating):
            return True
    return False


def supabase_text(text):
    return bool(SUPABASE_DB_PUSH.search(text)) or supabase_mutates(text)


def migration_text(text):
    return bool(re.search(r"\b(migrate|alembic|flyway|goose)\b", text, re.IGNORECASE) or supabase_text(text) or
                (re.search(r"\b(psql|mysql|mariadb)\b", text, re.IGNORECASE) and MIGRATION_PATH.search(text)))


class Heredoc(NamedTuple):
    receiver: str
    body: str
    scanned: bool
    expands: bool
    evaluated: bool
    runs_here: bool
    substituted: bool = False


class Heredocs(NamedTuple):
    bare: str
    scan: str
    fed: list


class Head(NamedTuple):
    name: str
    runs_here: bool


def command_head(text):
    """一句未切完的指令（heredoc 運算子之前）的指令頭：賦值、保留字與轉交指令剝掉後的第一個字。轉交指令把之後的字串
    當指令列執行（watch、ssh、`env -S`、`flock -c`）時視同 sh；runs_here 沿用剝掉的轉交指令。"""
    words = [w for w in (w.strip("(\"'") for w in text.split()) if w]
    unwrapped = unwrap(words, None)
    if unwrapped.words:
        return Head(command_name(unwrapped.words[0]), unwrapped.runs_here)
    return Head("sh" if unwrapped.forwarded is not None else "", unwrapped.runs_here)


class Context(NamedTuple):
    plain: bool
    starts: list


def contexts_at(text, positions, start=0, nesting=0, starts=(0,), quote=None):
    """一次掃描回答多個位置：該格是否會被 shell 當成語法（引號外、不在註解裡），以及由外到內包住它的各層命令替換
    內文起點。巢狀超過 MAX_SUBSTITUTION_NESTING 層的位置一律不算語法。"""
    result, pending = {}, sorted(set(positions))
    if nesting > MAX_SUBSTITUTION_NESTING:
        return {p: Context(False, list(starts)) for p in pending}
    for piece in ShellScan(text, start, nesting, quote):
        while pending and pending[0] < piece.start:
            result[pending.pop(0)] = Context(False, list(starts))
        if not pending:
            break
        if piece.kind is Live.SUBSTITUTION:
            inner = [p for p in pending if p < piece.end]
            if inner:
                result.update(contexts_at(text[:piece.end], inner, piece.start, nesting + 1, starts + (piece.start,)))
                pending = pending[len(inner):]
        elif pending[0] == piece.start:
            result[pending.pop(0)] = Context(piece.kind is Live.PLAIN, list(starts))
    result.update({p: Context(False, list(starts)) for p in pending})
    return result


class Receiver(NamedTuple):
    name: str
    evaluated: bool
    runs_here: bool


def heredoc_receiver(text, pos, starts):
    """接收 heredoc 內文的指令名；`git … "$(cat <<'EOF'` 的內文只流進 git，視同 git。`sh -c "$(cat <<E` 與
    `eval "$(cat <<E` 的內文會被當指令執行（evaluated）。任一層經 ssh／xargs／watch 轉交時內文不在本機執行。"""
    bounds = list(starts) + [pos]
    heads = [command_head(SUBSTITUTION_OPENER.sub("", re.split(r"[;&|\n]", text[bounds[i]:bounds[i + 1]])[-1]))
             for i in range(len(starts))]
    names = [head.name for head in heads]
    runs_here = all(head.runs_here for head in heads)
    if names[0] == "git" and all(name == "cat" for name in names[1:]):
        return Receiver("git", False, runs_here)
    return Receiver(names[-1], len(names) > 1 and names[-1] == "cat" and names[-2] in SCRIPT_EVALUATORS, runs_here)


def heredocs(cmd):
    """bare 去掉所有 heredoc 內文；scan 只去掉不展開且只流進 git 的內文。缺結尾分隔行時內文吃到指令結尾，同 shell。
    `<<` 的語境接著上一行結尾的引號狀態掃；結尾在命令替換或續行裡時，從上一個可接續的行重掃。"""
    lines, bare, scan, fed, i, chunk_start, chunk_quote = cmd.split("\n"), [], [], [], 0, 0, None
    while i < len(lines):
        line = lines[i]
        bare.append(line)
        scan.append(line)
        i += 1
        matches = list(HEREDOC.finditer(line)) if "<<" in line else []
        chunk = "\n".join(bare[chunk_start:])
        offset = len(chunk) - len(line)
        contexts = contexts_at(chunk, [offset + m.start() for m in matches], quote=chunk_quote) if matches else {}
        for match in matches:
            context = contexts[offset + match.start()]
            if not context.plain:
                continue
            body = []
            while i < len(lines) and (lines[i].lstrip("\t") if match.group(1) else lines[i]) != match.group(3):
                body.append(lines[i])
                i += 1
            i += 1
            body_text = "\n".join(body)
            receiver = heredoc_receiver(chunk, offset + match.start(), context.starts)
            scanned = receiver.name != "git" or (not match.group(2) and bool(re.search(r"\$\(|`", body_text)))
            scan += body if scanned else []
            fed.append(Heredoc(receiver.name, body_text, scanned, not match.group(2), receiver.evaluated, receiver.runs_here,
                               len(context.starts) > 1))
        end = scan_end(chunk, chunk_quote)
        if end.resumable:
            chunk_start, chunk_quote = len(bare), end.quote
    return Heredocs(strip_comments("\n".join(bare)), "\n".join(scan), fed)


class Redirect(NamedTuple):
    op: str
    target: str


class Segment(NamedTuple):
    cwd: Optional[str]
    assigns: dict
    words: list
    redirects: list
    source: str
    forwarded: Optional[str]
    nested: bool = False
    runs_here: bool = True
    wrapped: bool = False
    chdirs: tuple = ()
    entered: tuple = ()
    cwds: tuple = ()
    piped: bool = False


def resolve_word(word, base):
    """`~`、`$HOME` 一律展開；含其他變數、反引號、`{}` 或會展開的大括號、相對路徑缺 base → None。不做 normpath：`..` 交給
    realpath。"""
    if TILDE_FORM.match(word):
        return None
    expanded = os.path.expanduser(re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", "~", word))
    if re.search(r"[$`]|\{\}", expanded) or brace_expansions(word) != (word,):
        return None
    path = expanded if os.path.isabs(expanded) else os.path.join(base, expanded) if base else None
    return path.rstrip("/") or "/" if path else None


def resolve_directory(word, base):
    """cd 與 `-C` 這類目錄目標：glob 判不出（shell 展開後才知道進哪裡）。"""
    return None if glob.has_magic(word) else resolve_word(word, base)


class BraceUndetermined(Exception):
    pass


def closing_brace(word, start):
    depth = 0
    for i in range(start, len(word)):
        depth += BRACE_DEPTH.get(word[i], 0)
        if depth == 0:
            return i
    return None


def top_level_alternatives(body):
    parts, depth, start = [], 0, 0
    for i, char in enumerate(body):
        depth += BRACE_DEPTH.get(char, 0)
        if char == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    return parts + [body[start:]] if parts else None


def brace_sequence(body):
    """`{x..y[..n]}`：兩端都是整數照數字展開；兩端都是單一字元照 zsh 以字元碼展開（含 `{l..9}` 這類混合）；其他含 `..`
    的形狀認不得，判不出。"""
    if ".." not in body:
        return None
    found = BRACE_SEQUENCE.fullmatch(body)
    if not found:
        raise BraceUndetermined
    first, last = found.group(1), found.group(2)
    numeric = all(re.fullmatch(r"-?\d+", s) for s in (first, last))
    if not numeric and (len(first) != 1 or len(last) != 1):
        raise BraceUndetermined
    start, stop = (int(first), int(last)) if numeric else (ord(first), ord(last))
    step = abs(int(found.group(3) or 1)) or 1
    if abs(stop - start) // step >= BRACE_LIMIT:
        raise BraceUndetermined
    direction = step if stop >= start else -step
    values = range(start, stop + (1 if direction > 0 else -1), direction)
    if not numeric:
        return [chr(v) for v in values]
    width = max(len(first), len(last)) if any(re.match(r"-?0\d", s) for s in (first, last)) else 0
    return [str(v).zfill(width) for v in values]


def first_expansion(word):
    for start in (i for i, char in enumerate(word) if char == "{" and word[i - 1:i] != "$"):
        end = closing_brace(word, start)
        body = word[start + 1:end] if end is not None else ""
        choices = end is not None and (top_level_alternatives(body) or brace_sequence(body))
        if choices:
            return [word[:start] + choice + word[end + 1:] for choice in choices]
    return None


@functools.lru_cache(maxsize=1024)
def brace_expansions(word):
    """shell 的大括號展開（`{a,b}`、`{x..y[..n]}`，可巢狀），回 tuple；結果超過 BRACE_LIMIT 個、字太長、大括號太多或
    認不得的範圍 → None（判不出）。shlex 已去掉引號，引號內的大括號也照展開（只會多判）。"""
    if "{" not in word:
        return (word,)
    if len(word) > BRACE_WORD_LIMIT or word.count("{") > BRACE_LIMIT:
        return None
    pending, done = [word], []
    try:
        while pending:
            current = pending.pop()
            expanded = first_expansion(current)
            pending += expanded or []
            done += [] if expanded else [current]
            if len(pending) + len(done) > BRACE_LIMIT:
                return None
    except BraceUndetermined:
        return None
    return tuple(done)


def quote_word(word):
    return word if SAFE_WORD.fullmatch(word) else shlex.quote(word)


class Options(NamedTuple):
    found: list
    rest: list


def option_of(word, spec):
    """(選項名, 有沒有黏著值, 值)。短選項照 getopt 逐字看：第一個要值的字母之後都是它的值。"""
    if word.startswith("--"):
        name, has_value, value = word.partition("=")
        full = [option for option in spec.value_options if option.startswith(name)] if spec.abbreviates else []
        return full[0] if name not in spec.value_options and len(full) == 1 else name, bool(has_value), value
    if word in spec.value_options:
        return word, False, ""
    taking = next((i for i, letter in enumerate(word[1:], 1) if "-" + letter in spec.value_options), None)
    if taking is None:
        return word, False, ""
    return "-" + word[taking], len(word) > taking + 1, word[taking + 1:]


def split_options(words, spec):
    found, i = [], 0
    while i < len(words) and words[i].startswith("-") and (words[i] != "-" or spec.dash_is_option):
        if words[i] == "--":
            return Options(found, words[i + 1:])
        name, has_value, value = option_of(words[i], spec)
        if not has_value and name in spec.value_options:
            value, i = (words[i + 1] if i + 1 < len(words) else ""), i + 1
        found.append((name, value))
        i += 1
    return Options(found, words[i:])


class Unwrapped(NamedTuple):
    assigns: dict
    words: list
    forwarded: Optional[str]
    cwd: Optional[str]
    runs_here: bool
    wrapped: bool
    chdirs: tuple = ()


def unwrap(words, cwd):
    """段首的保留字、賦值與轉交指令剝掉；轉交指令的換目錄選項更新工作目錄，`env -S` 的字串拆開接回指令前，ssh／watch
    的字串另判。
    轉交指令名不分大小寫（macOS 檔案系統不分大小寫）；大小寫不同的寫法找到的是 PATH 上的外部程式而非 builtin，之後的
    指令不在本 shell 跑（runs_here=False）。wrapped：剝過任何轉交指令。"""
    assigns, forwarded, runs_here, wrapped, chdirs = {}, None, True, False, ()
    while words:
        if words[0] in RESERVED_HEADS:
            words = words[1:]
            continue
        assignment = ASSIGNMENT.fullmatch(words[0])
        if assignment:
            assigns[assignment["name"]] = assignment["value"]
            words = words[1:]
            continue
        forwarder = os.path.basename(words[0])
        spec = FORWARDERS.get(command_name(words[0]))
        if spec is None:
            break
        options = split_options(words[1:], spec)
        found, rest = options.found, options.rest
        if spec.subcommands:
            if rest[:1] not in [[name] for name in spec.subcommands]:
                break
            after = split_options(rest[1:], spec)
            found, rest = found + after.found, after.rest
        split = []
        for name, value in found:
            if name in spec.chdir_options:
                cwd = resolve_directory(value, cwd) if value else None
                chdirs += (value,)
            if name in spec.script_options:
                forwarded = value
            if name in spec.split_options:
                tokens = shell_tokens(value)
                split += tokens if tokens is not None else []
                forwarded = forwarded if tokens is not None else value
        words = rest[spec.positionals:]
        words = words[1:] if words[:1] == ["--"] else words
        words = [forwarder] + split + words if split else words
        runs_here = runs_here and spec.runs_here and forwarder in FORWARDERS
        wrapped = True
        if spec.command_flag and words[:1] == [spec.command_flag]:
            return Unwrapped(assigns, [], words[1] if len(words) > 1 else "", cwd, runs_here, wrapped, chdirs)
        if spec.through_shell:
            forwarded = " ".join(words)
    return Unwrapped(assigns, words, forwarded, cwd, runs_here, wrapped, chdirs)


def without_reserved(tokens):
    i = next((i for i, t in enumerate(tokens) if t not in RESERVED_HEADS), len(tokens))
    return tokens[i:]


def make_segment(cwd, tokens, runs_here=True):
    words, redirects, rest = [], [], list(tokens)
    while rest:
        token = rest.pop(0)
        if not (is_punct(token) and set(token) & set("<>")):
            words.append(token)
            continue
        target = rest.pop(0) if rest and not is_punct(rest[0]) else ""
        if words and words[-1].isdigit():
            words.pop()
        redirects.append(Redirect(token, target))
    spoken = without_reserved(tokens)
    source = " ".join(t if is_punct(t) else ESCAPED_SOURCE.get(t) or quote_word(t) for t in spoken)
    unwrapped = unwrap(words, cwd)
    return Segment(unwrapped.cwd, unwrapped.assigns, unwrapped.words, redirects, source, unwrapped.forwarded,
                   runs_here=runs_here and unwrapped.runs_here, wrapped=unwrapped.wrapped,
                   chdirs=unwrapped.chdirs)


def command_name(word):
    """走 PATH 找的外部指令：macOS 檔案系統不分大小寫，`GIT`、`/usr/bin/Git` 都是 git；zsh 的 `=git` 展開成 git 的路徑。"""
    return os.path.basename(word[1:] if word.startswith("=") else word).casefold()


def head_of(segment):
    return command_name(segment.words[0].lstrip("`")) if segment.words else ""


def changes_directory(segment):
    """只有本 shell 的 builtin 會換目錄：`CD`、`/usr/bin/cd` 是外部程式，跑完目錄不變。"""
    return bool(segment.words) and segment.words[0] in CD_HEADS


def blind_cd(segment):
    """轉交指令之後的 cd：`command`／`builtin`／`time` 會換目錄、`env`／`sudo` 不會，不逐一判，一律當目錄判不出。"""
    return changes_directory(segment) and segment.wrapped


def searches_cdpath(target):
    return not CDPATH_EXEMPT.match(target)


def cd_operands(segment):
    args = segment.words[1:]
    while args and CD_OPTION.fullmatch(args[0]):
        args = args[1:]
    return args[1:] if args[:1] == ["--"] else args


def directory_after(segment, cdpath):
    if not changes_directory(segment):
        return segment.cwd
    target = cd_target(segment, cdpath)
    return None if target is None else resolve_directory(target, segment.cwd)


def is_separator(token):
    return bool(token) and set(token) <= set("();|&\n")


def split_operators(token):
    """shlex 把相鄰的運算子併成一個 token（`;>`、`&&<`、換行接 `>&`）；拆回分隔字與重導，連續的分隔字仍併在一起。"""
    if not set(token) & set("<>") or not set(token) <= set("();<>|&\n"):
        return [token]
    parts = []
    for operator in SHELL_OPERATOR.findall(token):
        if parts and is_separator(parts[-1]) and is_separator(operator):
            parts[-1] += operator
        else:
            parts.append(operator)
    return parts


def is_statement_separator(token):
    return token == "||" or (bool(token) and set(token) <= set(";&\n"))


class Split(NamedTuple):
    segments: list
    separators: list


def split_segments(cmd, cwd, separator=is_separator, cdpath=False):
    """切段並追 cd；shlex 切不開回 None。separators[i] 是 segments[i] 之後的分隔字。"""
    tokens = shell_tokens(escape_punctuation(cmd.replace("\\\n", "")), newline_separates=True)
    if tokens is None:
        return None
    here = resolve_word(cwd, None) if cwd else None
    segments, separators, current = [], [], []
    for token in [part for token in tokens for part in split_operators(token)] + [";"]:
        if not separator(token):
            current.append(token)
            continue
        if current:
            segment = make_segment(here, current)
            segments.append(segment)
            separators.append(token)
            here = directory_after(segment, cdpath)
        elif separators:
            separators[-1] += token
        current = []
    piped = [s._replace(piped=bool(PIPE_OPERATOR.search(sep))) for s, sep in zip(segments, separators)]
    return Split(piped, separators[:-1])


def pipelines(cmd):
    """以 `;`、`&&`、`||`、換行切句，管線與括號留在句內；每句拆成管線各段。"""
    split = split_segments(cmd, None, is_statement_separator)
    if split is None:
        return None
    tokens_of = [shell_tokens(s.source, newline_separates=True) or [] for s in split.segments]
    found = []
    for tokens in tokens_of:
        parts, current = [], []
        for token in tokens + ["|"]:
            if token in ("|", "|&"):
                parts += [make_segment(None, current)] if current else []
                current = []
            else:
                current.append(token)
        found.append(parts)
    return found


def find_names(words):
    return [re.sub(r"[*?\[\]]", "", words[i + 1]) for i, word in enumerate(words[:-1]) if word in FIND_NAME_TESTS]


def exec_clauses(words):
    """每個 `-exec` 類子句各自截到 `+`、跳脫的 `;`（ESCAPED_SEMICOLON）或下一個子句。"""
    clauses, current = [], None
    for word in words:
        if word in FIND_EXEC:
            clauses += [current] if current else []
            current = []
        elif current is not None and word in ("+", ESCAPED_SEMICOLON):
            clauses += [current] if current else []
            current = None
        elif current is not None:
            current.append(word)
    return clauses + ([current] if current else [])


def exec_segments(segment, names):
    """`{}` 換成 `-name` 類條件去掉萬用字元後的字，讓來源檔名也進判定。"""
    return [make_segment(segment.cwd, [" ".join(names) if w == "{}" and names else w for w in clause], runs_here=False)
            for clause in exec_clauses(segment.words)]


def expand_all_top(segments):
    """find 的每個 `-exec` 子句另成一段（轉交執行，不當本機指令交給 Mike）。"""
    return [found for segment in segments for found in
            [segment] + (exec_segments(segment, find_names(segment.words)) if head_of(segment) == "find" else [])]


def escape_punctuation(text):
    """引號外、自成一字的 `\\;`、`';'`、`\\(`、`\\)` 等換成佔位字：shlex 會把它們切成分隔字，find 的子句與
    分組就斷掉了。"""
    candidates = [m for m in ESCAPED_WORD.finditer(text)]
    outside = contexts_at(text, [m.start() - 1 for m in candidates if m.start()]) if candidates else {}
    kept, resume = [], 0
    for match in candidates:
        if match.start() and not outside[match.start() - 1].plain:
            continue
        kept.append(text[resume:match.start()] + ESCAPED_PLACEHOLDERS[match.group(1).strip("\\'\"")])
        resume = match.end()
    return "".join(kept) + text[resume:]


class Live(enum.Enum):
    PLAIN = enum.auto()
    QUOTED = enum.auto()
    COMMENT = enum.auto()
    SUBSTITUTION = enum.auto()


class Piece(NamedTuple):
    kind: Live
    start: int
    end: int


class ShellScan:
    """依 shell 引號規則切出會被 shell 解讀的片段：引號外與雙引號內的字元、`#` 註解、`$(…)`、反引號與引號外
    `<(…)`／`>(…)` 的內文。單引號與 `$'…'` 內、被反斜線跳脫的字元不產出。quote 是起始的引號狀態，走完後是結尾的。"""

    def __init__(self, text, start=0, depth=0, quote=None):
        self.text, self.start, self.depth, self.quote = text, start, depth, quote

    def __iter__(self):
        self.quote = yield from self.pieces()

    def pieces(self):
        text, depth, quote, i = self.text, self.depth, self.quote, self.start
        while i < len(text):
            c = text[i]
            if quote in ("'", "$'"):
                i += 2 if quote == "$'" and c == "\\" else 1
                quote = None if c == "'" else quote
                continue
            if c == "\\":
                i += 2
                continue
            if text.startswith("$(", i):
                end = closing_paren(text, i + 2, depth + 1)
                yield Piece(Live.SUBSTITUTION, i + 2, end)
                i = end + 1
                continue
            if c == "`":
                end = closing_backtick(text, i + 1)
                yield Piece(Live.SUBSTITUTION, i + 1, end)
                i = end + 1
                continue
            if quote == '"':
                if c != '"':
                    yield Piece(Live.QUOTED, i, i + 1)
                quote = None if c == '"' else quote
                i += 1
                continue
            if c == "$" and text[i + 1:i + 2] == "'":
                quote, i = "$'", i + 2
                continue
            if c in "'\"":
                quote, i = c, i + 1
                continue
            if text.startswith(("<(", ">("), i):
                end = closing_paren(text, i + 2, depth + 1)
                yield Piece(Live.SUBSTITUTION, i + 2, end)
                i = end + 1
                continue
            if c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
                end = text.find("\n", i)
                end = len(text) if end == -1 else end
                yield Piece(Live.COMMENT, i, end)
                i = end
                continue
            yield Piece(Live.PLAIN, i, i + 1)
            i += 1
        return quote


class ScanEnd(NamedTuple):
    quote: Optional[str]
    resumable: bool


def scan_end(text, quote=None):
    """text 走完後的引號狀態；結尾在命令替換或續行裡就不能從下一行接著掃（resumable=False）。"""
    if text.endswith("\\"):
        return ScanEnd(quote, False)
    scan = ShellScan(text, quote=quote)
    pieces = list(scan)
    open_substitution = any(p.kind is Live.SUBSTITUTION and p.end >= len(text) for p in pieces)
    return ScanEnd(scan.quote, not open_substitution)


def closing_paren(text, start, nesting):
    """從 `$(` 之後找配對的 `)`；引號、註解與內層替換裡的括號不算。未閉合或巢狀過深回 len(text)。"""
    if nesting > MAX_SUBSTITUTION_NESTING:
        return len(text)
    depth = 1
    for piece in ShellScan(text, start, nesting):
        if piece.kind is Live.PLAIN:
            depth += {"(": 1, ")": -1}.get(text[piece.start], 0)
            if depth == 0:
                return piece.start
    return len(text)


def closing_backtick(text, start):
    i = start
    while i < len(text):
        if text[i] == "`":
            return i
        i += 2 if text[i] == "\\" else 1
    return len(text)


def substitutions(text):
    """原始指令裡會被 shell 執行的 `$(…)` 與反引號內文。"""
    return [text[p.start:p.end] for p in ShellScan(text) if p.kind is Live.SUBSTITUTION]


def strip_comments(text):
    """去掉 shell 註解（引號外、字首的 `#` 到行尾），保留換行。"""
    kept, resume = [], 0
    for piece in ShellScan(text):
        if piece.kind is Live.COMMENT:
            kept.append(text[resume:piece.start])
            resume = piece.end
    return "".join(kept) + text[resume:]


class Script(NamedTuple):
    text: str
    cwd: Optional[str]
    runs_here: bool
    chdirs: tuple = ()


def nested_scripts(segment):
    head, args = head_of(segment), segment.words[1:]
    scripts = [Script(segment.forwarded, segment.cwd, False)] if segment.forwarded else []
    if head == "eval":
        scripts.append(Script(" ".join(args), segment.cwd, segment.runs_here))
    if head == "trap":
        scripts += [Script(text, segment.cwd, segment.runs_here) for text in [arg for arg in args if arg != "--"][:1]]
    if head in SHELLS:
        scripts += [Script(args[i + 1], segment.cwd, segment.runs_here, segment.chdirs)
                    for i, arg in enumerate(args[:-1]) if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg)]
    return scripts


def reads_stdin_script(segment):
    """不帶 `-c` 與腳本檔的 shell（含 `bash -s`、`bash -`、`sh -x`）從 stdin 讀指令。"""
    args = segment.words[1:]
    return head_of(segment) in SHELLS and all(a.startswith("-") for a in args) and \
        not any(re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a) for a in args)


def piped_scripts(split, parts):
    """`echo '…' | sh`、`cat <<'E' | sh` 這類把字串或 heredoc 餵進 shell 的管線。"""
    scripts = []
    for i, sep in enumerate(split.separators):
        feeder, shell = split.segments[i], split.segments[i + 1]
        if sep not in ("|", "|&") or not reads_stdin_script(shell):
            continue
        if head_of(feeder) in ("echo", "printf"):
            text = re.sub(r"\\n", "\n", " ".join(feeder.words[1:]))
            scripts.append(Script(text, feeder.cwd, feeder.runs_here))
        if head_of(feeder) == "cat" and any("<<" in r.op for r in feeder.redirects):
            scripts += [Script(doc.body, feeder.cwd, feeder.runs_here) for doc in parts.fed if doc.receiver == "cat"]
    return scripts


class Expansion(NamedTuple):
    top: list
    separators: list
    segments: list
    opaque: list


def segments_of(parts, cwd, depth, cdpath):
    """所有段（含遞迴展開）；本層切不開回 None。內層切不開或超過深度的腳本收進 opaque，改看字面。"""
    split = split_segments(parts.bare, cwd, cdpath=cdpath)
    if split is None:
        return None
    found = expand_all_top(split.segments)
    here = resolve_word(cwd, None) if cwd else None
    substituted_cwd = here if all(segment.cwd == here for segment in split.segments) else None
    expanded = [parts.bare] + [doc.body for doc in parts.fed if doc.expands]
    nested = [script for segment in found for script in nested_scripts(segment)] + piped_scripts(split, parts) + \
        [Script(inner, substituted_cwd, True) for text in expanded for inner in substitutions(text)] + \
        [Script(doc.body, cwd, doc.runs_here) for doc in parts.fed if doc.receiver in SHELLS or doc.evaluated]
    opaque = []
    for script in nested:
        inner = segments_of(heredocs(script.text), script.cwd, depth - 1, cdpath) if depth > 1 else None
        if inner is None:
            opaque.append(script.text)
            continue
        found += [s._replace(nested=True, runs_here=s.runs_here and script.runs_here, entered=script.chdirs + s.entered)
                  for s in inner.segments]
        opaque += inner.opaque
    return Expansion(split.segments, split.separators, found, opaque)


class Parsed(NamedTuple):
    cmd: str
    cwd: Optional[str]
    heredocs: Heredocs
    parsable: bool
    top: list
    separators: list
    segments: list
    pipelines: list
    single: bool
    opaque: list
    exported: dict
    reaches_main_checkout: bool = True


def parse(cmd, cwd):
    parts = heredocs(cmd)
    cdpath = mentions_cdpath(cmd)
    expansion = None if glob_paren(parts.bare) else segments_of(parts, cwd, NESTING_DEPTH, cdpath)
    if expansion is None:
        parsed = Parsed(cmd, cwd, parts, False, [], [], [], [], False, [parts.bare], {})
        return parsed._replace(reaches_main_checkout=may_reach_main_checkout(parsed))
    exported = exported_variables(expansion.segments)
    settled = settle_segments(expansion, cwd, cdpath, exported)
    top, segments = [settled[id(s)] for s in expansion.top], [settled[id(s)] for s in expansion.segments]
    single = "\n" not in cmd and len(top) == 1
    parsed = Parsed(cmd, cwd, parts, True, top, expansion.separators, segments, pipelines(parts.bare) or [], single,
                    expansion.opaque, exported)
    return parsed._replace(reaches_main_checkout=may_reach_main_checkout(parsed))


def may_reach_main_checkout(parsed):
    cwd = parsed.cwd
    if not cwd or inside_claude_checkout(cwd) or hints_main_checkout(parsed) or mentions_cdpath(parsed.cmd):
        return True
    if any(CD_WORD.search(text) or "-C" in text for text in parsed.opaque):
        return True
    reachable = reachable_directories(parsed)
    if reachable is None:
        return True
    return not all(stays_in_known_directories(segment, parsed, reachable) for segment in parsed.segments)


def hints_main_checkout(parsed):
    """字面提到主 checkout 只在會換掉本 shell 目錄或看不到內容的地方才算：子行程換不了本 shell 的目錄，位置類參數與 cd
    由 stays_in_known_directories 逐一解析，寫入目標由 target_kind 判。"""
    if not MAIN_CHECKOUT_TEXT.search(parsed.cmd):
        return False
    return not parsed.parsable or bool(parsed.opaque) or any(map(relocates_unseen, parsed.segments))


def relocates_unseen(segment):
    head = head_of(segment)
    if segment.forwarded is not None or head in UNSEEN_RELOCATORS or (segment.wrapped and "xargs" in segment.source) or \
            (head == "find" and any(word in FIND_EXEC for word in segment.words)):
        return True
    if not segment.words:
        return False
    if re.search(r"[$`]", segment.words[0]):
        return any(MAIN_CHECKOUT_TEXT.search(word) for word in segment.words[1:])
    return bool(MAIN_CHECKOUT_TEXT.search(segment.words[0])) and os.path.isdir(resolve_word(segment.words[0], None) or "/")


def reachable_directories(parsed):
    """本指令任何地方 cd 得到的所有目錄（變數與迴圈展開後）；判不出回 None。"""
    found = {resolve_word(parsed.cwd, None)}
    moves = [segment for segment in parsed.segments if changes_directory(segment)]
    for _ in range(2):
        for segment in moves:
            target = cd_target(segment, False)
            words = possible_words(target, segment, parsed) if target is not None else None
            if words is None:
                return None
            found |= {resolve_directory(word, base) for word in words for base in list(found)}
            if None in found or len(found) > REACHABLE_DIRECTORY_LIMIT:
                return None
    return found


def inside_claude_checkout(path):
    common = os.path.join(CLAUDE_HOME, ".git")
    if under_root(path, CLAUDE_HOME):
        return True
    here = os.path.realpath(path)
    while True:
        marker = os.path.join(here, ".git")
        if os.path.isdir(marker):
            return under_root(marker, common)
        if os.path.lexists(marker):
            return gitfile_points_into(marker, common)
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent


def gitfile_points_into(marker, common):
    try:
        with open(marker, encoding="utf-8") as handle:
            line = handle.readline().strip()
    except (OSError, UnicodeDecodeError):
        return True
    if not line.startswith("gitdir:"):
        return True
    return under_root(os.path.join(os.path.dirname(marker), line[len("gitdir:"):].strip()), common)


def stays_in_known_directories(segment, parsed, reachable):
    located = [segment.assigns[name] for name in GIT_LOCATION_ENV if name in segment.assigns]
    if not all(known_outside_directory(word, segment, parsed, reachable) for word in located):
        return False
    if not changes_directory(segment) and not LOCATOR_TEXT.search(segment.source):
        return True
    tokens = shell_tokens(segment.source)
    if tokens is None or (changes_directory(segment) and cd_target(segment, False) is None) or tokens.count("-C") > 1:
        return False
    locators = [token for previous, token in zip([""] + tokens, tokens) if previous in LOCATOR_OPTIONS] + \
        [value for name, has_value, value in (token.partition("=") for token in tokens)
         if has_value and name in LOCATOR_OPTIONS] + (cd_operands(segment) if changes_directory(segment) else [])
    return all(known_outside_directory(word, segment, parsed, reachable) for word in locators)


def known_outside_directory(word, segment, parsed, reachable):
    words = possible_words(word, segment, parsed)
    if words is None:
        return False
    directories = {resolve_directory(word, base) for word in words for base in reachable}
    return all(directory is not None and not inside_claude_checkout(directory) and
               not ("$" in word and under_root(CLAUDE_HOME, directory)) for directory in directories)


def possible_words(word, segment, parsed, depth=EXPANSION_DEPTH):
    """word 裡的變數換成所有可能值後的字；任一個判不出、展開後不是字面路徑或組合太多回 None。"""
    pending, done = [word], set()
    while pending:
        current = pending.pop()
        found = VARIABLE_REFERENCE.search(current)
        if found is None:
            home = re.sub(r"^~(?=/|$)", lambda _: os.path.expanduser("~"), current)
            if not LITERAL_PATH.fullmatch(home) or home.startswith(("-", "+")):
                return None
            done.add(home)
            continue
        values = variable_values(found.group(1) or found.group(2), segment, parsed, depth)
        if values is None or (found.group(2) and re.match(r":[A-Za-z]", current[found.end():])):
            return None
        pending += [current[:found.start()] + piece + current[found.end():]
                    for value in values for piece in {value, *value.split()}]
        if len(pending) + len(done) > VALUE_LIMIT:
            return None
    return done


def top_position(parsed, segment):
    return next((i for i, other in enumerate(parsed.top) if other is segment), None)


def binds_before_use(parsed, name, binder, user):
    """binder 的賦值在 user 之前一定執行過：前面沒有條件串接、條件區塊或函式；在 `for` 本體裡賦值的只算同一個本體內的使用。"""
    before, after = parsed.separators[:binder], parsed.separators[binder]
    loops = [i for i in range(binder) if parsed.top[i].words[:1] == ["for"]]
    preceding = re.split(rf"\b{re.escape(name)}=", parsed.heredocs.bare, maxsplit=1)[0]
    return binder < user and not any(set(separator) - {";", "\n"} for separator in before) and \
        not re.search(r"[|&]", re.sub(r"&&|\|\|", "", after)) and not CONDITIONAL_BLOCK.search(preceding) and \
        all(loop_end(parsed, i) < binder or user < loop_end(parsed, i) for i in loops)


def loop_end(parsed, start):
    """`for` 本體結尾 `done` 的位置，巢狀 `for` 配對計算；本體有 while／until 時提早結束（只會多判不出）。"""
    depth = 0
    for i in range(start, len(parsed.top)):
        words = parsed.top[i].words
        depth += bool(words) and words[0] in LOOP_OPENERS
        depth -= bool(words) and words[0] == "done"
        if depth == 0:
            return i
    return start


@functools.lru_cache(maxsize=256)
def rebound_unseen(name, bare):
    """賦值與單變數 `for` 以外會改到變數的寫法。"""
    word = rf"\b{re.escape(name)}\b"
    return bool(re.search(rf"\b(?:{VARIABLE_BINDERS})\b[^;&|\n]*{word}|\bprintf\s+-v\s*{word}|{word}\+=|"
                          rf"\bfor\s+\w+\s+(?!in\b)[^;\n]*{word}|(?:^|[;&|({{\n])\s*function\s", bare))


def variable_values(name, segment, parsed, depth):
    """變數在使用段可能有的所有值：每一次賦值與 `for … in` 的字都要在頂層且是字面，使用前一定已綁定；判不出回 None。"""
    user = top_position(parsed, segment)
    if name == "HOME":
        return None if re.search(r"\bHOME\+?=", parsed.heredocs.bare) else [os.path.expanduser("~")]
    if user is None or depth == 0 or rebound_unseen(name, parsed.heredocs.bare):
        return None
    values, bound = [], False
    for other in parsed.segments:
        if name in other.assigns:
            binder, value = top_position(parsed, other), other.assigns[name]
            if binder is None or other.words or not re.match(r"[/~$]", value):
                return None
            found = possible_words(value, other, parsed, depth - 1)
            if found is None or not all(word.startswith("/") for word in found):
                return None
            values += found
            bound = bound or binds_before_use(parsed, name, binder, user)
    for i, other in enumerate(parsed.top):
        if other.words[:1] != ["for"] or other.words[1:2] != [name]:
            continue
        if other.words[2:3] != ["in"]:
            return None
        for word in other.words[3:]:
            found = possible_words(word, other, parsed, depth - 1)
            if found is None:
                return None
            values += found
        bound = bound or i < user < loop_end(parsed, i)
    loops = len(re.findall(rf"\bfor\s+{re.escape(name)}\b", parsed.heredocs.bare))
    if not bound or loops != sum(other.words[:2] == ["for", name] for other in parsed.top):
        return None
    return list(dict.fromkeys(values))


def mentions_cdpath(text):
    """CDPATH（或 cdable_vars）會讓裸相對路徑的 cd 換到別處；去引號、反斜線與底線後比對，export 動態組名稱也算。"""
    folded = re.sub(r"[\"'\\_]", "", text).casefold()
    return "cdpath" in folded or "cdablevars" in folded or bool(DYNAMIC_EXPORT.search(text))


def glob_paren(text):
    """引號外、緊貼在字後面的 `(`（zsh 的 `(a|b)`、glob qualifier、extglob）：shlex 會把它切成分隔字，路徑判錯，整條
    改看字面；`name()` 函式定義除外。"""
    plain = {piece.start for piece in ShellScan(text) if piece.kind is Live.PLAIN}
    return any(text[i] == "(" and i - 1 in plain and GLOB_PAREN_BEFORE.match(text[i - 1]) and
               not text.startswith("()", i) for i in plain)


def cd_target(segment, cdpath):
    """cd 類段要去的地方，回原字（相對路徑留給呼叫端對各候選目錄解析）。判不出回 None：轉交後的 cd、`popd`、無引數的
    `pushd`、`cd -`、目錄堆疊的 `[+-]N`、兩個以上運算元（zsh 字串替換）、glob，以及指令提到 CDPATH／cdable_vars
    時的裸相對路徑。"""
    given = cd_operands(segment)
    target = given[0] if given else "~"
    undetermined = blind_cd(segment) or segment.words[0] == "popd" or (segment.words[0] == "pushd" and not given) or \
        len(given) > 1 or target == "-" or DIRECTORY_STACK.fullmatch(target) or (cdpath and searches_cdpath(target)) or \
        glob.has_magic(target)
    return None if undetermined else target


def possible_cwds(cwd, expansion, cdpath):
    """整條指令可能的工作目錄：payload cwd 加上任何地方（巢狀、函式、子殼、條件）的 cd 目標；相對目標對已知候選
    逐一解析，走兩輪涵蓋迴圈與後定義的函式。判不出的放 None。"""
    found = {resolve_word(cwd, None) if cwd else None}
    if any(CD_WORD.search(text) for text in expansion.opaque):
        found.add(None)
    targets = [cd_target(segment, cdpath) for segment in expansion.segments if changes_directory(segment)]
    for _ in range(2):
        for target in targets:
            found |= {None} if target is None else {resolve_directory(target, base) for base in list(found)}
        if len(found) > REACHABLE_DIRECTORY_LIMIT:
            return {None} | {path for path in found if path and textually_under(path, CLAUDE_HOME)}
    return found if len(found) <= CWD_CANDIDATE_LIMIT else found | {None}


def converged(expansion):
    """工作目錄收斂成單一的頂層段：之前全以 `&&` 串接，且整條指令沒有頂層以外的 cd。shlex 把 `$(`、`<(` 的括號切成
    分隔字，替換內文的段與括號不算。"""
    if any(segment.nested and changes_directory(segment) for segment in expansion.segments) or \
            any(CD_WORD.search(text) for text in expansion.opaque):
        return set()
    ids, depth = set(), 0
    for segment, separator in zip(expansion.top, expansion.separators + [""]):
        ids |= {id(segment)} if depth == 0 else set()
        if separator == "(" and segment.source.endswith(("$", "<", ">")):
            depth += 1
            continue
        rest = separator.lstrip(")") if depth else separator
        depth = max(depth - (len(separator) - len(rest)), 0)
        if depth == 0 and rest not in ("&&", ""):
            break
    return ids


def settle_segments(expansion, cwd, cdpath, exported):
    """每段補上可能的工作目錄（cwds）；不收斂的段 cwd 改 None。export 的變數併進 git 段的賦值。"""
    candidates, settled_ids = possible_cwds(cwd, expansion, cdpath), converged(expansion)
    result = {}
    for segment in expansion.segments:
        done = id(segment) in settled_ids
        assigns = {**exported, **segment.assigns} if is_git(segment) else segment.assigns
        result[id(segment)] = segment._replace(cwd=segment.cwd if done else None, assigns=assigns,
                                               cwds=(segment.cwd,) if done else
                                               chdir_from(entered_from(candidates, segment.entered), segment.chdirs))
    return result


def entered_from(candidates, entered):
    """外層 `env -C` 之後才跑的內層腳本：起點換到那個目錄，內層自己的 cd 仍可能去任何候選。"""
    return candidates | set(chdir_from(candidates, entered)) if entered else candidates


def chdir_from(bases, chdirs):
    """轉交指令的換目錄選項（`env -C`）只對那一段有效，從每個可能的工作目錄各走一次。"""
    for value in chdirs:
        bases = {resolve_directory(value, base) if value else None for base in bases}
    return tuple(bases)


def exported_variables(segments):
    """export／declare -x／readonly -x 等，以及 `set -a`／`setopt allexport` 之後的裸賦值；判不出順序，整條指令共用。
    export 只給名稱、值又不在本指令的賦值裡（`read`、`typeset` 以外的來源）時記成 `$名稱`：位置判不出、執行字串不安全。"""
    exported, shell, allexport = {}, {}, False
    for segment in segments:
        words = segment.words
        if not words:
            shell.update(segment.assigns)
            exported.update(segment.assigns if allexport else {})
            continue
        head, args = words[0], words[1:]
        if head in ("set", "setopt", "unsetopt"):
            allexport = toggles_allexport(head, args, allexport)
        elif head in EXPORTERS:
            exports = head == "export" or any(a.startswith("-") and "x" in a for a in args)
            for name, has_value, value in (export_operand(a) for a in args if not a.startswith(("-", "+"))):
                known = value if has_value else shell.get(name, f"${name}")
                shell[name] = known
                exported.update({name: known} if exports else {})
    return exported


def export_operand(word):
    assignment = ASSIGNMENT.fullmatch(word)
    return (assignment["name"], True, assignment["value"]) if assignment else (word, False, "")


def toggles_allexport(head, args, current):
    names = [re.sub(r"_", "", a).casefold() for a in args]
    if head == "set":
        on = any(re.fullmatch(r"-[A-Za-z]*a[A-Za-z]*", a) for a in args) or ["-o", "allexport"] == names[:2]
        off = any(re.fullmatch(r"\+[A-Za-z]*a[A-Za-z]*", a) for a in args) or ["+o", "allexport"] == names[:2]
    else:
        on, off = head == "setopt" and "allexport" in names, head == "unsetopt" and "allexport" in names
    return True if on else False if off else current


def top_index(parsed, segment):
    return next((i for i, s in enumerate(parsed.top) if s.source == segment.source and s.cwd == segment.cwd), None)


def and_chain(parsed, index):
    """全條只以 && 串接，且 cd 至多一個、只在開頭（cd 失敗時後面都不會跑）。"""
    cds = [i for i, s in enumerate(parsed.top) if changes_directory(s)]
    return all(sep == "&&" for sep in parsed.separators) and cds in ([], [0]) and index not in cds


def leading_cd_then(parsed, subcommand):
    """`[cd <path> &&] git … <subcommand> …` 的 GitCall；其他形狀回 None。"""
    shape = len(parsed.top) == 1 or (len(parsed.top) == 2 and changes_directory(parsed.top[0]))
    if not parsed.parsable or not shape or not and_chain(parsed, len(parsed.top) - 1):
        return None
    segment = parsed.top[-1]
    call = git_call(segment)
    return call if call and call.subcommand == subcommand and not call.overrides and not segment.redirects else None


def mike_command(text, cwd):
    if CD_ABSOLUTE.match(text) or not cwd:
        return text
    return f"cd {shlex.quote(cwd)} && {text}"


def handoff(parsed, segment):
    """deny reason 第二行起：單段附原指令，多段只附違規那一段；違規的是 heredoc、轉交執行（runs_here=False）或判不出
    工作目錄的段時不附。"""
    if parsed.single:
        return [mike_runs(mike_command(parsed.heredocs.bare.rstrip(), parsed.cwd))]
    if segment is None or not segment.runs_here or segment.cwd is None or any("<<" in r.op for r in segment.redirects):
        return [MIKE_REVIEW]
    index = top_index(parsed, segment)
    others_only_cd = index is not None and all(changes_directory(s) for i, s in enumerate(parsed.top) if i != index)
    return [mike_runs(mike_command(segment.source, segment.cwd))] + ([] if others_only_cd else [PARTIAL_NOTE])


class Hit(NamedTuple):
    headline: str
    segment: Optional[Segment]


class GitCall(NamedTuple):
    subcommand: str
    args: list
    repos: list
    unresolved: bool
    configs: list
    overrides: bool
    globals_beyond_c: bool


def is_git(segment):
    head = head_of(segment)
    return head == "git" or bool(GIT_DASH.fullmatch(head))


def git_call(segment):
    """git 段（含 `git-<子命令>` 直接執行）；repo 對每個可能的工作目錄解析，`-C`、`--git-dir`、`--work-tree` 與
    GIT_DIR／GIT_WORK_TREE／GIT_COMMON_DIR／GIT_INDEX_FILE 都算目標。"""
    if not is_git(segment):
        return None
    dashed = GIT_DASH.fullmatch(head_of(segment))
    words = ([dashed.group(1)] if dashed else []) + segment.words[1:]
    repos = list(segment.cwds or (segment.cwd,))
    extra = [segment.assigns[name] for name in GIT_LOCATION_ENV if name in segment.assigns]
    configs, overrides = [], any(EXEC_ENVIRONMENT.fullmatch(name) for name in segment.assigns)
    globals_beyond_c = False
    while words and words[0].startswith("-"):
        option, has_value, value = words.pop(0).partition("=")
        globals_beyond_c = globals_beyond_c or option != "-C"
        if option in GIT_VALUE_OPTIONS and not has_value:
            value = words.pop(0) if words else ""
        if option == "-C" and value:
            repos = [resolve_directory(value, repo) for repo in repos]
        elif option in ("--git-dir", "--work-tree"):
            extra.append(value)
        elif option in ("-c", "--config-env"):
            configs.append((option, value))
            overrides = True
        elif option == "--exec-path" and has_value:
            overrides = True
    repos += [resolve_directory(path, repo) for path in extra for repo in repos]
    subcommand = re.sub(r"[`)]+$", "", words[0]).casefold() if words else ""
    known = list(dict.fromkeys(r for r in repos if r))
    return GitCall(subcommand, words[1:], known, any(r is None for r in repos), configs, overrides, globals_beyond_c)


def unsafe_config(option, value):
    """能執行指令的設定鍵太多（core.pager、include.path、diff.*.textconv、alias.* …），`-c` 只放行 SAFE_CONFIG_KEY；
    `--config-env` 的值在環境變數裡看不到，一律不放行。"""
    return option == "--config-env" or not SAFE_CONFIG_KEY.fullmatch(value.partition("=")[0])


def injects_config(call, segment):
    """git 臨時設定注入：白名單外的 `-c`（含 clone 的 `-c`／`--config`）、任何 `--config-env`，或 git 段（含 export
    併入的）帶 GIT_CONFIG_*、HOME、XDG_CONFIG_HOME 賦值。"""
    clone_configs = [("-c", value) for value in cluster_values(call.args, "c", "--config")] \
        if call.subcommand == "clone" else []
    return any(CONFIG_INJECTION_ENV.fullmatch(name) for name in segment.assigns) or \
        any(unsafe_config(option, value) for option, value in call.configs + clone_configs)


def executes_string(call):
    """任何 repo 裡會把引數當指令執行的形式。"""
    sub, args = call.subcommand, call.args
    short = EXEC_STRING_SHORT.get(sub)
    return has_flag(args, EXEC_STRING_OPTIONS) or \
        bool(short and any(re.match(rf"-[A-Za-z]*{short}", a) for a in args if not a.startswith("--"))) or \
        (sub == "submodule" and "foreach" in args) or (sub == "bisect" and args[:1] == ["run"]) or \
        (sub == "filter-branch" and any(EXEC_FILTER.match(a) for a in args)) or \
        (sub in ("clone", "init") and has_flag(args, ("--template",)))


def exec_assigned(assigns, git):
    """GIT_SSH、GIT_EDITOR 等任何段的賦值都算；PAGER／EDITOR／VISUAL 只看 git 段；值恰為空字串、true、:、cat 不算。"""
    return any((GIT_EXEC_ENV.fullmatch(name) or (git and SHELL_EXEC_ENV.fullmatch(name))) and value not in SAFE_EXEC_VALUES
               for name, value in assigns.items())


def git_hazard(segment):
    """git 段的設定注入、會執行字串的形式與寫入白名單外的設定鍵；回 deny 標題。"""
    if exec_assigned(segment.assigns, is_git(segment)):
        return GIT_EXEC_DENIAL
    call = git_call(segment)
    if call is None:
        return None
    if injects_config(call, segment):
        return CONFIG_INJECTION
    if executes_string(call):
        return GIT_EXEC_DENIAL
    written = config_write(call, segment.assigns) if call.subcommand == "config" else None
    return CONFIG_UNSAFE_KEY if written and not written.safe else None


def git_hazard_hit(parsed):
    if exec_assigned(parsed.exported, False):
        return Hit(GIT_EXEC_DENIAL, None)
    return next((Hit(headline, segment) for segment in parsed.segments for headline in [git_hazard(segment)]
                 if headline), None)


class PushForm(enum.Enum):
    TARGETED = enum.auto()
    INDIRECT = enum.auto()


def push_like(words):
    head = words[0].casefold() if words else ""
    return head in PUSH_LIKE or head.startswith("remote-") or (head == "subtree" and "push" in words[1:])


def names_alias(key, name):
    section, _, alias = key.casefold().partition(".")
    return section == "alias" and (alias == name or alias.startswith(f"{name}."))


def repo_config(repo, budget):
    found, listing = git_exit(repo, ALIAS_LOOKUP, budget, {0: True, 1: False})
    entries = (entry.partition("\n") for entry in listing.split("\0") if entry) if found else ()
    return [(key, value) for key, _, value in entries]


def autocorrects(entries):
    corrections = [value for key, value in entries if key == "help.autocorrect"]
    return bool(corrections) and corrections[-1].casefold() not in AUTOCORRECT_OFF


def installed_plugin(name, path_trusted):
    return path_trusted and bool(shutil.which(f"git-{name}"))


def runs_unknown_command(call, budget, path_trusted):
    name = call.subcommand
    if not name:
        return False
    if not PLAIN_SUBCOMMAND.fullmatch(name):
        return True
    if name in GIT_BUILTINS:
        return False
    if any(names_alias(value.partition("=")[0], name) for _, value in call.configs):
        return True
    repo = single_repo(call)
    if repo is None:
        return True
    try:
        entries = repo_config(repo, budget)
    except Exception:
        return True
    if any(names_alias(key, name) for key, _ in entries):
        return True
    return not installed_plugin(name, path_trusted) and autocorrects(entries)


def push_form(segment, budget, path_trusted):
    call = git_call(segment)
    if call and call.subcommand != "push" and push_like([call.subcommand, *call.args]):
        return PushForm.INDIRECT
    if call and PUSH_SUBCOMMAND.fullmatch(call.subcommand):
        return PushForm.TARGETED
    if call and runs_unknown_command(call, budget, path_trusted and not segment.wrapped):
        return PushForm.INDIRECT
    words = segment.words
    head = words[0] if words else ""
    if (head_of(segment) == "gh" and words[1:3] == ["repo", "create"] and "--push" in words) or head == "push" or \
            (head.startswith(("$", "`")) and "push" in words[1:3]):
        return PushForm.TARGETED
    return None


def unquoted(text):
    return re.sub(r"[\"'\\]", "", text)


def executed_text(text, depth=0):
    if depth > MAX_SUBSTITUTION_NESTING:
        return text
    parts = []
    for piece in ShellScan(text):
        if piece.kind is Live.PLAIN:
            parts.append(text[piece.start:piece.end])
        elif piece.kind is Live.SUBSTITUTION:
            parts.append(f" {executed_text(text[piece.start:piece.end], depth + 1)} ")
    return "".join(parts)


def changes_path(parsed):
    assigned = {name.casefold() for segment in parsed.segments for name in segment.assigns} | \
        {name.casefold() for name in parsed.exported}
    return "path" in assigned or bool(PATH_WORD.search(unquoted(parsed.cmd))) or bool(DYNAMIC_EXPORT.search(parsed.cmd))


def push_forms(parsed, budget):
    path_trusted = not changes_path(parsed)
    forms = {push_form(segment, budget, path_trusted) for segment in parsed.segments} - {None}
    if any("push" in unquoted(text) and "git" in unquoted(text).casefold() for text in parsed.opaque):
        forms.add(PushForm.TARGETED)
    if any(git_call(segment) and not git_call(segment).subcommand and separator.startswith("(")
           for segment, separator in zip(parsed.top, parsed.separators)):
        forms.add(PushForm.INDIRECT)
    return forms


def config_arguments(args):
    """長選項照 git parse-options 的唯一前綴展開成全名（`--glo` → `--global`）；認不得或有歧義 → None。"""
    expanded = []
    for arg in args:
        if not arg.startswith("--") or arg == "--":
            expanded.append(arg)
            continue
        name, has_value, value = arg.partition("=")
        matches = [name] if name in CONFIG_LONG_OPTIONS else [o for o in CONFIG_LONG_OPTIONS if o.startswith(name)]
        if len(matches) != 1:
            return None
        expanded.append(matches[0] + has_value + value)
    return expanded


def writes_config(args):
    """`git config` 的引數（已展開）是否寫入：寫入動作或旗標 → 是；`--get*`、`-l`／`--list`、`get`、`list` → 否；
    其餘看是否給了 key 以外的值。"""
    found = operands(args, CONFIG_VALUE_OPTIONS)
    action = found[0] if found else ""
    if action in CONFIG_WRITE_ACTIONS or any(a in CONFIG_WRITES or a.startswith("--unset") for a in args):
        return True
    if action in CONFIG_READ_ACTIONS or any(a.startswith("--get") or a in CONFIG_LISTS for a in args):
        return False
    return len(found) >= 2


def config_key(args):
    """寫入的鍵；section 操作與 edit 沒有單一鍵，回 None。"""
    found = operands(args, CONFIG_VALUE_OPTIONS)
    if found[:1] in (["rename-section"], ["remove-section"], ["edit"]) or \
            any(a in ("--edit", "-e", "--rename-section", "--remove-section") for a in args):
        return None
    keys = found[1:2] if found[:1] in (["set"], ["unset"]) else found[:1]
    return keys[0] if keys else None


class ConfigWrite(NamedTuple):
    files: Optional[list]
    safe: bool


def config_write(call, assigns):
    """`git config` 寫入的設定檔（判不出為 None）與鍵是否在 SAFE_CONFIG_KEY；不是寫入回 None。"""
    args = config_arguments(call.args)
    if args is None:
        return ConfigWrite(None, False)
    if not writes_config(args):
        return None
    key = config_key(args)
    return ConfigWrite(config_files(args, call, assigns), bool(key and SAFE_CONFIG_KEY.fullmatch(key)))


def config_files(args, call, assigns):
    explicit = option_value(args, "-f", "--file") or assigns.get("GIT_CONFIG")
    if explicit:
        return [explicit]
    if "--global" in args:
        return list(GIT_CONFIG_FILES)
    if "--system" in args:
        return None
    if "GIT_COMMON_DIR" in assigns:
        common = resolve_word(assigns["GIT_COMMON_DIR"], call.repos[0] if call.repos else None)
        return [os.path.join(common, "config")] if common else None
    dirs = [git_dirs(repo) for repo in call.repos]
    if call.unresolved or not dirs or None in dirs:
        return None
    return [os.path.join(found.common, "config") for found in dirs]


class GitDirs(NamedTuple):
    git_dir: str
    common: str


def git_dirs(path):
    """git 找 repo 的方式：由 path 往上找 `.git` 目錄、`.git` 檔（`gitdir:` 指向的目錄）或本身就是 git 目錄；linked
    worktree 再依 commondir 回到主 repo 的 git 目錄。找不到或讀不到回 None。"""
    try:
        for directory in existing_ancestors(os.path.realpath(path)):
            git_dir = git_dir_at(directory)
            if git_dir:
                return GitDirs(os.path.normpath(git_dir), common_dir_of(git_dir))
    except OSError:
        return None
    return None


def git_dir_at(directory):
    dot_git = os.path.join(directory, ".git")
    if os.path.isdir(dot_git):
        return dot_git
    if os.path.isfile(dot_git):
        with open(dot_git, encoding="utf-8") as f:
            pointer = f.read().strip()
        return os.path.join(directory, pointer[len("gitdir:"):].strip()) if pointer.startswith("gitdir:") else None
    is_git_dir = os.path.isfile(os.path.join(directory, "HEAD")) and os.path.isdir(os.path.join(directory, "objects"))
    return directory if is_git_dir else None


def common_dir_of(git_dir):
    pointer = os.path.join(git_dir, "commondir")
    if not os.path.isfile(pointer):
        return os.path.normpath(git_dir)
    with open(pointer, encoding="utf-8") as f:
        return os.path.normpath(os.path.join(git_dir, f.read().strip()))


def in_main_checkout(path, budget):
    if not under_root(path, CLAUDE_HOME):
        return False
    try:
        p = run_cli(["git", "-C", path, "rev-parse", "--show-toplevel"], budget)
    except Exception:
        return True
    return p.returncode != 0 or same_location(p.stdout.strip(), CLAUDE_HOME)


class MainCheckoutCall(NamedTuple):
    segment: Segment
    call: GitCall
    breach: Breach


def main_checkout_calls(parsed, budget):
    calls = [(segment, git_call(segment)) for segment in parsed.segments]
    breaches = [(segment, call, main_checkout_breach(call)) for segment, call in calls
                if call and not PUSH_SUBCOMMAND.fullmatch(call.subcommand)]
    return [MainCheckoutCall(segment, call, breach) for segment, call, breach in breaches
            if breach and ((call.unresolved and (parsed.reaches_main_checkout or call.subcommand == "merge")) or
                           any(in_main_checkout(repo, budget) for repo in call.repos))]


def moves_branch(call):
    args = call.args
    return call.subcommand == "branch" and (has_flag(args, BRANCH_MOVES) or
                                            any(BRANCH_MOVE_SHORT.fullmatch(arg) for arg in args))


def lists_tags(args):
    options = [arg for arg in args if arg.startswith("-")]
    return all(map(TAG_LIST_OPTION.fullmatch, options)) and \
        (len(options) == len(args) or any(map(TAG_LIST_MODE.fullmatch, options)))


def reads_repo_only(call):
    """不改 ref、index、工作區與設定的子命令形狀，在哪個 repo 跑都一樣。"""
    args = call.args
    if call.subcommand == "remote":
        return all(arg in ("-v", "--verbose") for arg in args) or args[:1] in (["get-url"], ["show"])
    if call.subcommand == "tag":
        return lists_tags(args)
    if call.subcommand == "archive":
        return not has_flag(args, ("--output", "--remote", "--exec")) and not any(ARCHIVE_OUTPUT.match(arg) for arg in args)
    return call.subcommand in READS_REPO_ONLY


def main_checkout_breach(call):
    if call.subcommand == "merge":
        return Breach.MERGE_SHAPE
    if call.subcommand not in MAIN_CHECKOUT_ALLOWED and not reads_repo_only(call):
        return Breach.SUBCOMMAND
    return Breach.REF_MOVE if moves_branch(call) else None


class Overwrite(NamedTuple):
    revisions: list
    commits: list
    paths: list
    dirty: bool


def single_revisions(words):
    return all(not word.startswith("-") and not REVISION_RANGE.search(word) for word in words)


def literal_paths(paths):
    return bool(paths) and not any(PATHSPEC_MAGIC.search(path) for path in paths)


def reset_scope(args):
    if args[:1] != [HARD_RESET] or len(args) > 2 or not single_revisions(args[1:]):
        return None
    return Overwrite(args[1:], [], [], True)


def checkout_scope(args):
    if PATHS_SEPARATOR not in args:
        return None
    separator = args.index(PATHS_SEPARATOR)
    revisions, paths = args[:separator], args[separator + 1:]
    if len(revisions) > 1 or not single_revisions(revisions) or not literal_paths(paths):
        return None
    return Overwrite(revisions, [], paths, True)


def restore_scope(args):
    separator = args.index(PATHS_SEPARATOR) if PATHS_SEPARATOR in args else len(args)
    head = args[:separator]
    options = [word for word in head if word.startswith("-")]
    paths = [word for word in head if not word.startswith("-")] + args[separator + 1:]
    sources = [option.removeprefix(RESTORE_SOURCE) for option in options if option.startswith(RESTORE_SOURCE)]
    known = all(option in RESTORE_FLAGS or option.startswith(RESTORE_SOURCE) for option in options)
    if not known or len(sources) > 1 or "" in sources or not single_revisions(sources) or not literal_paths(paths):
        return None
    return Overwrite(sources, [], paths, True)


def revert_scope(args):
    commits = [word for word in args if word != NO_EDIT]
    if len(commits) != 1 or len(args) - len(commits) > 1 or not single_revisions(commits):
        return None
    return Overwrite([], commits, [], False)


OVERWRITE_SCOPES = {"reset": reset_scope, "checkout": checkout_scope, "restore": restore_scope, "revert": revert_scope}


def overwrite_scope(call):
    scope_of = OVERWRITE_SCOPES.get(call.subcommand)
    return scope_of(call.args) if scope_of and not call.globals_beyond_c else None


def protected_hits(paths):
    folded = [path.casefold() for path in paths]
    return [name for name in PROTECTED_NAMES
            if any(path == name.casefold() or path.startswith(name.casefold() + "/") for path in folded)]


def changed_paths(repo, args, budget):
    return git_exit(repo, args, budget, {0: True})[1].split("\0")


def assume_unchanged_protected(repo, pathspec, budget):
    listing = ["ls-files", "-v", "-z", "--full-name", *(pathspec or [PATHS_SEPARATOR, WHOLE_TREE])]
    entries = git_exit(repo, listing, budget, {0: True})[1].split("\0")
    return protected_hits(entry[2:] for entry in entries if entry[:1].islower())


def protected_overwrites(repo, scope, budget):
    if repo is None:
        raise Undetermined("repo 判不出")
    pathspec = [PATHS_SEPARATOR, *scope.paths] if scope.paths else []
    hidden = assume_unchanged_protected(repo, pathspec, budget) if scope.dirty else []
    if hidden:
        raise Undetermined(HIDDEN_CHANGES.format("／".join(hidden)))
    listings = [["diff-tree", "-r", "--name-only", "-z", "--no-renames", "HEAD", revision, *pathspec]
                for revision in scope.revisions]
    listings += [["diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", "--no-renames", commit]
                 for commit in scope.commits]
    if scope.dirty:
        listings += [["diff-index", *cached, "--name-only", "-z", "--no-renames", "HEAD", *pathspec]
                     for cached in ([], ["--cached"])]
    return protected_hits(path for args in listings for path in changed_paths(repo, args, budget))


def overwrite_problem(repo, scope, budget):
    try:
        hits = protected_overwrites(repo, scope, budget)
    except Exception as exc:
        return OVERWRITE_UNDECIDED.format(error_summary(exc))
    return OVERWRITES_PROTECTED.format("／".join(hits)) if hits else None


def breach_denial(parsed, found, budget):
    sub, breach = found.call.subcommand, found.breach.value
    if found.call.unresolved:
        return Denial(deny_reason(UNRESOLVED_REPO_HEADLINE.format(sub, breach), REWRITE_LITERALLY), False)
    scope = overwrite_scope(found.call) if found.breach is Breach.SUBCOMMAND else None
    problem = overwrite_problem(single_repo(found.call), scope, budget) if scope else None
    approvable = scope is not None and problem is None
    handled_by = APPROVAL_OR_MIKE if approvable else MIKE_ONLY
    return Denial(deny_reason(MAIN_CHECKOUT_HEADLINE.format(CLAUDE_HOME, sub, problem or breach, handled_by),
                              *handoff(parsed, found.segment)), approvable)


class MainMerge(NamedTuple):
    repo: str
    ref: str


class MergeSources(NamedTuple):
    pattern: re.Pattern
    scope: str


FF_SOURCES = MergeSources(re.compile(r"refs/(?:heads|remotes)/[^\n]+"), "只合併 refs/heads／refs/remotes 下的分支")
NO_FF_SOURCES = MergeSources(re.compile(r"refs/heads/[^\n]+"), "--no-ff 只合併 refs/heads 下的本地分支")


def main_merge_target(found, shape):
    ref, repo = shape.args[-1], single_repo(found.call)
    if shape.after_cd or ref.startswith("-") or not MERGE_REF_RE.fullmatch(ref) or not repo or \
            not same_location(repo, CLAUDE_HOME):
        return None
    return MainMerge(repo, ref)


def ff_merge_shape(found, cmd):
    shape = single_git_c(cmd, "merge")
    return main_merge_target(found, shape) if shape and shape.args[:-1] == [FF_ONLY] else None


def no_ff_options(words):
    seen, rest = [], list(words)
    while rest:
        word = rest.pop(0)
        if word == MERGE_MESSAGE and rest and not rest[0].startswith("-"):
            rest.pop(0)
        elif word not in NO_FF_OPTIONS:
            return False
        seen.append(word)
    return NO_FF in seen and len(seen) == len(set(seen))


def no_ff_merge_shape(found, cmd):
    shape = single_git_c(cmd, "merge")
    return main_merge_target(found, shape) if shape and shape.args and no_ff_options(shape.args[:-1]) else None


def first_line(text):
    line, newline, _ = text.partition("\n")
    return one_line(line) + ("…" if newline else "")


def branch_commit(merge, sources, budget):
    if OBJECT_ID.fullmatch(merge.ref):
        raise NotMergeable(MAIN_MERGE_NOT_BRANCH.format(merge.ref, FULL_OBJECT_ID, sources.scope))
    full_ref = git_exit(merge.repo, ["rev-parse", "--symbolic-full-name", merge.ref], budget, {0: True})[1]
    if not sources.pattern.fullmatch(full_ref):
        raise NotMergeable(MAIN_MERGE_NOT_BRANCH.format(merge.ref, RESOLVED_AS.format(first_line(full_ref)),
                                                        sources.scope))
    _, out = git_exit(merge.repo, ["rev-parse", f"{merge.ref}^{{commit}}", f"{full_ref}^{{commit}}"], budget, {0: True})
    commits = out.split("\n")
    if len(commits) != 2 or commits[0] != commits[1]:
        raise NotMergeable(MAIN_MERGE_DIVERGES.format(merge.ref, full_ref))
    return commits[0]


def touches_protected(repo, commit, budget):
    listing = ["diff-tree", "-r", "--name-only", "-z", "--no-renames", "HEAD", commit]
    return bool(protected_hits(changed_paths(repo, listing, budget)))


def merge_problem_denials(merge, sources, headline, mike, budget):
    try:
        touches = touches_protected(merge.repo, branch_commit(merge, sources, budget), budget)
    except NotMergeable as exc:
        return False, [Denial(deny_reason(headline(str(exc)), *mike), False)]
    except Exception as exc:
        return False, [Denial(deny_reason(headline(f"判不出是否改到受保護檔（{error_summary(exc)}）"), *mike), False)]
    return touches, []


def ff_merge_denials(parsed, found, merge, merge_decision, budget):
    headline = functools.partial(MAIN_MERGE_HEADLINE.format, CLAUDE_HOME, FF_ONLY)
    mike = handoff(parsed, found.segment)
    if merge_decision:
        next_step = [VERIFY_FIRST] if merge_decision.decision == "deny" else mike
        return [Denial(deny_reason(headline("合併閘門未通過"), *next_step, merge_decision.reason), False)]
    touches, refused = merge_problem_denials(merge, FF_SOURCES, headline, mike, budget)
    if refused:
        return refused
    return [Denial(deny_reason(headline(MAIN_MERGE_TOUCHES), *mike), True)] if touches else []


def no_ff_merge_denials(parsed, found, merge, budget):
    headline = functools.partial(MAIN_MERGE_HEADLINE.format, CLAUDE_HOME, NO_FF)
    mike = handoff(parsed, found.segment)
    request = MergeRequest(merge.repo, merge.ref, local_branch_name(merge.ref), False, True)
    verdict = recorded_merge_verdict(request, budget)
    if verdict.status is not Evidence.COMPLETE:
        next_step = [VERIFY_FIRST] if verdict.status is Evidence.MISSING else mike
        return [Denial(deny_reason(headline(NO_FF_GATE.format(verdict.status.value)), *next_step, verdict.detail),
                       False)]
    touches, refused = merge_problem_denials(merge, NO_FF_SOURCES, headline, mike, budget)
    if refused:
        return refused
    return [Denial(deny_reason(headline(MAIN_MERGE_TOUCHES if touches else NO_FF_APPROVABLE), *mike), True)]


def main_checkout_call_denials(parsed, found, merge_decision, budget):
    if found.breach is Breach.MERGE_SHAPE:
        ff_merge = ff_merge_shape(found, parsed.cmd)
        if ff_merge:
            return ff_merge_denials(parsed, found, ff_merge, merge_decision, budget)
        no_ff_merge = no_ff_merge_shape(found, parsed.cmd)
        if no_ff_merge:
            return no_ff_merge_denials(parsed, found, no_ff_merge, budget)
    return [breach_denial(parsed, found, budget)]


def main_checkout_denials(parsed, merge_decision, budget):
    return [denial for found in main_checkout_calls(parsed, budget)
            for denial in main_checkout_call_denials(parsed, found, merge_decision, budget)]


def option_value(args, short, long=None):
    for i, arg in enumerate(args):
        if arg == short or (long and arg == long):
            return args[i + 1] if i + 1 < len(args) else None
        if long and arg.startswith(long + "="):
            return arg[len(long) + 1:]
        if arg.startswith(short) and len(arg) > len(short) and not arg.startswith("--"):
            return arg[len(short):]
    return None


def cluster_values(args, letter=None, long=None):
    """`-so file`、`-o file`、`-ofile`、`--output file`、`--output=file` 的值。"""
    values = []
    for i, arg in enumerate(args):
        following = args[i + 1] if i + 1 < len(args) else ""
        if long and arg == long:
            values.append(following)
        elif long and arg.startswith(long + "="):
            values.append(arg[len(long) + 1:])
        elif letter and re.fullmatch(r"-[A-Za-z0-9]+", arg) and letter in arg[1:]:
            values.append(arg[arg.index(letter, 1) + 1:] or following)
    return [v for v in values if v]


def operands(args, value_options=frozenset()):
    found, i, ended = [], 0, False
    while i < len(args):
        arg = args[i]
        if ended or arg == "-" or not arg.startswith("-"):
            found += [arg] if arg else []
        elif arg == "--":
            ended = True
        elif arg in value_options:
            i += 1
        i += 1
    return found


class Target(NamedTuple):
    """bases 空時對該段每個可能的工作目錄解析；undetermined 非空：判不出，直接以它為 deny 標題。"""
    word: str
    tree: bool = False
    bases: tuple = ()
    undetermined: str = ""


def recursive(args):
    return any(RECURSIVE.fullmatch(a) for a in args)


def destination(args):
    directory = option_value(args, "-t", "--target-directory")
    return [directory] if directory is not None else operands(args, COPY_VALUE_OPTIONS)[-1:]


def sources(args):
    found = operands(args, COPY_VALUE_OPTIONS)
    return found if option_value(args, "-t", "--target-directory") is not None else found[:-1]


def into_destination(args, tree):
    """目的端本身（是不是既有目錄都算：同一條指令可能先把它刪掉換掉）與目的端是目錄時每個來源落下的位置；來源結尾帶
    `/` 時 BSD cp 把內容直接倒進目的端。"""
    return [Target(word, tree) for word in destination(args)] + \
        [Target(directory if src.endswith("/") else os.path.join(directory, os.path.basename(src.rstrip("/"))), tree)
         for directory in destination(args) for src in sources(args)]


def cp_targets(args):
    return into_destination(args, recursive(args))


def mv_targets(args):
    return into_destination(args, True) + [Target(word, True) for word in sources(args)]


def install_targets(args):
    if "-d" in args:
        return [Target(word) for word in operands(args, {"-m", "-o", "-g", "-t", "--target-directory"})]
    return into_destination(args, False)


def ln_targets(args):
    return into_destination(args, True) + [Target(word, True) for word in sources(args)]


def last_operand_tree(value_options):
    return lambda args: [Target(word, True) for word in operands(args, value_options)[-1:]]


def operand_targets(args):
    return [Target(word, recursive(args)) for word in operands(args)]


def rmdir_targets(args):
    """刪掉受保護根或其上層，同一條指令就能換成 symlink：當整棵目錄的寫入。不帶 -r 的 rm 與 unlink 刪不了目錄，照一般
    寫入判。"""
    return [Target(word, True) for word in operands(args)]


def unlink_targets(args):
    return [Target(word) for word in operands(args)]


def dd_targets(args):
    return [Target(a[len("of="):]) for a in args if a.startswith("of=")]


def patch_targets(args):
    directory = option_value(args, "-d", "--directory") or "."
    output = option_value(args, "-o", "--output")
    files = operands(args, {"-d", "--directory", "-i", "--input", "-o", "--output", "-p", "-r", "-B", "-z"})
    return [Target(word) for word in files[:1] + ([output] if output else [])] + [Target(directory, True)]


def tar_targets(args):
    first = args[0] if args else ""
    mode = "" if first.startswith("--") else first.lstrip("-")
    if "x" in mode or any(a in ("--extract", "--get") or re.fullmatch(r"-[A-Za-z]*x[A-Za-z]*", a) for a in args):
        return [Target(option_value(args, "-C", "--directory") or ".", True)]
    archive = option_value(args, "-f", "--file")
    return [Target(archive)] if archive and archive != "-" else []


def unzip_targets(args):
    return [Target(option_value(args, "-d") or ".", True)]


def cpio_targets(args):
    flags = "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z]+", a))
    if "p" in flags:
        return [Target(word, True) for word in operands(args)[-1:]]
    return [Target(".", True)] if "i" in flags or "--extract" in args else []


def pax_targets(args):
    flags = "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z]+", a))
    if "r" in flags and "w" in flags:
        return [Target(word, True) for word in operands(args)[-1:]]
    return [Target(".", True)] if "r" in flags else []


def curl_targets(args):
    named = cluster_values(args, "o", "--output")
    remote_named = any(a == "--remote-name" or (re.fullmatch(r"-[A-Za-z0-9]+", a) and "O" in a[1:]) for a in args)
    urls = [a for a in args if "://" in a] if remote_named else []
    directory = option_value(args, "--output-dir") or "."
    return [Target(word) for word in named] + \
        [Target(os.path.join(directory, os.path.basename(url.split("?")[0].rstrip("/")) or "index.html")) for url in urls]


def wget_targets(args):
    prefix = option_value(args, "-P", "--directory-prefix")
    return [Target(word) for word in cluster_values(args, "O", "--output-document")] + \
        ([Target(prefix, True)] if prefix else [])


def output_option_targets(args):
    attached = option_value(args, "-o", "--output")
    return [Target(word) for word in dict.fromkeys(cluster_values(args, "o", "--output") + ([attached] if attached else []))]


def scp_targets(args):
    found = operands(args, {"-P", "-i", "-o", "-F", "-c", "-l", "-S", "-J"})
    if not found or re.match(r"[^/]*:", found[-1]):
        return []
    tree = recursive(args)
    return [Target(found[-1], tree)] + \
        [Target(os.path.join(found[-1], os.path.basename(src.rstrip("/"))), tree) for src in found[:-1]]


def openssl_targets(args):
    return [Target(args[i + 1]) for i, a in enumerate(args[:-1]) if a == "-out"]


def go_targets(args):
    if args[:1] not in (["build"], ["test"], ["install"]):
        return []
    return [Target(args[i + 1]) for i, a in enumerate(args[:-1]) if a == "-o"] + \
        [Target(a[len("-o="):]) for a in args if a.startswith("-o=")]


def pip_targets(args):
    directory = option_value(args, "-t", "--target")
    return [Target(directory, True)] if directory and "install" in args else []


WRITERS = {
    "cp": cp_targets, "mv": mv_targets, "install": install_targets, "ln": ln_targets,
    "rsync": last_operand_tree(RSYNC_VALUE_OPTIONS), "ditto": last_operand_tree(frozenset({"--arch", "--bom"})),
    "dd": dd_targets, "patch": patch_targets, "tar": tar_targets, "bsdtar": tar_targets, "unzip": unzip_targets,
    "cpio": cpio_targets, "pax": pax_targets, "curl": curl_targets, "wget": wget_targets, "go": go_targets,
    "openssl": openssl_targets,
    "scp": scp_targets,
    **{name: output_option_targets for name in ("sort", "base64", "plutil", "cc", "gcc", "clang", "swiftc", "g++",
                                                "clang++", "c++", "rustc")},
    **{name: operand_targets for name in ("tee", "chmod", "chown", "chgrp", "touch", "truncate", "rm", "mkdir", "shred",
                                          "sponge")},
    "rmdir": rmdir_targets, "unlink": unlink_targets,
}
WRITE_SHAPE = re.compile(r">|(?<![\w+-])(?:" + "|".join(map(re.escape, sorted(WRITERS) + sorted(IN_PLACE))) +
                         r")(?![\w+-])|open\s*\(|\.write")


def clone_directory(found):
    if len(found) > 1:
        return found[1:2]
    return [re.sub(r"\.git$", "", os.path.basename(found[0].rstrip("/")))] if found else []


def git_write_targets(call, assigns):
    bases = tuple(call.repos) + ((None,) if call.unresolved else ())
    targets = [Target(word, False, bases) for word in cluster_values(call.args, long="--output")]
    if call.subcommand == "archive":
        targets += [Target(word, False, bases) for word in cluster_values(call.args, "o")]
    written = config_write(call, assigns) if call.subcommand == "config" else None
    if written and written.files is None:
        targets.append(Target("", undetermined=CONFIG_UNDETERMINED))
    targets += [Target(path, False, bases) for path in (written.files or [])] if written else []
    if call.subcommand == "clone":
        targets += [Target(word, True, bases) for word in clone_directory(operands(call.args, CLONE_VALUE_OPTIONS))]
    if call.subcommand == "worktree" and call.args[:1] == ["add"]:
        targets += [Target(word, True, bases) for word in operands(call.args[1:], WORKTREE_ADD_VALUE_OPTIONS)[:1]]
    return targets


def writes_file(redirect):
    return ">" in redirect.op and bool(redirect.target) and not redirect.target.isdigit() and redirect.target != "-"


def environment_targets(segment):
    head = head_of(segment)
    targets = [Target(value) for name, value in segment.assigns.items()
               if GIT_TRACE.fullmatch(name) and value[:1] in ("/", "~", "$")]
    if head == "go" and segment.words[1:2] == ["install"] and "GOBIN" in segment.assigns:
        targets.append(Target(segment.assigns["GOBIN"], True))
    return targets


def runs_pip(segment):
    words = segment.words
    return bool(re.fullmatch(r"pip\d*(\.\d+)?", head_of(segment))) or \
        (bool(interpreter_name(head_of(segment))) and words[1:3] == ["-m", "pip"]) or \
        (head_of(segment) == "uv" and words[1:2] == ["pip"])


def write_targets(segment):
    head, args = head_of(segment), segment.words[1:]
    targets = [Target(r.target) for r in segment.redirects if writes_file(r)] + environment_targets(segment)
    targets += WRITERS[head](args) if head in WRITERS else []
    targets += pip_targets(args) if runs_pip(segment) else []
    if head in IN_PLACE and any(IN_PLACE[head].match(a) for a in args):
        targets += [Target(word) for word in operands(args)]
    call = git_call(segment)
    targets += git_write_targets(call, segment.assigns) if call else []
    return [target._replace(word=word) for target in targets for word in brace_expansions(target.word) or (target.word,)]


def target_bases(target, segment):
    return target.bases or segment.cwds or (segment.cwd,)


def unresolvable(word, base):
    """判不出、直接當寫入目標判不出：大括號展不開、`~` 的特殊形式（`~-`、`~+`、`~N`、具名目錄）、工作目錄判不出的相對
    路徑。含變數的字另判（dynamic_reaches）。"""
    relative = not ABSOLUTE_LEAD.match(word)
    return brace_expansions(word) is None or bool(TILDE_FORM.match(word)) or (relative and base is None)


def dynamic_reaches(word, base, named, roots):
    """含變數或反引號的目標：路徑含受保護名稱，或變數之前的固定前綴可能落在受保護根下。"""
    prefix = re.split(r"[$`{]", word, maxsplit=1)[0]
    reached = resolve_word(prefix, base) if prefix else ""
    return bool(named) or (bool(prefix) and (reached is None or any(
        path.casefold().startswith(reached.casefold()) for root in roots for path in {root, os.path.realpath(root)})))


BRACKET_EXPRESSION = re.compile(r"\[!?\]?[^\]]*\]")


def word_glob_matches(pattern, name):
    """pattern 取自指令。字元範圍顛倒（`[z-a]`）時 fnmatch 丟 re.error：每個方括號段放寬成 `?`，只會多擋。"""
    try:
        return fnmatch.fnmatchcase(name, pattern)
    except re.error:
        return fnmatch.fnmatchcase(name, BRACKET_EXPRESSION.sub("?", pattern))


def component_matches(pattern, name):
    if name.startswith(".") and not pattern.startswith("."):
        return False
    return word_glob_matches(pattern.casefold(), name.casefold())


def pattern_kind(pattern, tree, roots):
    """glob 不展開：逐層比對受保護根；pattern 比根短時（上層）只對整棵目錄的寫入算。"""
    parts = os.path.normpath(pattern).split("/")
    for root in roots:
        for path in {root.path, os.path.realpath(root.path)}:
            names = path.split("/")
            reaches = len(parts) >= len(names) or tree
            if reaches and all(component_matches(p, n) for p, n in zip(parts, names)):
                return root.denial
    return None


def expanded_targets(target, segment, parsed):
    """目標裡的變數展開成所有可能值；判不出就留原字，由 dynamic_reaches 看固定前綴。"""
    words = possible_words(target.word, segment, parsed) if "$" in target.word else None
    return [target] if words is None else [target._replace(word=word) for word in sorted(words)]


def target_kind(target, segment, parsed):
    return next(filter(None, (literal_target_kind(t, segment, parsed) for t in expanded_targets(target, segment, parsed))), None)


def literal_target_kind(target, segment, parsed):
    risky = parsed.reaches_main_checkout or names_protected_file(target.word) or bool(MAIN_CHECKOUT_TEXT.search(target.word))
    if target.undetermined:
        return target.undetermined if risky else None
    roots = protected_roots()
    named = PROTECTED_COMPONENT.search(target.word)
    for base in target_bases(target, segment):
        path = resolve_word(target.word, base)
        if path is None and unresolvable(target.word, base):
            if risky:
                return UNDETERMINED_WRITE
            continue
        if path is None:
            kind = PROTECTED_DENIAL if dynamic_reaches(target.word, base, named, [r.path for r in roots]) else None
        else:
            kind = pattern_kind(path, target.tree, roots) if glob.has_magic(path) else protected_kind(path, target.tree)
        if kind:
            return kind
    return None


def names_protected_file(word):
    return bool(PROTECTED_COMPONENT.search(word)) or word.casefold().endswith(TRANSCRIPT_SUFFIX)


def transcript_kind(target, segment, parsed):
    return next(filter(None, (literal_transcript_kind(t, segment) for t in expanded_targets(target, segment, parsed))), None)


def literal_transcript_kind(target, segment):
    """判不出的目標由 target_kind 擋；這裡只看解析得出或含變數的。"""
    if target.undetermined:
        return None
    named = target.word.casefold().endswith(TRANSCRIPT_SUFFIX) or PROJECTS_COMPONENT.search(target.word)
    for base in target_bases(target, segment):
        path = resolve_word(target.word, base)
        if path is None:
            hit = not unresolvable(target.word, base) and dynamic_reaches(target.word, base, named, [TRANSCRIPTS_ROOT])
        elif glob.has_magic(path):
            hit = bool(pattern_kind(path, target.tree, [ProtectedRoot(TRANSCRIPTS_ROOT, TRANSCRIPT_DENIAL)]))
        else:
            hit = writes_transcript(path, target.tree)
        if hit:
            return TRANSCRIPT_DENIAL
    return None


def in_transcripts(cwd):
    return bool(cwd) and under_root(cwd, TRANSCRIPTS_ROOT)


def mentions_protected(text, cwd):
    return bool(PROTECTED_TEXT.search(text)) or (bool(cwd) and (
        bool(protected_kind(os.path.join(cwd, "x"))) or (is_claude_home(cwd) and bool(PROTECTED_RELATIVE.search(text)))))


def protected_text(text, cwd):
    return mentions_protected(text, cwd) or bool(CLAUDE_ROOT_TEXT.search(text))


def refers_protected(code, cwd):
    return mentions_protected(code, cwd) or (".claude" in code.casefold() and bool(PROTECTED_WORD.search(code)))


def transcript_text(text, cwd):
    return bool(TRANSCRIPT_TEXT.search(text) or CLAUDE_ROOT_TEXT.search(text)) or \
        (in_transcripts(cwd) and TRANSCRIPT_SUFFIX in text.casefold())


def refers_transcripts(code, cwd):
    folded = code.casefold()
    return bool(TRANSCRIPT_TEXT.search(code)) or (".claude" in folded and bool(PROJECTS_WORD.search(code))) or \
        (in_transcripts(cwd) and TRANSCRIPT_SUFFIX in folded)


@functools.lru_cache(maxsize=4096)
def interpreter_name(word):
    base = command_name(word)
    return next((name for name in INLINE_CODE_FLAGS if re.fullmatch(rf"{name}[\d.]*", base)), None)


def inline_code(segment):
    name, args = interpreter_name(head_of(segment)), segment.words[1:]
    if name is None:
        return []
    return [args[i + 1] for i, arg in enumerate(args[:-1]) if INLINE_CODE_FLAGS[name].fullmatch(arg)]


def awk_program(segment):
    if head_of(segment) not in AWKS or "-f" in segment.words:
        return None
    found = operands(segment.words[1:], AWK_VALUE_OPTIONS)
    return found[0] if found else None


def python_only_reads(code):
    """只 import 讀取類模組、沒有其他寫檔或間接執行的途徑，才能把唯讀的 `open(…)` 當讀檔。"""
    modules = [name.strip() for source, names in PYTHON_IMPORT.findall(code) for name in (source or names).split(",")]
    return PYTHON_READING_MODULES.issuperset(modules) and not PYTHON_MAY_WRITE.search(code)


def writes_in_code(name, code, cwd, refers):
    """python 的 `open(路徑)`、`open(路徑, "r")` 只讀檔，不算寫入字樣；模式不是字面唯讀、或碼裡另有寫檔途徑的照判。"""
    text = PYTHON_READ.sub("read(", code) if name == "python" and python_only_reads(code) else code
    return refers(code, cwd) and bool(WRITE_IN_CODE.search(text))


def writes_in_awk(program, cwd, refers):
    return program is not None and refers(program, cwd) and bool(AWK_WRITE.search(program))


class WriteRule(NamedTuple):
    """opaque_unknown：切不開的字面有寫入字樣但沒提到受保護路徑時的標題（空字串＝不擋）。"""
    headline: str
    opaque: Callable[[str, Optional[str]], bool]
    target: Callable[[Target, Segment, Parsed], Optional[str]]
    refers: Callable[[str, Optional[str]], bool]
    opaque_unknown: str


PROTECTED_WRITES = WriteRule(PROTECTED_DENIAL, protected_text, target_kind, refers_protected, UNDETERMINED_WRITE)
TRANSCRIPT_WRITES = WriteRule(TRANSCRIPT_DENIAL, transcript_text, transcript_kind, refers_transcripts, "")


def write_hit(parsed, rule):
    shaped = [text for text in parsed.opaque if WRITE_SHAPE.search(text)]
    if any(rule.opaque(text, parsed.cwd) for text in shaped):
        return Hit(rule.headline, None)
    if shaped and rule.opaque_unknown and parsed.reaches_main_checkout:
        return Hit(rule.opaque_unknown, None)
    for segment in parsed.segments:
        kind = next((k for k in (rule.target(t, segment, parsed) for t in write_targets(segment)) if k), None)
        if kind:
            return Hit(kind, segment)
        cwds = segment.cwds or (segment.cwd,)
        language = interpreter_name(head_of(segment))
        if any(writes_in_code(language, code, cwd, rule.refers) for code in inline_code(segment) for cwd in cwds) or \
                any(writes_in_awk(awk_program(segment), cwd, rule.refers) for cwd in cwds):
            return Hit(rule.headline, segment)
    fed_code = [(interpreter_name(doc.receiver), doc.body) for doc in parsed.heredocs.fed if interpreter_name(doc.receiver)]
    return Hit(rule.headline, None) if any(writes_in_code(name, code, parsed.cwd, rule.refers)
                                           for name, code in fed_code) else None


def segment_text(segment):
    return " ".join([f"{name}={value}" for name, value in segment.assigns.items()] + segment.words +
                    [r.target for r in segment.redirects])


def migration_exempt(segment):
    """R16 豁免（a）唯讀、檢視、輸出文字、編輯、檔案操作、cd、diff、不帶覆寫設定的 git、不帶 `-exec` 類旗標的 go
    工具鏈；（b）測試或檢查的執行。命令替換的內文另成巢狀段自己判。只有賦值的段一律不豁免；賦值是執行類環境變數或帶
    migration 套用語意時也不豁免。"""
    if not segment.words:
        return not segment.assigns
    exempt = command_exempt(segment)
    return exempt and not any(assignment_runs_migration(name, value) for name, value in segment.assigns.items())


def container_cli(words):
    name, args = command_name(words[0]), words[1:]
    if name in CONTAINER_CLIS and args[:1] == ["compose"]:
        return "docker-compose", args[1:]
    return name, args


def views_containers(words):
    name, args = container_cli(words)
    if name == "docker-compose":
        return operands(args, COMPOSE_VALUED)[:1] in [[view] for view in COMPOSE_VIEWS]
    views = CONTAINER_VIEWS if name in CONTAINER_CLIS else KUBECTL_VIEWS if name == "kubectl" else frozenset()
    return args[:1] in [[view] for view in views]


def command_exempt(segment):
    head, args = head_of(segment), segment.words[1:]
    if head in MIGRATION_EXEMPT_HEADS or records_gate_evidence(segment.words) or views_containers(segment.words):
        return True
    if head in AWKS:
        program = awk_program(segment)
        return program is not None and not AWK_SYSTEM.search(program)
    if head == "git":
        call = git_call(segment)
        return not call.overrides and not has_flag(call.args, ("--exec",)) and \
            not (call.subcommand == "rebase" and "-x" in call.args)
    if head == "go":
        return bool(args) and args[0] in GO_TOOLCHAIN and not any(a.startswith(GO_EXEC_FLAGS) for a in args)
    return runs_clean_tests(head, args)


def runs_clean_tests(head, args):
    loaded = preloaded_modules(args) + test_files(args)
    return runs_tests(head, args) and not any(names_migration(value) for value in loaded)


def word_pieces(text):
    return set(re.split(r"[^a-z0-9]+", text.casefold())) - {""}


def assignment_runs_migration(name, value):
    """執行類環境變數，或名稱／值提到 migration 且帶套用動詞或 migrate 類動作字（`RUN_MIGRATIONS`、`DB_MIGRATE`）。"""
    pieces = word_pieces(f"{name} {value}")
    applies = pieces & (MIGRATION_VERBS | (MIGRATION_TOKENS - MIGRATION_NOUNS))
    return bool(EXEC_ENVIRONMENT.fullmatch(name)) or bool(pieces & MIGRATION_TOKENS and applies)


def test_files(args):
    """測試 runner 會執行的檔案：路徑或帶副檔名的引數；`-k`、`--filter` 這類名稱過濾的值不算。"""
    return [a for a in operands(args, TEST_FILTER_OPTIONS) if "/" in a or "." in os.path.basename(a)]


def preloaded_modules(args):
    """測試 runner 在測試前先執行的模組：`--require x`、`--import=x` 等的值。"""
    values = []
    for i, arg in enumerate(args):
        name, has_value, value = arg.partition("=")
        if name in PRELOAD_OPTIONS:
            values.append(value if has_value else args[i + 1] if i + 1 < len(args) else "")
    return values


def applies_migrations(words):
    """任一字（含 `KEY=VAL`）拆字含套用動詞（MIGRATION_VERBS）。"""
    return any(word_pieces(w) & MIGRATION_VERBS for w in words)


def acts_beyond_checking(words):
    """檢查形狀的腳本（`check-migrations`）帶任何旗標或套用動詞就不當單純檢查：腳本旗標的語意判不出，一律當可能套用。"""
    return any(w.startswith("-") and w != "-" for w in words[1:]) or applies_migrations(words)


def checks_only(target):
    return bool(re.fullmatch(r"(?:test|check|lint)(?:[-_].*)?", target, re.IGNORECASE)) and not names_migration(target)


def runs_tests(head, args):
    if interpreter_name(head) == "python":
        return args[:1] == ["-m"] and bool(args[1:2]) and args[1] in TEST_MODULES
    form = TEST_COMMANDS.get(head)
    if form is TestForm.TEST_FLAG:
        return "--test" in args
    if form is TestForm.TEST_SUBCOMMAND:
        return args[:1] == ["test"] or args[:2] == ["run", "test"]
    if form is TestForm.TEST_TARGETS:
        given = operands(args, MAKE_VALUE_OPTIONS)
        targets = [a for a in given if "=" not in a]
        return bool(targets) and all(checks_only(target) for target in targets) and not applies_migrations(given)
    return form is TestForm.ALWAYS


def migration_words(text):
    return set(re.split(r"[^a-z0-9]+", text.casefold())) & MIGRATION_TOKENS


def names_migration(word, applying=False):
    """測試檔形狀不算；`test-`／`check-`／`lint-` 前綴的字，去掉前綴後每個英數片段都是 migration 名詞（檢查
    migration 本身）且同段沒有 `--apply` 類旗標才不算，其餘照算。"""
    base = os.path.basename(word)
    if TEST_FILE.fullmatch(base):
        return False
    checked = CHECK_PREFIX.fullmatch(re.sub(r"\.[^.]*$", "", base))
    if not checked:
        return bool(migration_words(base))
    pieces = word_pieces(checked.group(1))
    return bool(pieces & MIGRATION_TOKENS) and (applying or not pieces <= MIGRATION_NOUNS)


def is_prose(word):
    return bool(re.search(r"\s", word))


def reads_as_command(word):
    tokens = shell_tokens(word)
    if not tokens:
        return False
    return (tokens[0] in PROSE_RUNNERS or "/" in tokens[0] or names_migration(tokens[0])
            or bool(re.search(r"&&|\|\||[;|]", word)))


def runs_migration_tool(segment, parsed):
    scripts = {script.text for script in nested_scripts(segment)}
    head, rest = segment.words[0], segment.words[1:]
    every_word = bool(re.search(r"[$`]", head))
    prose = [w for w in rest if w not in scripts and is_prose(w)]
    words = [head] + [w for w in rest if w not in scripts and (every_word or not is_prose(w))] + \
        [part for item in segment.assigns.items() for part in item if not is_prose(part)] + \
        head_variable_values(segment, parsed)
    applying = acts_beyond_checking(segment.words + [f"{name}={value}" for name, value in segment.assigns.items()])
    programs = inline_code(segment) + [program for program in [awk_program(segment)] if program is not None]
    return any(names_migration(word, applying) for word in words) or any(map(code_runs_migration, programs)) or \
        any(script_names_migration(source, applying) for source in script_sources(segment)) or \
        any(migration_hit(parse(word, segment.cwd)) for word in prose if reads_as_command(word)) or \
        (segment.nested and "supabase" in segment.source.casefold() and supabase_text(segment_text(segment)))


def script_names_migration(source, applying):
    if TEST_FILE.fullmatch(os.path.basename(source)):
        return False
    return names_migration(source, applying) or bool(MIGRATION_PATH.search(os.path.dirname(source)))


def head_variable_values(segment, parsed):
    names = {a or b for a, b in VARIABLE_REFERENCE.findall(segment.words[0])}
    if not names:
        return []
    return [value for other in parsed.segments for name, value in other.assigns.items() if name in names]


def script_sources(segment):
    head, args = head_of(segment), segment.words[1:]
    if head not in SCRIPT_EVALUATORS and not interpreter_name(head):
        return []
    flags = r"-[A-Za-z]*c[A-Za-z]*" if head in SHELLS else r"-[A-Za-z]*[ce][A-Za-z]*"
    inline = any(re.fullmatch(flags, arg) for arg in args)
    return ([] if inline else operands(args)[:1]) + \
        [redirect.target for redirect in segment.redirects if redirect.op in ("<", "<<<", "<>")]


def code_runs_migration(code):
    return bool(MIGRATION_TOOL_IN_CODE.search(code)) or supabase_text(code) or \
        (bool(MIGRATION_PATH.search(code)) and bool(CODE_RUNS_PROGRAMS.search(code)))


def runs_sql_migration(segment, origin, scope):
    options = SQL_CLIENT_OPTIONS[command_name(segment.words[0])]
    statements = inline_sql_values(options, segment.words, 1)
    reads_input = any("<" in redirect.op for redirect in segment.redirects)
    if not statements or reads_input or scope.output_executed or not output_stays_text(origin, scope.parsed) or \
            any(SQL_FILE_INCLUDE.match(part.strip()) for sql in statements for part in sql.split(";")):
        return sql_context_mentions_migration(segment, scope.parsed)
    writes = [sql for sql in statements if not readonly_sql(sql, options)]
    return any(MIGRATION_PATH.search(sql) for sql in writes) or \
        (any(re.search(r"[$`]", sql) for sql in writes) and sql_context_mentions_migration(segment, scope.parsed))


def output_stays_text(origin, parsed):
    index = next((i for i, segment in enumerate(parsed.segments) if segment is origin), None)
    if origin.nested or index is None:
        return False
    receivers = []
    while parsed.segments[index].piped:
        index += 1
        if index == len(parsed.segments):
            return False
        receivers.append(parsed.segments[index])
    return all(map(text_consumer, receivers))


def text_consumer(segment):
    name = command_name(segment.words[0]) if segment.words else ""
    if name not in TEXT_CONSUMERS or segment.assigns or segment.wrapped or segment.forwarded:
        return False
    if name == "cat" and segment.redirects or any(writes_file(redirect) for redirect in segment.redirects):
        return False
    return not (name == "sort" and any(word.startswith(("-o", "--output")) for word in segment.words[1:]))


def sql_context_mentions_migration(segment, parsed):
    texts = [segment_text(other) for other in parsed.segments] + [segment_text(segment)] + \
        [cwd or "" for cwd in segment.cwds or (segment.cwd,)] + parsed.opaque + \
        [doc.body for doc in parsed.heredocs.fed if doc.scanned]
    return any(MIGRATION_PATH.search(text) for text in texts)


def skip_options(args, valued):
    index = 0
    while index < len(args) and args[index].startswith("-") and args[index] != "-":
        index += 2 if args[index] in valued else 1
    return args[index:]


class ContainerCall(NamedTuple):
    command: list
    labels: list
    container: Optional[str]


def container_call(words):
    name, args = container_cli(words)
    if name == "kubectl":
        args = skip_options(args, KUBECTL_VALUED)
        if args[:1] != ["exec"]:
            return None
        rest = skip_options(args[1:], KUBECTL_VALUED)
        command = args[args.index("--") + 1:] if "--" in args else rest[1:]
        return ContainerCall(command, [], rest[0] if rest else None)
    if name == "docker-compose":
        args = skip_options(args, COMPOSE_VALUED)
    elif name not in CONTAINER_CLIS:
        return None
    if args[:1] not in (["exec"], ["run"]):
        return None
    rest = skip_options(args[1:], CONTAINER_VALUED)
    entrypoint = option_values(args[1:len(args) - len(rest)], "--entrypoint")
    if args[0] == "run":
        return ContainerCall(entrypoint[-1:] + rest[1:], rest[:1] + entrypoint, None)
    return ContainerCall(entrypoint[-1:] + rest[1:], [], rest[0] if rest else None)


def option_values(options, name):
    values = [options[i + 1] for i, option in enumerate(options[:-1]) if option == name]
    return values + [option.split("=", 1)[1] for option in options if option.startswith(name + "=")]


def known_executable(word):
    return "/" in word or command_name(word) in SHELLS or is_sql_client(word) or bool(interpreter_name(word))


def container_migrates(segment, call, scope, origin):
    if any(names_migration(label) for label in call.labels):
        return True
    if not call.command or not known_executable(call.command[0]):
        words = [word for word in segment.words if word != call.container]
        return any(migration_words(word) for word in words)
    inner = make_segment(segment.cwd, call.command)._replace(
        redirects=segment.redirects, cwds=segment.cwds, piped=segment.piped, nested=segment.nested)
    return segment_migrates(inner, scope, origin) or \
        any(migration_hit(parse(script.text, None)) for script in nested_scripts(inner))


class MigrationScope(NamedTuple):
    parsed: Parsed
    output_executed: bool
    scripts_run: frozenset


def scripts_run(parsed):
    found = set()
    for segment in parsed.segments:
        head = head_of(segment)
        runs_operand = head in SCRIPT_EVALUATORS or interpreter_name(head)
        found |= {os.path.normpath(word) for word in (operands(segment.words[1:])[:1] if runs_operand
                                                       else segment.words[:1])}
    return frozenset(found)


def writes_script_with_migration(segment, scope):
    written = {os.path.normpath(r.target) for r in segment.redirects if writes_file(r)} & scope.scripts_run
    if not written:
        return False
    texts = [segment_text(segment)] + [doc.body for doc in scope.parsed.heredocs.fed]
    return any(map(migration_text, texts)) and not only_moves_text(scope.parsed)


def segment_migrates(segment, scope, origin=None):
    if not segment.words:
        return False
    origin = origin or segment
    call = container_call(segment.words)
    if call is not None:
        return container_migrates(segment, call, scope, origin)
    if writes_script_with_migration(segment, scope):
        return True
    if migration_exempt(segment) or loop_over_exempt(segment, scope) or gate_evidence_by_variable(segment, scope.parsed):
        return False
    if is_sql_client(segment.words[0]):
        return runs_sql_migration(segment, origin, scope)
    return runs_migration_tool(segment, scope.parsed)


def loop_over_exempt(segment, scope):
    """`for x in …` 的字本身不執行；整條指令沒有任何一段會跑別的東西時才算資料。"""
    return segment.words[:1] == ["for"] and segment.words[2:3] == ["in"] and only_moves_text(scope.parsed)


def only_moves_text(parsed):
    """白名單：每一段都確定只讀檔、改檔、控制流程或檢查程式碼，或是跑證明過不能執行程式的 python。寫出的檔、迴圈的字與
    heredoc 內文轉幾手都不會被執行；任一段看不出在跑什麼就不算。"""
    if not parsed.parsable or parsed.opaque:
        return False
    scripts = heredoc_files(parsed)
    return all(inert(segment, parsed, scripts) for segment in parsed.segments)


def inert(segment, parsed, scripts):
    head, args = head_of(segment) if segment.words else "", segment.words[1:]
    if segment.forwarded is not None or changes_what_runs(segment, head, args):
        return False
    if not segment.words:
        return True
    if interpreter_name(head) == "python":
        return python_segment_inert(segment, parsed, scripts)
    if head in INERT_HEADS or gate_evidence_by_variable(segment, parsed):
        return True
    if head in STARTS_PROGRAMS or has_flag(args, STARTS_PROGRAM_FLAGS):
        return False
    if head == "git" and git_call(segment).subcommand not in INERT_GIT:
        return False
    return migration_exempt(segment) and not runs_clean_tests(head, args)


def changes_what_runs(segment, head, args):
    """改到「之後的指令會執行什麼」：PATH 與執行類環境變數，或寫進 git hook 與 git 設定。"""
    named = args if head in EXPORTERS | {"read"} else args[:1] if head == "for" else []
    names = list(segment.assigns) + [word.partition("=")[0] for word in named]
    if any(SWAPS_PROGRAMS.fullmatch(name) or EXEC_ENVIRONMENT.fullmatch(name) for name in names) or \
            any(assignment_runs_migration(name, value) for name, value in segment.assigns.items()):
        return True
    return any(GIT_HOOK_PATH.search(path) for path in args + [r.target for r in segment.redirects])


def python_segment_inert(segment, parsed, scripts):
    args = segment.words[1:]
    inline = inline_code(segment)
    if inline:
        return all(map(python_cannot_run, inline))
    if args[:1] == ["-m"]:
        return args[1:2] and args[1] in PYTHON_CHECK_MODULES
    script = operands(args)[:1]
    if script in ([], ["-"]):
        bodies = [doc.body for doc in parsed.heredocs.fed if interpreter_name(doc.receiver) == "python"]
        return any("<<" in r.op for r in segment.redirects) and bool(bodies) and all(map(python_cannot_run, bodies))
    bodies = scripts.get(os.path.normpath(script[0]))
    return bool(bodies) and all(map(python_cannot_run, bodies)) and not rewritten(script[0], segment, parsed)


def heredoc_files(parsed):
    """`cat > 檔 <<E` 直接寫出的檔與內文；段與內文對不上時回空的。"""
    writers = [segment for segment in parsed.segments for r in segment.redirects if "<<" in r.op and r.op != "<<<"]
    if len(writers) != len(parsed.heredocs.fed):
        return {}
    files = {}
    for segment, doc in zip(writers, parsed.heredocs.fed):
        for redirect in segment.redirects:
            if writes_file(redirect):
                files.setdefault(os.path.normpath(redirect.target), []).append(doc.body if segment.words == ["cat"] else "(")
    return files


def rewritten(script, runner, parsed):
    """寫出後又被別段提到（sed -i、mv、cp、tee）：內容不再是那份 heredoc。"""
    name = os.path.basename(script)
    return any(name in {os.path.basename(word) for word in other.words} and head_of(other) not in READONLY_CMDS | {"rm"} and
               interpreter_name(head_of(other)) != "python" for other in parsed.segments if other is not runner)


def gate_evidence_by_variable(segment, parsed):
    if not segment.words or not VARIABLE_REFERENCE.fullmatch(segment.words[0]):
        return False
    heads = possible_words(segment.words[0], segment, parsed)
    return bool(heads) and all(records_gate_evidence([head] + segment.words[1:]) for head in heads)


def pipe_receivers(segments):
    for index, segment in enumerate(segments):
        if segment.piped:
            receiver = index + 1 + (len(exec_clauses(segment.words)) if head_of(segment) == "find" else 0)
            yield from segments[receiver:receiver + 1]


def executes_piped_output(parsed):
    return any(not migration_exempt(receiver) for receiver in pipe_receivers(parsed.segments))


@functools.lru_cache(maxsize=64)
def python_cannot_run(code):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    os_uses = {id(node.value) for node in nodes if isinstance(node, ast.Attribute) and node.attr in OS_EDITING_ATTRIBUTES}
    return all(harmless_node(node, os_uses) for node in nodes)


def harmless_node(node, os_uses):
    if isinstance(node, ast.Import):
        return all(alias.name in PYTHON_EDITING_MODULES and not (alias.asname and alias.name in ("os", "sys"))
                   for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        return not node.level and node.module in PYTHON_EDITING_MODULES - {"os", "sys"} and \
            all(alias.name not in ("os", "sys") for alias in node.names)
    if isinstance(node, ast.Name):
        return node.id not in PYTHON_RUNNING_NAMES and (node.id != "os" or id(node) in os_uses) and plain_name(node.id)
    if isinstance(node, ast.Attribute):
        return not PYTHON_RUNNING_ATTRIBUTE.fullmatch(node.attr) and plain_name(node.attr)
    return True


def plain_name(name):
    return not name.startswith("__") or name in PYTHON_PLAIN_DUNDERS


def fed_body_migrates(doc, output_executed, parsed):
    if interpreter_name(doc.receiver):
        return code_runs_migration(doc.body) and \
            not (interpreter_name(doc.receiver) == "python" and not doc.substituted and only_moves_text(parsed))
    if doc.receiver in MIGRATION_EXEMPT_HEADS and not output_executed:
        return False
    return migration_text(doc.body)


def supabase_exempt(segment):
    return migration_exempt(segment) and not SUBSTITUTION.search(segment_text(segment))


class SqlOption(NamedTuple):
    takes_next: bool
    carries_sql: bool
    attached: str = ""


def is_sql_client(word):
    return command_name(word) in SQL_CLIENTS


def inline_sql_values(options, words, start):
    found, index = [], start
    while index < len(words):
        word, index = words[index], index + 1
        if word.startswith("--"):
            option = long_sql_option(options, word)
        elif word.startswith("-"):
            option = short_sql_options(options, word[1:])
        else:
            continue
        if option is None or (option.takes_next and index == len(words)):
            return None
        if option.carries_sql:
            found.append(words[index] if option.takes_next else option.attached)
        index += option.takes_next
    return found


def long_sql_option(options, word):
    name, has_value, _ = word.partition("=")
    if word == options.inline_long:
        return SqlOption(True, True)
    if options.inline_attached and word.startswith(options.inline_attached):
        return SqlOption(False, True, word.removeprefix(options.inline_attached))
    if name in SQL_LONG_VALUED:
        return SqlOption(not has_value, False)
    if word in SQL_LONG_FLAGS or word.startswith(SQL_PASSWORD_ATTACHED):
        return SqlOption(False, False)
    return None


def short_sql_options(options, letters):
    """短選項群照 getopt 拆：第一個帶值的字母吃掉群內其餘字元，沒有其餘字元時吃下一個字。"""
    for position, letter in enumerate(letters):
        rest = letters[position + 1:]
        if letter == options.inline:
            return SqlOption(not rest, True, rest)
        if letter in options.valued:
            return SqlOption(not rest, False)
        if letter in options.attached_only:
            return SqlOption(False, False)
        if letter not in options.flags:
            return None
    return SqlOption(False, False) if letters else None


def readonly_statement(statement):
    return bool(READONLY_SQL_START.match(statement)) and not EXPLAIN_EXECUTES.match(statement) and \
        not (re.match(r"WITH\b", statement, re.IGNORECASE) and CTE_MODIFIES.search(statement))


def readonly_sql(value, options):
    if options.client_syntax:
        value = re.sub(r"\\[Gg]\s*(?=;|$)", ";", value)
    statements = [statement.strip() for statement in value.split(";") if statement.strip()]
    return bool(statements) and all(map(readonly_statement, statements)) and not SQL_ESCAPES_READONLY.search(value) \
        and not (options.client_syntax and options.client_syntax.search(value))


def migration_hit(parsed):
    if any(migration_text(text) for text in parsed.opaque):
        return Hit(MIGRATION_DENIAL, None)
    output_executed = executes_piped_output(parsed)
    scope = MigrationScope(parsed, output_executed, scripts_run(parsed))
    found = next((segment for segment in parsed.segments if segment_migrates(segment, scope)), None)
    if found:
        return Hit(MIGRATION_DENIAL, found)
    for pipeline in parsed.pipelines:
        if not all(map(supabase_exempt, pipeline)) and \
                supabase_text(" | ".join(segment_text(part) for part in pipeline)):
            return Hit(MIGRATION_DENIAL, None)
    fed = [doc for doc in parsed.heredocs.fed if doc.scanned]
    return Hit(MIGRATION_DENIAL, None) if any(fed_body_migrates(doc, output_executed, parsed) for doc in fed) else None


def waives(segment):
    words = segment.words
    if words and interpreter_name(words[0]):
        words = operands(words[1:])
    if not words or not fnmatch.fnmatchcase(command_name(words[0]), "gate-evid*"):
        return False
    return [w for w in words[1:] if w != "--"][:1] == ["waive"]


def waive_hit(parsed):
    if any(re.search(r"gate-evidence\s+(--\s+)?waive", unquoted(text)) for text in parsed.opaque):
        return Hit(WAIVE_DENIAL, None)
    segment = next((s for s in parsed.segments if waives(s) or waives_by_variable(s, parsed)), None)
    return Hit(WAIVE_DENIAL, segment) if segment else None


def waives_by_variable(segment, parsed):
    if not segment.words or not VARIABLE_REFERENCE.fullmatch(segment.words[0]):
        return False
    heads = possible_words(segment.words[0], segment, parsed) or ()
    return any(waives(segment._replace(words=[head] + segment.words[1:])) for head in heads)


def is_release_flow(word):
    return word_glob_matches(command_name(word), RELEASE_FLOW)


def release_flow_args(segment):
    words = segment.words
    if not words:
        return None
    index = 0
    if interpreter_name(words[0]):
        script = next(iter(operands(words[1:])), None)
        index = None if script is None else words.index(script, 1)
    return words[index + 1:] if index is not None and is_release_flow(words[index]) else None


def release_flow_informational(segment, args):
    if segment.nested or not segment.runs_here or not all(RELEASE_FLOW_LITERAL_ARG.fullmatch(arg) for arg in args):
        return False
    options = args[:args.index("--")] if "--" in args else args
    if RELEASE_FLOW_READONLY_FLAGS.intersection(options):
        return True
    subcommand = args[1:]
    subcommand = subcommand[1:] if subcommand[:1] == ["--"] else subcommand
    return bool(args) and not args[0].startswith("-") and subcommand[:1] == ["status"]


def mentions_release_flow(text):
    return bool(OPAQUE_RELEASE_FLOW.search(text))


def interpreter_mentions_release_flow(segment):
    words = segment.words
    if not words or not interpreter_name(words[0]):
        return False
    texts = [r.target for r in segment.redirects] + inline_code(segment)
    return any(mentions_release_flow(word) or is_release_flow(word) for word in words[1:]) or \
        any(mentions_release_flow(text) for text in texts)


def release_flow_denied(segment):
    args = release_flow_args(segment)
    if args is None:
        return interpreter_mentions_release_flow(segment)
    return not release_flow_informational(segment, args)


def release_flow_hit(parsed):
    if any(mentions_release_flow(doc.body) for doc in parsed.heredocs.fed if interpreter_name(doc.receiver)):
        return Hit(RELEASE_FLOW_HEADLINE, None)
    segment = next((s for s in parsed.segments if release_flow_denied(s)), None)
    return Hit(RELEASE_FLOW_HEADLINE, segment) if segment else None


def opaque_release_flow(parsed):
    return any(OPAQUE_RELEASE_FLOW.search(executed_text(text)) for text in parsed.opaque)


class RmFlags(NamedTuple):
    recursive: bool
    force: bool


def rm_options_flags(args):
    """rm 的選項（到 `--` 為止）：`-r`／`-R`／`--recursive` 與 `-f`／`--force`，長選項接受縮寫。"""
    args = args[:args.index("--")] if "--" in args else args
    options = [arg for arg in args if arg.startswith("-") and arg != "-"]
    short = "".join(option[1:] for option in options if not option.startswith("--"))
    long = [option.split("=")[0] for option in options if option.startswith("--")]
    return RmFlags(bool(re.search(r"[rR]", short)) or any("--recursive".startswith(o) for o in long),
                   "f" in short or any("--force".startswith(o) for o in long))


def rm_flags(cmd):
    """字面上每個 rm 緊接的選項。"""
    return [rm_options_flags(match.group(1).split()) for match in RM_OPTIONS.finditer(cmd)]


def hard_block(segment):
    """硬擋對 shlex 去引號、剝殼後的字再判一次（`'rm' -rf`、`git 'stash' pop`）；rm 的選項可以在運算元之後。"""
    if head_of(segment) == "rm":
        flags = rm_options_flags(segment.words[1:])
        return RM_RF_BLOCK if flags.recursive and flags.force else None
    call = git_call(segment)
    if call is None:
        return None
    args, sub = call.args, call.subcommand
    shorts = [arg for arg in args if re.fullmatch(r"-[A-Za-z0-9]+", arg)]
    blocks = (
        (sub == "push" and (any(arg.split("=")[0] in ("--force", "--force-with-lease") for arg in args) or
                            any("f" in arg for arg in shorts) or any(arg.startswith("+") for arg in args)),
         FORCE_PUSH_BLOCK),
        (sub == "add" and (has_flag(args, ("--all",)) or any(arg == "." or (arg in shorts and "A" in arg) for arg in args)),
         ADD_ALL_BLOCK),
        (sub == "branch" and any("D" in arg for arg in shorts), BRANCH_D_BLOCK),
        (sub == "worktree" and args[:1] == ["remove"] and (has_flag(args, ("--force",)) or
                                                          any("f" in arg for arg in shorts)), WORKTREE_FORCE_BLOCK),
        (sub == "clean" and any(re.search(r"[fdxX]", arg) for arg in shorts), CLEAN_BLOCK),
        (sub == "stash" and args[:1] not in (["list"], ["show"]), STASH_BLOCK),
    )
    return next((message for matched, message in blocks if matched), None)


def effective_length(cmd):
    """整條指令只搬文字（only_moves_text）時 heredoc 內文不算長度；只流進 git 的一律不算；提到 ~/.claude 受保護檔或對話紀錄
    的照算。總長超過 MAX_FED_CMD 一律算超長。"""
    if len(cmd) <= MAX_CMD or len(cmd) > MAX_FED_CMD:
        return len(cmd)
    parsed = parse(cmd, None)
    moves_text = only_moves_text(parsed)
    in_claude = ".claude" in cmd.casefold()

    def is_data(doc):
        named = in_claude and (PROTECTED_WORD.search(doc.body) or
                               (PROJECTS_WORD.search(doc.body) and TRANSCRIPT_SUFFIX in doc.body.casefold()))
        return doc.receiver == "git" or (moves_text and not doc.substituted and not (named and interpreter_name(doc.receiver)))
    return len(cmd) - sum(len(doc.body) for doc in parsed.heredocs.fed if is_data(doc))


def too_long_keyword(cmd, cwd):
    has_git = "git" in cmd.casefold()
    if has_git and "push" in cmd:
        return "git push"
    if cwd and textually_under(cwd, CLAUDE_HOME) and (has_git or PROTECTED_RELATIVE.search(cmd)):
        return "~/.claude 內的 git 或受保護路徑"
    found = TOO_LONG_KEYWORDS.search(cmd)
    return found.group(0) if found else None


def glab_mr_create_permitted(flags):
    switches = []
    words = iter(flags)
    for word in words:
        name, equals, _ = word.partition("=")
        if name in GLAB_MR_CREATE_VALUED:
            if equals or not next(words, "-").startswith("-"):
                continue
            return False
        if word not in GLAB_MR_CREATE_SWITCHES:
            return False
        switches.append(word)
    return GLAB_NO_PUSH in switches


def glab_mr_update_permitted(words):
    if not words or not GLAB_MR_UPDATE_TARGET.fullmatch(words[0]):
        return False
    flags, rest = [], iter(words[1:])
    for word in rest:
        flags.append(f"{word}={next(rest, '')}" if word == GLAB_REVIEWER else word)
    given = set(flags)
    return bool(flags) and len(given) == len(flags) and given <= GLAB_MR_UPDATE_FLAGS and not GLAB_DRAFT_TOGGLES <= given


def glab_ci_trace_permitted(segment, words):
    return segment.runs_here and len(words) == 2 and bool(GLAB_TRACE_JOB.fullmatch(words[0])) and bool(GLAB_TRACE_PIPELINE.fullmatch(words[1]))


def glab_permitted(segment, exported):
    words = segment.words
    command, flags = tuple(words[1:3]), words[3:]
    if command in (GLAB_MR_CREATE, GLAB_MR_UPDATE, GLAB_CI_TRACE) and not {*segment.assigns, *exported} <= GLAB_MR_ASSIGNS:
        return False
    if command == GLAB_MR_CREATE:
        return glab_mr_create_permitted(flags)
    if command == GLAB_MR_UPDATE:
        return glab_mr_update_permitted(flags)
    if command == GLAB_AUTH_STATUS:
        return not any(GLAB_SHOW_TOKEN.fullmatch(word) for word in flags)
    if command == GLAB_CI_TRACE:
        return glab_ci_trace_permitted(segment, flags)
    return command in GLAB_READS


def glab_mr_merge_approvable(segment):
    words = segment.words
    if head_of(segment) != "glab" or tuple(words[1:3]) != GLAB_MR_MERGE or segment.nested or not segment.runs_here:
        return False
    target, flags = words[3:4], words[4:]
    return bool(target) and bool(GLAB_MR_UPDATE_TARGET.fullmatch(target[0])) and len(flags) == 2 and \
        GLAB_NO_AUTO_MERGE in flags and bool(set(flags) & GLAB_YES)


def glab_merge_hit(parsed):
    segment = next((s for s in parsed.segments if glab_mr_merge_approvable(s)), None)
    return Hit(GLAB_MERGE_HEADLINE, segment) if segment else None


def glab_outside_whitelist(parsed):
    return any(OPAQUE_GLAB.search(text) for text in parsed.opaque) or \
        any(head_of(segment) == "glab" and not glab_mr_merge_approvable(segment) and not glab_permitted(segment, parsed.exported)
            for segment in parsed.segments)


def hit_denial(parsed, hit, approvable):
    return Denial(deny_reason(hit.headline, *handoff(parsed, hit.segment)), approvable)


def opaque_git_may_harm(text, parsed):
    return parsed.reaches_main_checkout or bool(re.search(r"push", text, re.IGNORECASE)) or \
        bool(OPAQUE_GIT_HAZARD.search(text)) or not opaque_git_readonly(text)


def opaque_git_readonly(text):
    for match in OPAQUE_GIT.finditer(text):
        rest = text[match.end():]
        if rest[:1] and not re.match(r"[\s;|&)]", rest):
            return False
        args = re.split(r"[;|&()\n]", rest, maxsplit=1)[0].split()
        while args and args[0].startswith("-"):
            args = args[2:] if args[0] in OPAQUE_GIT_VALUED_GLOBALS else args[1:]
        if not args or not readonly_git_words(args):
            return False
    return True


def readonly_git_words(args):
    subcommand, rest = args[0], args[1:]
    if any(arg == "-o" or arg.startswith("--output") for arg in rest):
        return False
    if subcommand == "branch":
        return not rest or (rest[0] in ("--list", "-l") and not any(arg.startswith("-") for arg in rest[1:]))
    return subcommand in OPAQUE_GIT_READONLY


def gate_denials(parsed, readonly, push, main_denials):
    hit = waive_hit(parsed)
    denials = ([hit_denial(parsed, hit, True)] if hit else []) + main_denials
    release_flow = release_flow_hit(parsed)
    denials += [hit_denial(parsed, release_flow, True)] if release_flow else []
    if opaque_release_flow(parsed):
        denials.append(Denial(deny_reason(RELEASE_FLOW_HEADLINE, MIKE_REVIEW), False))
    if push:
        reason = deny_reason(push.headline.format(push.status.value), push.next_step, *push.lines)
        denials.append(Denial(reason, push.approvable))
    if any(OPAQUE_GIT.search(text) and opaque_git_may_harm(text, parsed) for text in parsed.opaque):
        denials.append(Denial(deny_reason(OPAQUE_GIT_DENIAL, MIKE_REVIEW), False))
    hazard = git_hazard_hit(parsed)
    denials += [hit_denial(parsed, hazard, False)] if hazard else []
    if glab_outside_whitelist(parsed):
        denials.append(Denial(deny_reason(GLAB_DENIAL, GLAB_NEXT_STEP), False))
    merge = glab_merge_hit(parsed)
    denials += [hit_denial(parsed, merge, True)] if merge else []
    if readonly:
        return denials
    protected, transcript, migration = (write_hit(parsed, PROTECTED_WRITES), write_hit(parsed, TRANSCRIPT_WRITES),
                                        migration_hit(parsed))
    if protected and protected.headline == UNDETERMINED_WRITE:
        denials.append(Denial(deny_reason(UNDETERMINED_WRITE, REWRITE_LITERALLY), False))
    elif protected:
        denials.append(hit_denial(parsed, protected, False))
    denials += [Denial(deny_reason(transcript.headline, TRANSCRIPT_NEXT_STEP), False)] if transcript else []
    denials += [hit_denial(parsed, migration, True)] if migration else []
    return denials


def code_may_write(parsed):
    fed_code = [doc.body for doc in parsed.heredocs.fed if interpreter_name(doc.receiver)]
    inline = [code for segment in parsed.segments for code in inline_code(segment)]
    awk = [program for program in map(awk_program, parsed.segments) if program is not None]
    return any(WRITE_SHAPE.search(text) for text in parsed.opaque) or \
        any(WRITE_IN_CODE.search(code) for code in fed_code + inline) or any(AWK_WRITE.search(p) for p in awk)


class WriteRealpaths(NamedTuple):
    paths: list
    determinable: bool


def write_realpaths(parsed):
    targets = [(target, segment) for segment in parsed.segments for target in write_targets(segment)]
    paths = [None if target.undetermined else resolve_word(target.word, base) for target, segment in targets
             for base in target_bases(target, segment)]
    if code_may_write(parsed) or any(path is None or glob.has_magic(path) for path in paths):
        return WriteRealpaths([], False)
    return WriteRealpaths(sorted({os.path.realpath(path) for path in paths}), True)


def assigns_or_wraps(parsed):
    words = simple_command(parsed.cmd) or []
    return any(segment.assigns for segment in parsed.segments) or \
        any(command_name(word) in FORWARDERS for word in words)


def conclude(payload, denials, parsed):
    targets = write_realpaths(parsed)
    if not targets.determinable or assigns_or_wraps(parsed):
        denials = [denial._replace(approvable=False) for denial in denials]
    outcome = settle(payload, GUARD_NAME, denials, targets.paths)
    if not outcome.approved:
        decide("deny", outcome.reason)


def main():
    signal.signal(signal.SIGALRM, on_timeout)
    signal.setitimer(signal.ITIMER_REAL, TIME_LIMIT)
    data = json.load(sys.stdin)
    cmd = data["tool_input"]["command"]
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
    too_long = effective_length(cmd) > MAX_CMD

    rm_options = rm_flags(cmd)
    if any(flags.recursive and flags.force for flags in rm_options):
        decide("deny", RM_RF_BLOCK)

    # 硬擋：force push
    if (re.search(GIT_WORD + r"\s+push\b", cmd) and re.search(r"(\s--force(-with-lease)?\b|\s-f\b)", cmd)) or \
            (not too_long and re.search(FORCE_RE, cmd)):
        decide("deny", FORCE_PUSH_BLOCK)

    # 硬擋：git add . / -A / --all
    if re.search(GIT_WORD + r"\s+add\s+(\.(\s|$)|-A\b|--all\b)", cmd):
        decide("deny", ADD_ALL_BLOCK)

    # 硬擋：強制刪分支 / 強制移除 worktree（/feature-flow：清理只用 -d / remove）
    if re.search(GIT_WORD + r"\s+branch\s+(-\w+\s+)*-D\b", cmd):
        decide("deny", BRANCH_D_BLOCK)
    if re.search(GIT_WORD + r"\s+worktree\s+remove\b", cmd) and re.search(r"(\s--force\b|\s-f\b)", cmd):
        decide("deny", WORKTREE_FORCE_BLOCK)

    # 硬擋：git clean 帶清除旗標（會洗掉未 commit / untracked 改動，含工人未回報的修正）
    if re.search(GIT_WORD + r"\s+clean\b", cmd) and re.search(r"\s-\w*[fdxX]", cmd):
        decide("deny", CLEAN_BLOCK)

    # 硬擋：git stash 變更操作（stash 堆疊跨 worktree 共用；乾淨樹上 push 是 no-op、pop 會彈出別人的 stash——2026-08-12/08-19 三起）
    if re.search(GIT_WORD + r"\s+(-C\s+\S+\s+)?stash\b", cmd) and not re.search(r"\bstash\s+(list|show)\b", cmd):
        decide("deny", STASH_BLOCK)

    # 硬擋：裸 npx（無 node_modules 時靜默抓 registry 新版產出假結果——/vue-dev 禁令）
    if re.search(r"(^|[;&|]\s*)(?i:npx)\s", cmd):
        decide("deny", "硬擋：裸 npx 被禁止——沒裝依賴時會靜默抓 registry 新版產出假結果。改用 pnpm exec <tool> 或 ./node_modules/.bin/<tool>（先確認依賴已依 lock 檔安裝）。")

    keyword = too_long_keyword(cmd, cwd) if too_long else None
    if keyword:
        deny(TOO_LONG_HEADLINE.format(MAX_CMD, keyword), MIKE_REVIEW)

    budget = Budget(GATE_BUDGET)
    parsed = None if too_long else parse(cmd, cwd)
    blocked = next(filter(None, map(hard_block, parsed.segments)), None) if parsed else None
    if blocked:
        decide("deny", blocked)
    readonly = simple_readonly(cmd)
    forms = push_forms(parsed, budget) if parsed else set()
    push = push_gate(parsed, budget, forms) if forms else None
    merge_decision = merge_gate(parsed, budget) if parsed else None
    main_denials = main_checkout_denials(parsed, merge_decision, budget) if parsed else []
    denials = gate_denials(parsed, readonly, push, main_denials) if parsed else []
    if denials:
        if merge_decision and merge_decision.decision == "deny":
            denials.append(Denial(merge_decision.reason, False))
        conclude(data, denials, parsed)

    # 強制詢問：覆蓋工作區未 commit 改動（退件教訓：曾洗掉工人未 commit 的修正）
    if re.search(GIT_WORD + r"\s+checkout\s+--\s", cmd):
        decide("ask", "警示：git checkout -- 會覆蓋未 commit 改動（變異還原請改用 cp 備份）。確定要丟棄？")
    if re.search(GIT_WORD + r"\s+restore\b", cmd) and not re.search(r"--staged\b", cmd):
        decide("ask", "警示：git restore 會覆蓋未 commit 改動。確定要丟棄？")

    if merge_decision:
        decide(*merge_decision)

    # 強制詢問：git reset --hard（丟棄工作區與 index）
    if re.search(GIT_WORD + r"\s+reset\s+(-\w+\s+)*--hard\b", cmd):
        decide("ask", "警示：git reset --hard 會丟棄未 commit 改動。確定？")

    # 強制詢問：遞迴刪除（rm -r 不帶 -f 也要問）與 find -delete
    if any(flags.recursive for flags in rm_options):
        decide("ask", "警示：遞迴刪除。目標路徑確認過了嗎？")
    if re.search(r"\b(?i:find)\b.*\s-delete\b", cmd):
        decide("ask", "警示：find -delete 批次刪除。先跑一次不帶 -delete 確認清單。")

    # 強制詢問：名稱疑似含 commit/push/部署的 script（hook 看不進 script 內容）
    if re.search(r"\b(?i:npm|pnpm|yarn)\s+run\s+(commit|push|deploy|release|publish)\b", cmd) or \
       re.search(r"\b(?i:make)\s+(deploy|release|publish|push)\b", cmd):
        decide("ask", "警示：此 script 名稱疑似含 commit/push/部署動作，hook 看不進內容。先讀 script 確認實際做什麼。")

    if readonly:
        allow()
    if re.search(r"\bnginx\b", cmd, re.IGNORECASE):
        decide("ask", "全域規則：nginx 相關操作需 Mike 確認。")

    allow()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        deny(CRASH_HEADLINE.format(type(e).__name__), mike_runs(RESCUE_COMMAND), RESCUE)
