#!/usr/bin/env python3
"""PreToolUse hook（Bash／PowerShell）：硬擋危險命令；正式分支 push、reset --hard、遞迴刪除 deny 並請 Mike 貼到終端機；其餘 push、nginx、migration 等 ask。

T3 的 session 跑在 bypassPermissions，ask 會自動放行，只有 deny 擋得住。
"""
import base64
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys


def respond(decision, reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }))
    sys.exit(0)


GIT_BEFORE = re.compile(r"\bgit(?:\.exe)?\s+(?:-\S+\s+\S+\s+)*\s?$")
DELETE_ALIASES = r"(?:remove-item|ri|rm|del|erase|rd|rmdir)"
# 指令名前可為行首、分隔符、空白或引號（powershell -Command "Remove-Item ..."、cmd /c "rd ..."）
PS_DELETE_CMD = re.compile(r"(?:^|[;&|({\"'`]\s*|\s)" + DELETE_ALIASES + r"(?=\s)", re.IGNORECASE)


def windows_recursive_delete(cmd):
    """PowerShell 參數可縮寫且不分大小寫（-r / -rec / -Recurse、-fo / -Force）；cmd 用 /s /q（可連寫 /s/q）。
    回傳 "deny"（遞迴＋強制）、"ask"（只遞迴）或 None。"""
    verdict = None
    for m in PS_DELETE_CMD.finditer(cmd):
        if GIT_BEFORE.search(cmd[:m.start() + 1]):
            continue
        seg = re.split(r"[;|&\n]", cmd[m.end():], maxsplit=1)[0]
        ps_flags = [f.lower() for f in re.findall(r"(?:^|\s)-([A-Za-z]+)", seg)]
        cmd_flags = [c.lower() for grp in re.findall(r"(?:^|\s)((?:/[A-Za-z])+)(?=[\s\"']|$)", seg) for c in grp[1::2]]
        recurse = "s" in cmd_flags or any("recurse".startswith(f) for f in ps_flags)
        force = "q" in cmd_flags or any(len(f) >= 2 and "force".startswith(f) for f in ps_flags)
        if recurse and force:
            return "deny"
        # 旗標：PowerShell 的 -X、cmd 的 /s /q（可連寫）；其餘都算刪除目標（含 /c/... 這種 Git Bash 路徑）
        targets = [t for t in seg.split()
                   if t != "--" and not t.startswith("-") and not re.fullmatch(r"(?:/[A-Za-z])+", t)
                   and not re.match(r"\d*>", t)]
        if recurse and not (targets and all(in_scratch(t, cmd) for t in targets)):
            verdict = "ask"
    # 管線批次刪除（gci -Recurse | Remove-Item、| ForEach-Object { Remove-Item ... }），等同 find -delete
    # 刪除指令只在「指令位置」才算：緊接 | 或 {，或經 xargs / ForEach-Object / % 轉呼
    if re.search(r"\s-r\w*\b[^;\n]*[|{]\s*(?:(?:xargs(?:\s+-\S+)*|foreach-object|foreach|%)\s*\{?\s*)?"
                 + DELETE_ALIASES + r"(?=\s|$|\})", cmd, re.IGNORECASE):
        verdict = verdict or "ask"
    return verdict


