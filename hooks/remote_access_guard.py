#!/usr/bin/env python3
"""PreToolUse hook（managed settings，matcher `Bash|Monitor`，`onFailure: block`；使用者層同名 hook 已移除）：擋 agent 直接連遠端資料庫、或 ssh 進 VM 清單（VM_LIST）登記的 VM。只會輸出 deny 或不輸出。
Mike 用 bypass 模式，ask 會被自動放行，所以這支 hook 沒有 ask：判定命中、或命中目標工具卻無法判定，一律 deny；
其餘不輸出任何東西。被擋時 reason 請 Mike 在提示列打 `! <原指令>` 自己執行；DB 另附 PRODDATA_HINT（先用 /lottery-proddata 的地端副本）。
問卷核准（approval.py）：看完所有段、收齊命中才決定。只有整條指令是可選 `cd <tok> && ` 加 `ssh <目的地> <args…>`、合乎
approval.simple_command 的文法、沒有任何 `-` 開頭的 token，而且 `ssh -G <dest>` 與只讀系統設定的
`ssh -G -F /etc/ssh/ssh_config <dest>` 相比，只有 CONFIG_DIFFERENCES_ALLOWED 內的 key 不同時（系統 ssh 設定 root 擁有、視為可信；
其餘差異來自 agent 可寫的使用者設定），連向已登記 VM 的命中與 VM 清單未部署的命中可核准（reason 最後附題目）；ProxyCommand 帶出的命中、DB 客戶端、
scp／rsync／sftp 等其他工具、「無法確認目標主機」的命中、Undecidable 與守衛例外一律不可核准。核准路徑的任何例外都退回不附題目的
deny。

前置過濾：指令去掉引號與反斜線後用 TOOL_WORD 找 DB_CLIENTS 與 SSH_TOOLS 的字樣；沒命中就放行，不解析也不載入
ipaddress、subprocess。

解析：Lexer 是自寫的 shell 切詞器（要分得出單雙引號）。切段：`;`、`&&`、`||`、`|`、`&`、換行、`( )`。`$( )`、
反引號、`$(( ))`、`$[ ]` 裡的指令替換只在不帶引號或雙引號裡解析；單引號與 `$'…'` 裡不解析；`(( ))` 與 `$(( ))` 裡的
`<<` 不是 heredoc。heredoc 內文跳過，分隔字不帶引號（`<<EOF`）時內文的 `$( )` 照解析，餵給 SHELLS 的 heredoc 內文
當腳本解析。SHELLS 的 `-c`（含 `-lc`）、eval、watch（沒帶 -x 時參數接成 sh -c 腳本）、parallel（每個 `:::` 輸入代入
`{}` 或接在尾端後接成腳本）、ssh_config 的 ProxyCommand 往內再切，至多 MAX_DEPTH 層，超過算無法判定。外層的
`VAR=x`、`export` 與 hook 行程 os.environ 的 HOST_ENV 一路帶進內層。
每段跳過 `VAR=x`、STEP_WRAPPERS（逐一跳選項）、SHELL_KEYWORDS，SCAN_WRAPPERS（docker exec／compose exec／run、
kubectl 等）掃到第一個 TARGETS 字樣為止，取 basename、不分大小寫比對。xargs 會補上的參數一律換成 STDIN_VALUE：
沒有 -I／-i／-J 時接在尾端，有就取代替換字串，所以 `xargs psql -h`、`xargs -I % ssh %` 都是未知主機。
長選項依 getopt_long 縮寫規則比對各工具的帶值長選項表（long_matches）：完全相符優先，否則取所有前綴相符者。

A. DB_CLIENTS：主機取自 `-h`（含 `-hX` 與短選項串）、LONG_ROLES 的 host、URI（任何 `scheme://`，含多主機與
`?host=`）、libpq conninfo 的 `host=`／`hostaddr=`（每個位置參數與 `-d`、`--dbname`、`--maintenance-db`）、
mysqlsh 的 `[user@]host[:port]`、各工具 env 欄的環境變數。is_local：沒指定主機、`/` 開頭的 socket 路徑、localhost、
host.docker.internal、127.0.0.0/8、::1、0.0.0.0／::（含 ::ffff: 映射）算本機，其餘 deny。主機含 `$`、反引號、`{}`，
或由設定檔決定（LONG_ROLES 的 config、PGSERVICE、`service=`）→「無法確認目標主機」deny。容器內沒有例外。

B. SSH_TOOLS：目的地取自 `[user@]host`、`ssh://`、`scp://`、`sftp://`、`host:path`、rsync 的 `host::module` 與
`rsync://`。每個目的地跑 `ssh -G <SSH_KEEP 等表保留的選項> <目的地>`（只留設定類選項，連線、轉發、log 檔類拿掉；
rsync -e、mosh --ssh 的 ssh 指令也照此取選項），印出的 hostname、ProxyJump 每一跳（每跳再 ssh -G，至多 MAX_DEPTH 跳）、
ProxyCommand（展開 %h %p %r %n 後當指令解析）連同原字串，不分大小寫等於 VM 清單 `{"vms": [{"name", "host"}]}` 的 host 就
deny，不論 port。rsync daemon 形式不走 ssh，只比原字串。loopback VM 不列入清單。目的地含 `$`、反引號、`{}` → 無法確認。
ssh -G 會執行 ssh_config 的 `Match … exec`：那是在 hook 判定之前就跑的任意本機指令，就算最後判 deny 也已經執行、
逾時被殺也可能留下背景行程。所以 spawn 前先掃這次會生效的設定檔：有 -F 就是所有 -F 檔（`none` 除外），否則是
~/.ssh/config（依 HOME）與 SYSTEM_SSH_CONFIG，連同 Include 進來的檔（展開 ~ 與 glob，相對路徑依 ssh 規則接
~/.ssh 或 /etc/ssh，至多 MAX_DEPTH 層）；任一檔有含 exec 的 Match 行、Include 超過層數或含 `%`／`${`、-F 檔或
Include 到的檔讀不到、-o 帶 Match／Include → 不 spawn，判無法判定 deny。預設檔不存在不算錯（ssh 本身也略過）。

失效策略：VM 清單讀 VM_LIST_ENV 指的檔（managed drop-in 把它釘成空字串）或 VM_LIST（install-guards hosts 部署、root 擁有），
只在 B 規則真的遇到目的地時才讀，以 O_NOFOLLOW 開檔。檔案不存在 → B 對任何目的地都 deny（MISSING_VM_LIST，可否核准同
已登記 VM），A 照常。命中目標工具之後的任何失敗都 deny 並註明「無法判定」：VM 清單是 symlink、不是一般檔、壞檔或格式不符、
引號或括號不成對、巢狀超過 MAX_DEPTH、設定檔掃描不過、ssh -G 逾時（每次 SSH_TIMEOUT 秒、全部共用 SSH_BUDGET 秒）、
解析時的例外。ssh -G 非 0 結束（ssh 本身也會照樣失敗）或找不到 ssh → 只比原字串。payload 壞掉（不是 JSON、沒有
command）→ 寫 stderr、不輸出：連指令都沒有，擋下只會讓所有 Bash 都不能用，而 bash_guard 照樣對同一個 payload 回 ask。
stdin 一律以 UTF-8 解碼（不依 locale）；解不了視同壞 payload。已判 deny 但輸出失敗（stdout 寫入或 flush 例外，
如 pipe 已關閉）→ stderr 一行、exit 2 阻擋，不放行。

已知漏抓（照舊放行）：
- 工具名被拆開或間接取得：`$'\\x70sql'`、`$"…"` 區域化字串、變數當指令（`$P -h x`）、alias、shell function、
  `env -S '…'`。
- 包一層：腳本檔（`bash x.sh`、`./x.sh`）、`… | bash`、`bash -s`、`bash < file`、`source`、make／npm script、
  `flock -c`、`tmux new '…'`／`screen` 的指令字串、`arch -arm64 …`、`op run -- …`、`mise exec -- …`、
  parallel 的 `-S` 遠端執行、kubectl port-forward 與其他 tunnel、find `-exec` 之外的 find 結構。
- 設定檔與環境：`source .env`／`set -a` 帶進的 PGHOST、`~/.my.cnf` 的 [client] host、`pgcli -D`／`mycli --dsn`
  的別名、mycli `--ssh-host`、Bash 工具的 shell snapshot 另外 export 的變數（hook 只看得到自己的 os.environ）、
  HOME 與 passwd 家目錄不同時 ssh 實際讀的 ~/.ssh/config。
- 非 CLI 連線：python／node／go 程式直接開 socket 或用驅動、nc、telnet、socat、curl、GUI 工具；Bash 與 Monitor
  以外的工具（managed matcher 只掛 `Bash|Monitor`）。
- ssh 目的地之後的選項（`ssh host -o HostName=x`）、scp／sftp 的 `-S 程式`、rsync -e 不是 ssh、`GIT_SSH_COMMAND`、
  `git -c core.sshCommand`、ssh -G 非 0 結束時設定檔裡的 HostName、超過 MAX_DEPTH 跳的 ProxyJump 鏈。
- VM 只比清單的 host 字串，不做 DNS：VM 登記 IP、指令用 DNS 名且 ssh_config 沒有對應 HostName 就漏。
- 掃描型包裝以「第一個目標工具字樣」當起點，容器名或映像名剛好叫 psql／ssh 時起點會錯（仍依其後參數判定）；
  容器內連 compose 服務名（`psql -h db`）算遠端，會被擋。
- 超大或病態指令讓 hook 超過 managed drop-in 的 5 秒 timeout：hook 被殺，`onFailure: block` 擋下該次呼叫。
- shell 語法：case 分支的 `)`、zsh 專屬語法、`<<<` here-string 餵給 shell、`(( ))` 被 bash 退回解成巢狀子殼。"""
import errno
import functools
import json
import os
import re
import stat
import sys
import time
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from approval import Denial, Outcome, one_line, printable, settle, simple_command  # noqa: E402

