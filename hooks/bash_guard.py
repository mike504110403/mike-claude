#!/usr/bin/env python3
"""PreToolUse hook（Bash）：硬擋危險命令；高風險動作 deny 並附下一步；nginx 與既有警示 ask。
bypassPermissions 下 ask 會被自動放行、只是提示，擋得住的只有 deny；Mike 在輸入框以 `! <指令>` 執行的指令不經 hook。
防的是自然寫出的高風險指令；刻意繞過（字串拼接、變數間接、同指令建 symlink 等）另走 OS 層，不在本 hook 範圍。

deny reason 一律由 file_guard.deny_reason 產生並跳脫控制字元：第一行說明擋什麼，第二行是下一步——`請 Mike 在輸入框執行：
! <指令>`（單段、無換行附原指令；多段只附違規那一段，其餘段不只是 cd 時註明未判定；heredoc、轉交、切不開、超長不附），
或 `請大腦先…`（push 證據未齊時）。依賴工作目錄的指令前面補 `cd <cwd> && `，以 `cd /絕對路徑` 開頭的不補。
hook 例外、壞 payload、逾 TIME_LIMIT 秒 → deny 附 file_guard.RESCUE。

問卷核准（流程與核對規則見 approval.py）：下列 deny 類別全部跑完、收齊命中後才決定。命中全部可核准時，reason 最後附核准題目
（含每個 deny 標題與寫入目標的 realpath），對話紀錄裡有 Mike 親答的有效核准就不再 deny，其後的 ask 照舊；任一命中不可核准就照
第一個 deny 原文、不附題目。整條指令不合 approval.simple_command 的文法（可選 `cd <tok> && ` 加一段只由安全字元組成、
不以賦值或 env 開頭的簡單指令），或解析後任何段帶賦值、任何 token 的 basename 是 FORWARDERS 的包裝指令，一律不可核准。可核准：gate-evidence waive、主 checkout 的 merge（限整條指令就是單獨一段 `[cd X &&] git [-C X] merge …`，git 與 merge
之間不得有 `-C` 以外的全域選項，且合併閘門證據齊）、
push 證據齊且組得出快照 push 指令、migration（核准不綁定 migration 檔內容）。不可核准：主 checkout 其他子命令（含 alias 與未知名稱）、
硬擋、超長、Bash 寫入受保護路徑（題目看不到寫入內容）、寫入對話紀錄、合併閘門缺紀錄、寫入目標判不出（變數、glob、inline 程式）、
例外與逾時。
寫入對話紀錄（~/.claude/projects 下的 .jsonl，核准的來源）與第 5 類同形判定（TRANSCRIPT_WRITES），第二行固定為
file_guard.TRANSCRIPT_NEXT_STEP。

解析：main 開頭解析一次（Parsed）。先依引號狀態去掉 `#` 註解，再以 shlex 切 token，以 `;`、`&&`、`|`、換行、括號
切段並逐段追 `cd`／`pushd`（`popd`、`cd -`、含變數 → 工作目錄無法判定）。段首的 shell 保留字（RESERVED_HEADS）、賦值
與轉交指令（FORWARDERS：sudo、env、timeout、xargs、ssh 等，以及 npx、pnpm／yarn／npm exec、bun／deno run、uv／poetry
run、bundle exec、dotenv、op／doppler／infisical／railway run、aws-vault／direnv exec 等 launcher；依選項 arity 剝掉，
`env -C`／`sudo -D`／`uv --directory` 更新工作目錄）剝掉。命令替換的工作目錄取所在指令的工作目錄，指令內有換目錄時
判不出，改走無法判定的退路。`sh -c`、`eval`、`env -S`、`echo …`／`cat <<E` 餵給從 stdin
讀指令的 shell、餵給 shell 的 heredoc、ssh／watch 轉交的字串、`find` 的每個 `-exec` 子句（引號外跳脫或加引號的 `;`、`(`、`)` 先換成佔位字，find 整段不斷），以及原始指令裡會被執行的
`$(…)` 與反引號（依引號狀態抽取：單引號內與跳脫的不算，雙引號內照算）遞迴展開；超過 NESTING_DEPTH 層或切不開的內層
改看字面。轉交執行的段（runs_here=False：find 的 `-exec` 子句、xargs／ssh／watch 之後的指令與其巢狀內層）在多段指令裡
命中時不附可複製指令；整條單段、無換行時照附原指令。`~`、`$HOME` 一律展開。

deny 類別（排在既有 ask 之前；寫入與 migration 兩類在單純唯讀指令免判）：
1. 超過 MAX_CMD 字元：不解析；同時含 `git`、`push`，或含 TOO_LONG_KEYWORDS，或 payload cwd 在 ~/.claude 之下且含
   `git` 或相對的受保護名稱 → deny。
2. `gate-evidence waive`：剝殼後指令頭（直譯器則取第一個引數）basename 符合 `gate-evid*` 且接 `waive`。
3. 主 checkout 的 git：目標 repo 是 ~/.claude（samefile）時，子命令只放行 MAIN_CHECKOUT_ALLOWED（`config` 只放行
   `--get` 系列），且不得帶 `--output`、`-c`／`--config-env`／`--exec-path`、EXEC_ENVIRONMENT 賦值、EXEC_OPTIONS 與
   SHORT_EXEC_OPTIONS；push 交給第 4 類。`-C`、`--git-dir`、`--work-tree`、GIT_DIR／GIT_WORK_TREE 都算目標。
   目標在 ~/.claude 之下但 git 判不出 toplevel → 視為主 checkout；目標無法判定或切不開 → 指令字面含 `.claude` 或
   payload cwd 在 ~/.claude 之下才算。merge 的 reason 附合併閘門判定。
4. push：git（含轉交）子命令是 push、`-c alias.*` 的值含 push、`git subtree push`、`gh repo create --push`、段首是
   `$…`／反引號且接 push（切不開時字面同時含 git 與 push）→ deny，任何 repo、任何形式。只有一個 push、整條以 `&&`
   串接、至多開頭一個 cd、push 前沒有移動 HEAD 的 git 時才跑 push 閘門（repo 取 GitCall），否則標無法判定。證據齊且
   快照一致附快照的 hash 指令給 Mike；快照後分支前進請大腦先回報差異；沒快照或無法判定請大腦先盤點；其餘請大腦先
   補證據。只是字面提到（commit 訊息、grep 引數、heredoc 內文）→ 其他 deny 類別都沒中時 ask。
5. 寫入受保護路徑（file_guard.protected_kind：~/.claude 的 GUARDED_NAMES 與 checks）：重導向目標（含 `>&` 檔名）、
   WRITERS 表各指令的目的端（cp／install／mv／ln 另算「目的端是目錄時每個來源落下的位置」）、`sed -i`／`gsed -i`／
   `perl -i`、git 的 `--output`、archive、`config -f`、clone 與 worktree add 目標、GIT_TRACE* 與 GOBIN 指到的路徑、
   pip 的 `--target`。整棵目錄的寫入（遞迴複製、mv、解壓、patch、ln）目標是受保護根的上層也算。相對路徑對該段的
   工作目錄解析；glob 不展開，逐層 fnmatch 受保護根（`*` 不配 `.` 開頭）。目標含變數或工作目錄無法判定 → 路徑含
   受保護名稱，且指令字面含 `.claude` 或 payload cwd 在 ~/.claude 之下才算。python／perl／ruby／node 的 `-c`／`-e`
   與餵給它們的 heredoc、awk 程式：提到受保護路徑（或同時含 `.claude` 與受保護名稱）且有寫入字樣即算。切不開 →
   字面提到受保護路徑且含寫入字樣即算。讀檔與執行受保護路徑下的程式不算寫入。
6. migration（R16）：帶命令替換的段一律看；賦值是執行類環境變數（EXEC_ENVIRONMENT），或名稱／值提到 migration
   且帶套用動詞（MIGRATION_VERBS）或 migrate 動作字的段一律看；其餘豁免只有三類——唯讀、編輯、檔案操作、cd、diff、不帶覆寫設定的
   git、不帶 `-exec` 類旗標的 `go test|build|vet`；測試或檢查的執行（pytest、`python -m pytest|unittest`、`node --test`、
   `npm|pnpm|yarn|bun test`、`make|just test*` 等）；`sh -c` 的程式字串（交給巢狀展開）。不豁免的段內任何字（含賦值的值、
   `--` 之後）取 basename、以英數以外的字元拆字命中 MIGRATION_TOKENS 即算，測試檔形狀（TEST_FILE）不算；`test-`／`check-`／
   `lint-` 前綴去掉後每個英數片段都是 migration 名詞、且同段不帶任何旗標、沒有字（含 `KEY=VAL`）拆出套用動詞才不算，其餘照算。make／just 要每個 target 都是測試形狀才豁免，
   測試 runner 的先執行模組選項（PRELOAD_OPTIONS）的值與要執行的檔案（路徑或帶副檔名、不是測試檔形狀）照判。
   echo／printf 只在寫檔時看字面；psql／mysql／mariadb 段在指令字面或該段工作目錄含 migrat 時算；supabase 以管線為
   單位（`;`、`&&`、`||`、換行切句）看 `db push|reset|pull`、`migration up|down|repair|squash`（`db pull --declarative`
   除外）；切不開與超過深度的內層看整段字面。豁免判錯的代價是誤擋（Mike `!`），不是放行。
heredoc：分隔字加引號、或內文沒有 `$(`／反引號，且內文只流進 git（`git commit -F - <<EOF`、`git commit -m "$(cat <<'EOF'`）
時內文不進判定；其他 heredoc 內文照算。收件者取剝殼後的指令頭；`cat <<E` 的結果被 shell、eval、source、`.` 執行時
內文當巢狀指令。`$(` 內另起引號上下文。

時間預算：子行程共用一條 deadline（模組載入時起算 GATE_BUDGET 秒），每個子行程 timeout＝min(3, 剩餘)，剩餘不足
MIN_SLICE 秒就無法判定。進 reason 的子行程輸出一律跳脫控制字元，例外訊息截到 ERROR_LIMIT 字。

合併閘門（主 checkout 以外的 repo）：只認 `[cd <path> &&] git [-C <path>] merge [--ff-only|--no-ff|--no-edit|-m <msg>]...
<branch>`（不帶 `-c` 等覆寫）。形狀對但 repo 無法判定或不是目錄、operand 不是恰好一個或是 `-` → ask。<branch> 去掉
refs/heads/、heads/ 前綴後須是本地分支，否則放行。`verify-run --check-record --repo <repo> --ref refs/heads/<branch>`：
exit 3（無設定）放行；目前分支不在它印的 PROTECTED 清單放行；1 deny；其他非 0 → ask；0 但 operand 解析到的 commit 不是
refs/heads/<branch> → ask；0 且帶 --no-ff → ask；0、沒帶 --ff-only 且 HEAD 不是 <branch> 的祖先 → ask；其餘放行。
已知漏抓：非單純形式的 merge、--squash、remote-tracking ref 或 hash 當 <branch>、超長指令、git pull、rebase、reset、
branch -f、checkout -B、cherry-pick、update-ref、`git fetch . x:dev`。

push 閘門判定順序：gate-evidence 先、push-plan 後，任一階段判缺就是「證據缺」。
1. gate-evidence check（每個 src ref）：exit 1 且有輸出 → 證據缺；例外記為無法判定，仍跑 push-plan。
2. push-plan（每個 refspec；沒指定 remote → 無法判定）：目的端 HEAD 解析成目前分支、去掉 refs/heads/；其他 refs/ 或
   tag → 無法判定；沒有 refs/remotes/<remote>/<分支> → 無法判定；src 等於 remote 追蹤分支 → 跳過；stage: mvp → 跳過；
   目的端沒有本地分支或改名推送 → 沒快照就證據缺、有快照則無法判定並列出會推的 commit；其餘跑 `push-plan check
   --no-fetch --remote --src`：0 → 待推清單併入 reason；1 → 證據缺（快照後分支前進）；2 且「找不到快照」→ 證據缺；
   其他 → 無法判定。
3. 兩階段都沒判缺 → 有無法判定就「無法判定」，否則「證據齊」。

已知漏抓：git alias 以外的包一層（script、alias、函式）、xargs 餵入的目標、直譯器或 script 檔案內的寫入與 push、
大括號展開、symlink 以外的間接（hard link、bind mount）、子殼 `(cd x)` 後的工作目錄（照 cd 之後算）、cd 失敗的分支、
heredoc 解析變體（註解內的 `<<`、半引號分隔字）、`supabase db $CMD` 與 `s$(echo upa)base db push`、
`echo push | xargs supabase db`、`docker exec`／`kubectl exec` 轉交、`python3 -m py_compile` 寫 `__pycache__`。
未涵蓋的 migration 工具：`prisma db push`、`typeorm migration:run`、`diesel migration run`、`dbmate up`。"""
import enum
import fnmatch
import glob
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from typing import Callable, NamedTuple, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from file_guard import (CLAUDE_HOME, PROTECTED_DENIAL, PROTECTED_NAMES, RESCUE, RESCUE_COMMAND, TRANSCRIPT_DENIAL,
                            TRANSCRIPT_NEXT_STEP, TRANSCRIPT_SUFFIX, TRANSCRIPTS_ROOT, ProtectedRoot, deny_reason,
                            mike_runs, protected_kind, protected_roots, respond, same_location, textually_under,
                            under_root, writes_transcript)
    from approval import Denial, one_line, printable, settle, simple_command