# (?![.\w])：HKU.cache 這類檔名不算
HIVE = r"(HKLM|HKEY_LOCAL_MACHINE|HKCR|HKEY_CLASSES_ROOT|HKU|HKEY_USERS)(?![.\w])"
SYSTEM_ADMIN = re.compile("|".join([
    r"\bwinget(\.exe)?\s+(--?\S+\s+)*(install|add|uninstall|remove|rm|upgrade|update|import|repair|configure)\b",
    r"\bmsiexec\b",
    r"\bchoco(\.exe)?\s+(install|uninstall|upgrade)\b",
    r"\bSet-ExecutionPolicy\b(?![^;|&\n]*-Scope\s+Process\b)",
    r"\breg(\.exe)?\s+(add|delete|copy|restore|load|unload)\s+[\"']?" + HIVE,
    r"\breg(\.exe)?\s+import\b",
    r"\bregedit(\.exe)?\b",
    r"\bsc(\.exe)?\s+(config|create|delete|start|stop|pause|continue|failure|sdset|privs)\b",
    r"\b(Set|New|Remove|Start|Stop|Restart|Suspend)-Service\b",
    r"(?<![-\w])(spsv|sasv)\s",
    r"\bnet(\.exe)?\s+(stop|start|pause|continue)\b",
    r"\bnet(\.exe)?\s+(user|localgroup)\b[^;|&\n]*\s[/-]+(add|delete)\b",
    r"\bschtasks(\.exe)?\s+[/-]+(create|delete|change)\b",
    r"\b(Register|Unregister|Set)-ScheduledTask\b",
    r"\b(bcdedit|dism|netsh|takeown|icacls)(\.exe)?\b",
    r"\b(Set|Add|Remove)-MpPreference\b",
    r"\b(Enable|Disable)-WindowsOptionalFeature\b",
    r"\b(Add|Remove)-WindowsCapability\b",
    r"\b(shutdown(\.exe)?\s|Restart-Computer\b|Stop-Computer\b)",
    # machine 級環境變數（系統 PATH）
    r"\bsetx(\.exe)?\b[^;|&\n]*\s[/-]+M\b",
    r"SetEnvironmentVariable\b[^\n]*\bMachine\b",
    # 直接跑安裝檔（winget 沒有的套件）
    r"\.msi\b",
    r"\bStart-Process\b[^;|&\n]*\.exe\b",
    r"\.exe\b[^;|&\n]*\s[/-]{1,2}(quiet|qn|passive|VERYSILENT|SILENT|S)(?![\w/])",
    # 防火牆、本機帳號（cmd 版 netsh／net user 在上面）
    r"\b(New|Set|Remove|Enable|Disable|Rename|Copy)-NetFirewall\w+\b",
    r"\b(New|Set|Remove|Enable|Disable|Rename)-LocalUser\b",
    r"\b(Add|Remove)-LocalGroupMember\b",
    # 全機信任憑證
    r"\bcertutil(\.exe)?\b[^;|&\n]*[/-]+(addstore|delstore|importpfx)\b",
    r"\bImport-(Pfx)?Certificate\b[^\n]*LocalMachine",
]), re.IGNORECASE)

HIVE_RE = re.compile(HIVE, re.IGNORECASE)
REG_WRITE = re.compile(r"(?<![-\w])((Set|New|Remove|Rename|Copy|Move|Clear)-Item(Property)?|sp|si|ni|rp|ri)\s", re.IGNORECASE)
# 寫入動作（重導、PowerShell 寫檔 cmdlet、cp/mv/tee/sed -i/rm、Python open）
WRITE_VERB = re.compile(r"(?<![\d&])>(?!&|\s*(/dev/null|\$null|nul)\b)|\b(Add|Set|Clear)-Content\b|\bOut-File\b|\b(Copy|Move|Remove|New|Rename)-Item\b|"
                        r"(?<![-\w])(cp|mv|tee|rm|ri|del|sc|ac)\s|\bsed\s+(-\w+\s+)*-i|\bopen\(|\bwrite", re.IGNORECASE)
SYSTEM_DIR = re.compile(r"(?:[A-Za-z]:|/[a-z])[\\/]+(Windows|Program Files( \(x86\))?|ProgramData)\b", re.IGNORECASE)
# PATH 類環境變數設定只是讀取路徑（例：export PATH="/c/Program Files/Go/bin:$PATH"），判斷系統目錄前先拿掉
PATH_ASSIGN = re.compile(r"""(?:\bexport\s+|\$env:)?\b(?:PATH|Path|GOROOT|GOPATH)\s*\+?=\s*(?:"[^"]*"|'[^']*'|[^\s;&|]*)""")
# 唯一防線本身：settings.json 與 hooks/
GUARD_FILES = re.compile(r"\.claude[\\/]+(settings(\.local)?\.json|hooks[\\/])", re.IGNORECASE)
# 執行 migration 才問：工具名在指令位置且帶子指令／旗標，或框架的 migrate 子指令；
# 檔名（migrate.go、migrations/0001.sql）、測試名（TestMigrate）不算。
MIGRATION_RUN = re.compile("|".join([
    r"(?:^|[\s;&|(])(?:goose|alembic|flyway|dbmate|migrate)(?:\.exe)?\s+(?:-|up\b|down\b|apply\b|upgrade\b|downgrade\b|"
    r"migrate\b|redo\b|reset\b|force\b|goto\b|status\b|stamp\b|clean\b|repair\b|baseline\b)",
    r"\bmanage\.py\s+migrate\b",
    r"\bdb:migrate\b",
    r"\b(?:prisma|knex|sequelize|typeorm|drizzle-kit)\s+(?:migrate|migration:run|db:migrate|push)\b",
    r"(?:^|[\s;&|(])(?:make|npm\s+run|pnpm(?:\s+run)?|yarn)\s+[\w:-]*migrat",
]), re.IGNORECASE)