GUARD_NAME = "remote_access_guard"
BLOCK_EXIT_CODE = 2
MULTILINE_NEXT_STEP = "指令含多行，請 Mike 檢視原指令後自行以 ! 執行。"
_exit = os._exit
UNKNOWN_HOST = "無法確認目標主機"
APPROVABLE_TOOL = "ssh"
CONFIG_DIFFERENCES_ALLOWED = frozenset({"hostname", "user", "port", "identityfile", "identitiesonly", "serveraliveinterval",
                                        "serveralivecountmax", "connecttimeout", "stricthostkeychecking",
                                        "userknownhostsfile", "addkeystoagent", "usekeychain", "loglevel", "compression",
                                        "hostkeyalias"})
VM_LIST_ENV = "REMOTE_HOSTS_FILE"
VM_LIST = "/Library/Application Support/ClaudeCode/remote-hosts.json"
MISSING_VM_LIST = "VM 清單未部署（install-guards hosts）"
SYSTEM_SSH_CONFIG = "/etc/ssh/ssh_config"
MAX_DEPTH = 3
SSH_TIMEOUT = 2.0
SSH_BUDGET = 3.0  # 秒，所有 ssh -G 共用；managed drop-in（bin/install-guards）的 hook timeout 是 5 秒
MIN_SLICE = 0.2
STDIN_VALUE = "$STDIN"
APPEND_INPUT = ""
PRODDATA_HINT = "查 prod 資料先用 /lottery-proddata 的地端副本；必須是此刻最新值時，請 Mike 以 `! <原指令>` 自行執行"


class DbClient(NamedTuple):
    short_values: str
    long_values: frozenset
    attached_only: str = ""
    conninfo_short: str = ""
    operand: str = ""
    env: Tuple[str, ...] = ()