except Exception as import_error:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"bash_guard 無法載入 file_guard（{type(import_error).__name__}）\n"
                                    "請 Mike 在輸入框執行：! git -C ~/.claude log -3\n"
                                    "hook 壞了：repo 端檢視後以 `! git -C ~/.claude revert <hash>` 回退，再由大腦跑 "
                                    "`/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B "
                                    "~/.claude/bin/install-guards stage --commit <hash>` 重新安裝；系統層守衛壞了：大腦跑 "
                                    "`/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B "
                                    "~/.claude/bin/install-guards rollback`，請 Mike 在終端機（cmux 另開 terminal pane 或 "
                                    "Terminal.app）貼上它印出的指令；hook 全擋時 Mike 在終端機貼總開關 `/usr/bin/sudo /bin/rm "
                                    "\"/Library/Application Support/ClaudeCode/managed-settings.d/50-mike-guards.json\"; "
                                    "/usr/bin/sudo -k`，刪除後仍被擋就重開 session"}}))
    sys.exit(0)

SP = r"(?:\s|\\\n)+"
VAL = r"""(?:[^\s"']|"[^"\n]*"|'[^'\n]*')+"""
VAL_OPTS = r"(?:-C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source)"
WORD_END = r"""(?=[\s;&|)<>'"\\`$]|$)"""
GIT_GLOBAL = rf"(?:{SP}{VAL_OPTS}{SP}{VAL}|{SP}(?!{VAL_OPTS}(?:\s|\\\n|$))--?[A-Za-z][\w-]*(?:={VAL})?){{0,8}}"
PUSH_RE = r"\bgit" + GIT_GLOBAL + SP + "push" + WORD_END
FORCE_RE = PUSH_RE + r"(?:[^;&|\n]|\\\n)*(?:\s--force(?:-with-lease)?\b|\s-[A-Za-z0-9]*f[A-Za-z0-9]*" + WORD_END + r"|\s\+\S)"
MAX_CMD = 8192
NESTING_DEPTH = 3
MAX_SUBSTITUTION_NESTING = 64
TIME_LIMIT = 7
PUSH_HEADLINE = "Push 閘門：git push 一律由 Mike 執行（{}）"
PUSH_MENTION_ASK = "Push 閘門：指令字面提到 git push，但不是在執行它。\npush 閘門無法判定，請人工確認證據"
NON_SIMPLE_PUSH = "非單純形式的 push，閘門未驗證據"
SNAPSHOT_FIRST = "請大腦先執行：{}（盤點並回報 Mike 後再判定；Mike 不必執行）"
REPORT_DIFF_FIRST = "請大腦先把差異回報 Mike，經同意後才重跑 push-plan snapshot；Mike 不必執行"
EVIDENCE_FIRST = ("請大腦先補證據（依下列閘門說明跑 gate-evidence record，或親跑 ~/.claude/bin/gate-evidence check 確認）"
                  "後再判定；Mike 不必執行")