# 前面不能是 - 或字母數字：排除 docker run --rm、git-rm 這類
POSIX_RM_CMD = re.compile(r"(?<![-\w])rm(\.exe)?(?=\s)")


def posix_rm(cmd):
    """GNU rm 旗標：-r / -R / --recursive（長旗標可縮寫成唯一前綴），-f / --force；短旗標可合寫、可放在路徑後。
    短旗標只認 GNU rm 字母集 [dfiIrRv]，含其他字母的（PowerShell 的 -Force、-Path）不算；只比前綴，-rf$x 照算。
    回傳 "deny"（遞迴＋強制）、"ask"（只遞迴）或 None。"""
    verdict = None
    for m in POSIX_RM_CMD.finditer(cmd):
        seg = re.split(r"[;|&\n]", cmd[m.end():], maxsplit=1)[0]
        recurse = force = False
        targets = []
        flags_done = False
        for tok in seg.split():
            if not flags_done and tok == "--":
                flags_done = True
                continue
            if not flags_done and tok.startswith("--"):
                name = tok[2:].split("=", 1)[0].lower()
                recurse = recurse or (name and "recursive".startswith(name))
                force = force or (name and "force".startswith(name))
            elif not flags_done and (fm := re.match(r"-([A-Za-z]+)", tok)) and set(fm.group(1)) <= set("dfiIrRv"):
                recurse = recurse or "r" in fm.group(1).lower()
                force = force or "f" in fm.group(1)
            elif not re.match(r"\d*>", tok):
                targets.append(tok)
        if recurse and force:
            return "deny"
        if recurse and GIT_BEFORE.search(cmd[:m.start()]):
            verdict = verdict or "git-rm"
        elif recurse and not (targets and all(in_scratch(t, cmd) for t in targets)):
            verdict = "ask"
    return verdict


# Claude 的暫存區：session scratchpad 底下的子目錄（AppData/Local/Temp/claude/<proj>/<session>/scratchpad/<x>）與 Git Bash 的 /tmp/<x>
SCRATCH_PREFIX = re.compile(r"^(?:/[a-z]|[a-z]:)/users/[^/]+/appdata/local/temp/claude/[^/]+/[^/]+/scratchpad/[^/]+|^/tmp/[^/]+", re.IGNORECASE)
SHELL_ASSIGN = re.compile(r"""(?:^|[;&\s])([A-Za-z_]\w*)=(?:"([^"]*)"|'([^']*)'|([^\s;&|]+))""")


def in_scratch(token, cmd):
    """rm -r 的目標是否整個落在 Claude 暫存區內（同一指令中的簡單變數指派會先展開）。"""
    vals = {m.group(1): next(g for g in m.groups()[1:] if g is not None) for m in SHELL_ASSIGN.finditer(cmd)}
    t = token.strip("\"'")
    t = re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda mm: vals.get(mm.group(1), "\0"), t)
    if "\0" in t or "*" in t or "?" in t:
        return False
    t = t.replace("\\", "/")
    if any(part == ".." for part in t.split("/")):
        return False
    return bool(SCRATCH_PREFIX.match(t))