PG_ENV = ("PGHOST", "PGHOSTADDR", "PGSERVICE")
MYSQL_ENV = ("MYSQL_HOST",)
HOST_ENV = PG_ENV + MYSQL_ENV
LONG_ROLES = {
    "host": "host", "dbname": "conninfo", "maintenance-db": "conninfo", "uri": "bare",
    "login-path": "config", "defaults-file": "config", "defaults-extra-file": "config",
    "defaults-group-suffix": "config",
}
PG_LONG = frozenset({
    "host", "port", "username", "dbname", "maintenance-db", "command", "file", "field-separator", "log-file",
    "output", "pset", "record-separator", "table-attr", "set", "variable", "schema", "exclude-schema", "table",
    "exclude-table", "exclude-table-data", "format", "jobs", "role", "superuser", "encoding", "lock-wait-timeout",
    "section", "compress", "snapshot", "extra-float-digits", "rows-per-insert", "filter", "extension",
    "exclude-extension", "database", "exclude-database", "index", "function", "trigger", "use-list", "tablespace",
    "template", "owner", "locale", "lc-collate", "lc-ctype", "strategy", "pgdata", "max-rate", "tablespace-mapping",
    "wal-method", "waldir", "checkpoint", "label", "slot", "target", "status-interval", "timeout", "parallel",
    "analyze-in-stages", "min-xid-age", "min-mxid-age", "buffer-usage-limit", "prompt", "row-limit", "dsn",
})
MYSQL_LONG = frozenset({
    "host", "port", "user", "database", "execute", "socket", "login-path", "defaults-file", "defaults-extra-file",
    "defaults-group-suffix", "init-command", "protocol", "character-sets-dir", "default-character-set", "ssl-ca",
    "ssl-cert", "ssl-key", "ssl-mode", "tls-version", "connect-timeout", "prompt", "pager", "tee", "bind-address",
    "plugin-dir", "default-auth", "server-public-key-path", "max-allowed-packet", "net-buffer-length", "delimiter",
    "result-file", "where", "tab", "ignore-table", "fields-terminated-by", "lines-terminated-by", "count", "sleep",
})
PG = {"long_values": PG_LONG, "env": PG_ENV}
MYSQL = {"long_values": MYSQL_LONG, "env": MYSQL_ENV}
DB_CLIENTS = {
    "psql": DbClient("cdfFhLopPRTUv", conninfo_short="d", operand="conninfo", **PG),
    "pg_dump": DbClient("deEfFhjnNpStTUZ", conninfo_short="d", operand="conninfo", **PG),
    "pg_dumpall": DbClient("dEfhlpSU", conninfo_short="d", **PG),
    "pg_restore": DbClient("dfFhIjLnNpPStTU", conninfo_short="d", **PG),
    "pg_basebackup": DbClient("cDdFhlprSsTtUXZ", conninfo_short="d", **PG),
    "pg_isready": DbClient("dhptU", conninfo_short="d", **PG),
    "createdb": DbClient("DEhlOpSTU", operand="plain", **PG),
    "dropdb": DbClient("hpU", operand="plain", **PG),
    "vacuumdb": DbClient("dhjnNPptU", conninfo_short="d", operand="conninfo", **PG),
    "reindexdb": DbClient("dhijpStU", conninfo_short="d", operand="conninfo", **PG),
    "clusterdb": DbClient("dhptU", conninfo_short="d", operand="conninfo", **PG),
    "pgcli": DbClient("hpUudDR", conninfo_short="d", operand="conninfo", **PG),
    "usql": DbClient("cfoPv", operand="uri", **PG),
    "mysql": DbClient("DehPSu", attached_only="p", **MYSQL),
    "mariadb": DbClient("DehPSu", attached_only="p", **MYSQL),
    "mysqldump": DbClient("hPSurwT", attached_only="p", **MYSQL),
    "mariadb-dump": DbClient("hPSurwT", attached_only="p", **MYSQL),
    "mysqladmin": DbClient("hPSuci", attached_only="p", **MYSQL),
    "mycli": DbClient("hPupSDRled", operand="uri", long_values=MYSQL_LONG | {"dsn", "logfile", "myclirc"},
                      env=MYSQL_ENV),
    "mysqlsh": DbClient("hPuSDef", attached_only="p", operand="bare",
                        long_values=MYSQL_LONG | {"uri", "file", "schema"}, env=MYSQL_ENV),
}

SSH_TOOLS = {"ssh", "autossh", "scp", "sftp", "rsync", "mosh", "sshfs"}
SSH_VALUES = "BbcDEeFIiJLlmOoPpQRSWw"
SCP_VALUES = "cDFiJloPSX"
SFTP_VALUES = "BbcDFiJloPRSsX"
SSHFS_VALUES = "opF"
RSYNC_VALUES = "BefMT"
RSYNC_LONG_VALUES = frozenset({
    "rsh", "rsync-path", "exclude", "include", "filter", "files-from", "exclude-from", "include-from", "temp-dir",
    "partial-dir", "compare-dest", "copy-dest", "link-dest", "backup-dir", "suffix", "chmod", "chown", "usermap",
    "groupmap", "log-file", "log-file-format", "out-format", "password-file", "port", "sockopts", "timeout",
    "contimeout", "bwlimit", "max-size", "min-size", "max-delete", "modify-window", "block-size", "checksum-choice",
    "compress-choice", "compress-level", "skip-compress", "info", "debug", "remote-option", "address", "iconv",
    "write-batch", "read-batch", "only-write-batch", "outbuf", "stop-after", "stop-at",
})
MOSH_LONG_VALUES = frozenset({"ssh", "port", "server", "predict", "family", "bind-server", "client",
                              "experimental-remote-ip"})
SSH_KEEP = {option: option for option in ("-F", "-o", "-l", "-p", "-J", "-P", "-4", "-6")}
SCP_KEEP = {"-F": "-F", "-o": "-o", "-J": "-J", "-P": "-p", "-4": "-4", "-6": "-6"}
SSHFS_KEEP = {"-F": "-F", "-p": "-p"}
NO_CONNECT_FLAGS = {"-G", "-V", "-Q"}


class Wrapper(NamedTuple):
    short_values: str = ""
    long_values: frozenset = frozenset()
    leading_operands: int = 0


SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
TARGETS = set(DB_CLIENTS) | SSH_TOOLS | SHELLS | {"eval", "watch", "parallel"}
STEP_WRAPPERS = {
    "env": Wrapper("uCSP", frozenset({"unset", "chdir", "split-string"})),
    "sudo": Wrapper("CDghpRrTtUu", frozenset({"close-from", "chdir", "group", "host", "prompt", "chroot", "role",
                                              "type", "command-timeout", "other-user", "user"})),
    "doas": Wrapper("Cu"),
    "exec": Wrapper("a"),
    "nohup": Wrapper(),
    "time": Wrapper("fo", frozenset({"format", "output"})),
    "command": Wrapper(),
    "builtin": Wrapper(),
    "timeout": Wrapper("ks", frozenset({"kill-after", "signal"}), leading_operands=1),
    "gtimeout": Wrapper("ks", frozenset({"kill-after", "signal"}), leading_operands=1),
    "nice": Wrapper("n", frozenset({"adjustment"})),
    "ionice": Wrapper("cnp", frozenset({"class", "classdata", "pid"})),
    "stdbuf": Wrapper("ioe", frozenset({"input", "output", "error"})),
    "caffeinate": Wrapper("tw"),
    "setsid": Wrapper(),
    "chronic": Wrapper(),
    "unbuffer": Wrapper(),
    "sshpass": Wrapper("pfdP"),
}
XARGS = Wrapper("aEIJLnPRSsd", frozenset({"arg-file", "eof", "max-lines", "max-args", "max-procs", "max-chars",
                                          "delimiter", "process-slot-var"}))
WATCH = Wrapper("n", frozenset({"interval", "differences"}))
PARALLEL = Wrapper("aCdEIjLNnPSsX", frozenset({
    "jobs", "sshlogin", "sshloginfile", "arg-file", "colsep", "delimiter", "eof", "replace", "max-args", "max-lines",
    "max-replace-args", "timeout", "joblog", "results", "tmpdir", "workdir", "env", "tag-string", "basefile",
    "transfer-file", "return", "load", "memfree", "delay", "retries", "halt", "nice", "profile"}))
PARALLEL_SEPARATORS = {":::", "::::", ":::+", "::::+"}
PARALLEL_FIELD = re.compile(r"\{[^{}\s]*\}")
SCAN_WRAPPERS = {"docker", "docker-compose", "podman", "kubectl", "find", "script", "strace"}
SHELL_KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
ENV_BUILTINS = {"export", "declare", "typeset", "readonly", "local"}

TOOL_WORD = re.compile(r"(?<![\w.-])(?:%s)(?![\w-])" % "|".join(
    re.escape(name) for name in sorted(set(DB_CLIENTS) | SSH_TOOLS, key=len, reverse=True)), re.IGNORECASE)