MIKE_REVIEW = "hook 未逐段判定此指令，不附可複製指令：請 Mike 檢視原指令後自行以 `!` 執行"
PARTIAL_NOTE = "（上列只是違規的那一段；其餘段未判定）"
WAIVE_DENIAL = "gate-evidence waive 是略過閘門，一律由 Mike 執行"
MIGRATION_DENIAL = "全域規則：DB migration 一律由 Mike 執行"
MAIN_CHECKOUT_HEADLINE = "主 checkout（{}）的 git {}：{}，一律由 Mike 執行"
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
MODULE_START = time.monotonic()
MERGE_FLAGS = {"--ff-only", "--no-ff", "--no-edit"}
MERGE_REF_RE = re.compile(r"[A-Za-z0-9._/+@-]+")
MERGE_UNDECIDED = "合併閘門無法判定，請人工確認"
MAIN_CHECKOUT_ALLOWED = frozenset({"commit", "add", "update-index", "hash-object", "worktree", "branch", "fetch", "log",
                                   "status", "diff", "show", "blame", "ls-files", "rev-parse", "ls-remote", "merge-base",
                                   "cat-file", "for-each-ref", "config", "rev-list", "ls-tree", "grep", "reflog",
                                   "show-ref", "describe", "shortlog", "check-ignore"})
EXEC_OPTIONS = ("--upload-pack", "--receive-pack", "--exec", "--ext-diff", "--open-files-in-pager")
SHORT_EXEC_OPTIONS = {"grep": "-O", "ls-remote": "-u"}
EXEC_ENVIRONMENT = re.compile(r"GIT_CONFIG\w*|GIT_EDITOR|GIT_SEQUENCE_EDITOR|GIT_EXTERNAL_DIFF|GIT_SSH\w*|GIT_EXEC_PATH|"
                              r"NODE_OPTIONS|BASH_ENV|ENV|PYTEST_ADDOPTS|PYTHONSTARTUP|RUBYOPT|PERL5OPT|LD_PRELOAD|"
                              r"DYLD_INSERT_LIBRARIES|"
                              r"GIT_PAGER|GIT_ASKPASS|PAGER|EDITOR|VISUAL")
GIT_TRACE = re.compile(r"GIT_TRACE\w*")
HEAD_MOVING = frozenset({"commit", "switch", "checkout", "merge", "rebase", "pull", "reset", "am", "cherry-pick",
                         "revert", "stash", "update-ref"})
RESERVED_HEADS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{"})
CD_HEADS = frozenset({"cd", "pushd", "popd"})
CONFIG_WRITES = frozenset({"--add", "--replace-all", "--edit", "-e", "--rename-section", "--remove-section"})
GIT_SUBCOMMAND_TEXT = re.compile(r"\bgit(?:\s+-[^\s]+(?:\s+[^\s-][^\s]*)?)*\s+([a-z][a-z-]*)")
GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"})
PUSH_SUBCOMMAND = re.compile(r"\$?push(?:\$.*)?", re.DOTALL)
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
TOO_LONG_KEYWORDS = re.compile(r"\.claude|waive|migrat|alembic|flyway|goose|supabase|psql|mysql|mariadb", re.IGNORECASE)
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=.*", re.DOTALL)
SAFE_WORD = re.compile(r"[\w@%+=:,./~${}-]+")
CD_ABSOLUTE = re.compile(r"\s*cd\s+['\"]?/")
SUBSTITUTION = re.compile(r"\$\s*\(|`")
ERROR_LIMIT = 200
LIST_LIMIT = 50
GO_TOOLCHAIN = frozenset({"test", "build", "vet"})
TEXT_COMMANDS = frozenset({"echo", "printf"})
SQL_CLIENTS = frozenset({"psql", "mysql", "mariadb"})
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
                           "yq", "sort", "uniq", "cut", "tr"},
    "編輯": frozenset({"vim", "vi", "nvim", "nano", "emacs", "code", "subl", "open", "sed", "gsed"}),
    "檔案操作": frozenset({"cp", "mv", "ln", "mkdir", "rmdir", "touch", "rm", "chmod", "chown", "find", "tree", "tee"}),
    "比對": frozenset({"diff", "cmp"}),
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


FORWARDERS = {
    "sudo": Forwarder(frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "--chdir", "-r", "-t", "-U", "-T"}),
                      chdir_options=frozenset({"-D", "--chdir"})),
    "env": Forwarder(frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
                     chdir_options=frozenset({"-C", "--chdir"}), script_options=frozenset({"-S", "--split-string"})),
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
}


class Evidence(enum.Enum):
    COMPLETE = "證據齊"
    MISSING = "證據缺"
    UNDECIDED = "無法判定"
    SKIPPED = "閘門不檢查"