# ── 正式分支 push／reset --hard：分段解析指令（含 cd、git -C、shell -c 包裝），判不出一律當正式（fail-closed）──
PROD_TARGETS = os.environ.get("PC_GUARD_PROD_TARGETS") or "D:/src/mike-claude/hooks/prod_targets.json"
PASTE_STEP = "請 Mike 在 PC 的終端機（Git Bash 或 PowerShell）貼上執行："
PUNCT = set(";&|()")
REDIRECT = re.compile(r"^\d*(?:>>?|<<?|>&|&>)")
GIT_EXEC_SUBS = {"submodule", "for-each-repo", "bisect", "rebase", "filter-branch", "filter-repo"}
GIT_KNOWN_SUBS = {
    "add", "am", "apply", "archive", "bisect", "blame", "branch", "bundle", "cat-file", "checkout", "cherry",
    "cherry-pick", "clean", "clone", "commit", "config", "count-objects", "describe", "diff", "diff-tree", "fetch",
    "for-each-ref", "format-patch", "fsck", "gc", "grep", "hash-object", "help", "init", "log", "ls-files", "ls-remote",
    "ls-tree", "maintenance", "merge", "merge-base", "mv", "name-rev", "notes", "pull", "range-diff", "rebase", "reflog",
    "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm", "shortlog", "show", "show-ref",
    "sparse-checkout", "stash", "status", "submodule", "switch", "symbolic-ref", "tag", "update-index", "update-ref",
    "version", "worktree", "write-tree", "for-each-repo", "filter-branch",
}
PUSH_LONG = {
    "all", "branches", "mirror", "tags", "no-tags", "follow-tags", "no-follow-tags", "atomic", "no-atomic", "dry-run",
    "porcelain", "delete", "prune", "no-prune", "verbose", "quiet", "progress", "no-progress", "set-upstream", "thin",
    "no-thin", "no-verify", "verify", "signed", "no-signed", "force", "force-with-lease", "no-force-with-lease",
    "force-if-includes", "no-force-if-includes", "repo", "receive-pack", "exec", "push-option", "no-push-option",
    "ipv4", "ipv6", "recurse-submodules", "no-recurse-submodules",
}
PUSH_VALUE = {"repo", "receive-pack", "exec", "push-option"}
PUSH_FORCE = {"force", "force-with-lease", "force-if-includes"}
PUSH_MANY = {"all", "branches", "mirror", "tags", "prune"}


class Unknown(Exception):
    pass


class Force(Exception):
    pass


def deny_paste(headline, raw):
    respond("deny", headline + "\n" + PASTE_STEP + raw)