ASSIGNMENT = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<append>\+)?=")
PLACEHOLDER = re.compile(r"[$`]|\{\}")
REMOTE_OPERAND = re.compile(r"(?P<dest>(?:[^@/:]+@)?(?P<host>\[[^\]/]+\]|[^@/:\[\]]+)):")
CONNINFO_PAIR = re.compile(r"(\w+)\s*=\s*('(?:[^'\\]|\\.)*'|\S*)")
OPERATOR_CHARS = ";&|<>"
WORD_BREAK = " \t\r\n;&|<>()"
DQ_ESCAPES = '$`"\\\n'


class Op(NamedTuple):
    value: str


class Word(NamedTuple):
    text: str
    quoted: bool
    substitutions: tuple
    heredoc: Optional[str] = None


class Segment(NamedTuple):
    words: List[Word]
    redirects: List[Word]


class Endpoint(NamedTuple):
    host: str
    unknown: str = ""


class SshTarget(NamedTuple):
    dest: str
    host: str
    ssh_args: Tuple[str, ...]
    via_ssh: bool = True


class Launch(NamedTuple):
    name: str
    args: List[str]
    env: Dict[str, str]


class Finding(NamedTuple):
    tool: str
    host: str
    detail: str
    confirmed: bool
    config_safe: bool


class Short(NamedTuple):
    flags: str
    option: str
    value: Optional[str]


class ShellSyntaxError(Exception):
    pass


class Undecidable(Exception):
    pass


class Lexer:
    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.pending = []

    def char(self, offset=0):
        index = self.pos + offset
        return self.text[index] if index < len(self.text) else ""

    def tokens(self, closing=False):
        out = []
        depth = 0
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if ch in " \t\r":
                self.pos += 1
            elif ch == "\\" and self.char(1) == "\n":
                self.pos += 2
            elif ch == "#":
                end = self.text.find("\n", self.pos)
                self.pos = len(self.text) if end < 0 else end
            elif ch == "\n":
                self.pos += 1
                self.read_heredocs()
                out.append(Op("\n"))
            elif ch == ")" and closing and depth == 0:
                self.pos += 1
                return out
            elif ch == "(" and self.char(1) == "(":
                self.pos += 2
                substitutions = []
                self.read_arithmetic(substitutions, "))")
                out.append(Word("(())", True, tuple(substitutions)))
            elif ch in "()":
                depth += 1 if ch == "(" else -1
                self.pos += 1
                out.append(Op(ch))
            elif ch in OPERATOR_CHARS:
                out.append(Op(self.read_operator()))
            else:
                out.append(self.read_word())
                if len(out) > 1 and out[-2] in (Op("<<"), Op("<<-")):
                    self.pending.append((out, len(out) - 1, out[-2] == Op("<<-")))
        if closing:
            raise ShellSyntaxError("$( 沒有對應的 )")
        return out

    def read_operator(self):
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in OPERATOR_CHARS:
            self.pos += 1
        if self.text[start:self.pos] == "<<" and self.char() == "-":
            self.pos += 1
        return self.text[start:self.pos]

    def read_word(self):
        text, substitutions, quoted = [], [], False
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if ch in WORD_BREAK:
                break
            if ch == "\\":
                if self.char(1) != "\n":
                    text.append(self.char(1))
                    quoted = True
                self.pos += 2
            elif ch == "'":
                text.append(self.read_single())
                quoted = True
            elif ch == '"':
                self.pos += 1
                self.read_double(text, substitutions, '"')
                quoted = True
            elif ch == "$" and self.char(1) == "'":
                text.append(self.read_ansi_c())
                quoted = True
            else:
                self.read_expansion(text, substitutions)
        return Word("".join(text), quoted, tuple(substitutions))

    def read_single(self):
        end = self.text.find("'", self.pos + 1)
        if end < 0:
            raise ShellSyntaxError("單引號沒有結尾")
        value = self.text[self.pos + 1:end]
        self.pos = end + 1
        return value

    def read_ansi_c(self):
        index = self.pos + 2
        while index < len(self.text) and self.text[index] != "'":
            index += 2 if self.text[index] == "\\" else 1
        if index >= len(self.text):
            raise ShellSyntaxError("$' 沒有結尾")
        value = self.text[self.pos + 2:index]
        self.pos = index + 1
        return value

    def read_double(self, text, substitutions, terminator):
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if ch == terminator:
                self.pos += 1
                return
            following = self.char(1)
            if ch == "\\" and following and following in DQ_ESCAPES:
                if following != "\n":
                    text.append(following)
                self.pos += 2
            elif ch in "$`":
                self.read_expansion(text, substitutions)
            else:
                text.append(ch)
                self.pos += 1
        if terminator:
            raise ShellSyntaxError("雙引號沒有結尾")

    def read_expansion(self, text, substitutions):
        rest = self.text[self.pos:self.pos + 3]
        if rest == "$((":
            self.pos += 3
            self.read_arithmetic(substitutions, "))")
            text.append("$(())")
        elif rest[:2] == "$[":
            self.pos += 2
            self.read_arithmetic(substitutions, "]")
            text.append("$[]")
        elif rest[:2] == "$(":
            self.pos += 2
            substitutions.append(self.tokens(closing=True))
            text.append("$()")
        elif rest[:1] == "`":
            substitutions.append(self.read_backtick())
            text.append("$()")
        else:
            text.append(rest[:1])
            self.pos += 1

    def read_arithmetic(self, substitutions, end):
        opener, closer = ("(", ")") if end == "))" else ("[", "]")
        depth = 0
        while self.pos < len(self.text):
            if self.text.startswith("$((", self.pos):
                self.pos += 3
                self.read_arithmetic(substitutions, "))")
            elif self.text.startswith("$(", self.pos):
                self.pos += 2
                substitutions.append(self.tokens(closing=True))
            elif self.text[self.pos] == "`":
                substitutions.append(self.read_backtick())
            elif depth == 0 and self.text.startswith(end, self.pos):
                self.pos += len(end)
                return
            else:
                ch = self.text[self.pos]
                depth += (ch == opener) - (ch == closer)
                self.pos += 1
        raise ShellSyntaxError(f"算術展開沒有對應的 {end}")

    def read_backtick(self):
        index, inner = self.pos + 1, []
        while index < len(self.text) and self.text[index] != "`":
            if self.text[index] == "\\" and self.text[index + 1:index + 2] in ("`", "\\", "$"):
                index += 1
            inner.append(self.text[index])
            index += 1
        if index >= len(self.text):
            raise ShellSyntaxError("反引號沒有結尾")
        self.pos = index + 1
        return Lexer("".join(inner)).tokens()

    def read_heredocs(self):
        for tokens, index, strip_tabs in self.pending:
            delimiter = tokens[index]
            lines = []
            while self.pos < len(self.text):
                end = self.text.find("\n", self.pos)
                end = len(self.text) if end < 0 else end
                line = self.text[self.pos:end]
                self.pos = min(end + 1, len(self.text))
                if (line.lstrip("\t") if strip_tabs else line) == delimiter.text:
                    break
                lines.append(line)
            body = "\n".join(lines)
            expanded = () if delimiter.quoted else Lexer(body).body_substitutions()
            tokens[index] = delimiter._replace(heredoc=body, substitutions=delimiter.substitutions + expanded)
        self.pending = []

    def body_substitutions(self):
        substitutions = []
        self.read_double([], substitutions, None)
        return tuple(substitutions)