class Breach(enum.Enum):
    SUBCOMMAND = "子命令不在白名單"
    WRITE_FLAG = "帶寫檔旗標 --output"
    CONFIG_WRITE = "config 不是讀取（只放行 --get 系列）"
    CONFIG_OVERRIDE = "帶 -c／--config-env 或 GIT_CONFIG_*／GIT_EDITOR 等環境變數，可改寫 git 執行的程式"
    EXEC_OPTION = "帶 --upload-pack／--receive-pack／--exec／--ext-diff，會執行外部程式"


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


class Budget:
    def __init__(self, seconds):
        self.deadline = MODULE_START + seconds

    def timeout(self):
        left = self.deadline - time.monotonic()
        if left < MIN_SLICE:
            raise BudgetExhausted(f"hook 時間預算剩 {max(left, 0):.2f} 秒")
        return min(CLI_TIMEOUT, left)


def run_cli(argv, budget):
    """以 bytes 讀再解碼：text=True 的 universal newlines 會把輸出裡的 \\r 變成換行，跳脫就來不及了。"""
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=budget.timeout())
    return subprocess.CompletedProcess(argv, p.returncode, p.stdout.decode("utf-8", "replace"),
                                       p.stderr.decode("utf-8", "replace"))


def cli_output(p):
    return "\n".join(printable(s.strip()) for s in (p.stdout, p.stderr) if s.strip())


def error_summary(exc):
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"子行程逾時（{exc.timeout:.1f} 秒）"
    return printable(f"{type(exc).__name__}: {exc}")[:ERROR_LIMIT]


def git_exit(repo, args, budget, meaning):
    """meaning 把 git 的 exit code 對到回傳值；其他 exit code 是 git 錯誤，raise。"""
    p = run_cli(["git", "-C", repo, *args], budget)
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
    repo, branch = request.repo, request.branch
    if not ref_exists(repo, f"refs/heads/{branch}", budget):
        return MergeVerdict(Evidence.SKIPPED, f"{one_line(branch)} 不是本地分支")
    p = run_cli([sys.executable, "-I", VERIFY_RUN, "--check-record", "--repo", repo, "--ref", f"refs/heads/{branch}"],
                budget)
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
    if p.returncode != 0:
        return MergeVerdict(Evidence.UNDECIDED, cli_output(p))
    if resolve_commit(repo, request.operand, budget) != resolve_commit(repo, f"refs/heads/{branch}", budget):
        return MergeVerdict(Evidence.UNDECIDED,
                            f"refname 有歧義：{one_line(request.operand)} 解析到的 commit 不是 refs/heads/{shown}（同名 tag 等）")
    if request.no_ff:
        return MergeVerdict(Evidence.UNDECIDED, "--no-ff 會產生 merge commit，合併結果沒有經過 verify-run 驗證")
    if not request.ff_only and not is_ancestor(repo, "HEAD", f"refs/heads/{branch}", budget):
        return MergeVerdict(Evidence.UNDECIDED,
                            f"{shown} 不能 fast-forward，合併會產生 merge commit，合併結果沒有經過 verify-run 驗證")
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
    args = [t for t in call.args if t not in ("-u", "--set-upstream")]
    if any(not t or t.startswith(("-", ":", "^")) or re.search(r"[$`]", t) for t in args):
        return None
    pairs = [(t.split(":", 1)[0], t.split(":", 1)[-1]) for t in args[1:]]
    return PushTarget(repo, args[0] if args else None, pairs)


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


def gate_evidence_phase(repo, remote, refs, budget):
    """任何例外都落到 unknown。"""
    notes, unknown = [], False
    try:
        for ref in refs or [None]:
            argv = [sys.executable, "-I", GATE, "check", "--repo", repo] + (["--ref", ref] if ref else []) + \
                   (["--remote", remote] if remote else [])
            p = run_cli(argv, budget)
            out = p.stdout.strip()
            if p.returncode == 1 and out:
                return PhaseResult(out, notes, unknown)
            unknown = unknown or p.returncode != 0
            notes += [out] if out else []
    except Exception:
        return PhaseResult(None, notes, True)
    return PhaseResult(None, notes, unknown)


class PushVerdict(NamedTuple):
    status: Evidence
    next_step: str
    lines: list
    approvable: bool = False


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
        quoted_remote = shlex.quote(one_line(remote))
        return " && ".join(f"git -C {shlex.quote(main)} push {quoted_remote} {resolve_commit(repo, src, budget)}:"
                           f"{shlex.quote(one_line(destination_branch(repo, dst, budget)))}"
                           for src, dst in pairs or [("HEAD", "HEAD")])
    except Exception:
        return None


def push_gate(parsed, budget=None):
    budget = budget or Budget(GATE_BUDGET)
    try:
        target = push_target(parsed)
    except Exception:
        target = None
    if target is None:
        return PushVerdict(Evidence.UNDECIDED, SNAPSHOT_FIRST.format(snapshot_suggestion(None, [], budget)),
                           [NON_SIMPLE_PUSH])
    evidence = gate_evidence_phase(target.repo, target.remote, [src for src, _ in target.pairs], budget)
    plan = push_plan_phase(target.repo, target.remote, target.pairs, budget)
    denials = [d for d in (evidence.denial, plan.denial) if d]
    status = Evidence.MISSING if denials else Evidence.UNDECIDED if evidence.unknown or plan.unknown \
        else Evidence.COMPLETE
    lines = denials + list(dict.fromkeys(evidence.notes + plan.notes))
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
    return head in READONLY_CMDS or (head in GATE_CLIS and args[:1] in (["record"], ["check"]))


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


def may_be_main_checkout(text, cwd):
    """目標無法判定時的退路：指令字面含 `.claude`，或 payload cwd 在 ~/.claude 之下。"""
    return ".claude" in text.casefold() or (bool(cwd) and textually_under(cwd, CLAUDE_HOME))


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
        return Head(os.path.basename(unwrapped.words[0]), unwrapped.runs_here)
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
            fed.append(Heredoc(receiver.name, body_text, scanned, not match.group(2), receiver.evaluated, receiver.runs_here))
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