def split_segments(text):
    lex = shlex.shlex(text.replace("\r\n", "\n").replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    segs = [[]]
    for tok in lex:
        if tok and set(tok) <= PUNCT:
            segs.append([])
        else:
            segs[-1].append(tok)
    return [s for s in segs if s]


def strip_redirects(tokens):
    out, skip = [], False
    for tok in tokens:
        if skip:
            skip = False
            continue
        m = REDIRECT.match(tok)
        if m:
            skip = m.end() == len(tok)
            continue
        out.append(tok)
    return out


def exe_name(tok):
    name = tok.strip("\"'`$(&").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def resolve_dir(cwd, path):
    if cwd is None or "$" in path or "`" in path or path == "-":
        return None
    path = os.path.expanduser(path)
    m = re.match(r"^/([A-Za-z])(/|$)", path)
    if m:
        path = m.group(1).upper() + ":/" + path[3:]
    elif path.startswith("/"):
        cyg = shutil.which("cygpath")
        if not cyg:
            return None
        r = subprocess.run([cyg, "-m", path], capture_output=True, text=True)
        if r.returncode != 0:
            return None
        path = r.stdout.strip()
    return os.path.normpath(os.path.join(cwd, path))


def git_out(cwd, *args):
    if cwd is None:
        raise Unknown("工作目錄判不出")
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8", timeout=4)
    except Exception as e:
        raise Unknown(f"git 執行失敗：{type(e).__name__}")
    if r.returncode != 0:
        raise Unknown("git " + " ".join(args[:2]) + " 失敗")
    return r.stdout.strip()


def git_config(cwd, key):
    try:
        return git_out(cwd, "config", "--get", key)
    except Unknown:
        return ""


def load_prod_targets():
    try:
        with open(PROD_TARGETS, encoding="utf-8") as f:
            data = json.load(f)
        patterns, remotes = data["branch_patterns"], data["remotes"]
        assert isinstance(patterns, list) and all(isinstance(p, str) for p in patterns)
        assert isinstance(remotes, dict) and all(isinstance(v, list) and all(isinstance(p, str) for p in v)
                                                 for v in remotes.values())
    except Exception:
        raise Unknown(f"讀不到 {PROD_TARGETS}")
    return patterns, {k.lower(): v for k, v in remotes.items()}


def url_key(url):
    u = url.strip()
    m = re.match(r"^[A-Za-z][\w+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.*)$", u)
    if not m:
        m = re.match(r"^(?:[^@/]*@)?([^/:\\]{2,}):(?!/)(.*)$", u)
    if not m:
        return None
    host, path = m.groups()
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return (host + "/" + path).lower()


def long_opt(name):
    if name in PUSH_LONG:
        return name
    hits = [o for o in PUSH_LONG if o.startswith(name)]
    if len(hits) != 1:
        raise Unknown(f"不認得的 push 選項 --{name}")
    return hits[0]


def parse_push_args(args):
    remote, specs, i, positional_only = None, [], 0, False
    while i < len(args):
        a = args[i]
        i += 1
        if not positional_only and a == "--":
            positional_only = True
        elif not positional_only and a.startswith("--"):
            name, eq, value = a[2:].partition("=")
            opt = long_opt(name.lower())
            if opt in PUSH_FORCE:
                raise Force()
            if opt in PUSH_MANY:
                raise Unknown(f"--{opt} 一次推多個 ref")
            if opt in PUSH_VALUE and not eq:
                if i >= len(args):
                    raise Unknown(f"--{opt} 缺值")
                value = args[i]
                i += 1
            if opt == "repo":
                remote = value
        elif not positional_only and a.startswith("-") and len(a) > 1:
            letters = a[1:]
            for j, c in enumerate(letters):
                if c == "f":
                    raise Force()
                if c == "o":
                    if j == len(letters) - 1:
                        i += 1
                    break
                if c not in "uvqnd46":
                    raise Unknown(f"不認得的 push 選項 -{c}")
        elif remote is None:
            remote = a
        else:
            specs.append(a)
    for s in specs:
        if s.startswith("+"):
            raise Force()
    return remote, specs


def current_branch(cwd):
    try:
        return git_out(cwd, "symbolic-ref", "--short", "-q", "HEAD")
    except Unknown:
        raise Unknown("HEAD 不在分支上")


def push_destinations(cwd, remote, specs):
    if not specs:
        if git_config(cwd, f"remote.{remote}.push"):
            raise Unknown(f"remote.{remote}.push 有設定")
        mode = git_config(cwd, "push.default") or "simple"
        if mode == "nothing":
            return []
        if mode == "matching":
            raise Unknown("push.default=matching")
        cur = current_branch(cwd)
        merge = git_config(cwd, f"branch.{cur}.merge")
        if mode in ("upstream", "tracking") and merge:
            return [merge]
        return [cur]
    dsts = []
    for spec in specs:
        if "*" in spec:
            raise Unknown("refspec 含萬用字元")
        src, colon, dst = spec.partition(":")
        if not colon or not dst:
            if src in ("HEAD", "@"):
                dst = current_branch(cwd)
            elif re.search(r"[~^@{}]", src) or re.fullmatch(r"[0-9a-fA-F]{7,40}", src):
                raise Unknown(f"refspec {spec} 沒寫目的分支")
            else:
                dst = src
        dsts.append(dst)
    return dsts


def short_ref(ref):
    for prefix in ("refs/heads/", "refs/tags/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def push_urls(cwd, remote):
    if re.search(r"[:/\\]", remote) or remote.startswith("."):
        return [remote]
    out = git_out(cwd, "remote", "get-url", "--push", "--all", remote)
    urls = [u for u in out.splitlines() if u.strip()]
    if not urls:
        raise Unknown(f"remote {remote} 沒有 URL")
    return urls


def classify_push(args, cwd, repo_override):
    """回傳 None（非正式路徑）或擋下原因；force 形式丟 Force。"""
    remote, specs = parse_push_args(args)
    try:
        if repo_override:
            raise Unknown(repo_override)
        if cwd is None:
            raise Unknown("工作目錄判不出")
        patterns, remotes = load_prod_targets()
        if remote is None:
            cur = current_branch(cwd)
            remote = (git_config(cwd, f"branch.{cur}.pushRemote") or git_config(cwd, "remote.pushDefault")
                      or git_config(cwd, f"branch.{cur}.remote") or "origin")
        dsts = [short_ref(d) for d in push_destinations(cwd, remote, specs)]
        keys = [url_key(u) for u in push_urls(cwd, remote)]
    except Unknown as e:
        return f"判不出推送目標（{e}），一律視為正式分支"
    for dst in dsts:
        if any(fnmatch.fnmatchcase(dst, p) for p in patterns):
            return f"push 到正式分支（{remote} {dst}）"
        for key in keys:
            if key and any(fnmatch.fnmatchcase(dst, p) for p in remotes.get(key, [])):
                return f"push 到正式分支（{remote} {dst}）"
    return None


def git_alias_pushes(cwd, sub):
    if sub in GIT_KNOWN_SUBS or cwd is None:
        return False
    value = git_config(cwd, f"alias.{sub}")
    return bool(value) and re.search(r"\bpush\b|send-pack|http-push", value) is not None


def hard_reset(args):
    return any(a.startswith("--h") and "hard".startswith(a[2:].split("=", 1)[0]) for a in args)


def mentions_push(tokens):
    text = " ".join(tokens)
    return re.search(r"\bgit(?:\.exe)?\b[\s\S]*\bpush\b|\bgit-(?:push|send-pack|http-push|remote-)", text, re.IGNORECASE)


def shell_payload(tokens):
    head = exe_name(tokens[0])
    rest = tokens[1:]
    if head in ("bash", "sh", "zsh", "dash", "ksh"):
        for i, t in enumerate(rest):
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", t) and i + 1 < len(rest):
                return rest[i + 1]
        return None
    if head in ("powershell", "pwsh"):
        for i, t in enumerate(rest):
            low = t.lower()
            if low.startswith("-e") and len(low) >= 2 and "-encodedcommand".startswith(low) and low not in ("-ex",):
                if i + 1 < len(rest):
                    try:
                        return base64.b64decode(rest[i + 1]).decode("utf-16-le")
                    except Exception:
                        return "git push ?"
            if len(low) >= 2 and "-command".startswith(low):
                return " ".join(rest[i + 1:])
        return None
    if head == "cmd":
        for i, t in enumerate(rest):
            if t.lower() in ("/c", "/k", "/r"):
                return " ".join(rest[i + 1:])
        return None
    if head == "eval":
        return " ".join(rest)
    return None


def analyze_git(text, cwd, findings, depth=0):
    """findings 收集 ("force"|"deny"|"ask"|"reset", 說明)；cwd 隨 cd 更新。"""
    if depth > 4:
        findings.append(("deny", "判不出推送目標（包裝層數過多），一律視為正式分支"))
        return
    try:
        segs = split_segments(text)
    except ValueError:
        if re.search(r"\bgit\b[^\n]*\bpush\b", text):
            findings.append(("deny", "判不出推送目標（指令無法斷詞），一律視為正式分支"))
        return
    for raw_seg in segs:
        seg = strip_redirects(raw_seg)
        repo_override = None
        while seg and re.match(r"^[A-Za-z_]\w*=", seg[0]):
            if seg[0].upper().startswith("GIT_"):
                repo_override = f"指令前帶 {seg[0].split('=', 1)[0]}"
            seg = seg[1:]
        if seg and exe_name(seg[0]) == "env":
            seg = seg[1:]
            while seg and (seg[0].startswith("-") or re.match(r"^[A-Za-z_]\w*=", seg[0])):
                if seg[0].upper().startswith("GIT_"):
                    repo_override = f"指令前帶 {seg[0].split('=', 1)[0]}"
                seg = seg[1:]
        if not seg:
            continue
        head = exe_name(seg[0])
        if head in ("cd", "pushd", "chdir", "set-location", "sl"):
            args = [a for a in seg[1:] if not a.startswith("-")]
            cwd = resolve_dir(cwd, args[0]) if args else os.path.expanduser("~")
            continue
        payload = shell_payload(seg)
        if payload is not None:
            analyze_git(payload, cwd, findings, depth + 1)
            continue
        if head in ("git-push", "git-send-pack", "git-http-push") or head.startswith("git-remote-"):
            findings.append(("deny", "判不出推送目標（直接呼叫 git 內部推送指令），一律視為正式分支"))
            continue
        if head != "git":
            if mentions_push(seg):
                findings.append(("deny", "判不出推送目標（git push 包在其他指令裡），一律視為正式分支"))
            continue
        i, git_cwd = 1, cwd
        while i < len(seg) and seg[i].startswith("-"):
            opt = seg[i]
            if opt == "-C" and i + 1 < len(seg):
                git_cwd = resolve_dir(git_cwd, seg[i + 1])
                i += 2
            elif opt in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"):
                repo_override = f"git 全域選項 {opt}"
                i += 2
            elif opt.startswith(("--git-dir=", "--work-tree=", "--namespace=", "--exec-path=", "--config-env=", "-c")):
                repo_override = f"git 全域選項 {opt.split('=', 1)[0]}"
                i += 1
            else:
                i += 1
        if i >= len(seg):
            continue
        sub, args = seg[i], seg[i + 1:]
        if sub == "push":
            try:
                reason = classify_push(args, git_cwd, repo_override)
            except Force:
                findings.append(("force", ""))
                continue
            except Unknown as e:
                findings.append(("deny", f"判不出推送目標（{e}），一律視為正式分支"))
                continue
            findings.append(("deny", reason) if reason else ("ask", ""))
        elif sub == "reset" and hard_reset(args):
            findings.append(("reset", ""))
        elif sub in ("send-pack", "http-push") or sub.startswith("remote-"):
            findings.append(("deny", "判不出推送目標（git 底層推送指令），一律視為正式分支"))
        elif sub in GIT_EXEC_SUBS and mentions_push(args):
            findings.append(("deny", f"判不出推送目標（git {sub} 內含 push），一律視為正式分支"))
        elif git_alias_pushes(git_cwd, sub):
            findings.append(("deny", f"判不出推送目標（git alias {sub} 會 push），一律視為正式分支"))


RAW_RESET_HARD = re.compile(r"\bgit(?:\.exe)?\b[^;&|\n]*?\breset\b[^;&|\n]*?(?<!\S)--h(?:a(?:r(?:d)?)?)?(?=[\s\"'`;&|)]|$)")


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    raw = (data.get("tool_input") or {}).get("command") or ""
    cmd = raw
    # bash 反斜線續行接回同一行（rm x \⏎ -rf）
    cmd = re.sub(r"\\\r?\n", " ", cmd)

    # 硬擋：rm 帶有遞迴＋強制旗標（-rf / -fR / -r -f / --recursive --force ...）
    rm_del = posix_rm(cmd)
    if rm_del == "deny":
        respond("deny", "硬擋：rm -rf 被全域規則禁止。請改用精確路徑逐一刪除，或請 Mike 手動執行。")

    # 硬擋：force push
    if re.search(r"\bgit\s+push\b", cmd) and re.search(r"(\s--force(-with-lease)?\b|\s-f\b)", cmd):
        respond("deny", "硬擋：force push 被全域規則禁止。")

    # 硬擋：git add . / -A / --all
    if re.search(r"\bgit\s+add\s+(\.(\s|$)|-A\b|--all\b)", cmd):
        respond("deny", "硬擋：git add . / -A 被禁止，請逐一指定要加入的檔案。")

    # 硬擋：強制刪分支 / 強制移除 worktree（/feature-flow：清理只用 -d / remove）
    if re.search(r"\bgit\s+branch\s+(-\w+\s+)*-D\b", cmd):
        respond("deny", "硬擋：git branch -D 被禁止——分支未完全合併就先查明差在哪些 commit，清理只用 -d（/feature-flow）。")
    if re.search(r"\bgit\s+worktree\s+remove\b", cmd) and re.search(r"(\s--force\b|\s-f\b)", cmd):
        respond("deny", "硬擋：git worktree remove --force 被禁止——先查明未 commit 改動是什麼再處置（/feature-flow）。")

    # Windows（PC 版）：PowerShell Remove-Item 系與 cmd rd/del 的遞迴＋強制刪除
    ps_del = windows_recursive_delete(cmd)
    if ps_del == "deny":
        respond("deny", "硬擋：遞迴＋強制刪除（Remove-Item -Recurse -Force / rd /s /q）被全域規則禁止。請改用精確路徑逐一刪除，或請 Mike 手動執行。")

    findings = []
    analyze_git(cmd, data.get("cwd"), findings)
    if any(kind == "force" for kind, _ in findings):
        respond("deny", "硬擋：force push（--force、-f、+refspec 及其縮寫）被全域規則禁止。")
    for kind, msg in findings:
        if kind == "deny":
            deny_paste("擋下：" + msg + "。", raw)
    if any(kind == "reset" for kind, _ in findings) or RAW_RESET_HARD.search(cmd):
        deny_paste("擋下：git reset --hard 會丟棄未 commit 改動。", raw)

    # 遞迴刪除：目標全在 Claude 暫存區才放行（posix_rm／windows_recursive_delete 已判例外）
    if rm_del == "ask" or ps_del == "ask":
        deny_paste("擋下：遞迴刪除，目標不全在 Claude 暫存區。", raw)

    # 硬擋：git clean 帶清除旗標（會洗掉未 commit / untracked 改動，含工人未回報的修正）
    if re.search(r"\bgit\s+clean\b", cmd) and re.search(r"\s-\w*[fdxX]", cmd):
        respond("deny", "硬擋：git clean -f/-d/-x 會洗掉未 commit 與 untracked 改動。先 git status 查明，逐一處置。")

    # 硬擋：git stash 變更操作（stash 堆疊跨 worktree 共用；乾淨樹上 push 是 no-op、pop 會彈出別人的 stash——2026-08-12/08-19 三起）
    if re.search(r"\bgit\s+(-C\s+\S+\s+)?stash\b", cmd) and not re.search(r"\bstash\s+(list|show)\b", cmd):
        respond("deny", "硬擋：git stash 變更操作被禁止（堆疊跨 worktree 共用，pop 會彈出別人的 WIP）。暫存改動用 cp 備份；取舊版用 git show <ref>:<path>；baseline 比對用 git diff <ref>。")

    # 硬擋：裸 npx（無 node_modules 時靜默抓 registry 新版產出假結果——/vue-dev 禁令）
    if re.search(r"(^|[;&|]\s*)npx\s", cmd):
        respond("deny", "硬擋：裸 npx 被禁止——沒裝依賴時會靜默抓 registry 新版產出假結果。改用 pnpm exec <tool> 或 ./node_modules/.bin/<tool>（先確認依賴已依 lock 檔安裝）。")

    # 以下是 ask：T3（bypassPermissions）會自動放行，只是提示
    if re.search(r"\bgit\s+checkout\s+--\s", cmd):
        respond("ask", "警示：git checkout -- 會覆蓋未 commit 改動（變異還原請改用 cp 備份）。確定要丟棄？")
    if re.search(r"\bgit\s+restore\b", cmd) and not re.search(r"--staged\b", cmd):
        respond("ask", "警示：git restore 會覆蓋未 commit 改動。確定要丟棄？")

    if any(kind == "ask" for kind, _ in findings):
        respond("ask", "Push 閘門：非正式分支的 git push，Mike 明確說「推」才執行。")

    if rm_del == "git-rm":
        respond("ask", "警示：git rm -r 會刪除工作區裡受版控的檔案（可從 git 還原）。目標確認過了嗎？")
    if re.search(r"\bfind\b.*\s-delete\b", cmd):
        respond("ask", "警示：find -delete 批次刪除。先跑一次不帶 -delete 確認清單。")

    # 強制詢問：名稱疑似含 commit/push/部署的 script（hook 看不進 script 內容）
    if re.search(r"\b(npm|pnpm|yarn)\s+run\s+(commit|push|deploy|release|publish)\b", cmd) or \
       re.search(r"\bmake\s+(deploy|release|publish|push)\b", cmd):
        respond("ask", "警示：此 script 名稱疑似含 commit/push/部署動作，hook 看不進內容。先讀 script 確認實際做什麼。")

    # 強制詢問：系統權限動作（PC 上 CC 以管理員執行，沒有 UAC 把關，改由這裡在 CC 內確認——手機 Remote Control 可按）
    if SYSTEM_ADMIN.search(cmd) or (HIVE_RE.search(cmd) and REG_WRITE.search(cmd)) or \
       (SYSTEM_DIR.search(PATH_ASSIGN.sub(" ", cmd)) and WRITE_VERB.search(cmd)):
        respond("ask", "系統權限動作（CC 以管理員執行、無 UAC 把關）：安裝／移除軟體、改 HKLM 登錄、服務、排程工作、開機或防護設定。確認要執行？")

    # 強制詢問：改 hook 本身或 settings.json（agent 被擋後改防線繞過）
    if GUARD_FILES.search(cmd) and WRITE_VERB.search(cmd):
        respond("ask", "警示：要改 ~/.claude 的 settings.json 或 hooks（全域防線本身）。確認？")

    # 強制詢問：nginx / 執行 migration
    if re.search(r"\bnginx\b", cmd, re.IGNORECASE):
        respond("ask", "全域規則：nginx 相關操作需 Mike 確認。")
    if MIGRATION_RUN.search(cmd):
        respond("ask", "全域規則：DB migration 相關操作需 Mike 確認。")

    sys.exit(0)


if __name__ == "__main__":
    main()