def segments(tokens) -> Iterator[Segment]:
    words, redirects, redirect_next = [], [], False
    for token in tokens:
        if isinstance(token, Op):
            if "<" in token.value or ">" in token.value:
                redirect_next = True
            else:
                yield Segment(words, redirects)
                words, redirects, redirect_next = [], [], False
            continue
        (redirects if redirect_next else words).append(token)
        redirect_next = False
    yield Segment(words, redirects)


def parse_short(word, values, attached=""):
    body = word[1:]
    for index, ch in enumerate(body):
        if ch in values or ch in attached:
            rest = body[index + 1:]
            return Short(body[:index], ch, rest if rest or ch in attached else None)
    return Short(body, "", None)


def long_matches(name, options):
    if name in options:
        return [name]
    return sorted(option for option in options if name and option.startswith(name))


def scan(words, short_values, long_values=frozenset(), attached=""):
    """逐一產生 (選項, 值)；旗標的值是 None，位置參數的選項是 None。縮寫的長選項依所有相符者各產生一次。"""
    rest = iter(words)
    for word in rest:
        if word == "--":
            for operand in rest:
                yield None, operand
            return
        if word.startswith("--"):
            name, eq, value = word[2:].partition("=")
            matches = long_matches(name, long_values)
            if not matches:
                yield "--" + name, value if eq else None
                continue
            if not eq:
                value = next(rest, "")
            for match in matches:
                yield "--" + match, value
        elif word.startswith("-") and len(word) > 1:
            short = parse_short(word, short_values, attached)
            for flag in short.flags:
                yield "-" + flag, None
            if short.option:
                yield "-" + short.option, next(rest, "") if short.value is None else short.value
        else:
            yield None, word


def split_scan(words, short_values, long_values=frozenset()):
    options, operands = [], []
    for option, value in scan(words, short_values, long_values):
        if option is None:
            operands.append(value)
        else:
            options.append((option, value))
    return options, operands


def first_operand(words, wrapper):
    index = 0
    while index < len(words):
        word = words[index]
        if word == "--":
            return index + 1
        if not word.startswith("-") or word == "-":
            return index
        index += 1
        if word.startswith("--"):
            name, eq, _ = word[2:].partition("=")
            index += not eq and bool(long_matches(name, wrapper.long_values))
        else:
            short = parse_short(word, wrapper.short_values)
            index += bool(short.option) and short.value is None
    return index


def xargs_options(words):
    """回傳 (選項佔用的字數, 替換字串)；沒有 -I／-i／-J／--replace 時替換字串是 APPEND_INPUT。"""
    replace, index = APPEND_INPUT, 0
    while index < len(words):
        word = words[index]
        if word == "--":
            return index + 1, replace
        if not word.startswith("-") or word == "-":
            break
        index += 1
        if word.startswith("--"):
            name, eq, value = word[2:].partition("=")
            if long_matches(name, {"replace"}):
                replace = value if eq else "{}"
            elif not eq and long_matches(name, XARGS.long_values):
                index += 1
            continue
        short = parse_short(word, XARGS.short_values, attached="i")
        if short.option == "i":
            replace = short.value or "{}"
        elif short.option:
            value = short.value
            if value is None:
                value = words[index] if index < len(words) else ""
                index += 1
            if short.option in "IJ":
                replace = value
    return index, replace


def fill_stdin(args, replace):
    if replace is None:
        return args
    if replace == APPEND_INPUT:
        return args + [STDIN_VALUE]
    return [arg.replace(replace, STDIN_VALUE) for arg in args]


def command_name(word):
    return os.path.basename(word).lower()


def find_command(words, env):
    env, index, replace = dict(env), 0, None
    while index < len(words):
        word = words[index]
        name = command_name(word)
        assignment = ASSIGNMENT.match(word)
        if assignment:
            env[assignment["name"]] = word[assignment.end():]
            index += 1
        elif name in TARGETS:
            return Launch(name, fill_stdin(words[index + 1:], replace), env)
        elif name == "xargs":
            consumed, replace = xargs_options(words[index + 1:])
            index += 1 + consumed
        elif name in STEP_WRAPPERS:
            wrapper = STEP_WRAPPERS[name]
            index += 1 + first_operand(words[index + 1:], wrapper) + wrapper.leading_operands
        elif word in SHELL_KEYWORDS:
            index += 1
        elif name in SCAN_WRAPPERS:
            index += 1
            while index < len(words) and command_name(words[index]) not in TARGETS:
                assignment = ASSIGNMENT.match(words[index])
                if assignment:
                    env[assignment["name"]] = words[index][assignment.end():]
                index += 1
        else:
            return None
    return None


def shell_script(args):
    has_c, rest = False, iter(args)
    for arg in rest:
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            next(rest, None)
        elif arg.startswith("--"):
            continue
        elif arg[:1] in "-+" and len(arg) > 1:
            has_c = has_c or "c" in arg[1:]
        else:
            return arg if has_c else None
    return None


def parallel_scripts(args):
    words = args[first_operand(args, PARALLEL):]
    separators = [index for index, word in enumerate(words) if word in PARALLEL_SEPARATORS]
    command = words[:separators[0]] if separators else words
    if not command:
        return []
    inputs = [word for word in words[len(command):] if word not in PARALLEL_SEPARATORS]
    if not separators or any(words[index].startswith("::::") for index in separators):
        inputs.append(STDIN_VALUE)
    scripts = []
    for value in inputs:
        filled = [PARALLEL_FIELD.sub(lambda _: value, word) for word in command]
        scripts.append(" ".join(filled if filled != command else command + [value]))
    return scripts


def watch_command(args):
    start = first_operand(args, WATCH)
    exec_mode = any(bool(long_matches(option[2:], {"exec"})) if option.startswith("--") else
                    option.startswith("-") and "x" in parse_short(option, WATCH.short_values).flags
                    for option in args[:start])
    return exec_mode, args[start:]


def record_exports(words, env):
    for word in words:
        assignment = ASSIGNMENT.match(word)
        name = assignment["name"] if assignment else word
        if name not in HOST_ENV:
            continue
        if assignment is None:
            env.setdefault(name, "$" + name)
        elif assignment["append"]:
            env[name] = "$" + name + word[assignment.end():]
        else:
            env[name] = word[assignment.end():]


def strip_port(host):
    if host.startswith("["):
        return host[1:host.index("]")] if "]" in host else host[1:]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def setting_endpoints(key, value):
    key = key.lower()
    if key in ("host", "hostaddr"):
        return [Endpoint(host) for host in value.split(",")]
    if key == "service":
        return [Endpoint(value, "service= 由 pg_service.conf 決定主機")]
    return []