def resolve_word(word, base):
    """`~`、`$HOME` 一律展開；含其他變數、反引號或 `{}`、相對路徑缺 base → None。不做 normpath：`..` 交給 realpath。"""
    expanded = os.path.expanduser(re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", "~", word))
    if re.search(r"[$`]|\{\}", expanded):
        return None
    path = expanded if os.path.isabs(expanded) else os.path.join(base, expanded) if base else None
    return path.rstrip("/") or "/" if path else None


def quote_word(word):
    return word if SAFE_WORD.fullmatch(word) else shlex.quote(word)


class Options(NamedTuple):
    found: list
    rest: list


def split_options(words, value_options):
    found, i = [], 0
    while i < len(words) and words[i].startswith("-") and words[i] != "-":
        word = words[i]
        if word == "--":
            return Options(found, words[i + 1:])
        name, has_value, value = word.partition("=") if word.startswith("--") else (word, "", "")
        if not word.startswith("--") and word[:2] in value_options and len(word) > 2:
            name, has_value, value = word[:2], "=", word[2:]
        elif not word.startswith("--") and len(word) > 2 and "-" + word[-1] in value_options:
            name = "-" + word[-1]
        if not has_value and name in value_options:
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


def unwrap(words, cwd):
    """段首的保留字、賦值與轉交指令剝掉；轉交指令的換目錄選項更新工作目錄，`env -S` 與 ssh／watch 的字串另判。"""
    assigns, forwarded, runs_here = {}, None, True
    while words:
        if words[0] in RESERVED_HEADS:
            words = words[1:]
            continue
        if ASSIGNMENT.fullmatch(words[0]):
            name, _, value = words[0].partition("=")
            assigns[name] = value
            words = words[1:]
            continue
        spec = FORWARDERS.get(os.path.basename(words[0]))
        if spec is None:
            break
        options = split_options(words[1:], spec.value_options)
        found, rest = options.found, options.rest
        if spec.subcommands:
            if rest[:1] not in [[name] for name in spec.subcommands]:
                break
            after = split_options(rest[1:], spec.value_options)
            found, rest = found + after.found, after.rest
        for name, value in found:
            if name in spec.chdir_options:
                cwd = resolve_word(value, cwd) if value else None
            if name in spec.script_options:
                forwarded = value
        words = rest[spec.positionals:]
        words = words[1:] if words[:1] == ["--"] else words
        runs_here = runs_here and spec.runs_here
        if spec.command_flag and words[:1] == [spec.command_flag]:
            return Unwrapped(assigns, [], words[1] if len(words) > 1 else "", cwd, runs_here)
        if spec.through_shell:
            forwarded = " ".join(words)
    return Unwrapped(assigns, words, forwarded, cwd, runs_here)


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
                   runs_here=runs_here and unwrapped.runs_here)


def head_of(segment):
    return os.path.basename(segment.words[0].lstrip("`")) if segment.words else ""


def directory_after(segment):
    head, args = head_of(segment), [w for w in segment.words[1:] if not w.startswith("-")]
    if head == "popd":
        return None
    if head not in ("cd", "pushd"):
        return segment.cwd
    target = args[0] if args else "~"
    return None if target == "-" else resolve_word(target, segment.cwd)


def is_separator(token):
    return bool(token) and set(token) <= set("();|&\n")


def is_statement_separator(token):
    return token == "||" or (bool(token) and set(token) <= set(";&\n"))


class Split(NamedTuple):
    segments: list
    separators: list


def split_segments(cmd, cwd, separator=is_separator):
    """切段並追 cd；shlex 切不開回 None。separators[i] 是 segments[i] 之後的分隔字。"""
    tokens = shell_tokens(escape_punctuation(cmd.replace("\\\n", "")), newline_separates=True)
    if tokens is None:
        return None
    here = resolve_word(cwd, None) if cwd else None
    segments, separators, current = [], [], []
    for token in tokens + [";"]:
        if not separator(token):
            current.append(token)
            continue
        if current:
            segment = make_segment(here, current)
            segments.append(segment)
            separators.append(token)
            here = directory_after(segment)
        elif separators:
            separators[-1] += token
        current = []
    return Split(segments, separators[:-1])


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