def uri_endpoints(text):
    rest = text.partition("://")[2] if "://" in text else text
    netloc, tail = re.match(r"([^/?#]*)(.*)", rest, re.S).groups()
    endpoints = [Endpoint(unquote(strip_port(host))) for host in netloc.rpartition("@")[2].split(",")]
    for item in tail.partition("?")[2].partition("#")[0].split("&"):
        key, _, value = item.partition("=")
        endpoints += setting_endpoints(key, unquote(value))
    return endpoints


def keyword_endpoints(text):
    endpoints = []
    for key, value in CONNINFO_PAIR.findall(text):
        if value.startswith("'"):
            value = re.sub(r"\\(.)", r"\1", value[1:-1])
        endpoints += setting_endpoints(key, value)
    return endpoints


def conninfo_endpoints(text, mode):
    if "://" in text:
        return uri_endpoints(text)
    if mode == "conninfo" and "=" in text:
        return keyword_endpoints(text)
    if mode == "bare":
        return uri_endpoints(text)
    if PLACEHOLDER.search(text):
        return [Endpoint(text, "連線字串是變數")]
    return []


def db_endpoints(spec, args, env):
    endpoints = []
    for key in spec.env:
        if key not in env:
            continue
        if key == "PGSERVICE":
            endpoints.append(Endpoint(env[key], "PGSERVICE 由 pg_service.conf 決定主機"))
        else:
            endpoints += [Endpoint(host) for host in env[key].split(",")]
    conninfo_options = {"-" + ch for ch in spec.conninfo_short}
    for option, value in scan(args, spec.short_values, spec.long_values, spec.attached_only):
        role = LONG_ROLES.get(option[2:]) if option else None
        if option is None:
            if spec.operand:
                endpoints += conninfo_endpoints(value, spec.operand)
        elif value is None:
            continue
        elif option == "-h" or role == "host":
            endpoints += [Endpoint(host) for host in value.split(",")]
        elif option in conninfo_options:
            endpoints += conninfo_endpoints(value, "conninfo")
        elif role == "config":
            endpoints.append(Endpoint(value, f"{option} 由設定檔決定主機"))
        elif role:
            endpoints += conninfo_endpoints(value, role)
    return endpoints


def normalize_host(host):
    host = host.strip().lower().rstrip(".")
    return host[1:-1] if host.startswith("[") and host.endswith("]") else host


def is_local(host):
    import ipaddress

    host = normalize_host(host)
    if not host or host.startswith("/") or host in ("localhost", "host.docker.internal"):
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_loopback or address.is_unspecified


def endpoint_problem(endpoint):
    if endpoint.unknown:
        return f"{UNKNOWN_HOST}：{endpoint.unknown}"
    if PLACEHOLDER.search(endpoint.host):
        return f"{UNKNOWN_HOST}：主機是變數或佔位符"
    return None if is_local(endpoint.host) else "非本機主機"


def ssh_g_args(options, keep):
    args = []
    for option, value in options:
        mapped = keep.get(option)
        if mapped:
            args += [mapped] if value is None else [mapped, value]
    return tuple(args)


def destination_target(dest, ssh_args):
    host = uri_endpoints(dest)[0].host if "://" in dest else dest.rpartition("@")[2]
    return SshTarget(dest, host, ssh_args)


def remote_operand(text, ssh_args, bare):
    if re.match(r"(scp|sftp)://", text):
        return SshTarget("ssh://" + text.partition("://")[2].split("/", 1)[0], uri_endpoints(text)[0].host, ssh_args)
    match = REMOTE_OPERAND.match(text)
    if match:
        return SshTarget(match.group("dest"), normalize_host(match.group("host")), ssh_args)
    return destination_target(text, ssh_args) if bare else None


def rsync_operand(text, ssh_args):
    if text.startswith("rsync://"):
        return SshTarget(text, uri_endpoints(text)[0].host, (), via_ssh=False)
    match = REMOTE_OPERAND.match(text)
    if not match:
        return None
    daemon = text[match.end():].startswith(":")
    return SshTarget(match.group("dest"), normalize_host(match.group("host")), ssh_args, via_ssh=not daemon)


def remote_shell_args(command):
    words = [token.text for token in Lexer(command).tokens() if isinstance(token, Word)]
    if not words or command_name(words[0]) not in ("ssh", "autossh"):
        return ()
    options = []
    for option, value in scan(words[1:], SSH_VALUES):
        if option is None:
            break
        options.append((option, value))
    return ssh_g_args(options, SSH_KEEP)


def autossh_args(args):
    index = 0
    while index < len(args) and (args[index] in ("-f", "-V") or args[index].startswith("-M")):
        index += 2 if args[index] == "-M" else 1
    return args[index:]


def ssh_targets(name, args):
    if name in ("ssh", "autossh"):
        options = []
        for option, value in scan(autossh_args(args) if name == "autossh" else args, SSH_VALUES):
            if option in NO_CONNECT_FLAGS:
                return []
            if option is None:
                return [destination_target(value, ssh_g_args(options, SSH_KEEP))]
            options.append((option, value))
        return []
    if name in ("scp", "sftp"):
        options, operands = split_scan(args, SCP_VALUES if name == "scp" else SFTP_VALUES)
        ssh_args = ssh_g_args(options, SCP_KEEP)
        candidates = operands if name == "scp" else operands[:1]
        return [t for t in (remote_operand(o, ssh_args, bare=name == "sftp") for o in candidates) if t]
    if name == "rsync":
        options, operands = split_scan(args, RSYNC_VALUES, RSYNC_LONG_VALUES)
        rsh = [value for option, value in options if option in ("-e", "--rsh") and value]
        ssh_args = remote_shell_args(rsh[-1]) if rsh else ()
        return [t for t in (rsync_operand(o, ssh_args) for o in operands) if t]
    if name == "mosh":
        options, operands = split_scan(args, "p", MOSH_LONG_VALUES)
        rsh = [value for option, value in options if option == "--ssh" and value]
        ssh_args = remote_shell_args(rsh[-1]) if rsh else ()
        return [destination_target(operands[0], ssh_args)] if operands else []
    options, operands = split_scan(args, SSHFS_VALUES)
    ssh_args = ssh_g_args(options, SSHFS_KEEP)
    targets = [t for t in (remote_operand(o, ssh_args, bare=False) for o in operands) if t]
    return targets[:1]


def jump_specs(value):
    return [] if not value or value.lower() == "none" else value.split(",")


def jump_dest(spec):
    return spec if "://" in spec else "ssh://" + spec


def config_file_args(ssh_args):
    args = []
    for index, arg in enumerate(ssh_args[:-1]):
        if arg == "-F":
            args += ["-F", ssh_args[index + 1]]
    return tuple(args)


def expand_proxy(command, config, dest):
    tokens = {"h": config.get("hostname", ""), "p": config.get("port", ""), "r": config.get("user", ""),
              "n": dest, "%": "%"}
    return re.sub(r"%(.)", lambda m: tokens.get(m.group(1), m.group(0)), command)


def config_words(line, path):
    import shlex

    try:
        words = shlex.split(line, comments=True)
    except ValueError:
        raise Undecidable(f"ssh 設定檔 {path} 有無法解析的行")
    if not words:
        return "", []
    head, _, rest = words[0].partition("=")
    return head.lower(), ([rest] if rest else []) + words[1:]


def runs_exec(arguments):
    return any(word.lower().lstrip("!").partition("=")[0] == "exec" for word in arguments)


def include_paths(pattern, user_config):
    import glob

    if "%" in pattern or "${" in pattern:
        raise Undecidable(f"ssh 設定的 Include {pattern} 含展開符號")
    path = os.path.expanduser(pattern)
    if not os.path.isabs(path):
        path = os.path.join(os.path.expanduser("~/.ssh") if user_config else os.path.dirname(SYSTEM_SSH_CONFIG), path)
    return sorted(glob.glob(path))


def scan_ssh_config(path, required, user_config, depth):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        if required:
            raise Undecidable(f"讀不到 ssh 設定檔 {path}")
        return
    except OSError as exc:
        raise Undecidable(f"讀不到 ssh 設定檔 {path}（{type(exc).__name__}）")
    for line in lines:
        keyword, arguments = config_words(line, path)
        if keyword == "match" and runs_exec(arguments):
            raise Undecidable(f"ssh 設定檔 {path} 有 Match exec，ssh -G 會執行它")
        if keyword == "include":
            if depth >= MAX_DEPTH:
                raise Undecidable(f"ssh 設定檔 Include 超過 {MAX_DEPTH} 層")
            for pattern in arguments:
                for included in include_paths(pattern, user_config):
                    scan_ssh_config(included, True, user_config, depth + 1)


def vm_list_path():
    return os.environ.get(VM_LIST_ENV) or VM_LIST


def read_vm_list(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Undecidable(f"{path} 不是一般檔")
        with os.fdopen(fd, encoding="utf-8", closefd=False) as handle:
            return json.load(handle)
    finally:
        os.close(fd)


class VmList(NamedTuple):
    deployed: bool
    names: Dict[str, str]


UNDEPLOYED_VMS = VmList(False, {})


def load_vms(path) -> VmList:
    try:
        data = read_vm_list(path)
    except FileNotFoundError:
        return UNDEPLOYED_VMS
    except OSError as exc:
        raise Undecidable(f"{path} 是 symlink" if exc.errno == errno.ELOOP else f"{path} 無法讀取（{type(exc).__name__}）")
    except ValueError as exc:
        raise Undecidable(f"{path} 無法讀取（{type(exc).__name__}）")
    try:
        entries = [(c["host"], c.get("name", "")) for c in data["vms"]]
    except (KeyError, TypeError, AttributeError) as exc:
        raise Undecidable(f"{path} 格式不符（{type(exc).__name__}）")
    names = {normalize_host(host): name for host, name in entries if isinstance(host, str) and not is_local(host)}
    return VmList(True, names)


def initial_env():
    return {key: os.environ[key] for key in HOST_ENV if key in os.environ}


class Guard:
    def __init__(self, command, cwd=None):
        self.command = command
        self.cwd = cwd if isinstance(cwd, str) and os.path.isdir(cwd) else None
        self.deadline = time.monotonic() + SSH_BUDGET
        self.safe_configs = set()
        self._settings = {}

    @functools.cached_property
    def vms(self):
        return load_vms(vm_list_path())

    def inspect(self):
        yield from self.inspect_text(self.command, MAX_DEPTH + 1, initial_env())

    def inspect_text(self, text, depth, env):
        if depth <= 0:
            raise Undecidable(f"巢狀超過 {MAX_DEPTH} 層")
        try:
            tokens = Lexer(text).tokens()
        except ShellSyntaxError as exc:
            raise Undecidable(f"無法解析指令：{exc}")
        yield from self.inspect_tokens(tokens, depth, dict(env))

    def inspect_tokens(self, tokens, depth, env):
        for segment in segments(tokens):
            for word in segment.words + segment.redirects:
                for substitution in word.substitutions:
                    yield from self.inspect_tokens(substitution, depth, dict(env))
            yield from self.inspect_segment(segment, env, depth)

    def inspect_segment(self, segment, env, depth):
        words = [word.text for word in segment.words]
        if not words:
            return
        if words[0] in ENV_BUILTINS or all(ASSIGNMENT.match(word) for word in words):
            record_exports(words, env)
            return
        if words[0] == "unset":
            for word in words[1:]:
                env.pop(word, None)
            return
        heredoc = next((word.heredoc for word in segment.redirects if word.heredoc is not None), None)
        yield from self.inspect_command(words, env, depth, heredoc)

    def inspect_command(self, words, env, depth, heredoc=None):
        launch = find_command(words, env)
        if launch is None:
            return
        if launch.name in SHELLS:
            script = shell_script(launch.args)
            script = heredoc if script is None else script
            if script is not None:
                yield from self.inspect_text(script, depth - 1, launch.env)
        elif launch.name == "eval":
            yield from self.inspect_text(" ".join(launch.args), depth - 1, launch.env)
        elif launch.name == "watch":
            exec_mode, command = watch_command(launch.args)
            if exec_mode:
                yield from self.inspect_command(command, launch.env, depth)
            elif command:
                yield from self.inspect_text(" ".join(command), depth - 1, launch.env)
        elif launch.name == "parallel":
            for script in parallel_scripts(launch.args):
                yield from self.inspect_text(script, depth - 1, launch.env)
        elif launch.name in DB_CLIENTS:
            yield from self.db_findings(launch)
        else:
            yield from self.ssh_findings(launch, depth)

    def db_findings(self, launch):
        for endpoint in db_endpoints(DB_CLIENTS[launch.name], launch.args, launch.env):
            problem = endpoint_problem(endpoint)
            if problem:
                yield Finding(launch.name, endpoint.host or "（未指定）", problem, False, False)

    def ssh_findings(self, launch, depth):
        targets = ssh_targets(launch.name, launch.args)
        if not targets or (self.vms.deployed and not self.vms.names):
            return
        for target in targets:
            yield from self.check_target(launch.name, target, depth, launch.env)

    def check_target(self, tool, target, depth, env):
        if not target.host or PLACEHOLDER.search(target.host):
            yield Finding(tool, target.host or "（未指定）", f"{UNKNOWN_HOST}：主機是變數、佔位符或來自 stdin", False,
                          False)
            return
        proxies = []
        hosts = [target.host]
        config_safe = False
        if target.via_ssh:
            hosts += self.resolve(target.dest, target.ssh_args, MAX_DEPTH, proxies)
            config_safe = self.adds_only_allowed_settings(target.ssh_args, target.dest)
        yield from self.vm_findings(tool, target.host, hosts, config_safe)
        for command in proxies:
            for finding in self.inspect_text(command, depth - 1, env):
                yield finding._replace(config_safe=False)

    def vm_findings(self, tool, dest, hosts, config_safe):
        if not self.vms.deployed:
            yield Finding(tool, dest, MISSING_VM_LIST, True, config_safe)
            return
        for host in hosts:
            name = self.vms.names.get(normalize_host(host))
            if name is not None:
                yield Finding(tool, host, f"已登記 VM「{name}」", True, config_safe)

    def resolve(self, dest, ssh_args, hops, proxies):
        config = self.ssh_config(ssh_args, dest)
        if config is None:
            return []
        hosts = [config.get("hostname", "")]
        for spec in jump_specs(config.get("proxyjump", "")):
            hosts.append(destination_target(jump_dest(spec), ()).host)
            if hops > 1:
                hosts += self.resolve(jump_dest(spec), config_file_args(ssh_args), hops - 1, proxies)
        proxy = config.get("proxycommand", "none")
        if proxy.lower() != "none":
            proxies.append(expand_proxy(proxy, config, dest))
        return hosts

    def config_files(self, ssh_args):
        explicit = [ssh_args[index + 1] for index, arg in enumerate(ssh_args[:-1]) if arg == "-F"]
        if not explicit:
            return ((os.path.expanduser("~/.ssh/config"), False, True), (SYSTEM_SSH_CONFIG, False, False))
        base = self.cwd or os.getcwd()
        return tuple((os.path.join(base, os.path.expanduser(path)), True, True)
                     for path in explicit if path.lower() != "none")

    def ensure_configs_inert(self, ssh_args):
        for index, arg in enumerate(ssh_args[:-1]):
            if arg == "-o" and config_words(ssh_args[index + 1], "-o")[0] in ("match", "include"):
                raise Undecidable("-o 帶 Match／Include，ssh -G 可能執行設定裡的指令")
        files = self.config_files(ssh_args)
        if files in self.safe_configs:
            return
        for path, required, user_config in files:
            scan_ssh_config(path, required, user_config, 1)
        self.safe_configs.add(files)

    def adds_only_allowed_settings(self, ssh_args, dest):
        configured = self.ssh_settings(tuple(ssh_args), dest)
        baseline = self.ssh_settings((*ssh_args, "-F", SYSTEM_SSH_CONFIG), dest)
        if configured is None or baseline is None:
            return False
        changed = {key for key in configured.keys() | baseline.keys() if configured.get(key) != baseline.get(key)}
        return changed <= CONFIG_DIFFERENCES_ALLOWED

    def ssh_config(self, ssh_args, dest):
        settings = self.ssh_settings(tuple(ssh_args), dest)
        return None if settings is None else {key: values[0] for key, values in settings.items()}

    def ssh_settings(self, ssh_args, dest):
        if (ssh_args, dest) not in self._settings:
            self._settings[(ssh_args, dest)] = self.read_ssh_settings(ssh_args, dest)
        return self._settings[(ssh_args, dest)]

    def read_ssh_settings(self, ssh_args, dest):
        import subprocess

        if dest.startswith("-"):
            return None
        self.ensure_configs_inert(ssh_args)
        remaining = self.deadline - time.monotonic()
        if remaining < MIN_SLICE:
            raise Undecidable(f"ssh -G 時間預算 {SSH_BUDGET:g} 秒用完")
        try:
            result = subprocess.run(["ssh", "-G", *ssh_args, dest], capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL, timeout=min(SSH_TIMEOUT, remaining), cwd=self.cwd)
        except subprocess.TimeoutExpired:
            raise Undecidable(f"ssh -G 逾時（{SSH_TIMEOUT:g} 秒）")
        except OSError:
            return None
        if result.returncode != 0:
            return None
        settings = {}
        for line in result.stdout.splitlines():
            key, _, value = line.partition(" ")
            settings[key.lower()] = settings.get(key.lower(), ()) + (value,)
        return settings


def mentioned_tools(command):
    return {match.group(0).lower() for match in TOOL_WORD.finditer(re.sub(r"[\"'\\]", "", command))}


def deny_reason(headline, db_hint, command):
    lines = [headline] + ([PRODDATA_HINT] if db_hint else [])
    if "\n" in command or "\r" in command:
        lines.append(MULTILINE_NEXT_STEP)
    else:
        lines.append(f"確需直接執行，請 Mike 在提示列自行輸入：! {command}")
    return printable("\n".join(lines))


def finding_reason(finding, command):
    headline = f"遠端連線守衛：已擋下 {finding.tool} 連向 {one_line(finding.host)}（{one_line(finding.detail)}）。"
    return deny_reason(headline, finding.tool in DB_CLIENTS, command)


def undecidable_reason(detail, tools, command):
    headline = f"遠端連線守衛：無法判定（{one_line(detail)}）。指令含 {', '.join(sorted(tools))}，視同遠端連線擋下。"
    return deny_reason(headline, bool(tools & set(DB_CLIENTS)), command)


def deny_output(reason):
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=True)