def nested_scripts(segment):
    head, args = head_of(segment), segment.words[1:]
    scripts = [Script(segment.forwarded, segment.cwd, False)] if segment.forwarded else []
    if head == "eval":
        scripts.append(Script(" ".join(args), segment.cwd, segment.runs_here))
    if head in SHELLS:
        scripts += [Script(args[i + 1], segment.cwd, segment.runs_here)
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


def segments_of(parts, cwd, depth):
    """所有段（含遞迴展開）；本層切不開回 None。內層切不開或超過深度的腳本收進 opaque，改看字面。"""
    split = split_segments(parts.bare, cwd)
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
        inner = segments_of(heredocs(script.text), script.cwd, depth - 1) if depth > 1 else None
        if inner is None:
            opaque.append(script.text)
            continue
        found += [s._replace(nested=True, runs_here=s.runs_here and script.runs_here) for s in inner.segments]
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


def parse(cmd, cwd):
    parts = heredocs(cmd)
    expansion = segments_of(parts, cwd, NESTING_DEPTH)
    if expansion is None:
        return Parsed(cmd, cwd, parts, False, [], [], [], [], False, [parts.bare])
    single = "\n" not in cmd and len(expansion.top) == 1
    return Parsed(cmd, cwd, parts, True, expansion.top, expansion.separators, expansion.segments,
                  pipelines(parts.bare) or [], single, expansion.opaque)


def top_index(parsed, segment):
    return next((i for i, s in enumerate(parsed.top) if s.source == segment.source and s.cwd == segment.cwd), None)


def and_chain(parsed, index):
    """全條只以 && 串接，且 cd 至多一個、只在開頭（cd 失敗時後面都不會跑）。"""
    cds = [i for i, s in enumerate(parsed.top) if head_of(s) in CD_HEADS]
    return all(sep == "&&" for sep in parsed.separators) and cds in ([], [0]) and index not in cds


def leading_cd_then(parsed, subcommand):
    """`[cd <path> &&] git … <subcommand> …` 的 GitCall；其他形狀回 None。"""
    shape = len(parsed.top) == 1 or (len(parsed.top) == 2 and head_of(parsed.top[0]) in CD_HEADS)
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
    others_only_cd = index is not None and all(head_of(s) in CD_HEADS for i, s in enumerate(parsed.top) if i != index)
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


def git_call(segment):
    if head_of(segment) != "git":
        return None
    repo, words = segment.cwd, segment.words[1:]
    extra = [segment.assigns[name] for name in ("GIT_DIR", "GIT_WORK_TREE") if name in segment.assigns]
    configs, overrides = [], any(EXEC_ENVIRONMENT.fullmatch(name) for name in segment.assigns)
    while words and words[0].startswith("-"):
        option, has_value, value = words.pop(0).partition("=")
        if option in GIT_VALUE_OPTIONS and not has_value:
            value = words.pop(0) if words else ""
        if option == "-C":
            repo = resolve_word(value, repo) if value else repo
        elif option in ("--git-dir", "--work-tree"):
            extra.append(value)
        elif option in ("-c", "--config-env"):
            configs.append(value)
            overrides = True
        elif option == "--exec-path" and has_value:
            overrides = True
    repos = [repo] + [resolve_word(path, repo) for path in extra]
    subcommand = re.sub(r"[`)]+$", "", words[0]) if words else ""
    return GitCall(subcommand, words[1:], [r for r in repos if r], any(r is None for r in repos), configs, overrides)


def aliases_push(call):
    return any(config.casefold().startswith("alias.") and "push" in config for config in call.configs)


def pushes(segment):
    call = git_call(segment)
    if call and (PUSH_SUBCOMMAND.fullmatch(call.subcommand) or aliases_push(call) or
                 (call.subcommand == "subtree" and "push" in call.args)):
        return True
    words = segment.words
    if words[:1] and head_of(segment) == "gh" and words[1:3] == ["repo", "create"] and "--push" in words:
        return True
    head = words[0] if words else ""
    return head == "push" or (head.startswith(("$", "`")) and "push" in words[1:3])


def unquoted(text):
    return re.sub(r"[\"'\\]", "", text)


def executes_push(parsed):
    literal = any("push" in unquoted(text) and "git" in unquoted(text) for text in parsed.opaque)
    return literal or any(pushes(segment) for segment in parsed.segments)


def in_main_checkout(path, budget):
    """在 ~/.claude 之下但 git 判不出 toplevel 也算。"""
    if not under_root(path, CLAUDE_HOME):
        return False
    try:
        p = run_cli(["git", "-C", path, "rev-parse", "--show-toplevel"], budget)
    except Exception:
        return True
    return p.returncode != 0 or same_location(p.stdout.strip(), CLAUDE_HOME)


def reads_config(args):
    return bool(args) and args[0].startswith("--get") and \
        not any(a in CONFIG_WRITES or a.startswith("--unset") for a in args)


def main_checkout_breach(call):
    short_exec = SHORT_EXEC_OPTIONS.get(call.subcommand)
    if call.overrides:
        return Breach.CONFIG_OVERRIDE
    if has_flag(call.args, EXEC_OPTIONS) or (short_exec and any(a.startswith(short_exec) for a in call.args)):
        return Breach.EXEC_OPTION
    if call.subcommand not in MAIN_CHECKOUT_ALLOWED:
        return Breach.SUBCOMMAND
    if call.subcommand == "config" and not reads_config(call.args):
        return Breach.CONFIG_WRITE
    if has_flag(call.args, ("--output",)):
        return Breach.WRITE_FLAG
    return None


class Violation(NamedTuple):
    call: GitCall
    breach: Breach
    segment: Optional[Segment]


def literal_main_checkout(text, parsed):
    if not may_be_main_checkout(parsed.heredocs.scan, parsed.cwd):
        return []
    words = [m.group(1) for m in GIT_SUBCOMMAND_TEXT.finditer(text)
             if m.group(1) not in MAIN_CHECKOUT_ALLOWED and m.group(1) != "push"]
    return [Violation(GitCall(word, [], [], True, [], False), Breach.SUBCOMMAND, None) for word in words]


def main_checkout_violations(parsed, budget):
    violations = [violation for text in parsed.opaque for violation in literal_main_checkout(text, parsed)]
    for segment in parsed.segments:
        call = git_call(segment)
        if call is None or PUSH_SUBCOMMAND.fullmatch(call.subcommand):
            continue
        breach = main_checkout_breach(call)
        if breach is None:
            continue
        unresolved_main = call.unresolved and may_be_main_checkout(parsed.heredocs.scan, parsed.cwd)
        if unresolved_main or any(in_main_checkout(repo, budget) for repo in call.repos):
            violations.append(Violation(call, breach, segment))
    return violations


def only_directory_option(segment):
    """原始 token 白名單：git 與 merge 之間只能沒有選項，或恰好一個 `-C <tok>`。"""
    words = segment.words
    global_options = words[1:words.index("merge")] if "merge" in words else None
    return global_options == [] or (global_options is not None and len(global_options) == 2 and global_options[0] == "-C")


def main_checkout_denial(parsed, violation, sole_merge, budget):
    call = violation.call
    reason = [MAIN_CHECKOUT_HEADLINE.format(CLAUDE_HOME, call.subcommand, violation.breach.value),
              *handoff(parsed, violation.segment)]
    if call.subcommand != "merge":
        return Denial(deny_reason(*reason), False)
    verdict = merge_verdict_of(lambda: merge_request(single_repo(call), call.args),
                               MergeVerdict(Evidence.UNDECIDED, "非單純形式的 merge，未查 verify-run 紀錄"), budget)
    approvable = verdict.status is Evidence.COMPLETE and sole_merge is not None and violation.segment is sole_merge and \
        only_directory_option(violation.segment)
    return Denial(deny_reason(*reason, f"合併閘門：{verdict.status.value}（{verdict.detail}）"), approvable)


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
    word: str
    tree: bool = False
    base: Optional[str] = None


def recursive(args):
    return any(RECURSIVE.fullmatch(a) for a in args)


def destination(args):
    directory = option_value(args, "-t", "--target-directory")
    return [directory] if directory is not None else operands(args, COPY_VALUE_OPTIONS)[-1:]


def sources(args):
    found = operands(args, COPY_VALUE_OPTIONS)
    return found if option_value(args, "-t", "--target-directory") is not None else found[:-1]


def into_destination(args, tree):
    """目的端與「目的端是目錄時」每個來源落下的位置。"""
    return [Target(word, tree) for word in destination(args)] + \
        [Target(os.path.join(directory, os.path.basename(src.rstrip("/"))), tree)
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
    **{name: operand_targets for name in ("tee", "chmod", "chown", "chgrp", "touch", "truncate", "rm", "rmdir",
                                          "unlink", "mkdir", "shred", "sponge")},
}
WRITE_SHAPE = re.compile(r">|(?<![\w+-])(?:" + "|".join(map(re.escape, sorted(WRITERS) + sorted(IN_PLACE))) +
                         r")(?![\w+-])|open\s*\(|\.write")


def clone_directory(found):
    if len(found) > 1:
        return found[1:2]
    return [re.sub(r"\.git$", "", os.path.basename(found[0].rstrip("/")))] if found else []


def git_write_targets(call):
    base = call.repos[0] if call.repos else None
    targets = [Target(word, False, base) for word in cluster_values(call.args, long="--output")]
    if call.subcommand == "archive":
        targets += [Target(word, False, base) for word in cluster_values(call.args, "o")]
    if call.subcommand == "config":
        config_file = option_value(call.args, "-f", "--file")
        targets += [Target(config_file, False, base)] if config_file else []
    if call.subcommand == "clone":
        targets += [Target(word, True, base) for word in clone_directory(operands(call.args, CLONE_VALUE_OPTIONS))]
    if call.subcommand == "worktree" and call.args[:1] == ["add"]:
        targets += [Target(word, True, base) for word in operands(call.args[1:], WORKTREE_ADD_VALUE_OPTIONS)[:1]]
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
    return targets + (git_write_targets(call) if call else [])


def component_matches(pattern, name):
    if name.startswith(".") and not pattern.startswith("."):
        return False
    return fnmatch.fnmatchcase(name.casefold(), pattern.casefold())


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


def target_kind(target, segment, parsed):
    path = resolve_word(target.word, target.base or segment.cwd)
    if path is None:
        unresolved = PROTECTED_COMPONENT.search(target.word) and may_be_main_checkout(parsed.cmd, parsed.cwd)
        return PROTECTED_DENIAL if unresolved else None
    if glob.has_magic(path):
        return pattern_kind(path, target.tree, protected_roots())
    return protected_kind(path, target.tree)


def transcript_kind(target, segment, parsed):
    path = resolve_word(target.word, target.base or segment.cwd)
    if path is None:
        named = target.word.casefold().endswith(TRANSCRIPT_SUFFIX) or PROJECTS_COMPONENT.search(target.word)
        return TRANSCRIPT_DENIAL if named and may_be_main_checkout(parsed.cmd, parsed.cwd) else None
    if glob.has_magic(path):
        return pattern_kind(path, target.tree, [ProtectedRoot(TRANSCRIPTS_ROOT, TRANSCRIPT_DENIAL)])
    return TRANSCRIPT_DENIAL if writes_transcript(path, target.tree) else None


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


def interpreter_name(word):
    base = os.path.basename(word)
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


def writes_in_code(code, cwd, refers):
    return refers(code, cwd) and bool(WRITE_IN_CODE.search(code))


def writes_in_awk(program, cwd, refers):
    return program is not None and refers(program, cwd) and bool(AWK_WRITE.search(program))


class WriteRule(NamedTuple):
    headline: str
    opaque: Callable[[str, Optional[str]], bool]
    target: Callable[[Target, Segment, Parsed], Optional[str]]
    refers: Callable[[str, Optional[str]], bool]


PROTECTED_WRITES = WriteRule(PROTECTED_DENIAL, protected_text, target_kind, refers_protected)
TRANSCRIPT_WRITES = WriteRule(TRANSCRIPT_DENIAL, transcript_text, transcript_kind, refers_transcripts)


def write_hit(parsed, rule):
    if any(rule.opaque(text, parsed.cwd) and WRITE_SHAPE.search(text) for text in parsed.opaque):
        return Hit(rule.headline, None)
    for segment in parsed.segments:
        kind = next((k for k in (rule.target(t, segment, parsed) for t in write_targets(segment)) if k), None)
        if kind:
            return Hit(kind, segment)
        if any(writes_in_code(code, segment.cwd, rule.refers) for code in inline_code(segment)) or \
                writes_in_awk(awk_program(segment), segment.cwd, rule.refers):
            return Hit(rule.headline, segment)
    fed_code = [doc.body for doc in parsed.heredocs.fed if interpreter_name(doc.receiver)]
    return Hit(rule.headline, None) if any(writes_in_code(code, parsed.cwd, rule.refers) for code in fed_code) else None


def segment_text(segment):
    return " ".join([f"{name}={value}" for name, value in segment.assigns.items()] + segment.words +
                    [r.target for r in segment.redirects])


def migration_exempt(segment):
    """R16 豁免（a）唯讀、編輯、檔案操作、cd、diff、不帶覆寫設定的 git、不帶 `-exec` 類旗標的 go 工具鏈；（b）測試或
    檢查的執行。帶命令替換的段、只有賦值的段一律不豁免；賦值是執行類環境變數或帶 migration 套用語意時也不豁免。"""
    if SUBSTITUTION.search(segment_text(segment)):
        return False
    if not segment.words:
        return not segment.assigns
    exempt = command_exempt(segment)
    return exempt and not any(assignment_runs_migration(name, value) for name, value in segment.assigns.items())


def command_exempt(segment):
    head, args = head_of(segment), segment.words[1:]
    if head in MIGRATION_EXEMPT_HEADS:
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


def runs_migration_tool(segment):
    """R16：段內任何字（basename 拆字）命中 migrate 類字詞即算；交給巢狀展開判的腳本字串、測試形狀的字不算。"""
    if head_of(segment) in TEXT_COMMANDS:
        return any(writes_file(r) for r in segment.redirects) and migration_text(" ".join(segment.words[1:]))
    scripts = {script.text for script in nested_scripts(segment)}
    words = [w for w in segment.words if w not in scripts] + [part for item in segment.assigns.items() for part in item]
    applying = acts_beyond_checking(segment.words + [f"{name}={value}" for name, value in segment.assigns.items()])
    return any(names_migration(word, applying) for word in words)


def runs_sql_migration(segment, parsed):
    """psql／mysql／mariadb 跑 migration 檔：指令字面或該段的工作目錄含 migration 字樣。"""
    if os.path.basename(segment.words[0]).casefold() not in SQL_CLIENTS:
        return False
    return bool(MIGRATION_PATH.search(parsed.heredocs.scan) or (segment.cwd and MIGRATION_PATH.search(segment.cwd)))


def migration_hit(parsed):
    if any(migration_text(text) for text in parsed.opaque):
        return Hit(MIGRATION_DENIAL, None)
    for segment in parsed.segments:
        if segment.words and not migration_exempt(segment) and \
                (runs_migration_tool(segment) or runs_sql_migration(segment, parsed)):
            return Hit(MIGRATION_DENIAL, segment)
    for pipeline in parsed.pipelines:
        if not all(migration_exempt(part) for part in pipeline) and \
                supabase_text(" | ".join(segment_text(part) for part in pipeline)):
            return Hit(MIGRATION_DENIAL, None)
    bodies = [doc.body for doc in parsed.heredocs.fed if doc.scanned]
    return Hit(MIGRATION_DENIAL, None) if any(migration_text(body) for body in bodies) else None


def waives(segment):
    words = segment.words
    if words and interpreter_name(words[0]):
        words = operands(words[1:])
    if not words or not fnmatch.fnmatchcase(os.path.basename(words[0]), "gate-evid*"):
        return False
    return [w for w in words[1:] if w != "--"][:1] == ["waive"]


def waive_hit(parsed):
    if any(re.search(r"gate-evidence\s+(--\s+)?waive", unquoted(text)) for text in parsed.opaque):
        return Hit(WAIVE_DENIAL, None)
    segment = next((s for s in parsed.segments if waives(s)), None)
    return Hit(WAIVE_DENIAL, segment) if segment else None


def too_long_keyword(cmd, cwd):
    if "git" in cmd and "push" in cmd:
        return "git push"
    if may_be_main_checkout("", cwd) and ("git" in cmd or PROTECTED_RELATIVE.search(cmd)):
        return "主 checkout 內的 git 或受保護路徑"
    found = TOO_LONG_KEYWORDS.search(cmd)
    return found.group(0) if found else None


def hit_denial(parsed, hit, approvable):
    return Denial(deny_reason(hit.headline, *handoff(parsed, hit.segment)), approvable)


def gate_denials(parsed, readonly, violations, sole_merge, budget):
    hit = waive_hit(parsed)
    denials = [hit_denial(parsed, hit, True)] if hit else []
    denials += [main_checkout_denial(parsed, violation, sole_merge, budget) for violation in violations]
    if executes_push(parsed):
        verdict = push_gate(parsed, budget)
        reason = deny_reason(PUSH_HEADLINE.format(verdict.status.value), verdict.next_step, *verdict.lines)
        denials.append(Denial(reason, verdict.approvable))
    if readonly:
        return denials
    protected, transcript, migration = (write_hit(parsed, PROTECTED_WRITES), write_hit(parsed, TRANSCRIPT_WRITES),
                                        migration_hit(parsed))
    denials += [hit_denial(parsed, protected, False)] if protected else []
    denials += [Denial(deny_reason(transcript.headline, TRANSCRIPT_NEXT_STEP), False)] if transcript else []
    denials += [hit_denial(parsed, migration, True)] if migration else []
    return denials


def sole_merge_segment(parsed):
    return parsed.top[-1] if leading_cd_then(parsed, "merge") else None


def main_checkout_judged(sole_merge, violations):
    return sole_merge is not None and any(violation.segment is sole_merge for violation in violations)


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
    paths = [resolve_word(target.word, target.base or segment.cwd) for segment in parsed.segments
             for target in write_targets(segment)]
    if code_may_write(parsed) or any(path is None or glob.has_magic(path) for path in paths):
        return WriteRealpaths([], False)
    return WriteRealpaths(sorted({os.path.realpath(path) for path in paths}), True)


def assigns_or_wraps(parsed):
    words = simple_command(parsed.cmd) or []
    return any(segment.assigns for segment in parsed.segments) or \
        any(os.path.basename(word) in FORWARDERS for word in words)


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
    too_long = len(cmd) > MAX_CMD

    # 硬擋：rm 帶有 r+f 組合旗標（rm -rf / -fr / -r -f ...）
    if re.search(r"\brm\s+(-[^\Wr]*r\w*\s+)*-\w*f", cmd) and re.search(r"\brm\s+(-\w*\s+)*-\w*r", cmd):
        decide("deny", "硬擋：rm -rf 被全域規則禁止。請改用精確路徑逐一刪除，或請 Mike 手動執行。")
    if re.search(r"\brm\s+-\w*(rf|fr)\w*\b", cmd):
        decide("deny", "硬擋：rm -rf 被全域規則禁止。請改用精確路徑逐一刪除，或請 Mike 手動執行。")

    # 硬擋：force push
    if (re.search(r"\bgit\s+push\b", cmd) and re.search(r"(\s--force(-with-lease)?\b|\s-f\b)", cmd)) or \
            (not too_long and re.search(FORCE_RE, cmd)):
        decide("deny", "硬擋：force push 被全域規則禁止。")

    # 硬擋：git add . / -A / --all
    if re.search(r"\bgit\s+add\s+(\.(\s|$)|-A\b|--all\b)", cmd):
        decide("deny", "硬擋：git add . / -A 被禁止，請逐一指定要加入的檔案。")

    # 硬擋：強制刪分支 / 強制移除 worktree（/feature-flow：清理只用 -d / remove）
    if re.search(r"\bgit\s+branch\s+(-\w+\s+)*-D\b", cmd):
        decide("deny", "硬擋：git branch -D 被禁止——分支未完全合併就先查明差在哪些 commit，清理只用 -d（/feature-flow）。")
    if re.search(r"\bgit\s+worktree\s+remove\b", cmd) and re.search(r"(\s--force\b|\s-f\b)", cmd):
        decide("deny", "硬擋：git worktree remove --force 被禁止——先查明未 commit 改動是什麼再處置（/feature-flow）。")

    # 硬擋：git clean 帶清除旗標（會洗掉未 commit / untracked 改動，含工人未回報的修正）
    if re.search(r"\bgit\s+clean\b", cmd) and re.search(r"\s-\w*[fdxX]", cmd):
        decide("deny", "硬擋：git clean -f/-d/-x 會洗掉未 commit 與 untracked 改動。先 git status 查明，逐一處置。")

    # 硬擋：git stash 變更操作（stash 堆疊跨 worktree 共用；乾淨樹上 push 是 no-op、pop 會彈出別人的 stash——2026-08-12/08-19 三起）
    if re.search(r"\bgit\s+(-C\s+\S+\s+)?stash\b", cmd) and not re.search(r"\bstash\s+(list|show)\b", cmd):
        decide("deny", "硬擋：git stash 變更操作被禁止（堆疊跨 worktree 共用，pop 會彈出別人的 WIP）。暫存改動用 cp 備份；取舊版用 git show <ref>:<path>；baseline 比對用 git diff <ref>。")

    # 硬擋：裸 npx（無 node_modules 時靜默抓 registry 新版產出假結果——/vue-dev 禁令）
    if re.search(r"(^|[;&|]\s*)npx\s", cmd):
        decide("deny", "硬擋：裸 npx 被禁止——沒裝依賴時會靜默抓 registry 新版產出假結果。改用 pnpm exec <tool> 或 ./node_modules/.bin/<tool>（先確認依賴已依 lock 檔安裝）。")

    keyword = too_long_keyword(cmd, cwd) if too_long else None
    if keyword:
        deny(TOO_LONG_HEADLINE.format(MAX_CMD, keyword), MIKE_REVIEW)

    budget = Budget(GATE_BUDGET)
    parsed = None if too_long else parse(cmd, cwd)
    readonly = simple_readonly(cmd)
    sole_merge = sole_merge_segment(parsed) if parsed else None
    violations = main_checkout_violations(parsed, budget) if parsed else []
    denials = gate_denials(parsed, readonly, violations, sole_merge, budget) if parsed else []
    judged = main_checkout_judged(sole_merge, violations)
    merge_decision = merge_gate(parsed, budget) if parsed and not judged else None
    if denials:
        if merge_decision and merge_decision.decision == "deny":
            denials.append(Denial(merge_decision.reason, False))
        conclude(data, denials, parsed)

    # 強制詢問：覆蓋工作區未 commit 改動（退件教訓：曾洗掉工人未 commit 的修正）
    if re.search(r"\bgit\s+checkout\s+--\s", cmd):
        decide("ask", "警示：git checkout -- 會覆蓋未 commit 改動（變異還原請改用 cp 備份）。確定要丟棄？")
    if re.search(r"\bgit\s+restore\b", cmd) and not re.search(r"--staged\b", cmd):
        decide("ask", "警示：git restore 會覆蓋未 commit 改動。確定要丟棄？")

    if merge_decision:
        decide(*merge_decision)
    if not too_long and (re.search(r"\bgit\s+push\b", cmd) or re.search(PUSH_RE, cmd)):
        decide("ask", PUSH_MENTION_ASK)

    # 強制詢問：git reset --hard（丟棄工作區與 index）
    if re.search(r"\bgit\s+reset\s+(-\w+\s+)*--hard\b", cmd):
        decide("ask", "警示：git reset --hard 會丟棄未 commit 改動。確定？")

    # 強制詢問：遞迴刪除（rm -r 不帶 -f 也要問）與 find -delete
    if re.search(r"\brm\s+(-\w*\s+)*-\w*r", cmd):
        decide("ask", "警示：遞迴刪除。目標路徑確認過了嗎？")
    if re.search(r"\bfind\b.*\s-delete\b", cmd):
        decide("ask", "警示：find -delete 批次刪除。先跑一次不帶 -delete 確認清單。")

    # 強制詢問：名稱疑似含 commit/push/部署的 script（hook 看不進 script 內容）
    if re.search(r"\b(npm|pnpm|yarn)\s+run\s+(commit|push|deploy|release|publish)\b", cmd) or \
       re.search(r"\bmake\s+(deploy|release|publish|push)\b", cmd):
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