def block_after_output_failure():
    try:
        sys.stderr.write("remote_access_guard: deny output failed, blocking with exit 2\n")
        sys.stderr.flush()
    finally:
        _exit(BLOCK_EXIT_CODE)


def deny(reason):
    try:
        sys.stdout.write(deny_output(reason) + "\n")
        sys.stdout.flush()
    except Exception:
        block_after_output_failure()
    sys.exit(0)


def plain_ssh(command):
    words = simple_command(command)
    return bool(words) and words[0] == APPROVABLE_TOOL and not any(word.startswith("-") for word in words)


def finding_approvable(finding, plain):
    return plain and finding.tool == APPROVABLE_TOOL and finding.confirmed and finding.config_safe


def inspection_denials(command, cwd, tools):
    guard, findings, failures = Guard(command, cwd), [], []
    try:
        for finding in guard.inspect():
            findings.append(finding)
    except Undecidable as exc:
        failures.append(Denial(undecidable_reason(str(exc), tools, command), False))
    except Exception as exc:
        print(f"remote_access_guard 例外：{type(exc).__name__}: {exc}", file=sys.stderr)
        failures.append(Denial(undecidable_reason(f"守衛例外 {type(exc).__name__}", tools, command), False))
    plain = plain_ssh(command)
    return [Denial(finding_reason(finding, command), finding_approvable(finding, plain)) for finding in findings] + failures


def conclude(payload, denials):
    try:
        outcome = settle(payload, GUARD_NAME, denials)
    except Exception:
        outcome = Outcome(False, denials[0].reason)
    if not outcome.approved:
        deny(outcome.reason)


def main():
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    command = payload["tool_input"]["command"]
    if not isinstance(command, str):
        raise TypeError("tool_input.command 不是字串")
    tools = mentioned_tools(command)
    if not tools:
        return
    denials = inspection_denials(command, payload.get("cwd"), tools)
    if denials:
        conclude(payload, denials)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"remote_access_guard 無法讀取 payload（{type(e).__name__}），本次不判定。", file=sys.stderr)
