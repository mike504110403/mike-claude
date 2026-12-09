#!/usr/bin/env python3
"""install-guards 探針：source repo 是暫存 git repo（commit 本 worktree 的守衛檔），prefix 是含空白的暫存目錄。
install-guards 以模組載入、呼叫 main(argv, owner_uid=<目前 uid>)（安裝結果屬於跑測試的使用者；預設 0 另有一條測試），
另以 CLT python -I -S -B 跑一次 CLI。stage 印出的 root 指令去掉 `/usr/bin/sudo ` 與結尾 `; /usr/bin/sudo -k` 後經
/bin/sh -c 真跑，再以 drop-in 原樣的 command 字串執行守衛：驗證 deny、直譯器旗標、劫持測資、object hash 鏈、
symlink 原樣進版本樹判 STALE、壞版本目錄修復、status 嚴格檢查、rollback 安裝順序與 drop-in 一起切回。"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import zlib
from typing import NamedTuple

HERE = os.path.dirname(os.path.abspath(__file__))
WORKTREE = os.path.dirname(os.path.dirname(HERE))
INSTALLER = os.path.join(WORKTREE, "bin", "install-guards")
GUARD_FILES = ("hooks/bash_guard.py", "hooks/file_guard.py", "hooks/remote_access_guard.py", "hooks/reviewer_gate.py",
               "hooks/approval.py", "hooks/push_command.py", "hooks/prod_targets.json", "hooks/branch_policy.json", "bin/gate-evidence", "bin/push-plan",
               "bin/verify-run")
HOOK_PYTHON = "/Library/Developer/CommandLineTools/usr/bin/python3"
SUDO = "/usr/bin/sudo"
TERMINAL_PROMPT = "請 Mike 在終端機（cmux 另開 terminal pane 或 Terminal.app）執行："
SELF_COMMAND = f"{HOOK_PYTHON} -I -S -B ~/.claude/bin/install-guards"
DROP_IN_NAME = "50-mike-guards.json"
DROP_IN = f"managed-settings.d/{DROP_IN_NAME}"
EXPECTED_HOOKS = [("Bash|Monitor", "bash_guard.py", 10), ("Bash|Monitor", "remote_access_guard.py", 5),
                  ("Edit|Write|MultiEdit|NotebookEdit", "file_guard.py", 10), ("Agent|Task", "reviewer_gate.py", 10)]
INSTALL_BINARIES = {"/bin/mkdir", "/bin/rm", "/bin/cp", "/bin/ln"}
ROLLBACK_BINARIES = {"/bin/rm", "/bin/cp", "/bin/ln"}
BARE_SUDO_RE = re.compile(r"(?<![/\w])sudo\b")
DENY_COMMAND = "git push --force /nonexistent/x HEAD:probe"
DENY_REASON = "硬擋：force push"
DENY_PAYLOAD = {"tool_input": {"command": DENY_COMMAND}, "cwd": "/tmp"}
MONITOR_PAYLOAD = {"tool_name": "Monitor", "tool_input": {"command": DENY_COMMAND}}
FLAGS_PROBE = "import sys\nprint(sys.flags.isolated, sys.flags.no_site, sys.flags.dont_write_bytecode)\n"
UNQUOTABLE = ('"', "$", "`", "\\", "!", "\n",
              *map(chr, (0x202E, 0x200B, 0x2066, 0x2060, 0xFEFF, 0x00AD, 0x2028)))
HOSTILE_SUBJECT = "guards v2 \x1b[31m\u202e"
HOSTILE_LINE = "# second version \x1b[2K"
FAILS = 0


def check(cond, label):
    global FAILS
    FAILS += not cond
    print(f"{'OK  ' if cond else 'FAIL'} {label}")


def load_installer():
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("install_guards", INSTALLER)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("install_guards", loader))
    loader.exec_module(module)
    return module


INSTALL_GUARDS = load_installer()


class Result(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


@contextlib.contextmanager
def patched_environ(extra):
    saved = dict(os.environ)
    os.environ.update(extra or {})
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def make_source_repo(root):
    repo = os.path.join(root, "source")
    for rel in GUARD_FILES:
        os.makedirs(os.path.join(repo, os.path.dirname(rel)), exist_ok=True)
        shutil.copy2(os.path.join(WORKTREE, rel), os.path.join(repo, rel))
    git(repo, "init", "-q")
    git(repo, "add", *GUARD_FILES)
    git(repo, "commit", "-q", "-m", "guards v1")
    return repo, git(repo, "rev-parse", "HEAD")


class Sandbox:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.prefix = os.path.join(root, "Application Support", "ClaudeCode")
        self.staging = os.path.join(root, "staging")
        self.repo, self.first = make_source_repo(root)

    def run(self, *args, prefix=None, env=None, owner_uid=os.getuid()):
        argv = ["--prefix", prefix or self.prefix, "--source-repo", self.repo, *args]
        out, err = io.StringIO(), io.StringIO()
        with patched_environ(env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = INSTALL_GUARDS.main(argv, owner_uid=owner_uid)
        return Result(code, out.getvalue(), err.getvalue())

    def stage(self, commit, prefix=None, staging=None, env=None):
        return self.run("stage", "--commit", commit, "--staging", staging or self.staging, prefix=prefix, env=env)

    def status_output(self, commit, owner_uid=os.getuid()):
        return self.run("status", "--commit", commit, owner_uid=owner_uid)

    def status(self, commit, owner_uid=os.getuid()):
        p = self.status_output(commit, owner_uid)
        return p.stdout.split("\n")[0], p.returncode

    def path(self, *parts):
        return os.path.join(self.prefix, *parts)

    def version(self, commit):
        return self.path("versions", commit)

    def drop_in(self):
        with open(self.path(DROP_IN)) as f:
            return json.load(f)

    def hook_command(self, script):
        return next(h["command"] for entry in self.drop_in()["hooks"]["PreToolUse"] for h in entry["hooks"]
                    if h["command"].endswith(f'/{script}"'))

    def cli_stage(self, commit, timeout=30):
        python = HOOK_PYTHON if os.path.exists(HOOK_PYTHON) else sys.executable
        argv = [python, "-I", "-S", "-B", INSTALLER, "--prefix", self.prefix, "--source-repo", self.repo,
                "stage", "--commit", commit, "--staging", self.staging]
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return Result(-1, "", f"逾時 {timeout} 秒")
        return Result(p.returncode, p.stdout, p.stderr)

    def install(self, commit):
        p = self.stage(commit)
        proc = run_as_user(root_command(p.stdout))
        return p.returncode == 0 and proc.returncode == 0


def root_command(output):
    return output.rstrip("\n").split("\n")[-1]


def prompt_line(output):
    lines = output.rstrip("\n").split("\n")
    return lines[-2] if len(lines) >= 2 else ""


def as_user(command):
    body = command[:-len(f"; {SUDO} -k")] if command.endswith(f"; {SUDO} -k") else command
    return body.replace(f"{SUDO} ", "")


def run_as_user(command):
    return subprocess.run(["/bin/sh", "-c", as_user(command)], capture_output=True, text=True, timeout=30)


def sudo_binaries(command):
    words = shlex.split(command)
    return {words[i + 1] for i, word in enumerate(words) if word == SUDO and i + 1 < len(words) and words[i + 1] != "-k"}


def runnable(command):
    return command if os.path.exists(HOOK_PYTHON) else command.replace(HOOK_PYTHON, shlex.quote(sys.executable), 1)


def run_hook(command, payload, **env):
    return subprocess.run(["/bin/sh", "-c", runnable(command)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=30, env=dict(os.environ, **env))


def interpreter_and_flags(command):
    words = shlex.split(runnable(command))
    return words[0], words[1:-1]


def decision(proc):
    try:
        return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return None


def force_push_denied(proc):
    try:
        spec = json.loads(proc.stdout)["hookSpecificOutput"]
    except (ValueError, KeyError, TypeError):
        return False
    return spec.get("permissionDecision") == "deny" and DENY_REASON in spec.get("permissionDecisionReason", "")


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def committed(repo, commit, rel):
    return subprocess.run(["git", "-C", repo, "show", f"{commit}:{rel}"], capture_output=True, check=True).stdout


def read(path):
    with open(path, "rb") as f:
        return f.read()


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def remove_quietly(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def marker_writer(marker):
    return f"open({marker!r}, 'w').write('hijacked')\n"


def check_root_command(output, label, allowed):
    command = root_command(output)
    check(prompt_line(output) == TERMINAL_PROMPT, f"{label}：root 指令前一行是終端機提示")
    check(command.startswith(f"{SUDO} ") and command.endswith(f"; {SUDO} -k") and not command.startswith("!"),
          f"{label}：root 指令不帶 ! 前綴、{SUDO} 開頭、; {SUDO} -k 結尾")
    check(not BARE_SUDO_RE.search(command), f"{label}：沒有裸 sudo")
    check(sudo_binaries(command) <= allowed, f"{label}：sudo 只跑 {sorted(allowed)}（got {sorted(sudo_binaries(command))}）")
    return command


def check_staging(box, commit):
    root = os.path.join(box.staging, commit)
    dirs = [root, os.path.join(root, "hooks"), os.path.join(root, "bin")]
    check(all(mode(d) == 0o755 for d in dirs), f"staging 目錄 0755（got {[oct(mode(d)) for d in dirs]}）")
    check(all(mode(os.path.join(root, rel)) == 0o755 for rel in GUARD_FILES), "staging 守衛檔 0755")
    check(mode(os.path.join(root, DROP_IN_NAME)) == 0o644, "staging 版本自帶 drop-in 0644")
    check(all(read(os.path.join(root, rel)) == committed(box.repo, commit, rel) for rel in GUARD_FILES),
          "staging 內容取自 commit，不讀工作樹（工作樹有未 commit 的改動）")


def check_drop_in(box):
    data = box.drop_in()
    entries = data["hooks"]["PreToolUse"]
    actual = [(e["matcher"], os.path.basename(shlex.split(h["command"])[-1]), h["timeout"])
              for e in entries for h in e["hooks"]]
    check(sorted(data) == ["env", "hooks"] and list(data["hooks"]) == ["PreToolUse"],
          f"drop-in 只有 env 與 hooks.PreToolUse（got {sorted(data)}）")
    check(data["env"] == {"CLAUDE_CODE_SHELL_PREFIX": ""}, f"drop-in env 清空 CLAUDE_CODE_SHELL_PREFIX（got {data['env']}）")
    check(actual == EXPECTED_HOOKS, f"drop-in 四項 matcher／守衛／timeout（got {actual}）")
    check(all(h["type"] == "command" and h["onFailure"] == "block" for e in entries for h in e["hooks"]),
          "drop-in 每項 type command、onFailure block")
    expected = [f'{HOOK_PYTHON} -I -S -B "{box.prefix}/guards/hooks/{script}"' for _, script, _ in EXPECTED_HOOKS]
    check([h["command"] for e in entries for h in e["hooks"]] == expected, "drop-in command 為 CLT python -I -S -B 加引號路徑")
    check(read(box.path(DROP_IN)) == read(os.path.join(box.version(box.first), DROP_IN_NAME)),
          "managed-settings.d 的 drop-in 由版本目錄自帶的那份複製")
    check(not os.path.exists(box.path("managed-settings.json")), "不寫 managed-settings.json 主檔")


def check_installed_guard(box):
    command = box.hook_command("bash_guard.py")
    proc = run_hook(command, DENY_PAYLOAD)
    check(force_push_denied(proc), f"drop-in 原樣 command 經 /bin/sh -c 執行已安裝的 bash_guard → force push 硬擋（got {proc.stdout[:120]!r} {proc.stderr[-300:]!r}）")
    proc = run_hook(command, MONITOR_PAYLOAD)
    check(force_push_denied(proc), f"Monitor 形 payload 餵已安裝的 bash_guard → force push 硬擋（got {proc.stdout[:120]!r}）")

    interpreter, flags = interpreter_and_flags(command)
    probe = os.path.join(box.root, "flags_probe.py")
    write(probe, FLAGS_PROBE)
    out = subprocess.run([interpreter, *flags, probe], capture_output=True, text=True, timeout=30).stdout.split()
    check(out == ["1", "1", "1"], f"drop-in 直譯器旗標：isolated、no_site、dont_write_bytecode 皆 1（got {out}）")

    shadow = os.path.join(box.root, "shadow")
    os.makedirs(shadow)
    json_marker = os.path.join(box.root, "json-marker")
    write(os.path.join(shadow, "json.py"), marker_writer(json_marker))
    subprocess.run([interpreter, "-c", "import json"], env=dict(os.environ, PYTHONPATH=shadow), capture_output=True)
    probe_live = os.path.exists(json_marker)
    remove_quietly(json_marker)
    proc = run_hook(command, DENY_PAYLOAD, PYTHONPATH=shadow)
    check(probe_live and not os.path.exists(json_marker) and decision(proc) == "deny",
          f"PYTHONPATH 遮蔽 stdlib 的 json.py 不載入（無旗標時探針會觸發＝{probe_live}）")

    home = os.path.join(box.root, "fake-home")
    site = subprocess.run([interpreter, "-c", "import site; print(site.getusersitepackages())"],
                          env=dict(os.environ, HOME=home), capture_output=True, text=True, check=True).stdout.strip()
    os.makedirs(site)
    pth_marker, custom_marker = os.path.join(box.root, "pth-marker"), os.path.join(box.root, "sitecustomize-marker")
    write(os.path.join(site, "hijack.pth"), "import os; " + marker_writer(pth_marker))
    custom = os.path.join(box.root, "custom")
    os.makedirs(custom)
    write(os.path.join(custom, "sitecustomize.py"), marker_writer(custom_marker))
    env = dict(HOME=home, PYTHONPATH=custom)
    subprocess.run([interpreter, "-c", "pass"], env=dict(os.environ, **env), capture_output=True)
    probes_live = os.path.exists(pth_marker) and os.path.exists(custom_marker)
    for marker in (pth_marker, custom_marker):
        remove_quietly(marker)
    run_hook(command, DENY_PAYLOAD, **env)
    check(probes_live and not os.path.exists(pth_marker),
          f"假 HOME user site 的 .pth 不載入（無旗標時探針會觸發＝{probes_live}）")
    check(probes_live and not os.path.exists(custom_marker),
          f"PYTHONPATH 的 sitecustomize.py 不載入（無旗標時探針會觸發＝{probes_live}）")


def check_cli(box):
    python = HOOK_PYTHON if os.path.exists(HOOK_PYTHON) else sys.executable
    base = [python, "-I", "-S", "-B", INSTALLER, "--prefix", box.prefix, "--source-repo", box.repo, "status",
            "--commit", box.first]
    p = subprocess.run(base, capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and p.stdout.startswith("NOT-INSTALLED"),
          f"以 CLT python -I -S -B 執行 CLI：status → NOT-INSTALLED exit 2（got {p.returncode} {p.stderr[-200:]!r}）")
    p = subprocess.run(base + ["--owner-uid", "0"], capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and "unrecognized arguments" in p.stderr, "CLI 沒有 --owner-uid（只能以函式參數注入）")


def first_install(box):
    line, code = box.status(box.first)
    check((line, code) == ("NOT-INSTALLED", 2), f"未安裝 status → NOT-INSTALLED exit 2（got {line!r} {code}）")
    p = box.run("rollback")
    check(p.returncode == 2 and p.stdout == "", f"沒有版本時 rollback exit 2、不印指令（got {p.returncode} {p.stdout!r}）")
    check_cli(box)

    with open(os.path.join(box.repo, "hooks", "file_guard.py"), "a") as f:
        f.write("raise SystemExit('uncommitted')\n")
    write(os.path.join(box.repo, ".git", "info", "attributes"), "* export-subst\nhooks/file_guard.py export-ignore\n")
    hostile_git_env = {"GIT_DIR": os.path.join(box.root, "no-such-git-dir"), "GIT_CONFIG_PARAMETERS": "'core.bare'='true'",
                       "DEVELOPER_DIR": os.path.join(box.root, "no-such-developer-dir")}
    p = box.stage(box.first[:12], env=hostile_git_env)
    check(p.returncode == 0, "stage exit 0：不受 .git/info/attributes（export-ignore／export-subst）與繼承的 GIT_DIR、"
                             f"GIT_CONFIG_PARAMETERS 影響（got {p.returncode} {p.stderr!r}）")
    lines = p.stdout.split("\n")
    check(lines[0] == f"commit {box.first}" and lines[1] == f"{box.first} guards v1",
          f"stage 先印 commit 與 git log -1（got {lines[:2]}）")
    command = check_root_command(p.stdout, "首次 stage", INSTALL_BINARIES)
    staged = os.path.join(box.staging, box.first)
    check(f'/bin/rm -Rf "{box.version(box.first)}" && {SUDO} /bin/cp -RP "{staged}" "{box.prefix}/versions/"' in command
          and f'/bin/rm -f "{box.path(DROP_IN)}" && {SUDO} /bin/cp -P "{box.version(box.first)}/{DROP_IN_NAME}" '
              f'"{box.path(DROP_IN)}"' in command,
          "--commit 短 hash 正規化成完整 hash；版本目錄先 rm -Rf 再 cp -RP、drop-in 先 rm -f 再由版本目錄 cp -P")
    check(f"安裝後大腦跑：{SELF_COMMAND} status --commit {box.first}" in p.stdout, "stage 輸出提示以 CLT python -I -S -B 呼叫 status")
    check("--- /dev/null" in p.stdout and "+#!/usr/bin/env python3" in p.stdout and '+  "hooks": {' in p.stdout,
          "未安裝時印守衛檔與 drop-in 全文")
    check_staging(box, box.first)
    check(not os.path.exists(box.prefix), "stage 本身不寫 prefix")

    for attempt in ("第一次", "第二次"):
        proc = run_as_user(command)
        check(proc.returncode == 0, f"root 指令（去 sudo）{attempt}在暫存 prefix 執行成功（got {proc.returncode} {proc.stderr!r}）")
    check(not os.path.exists(os.path.join(box.version(box.first), box.first)) and box.status(box.first)[1] == 0,
          "同一條 root 指令連貼兩次不巢狀（versions/<hash>/<hash> 不存在、status 仍 UP-TO-DATE）")
    check(os.path.islink(box.path("guards")) and os.readlink(box.path("guards")) == f"versions/{box.first}",
          "guards 是指向 versions/<hash> 的相對 symlink")
    version = box.version(box.first)
    check(all(mode(os.path.join(version, rel)) == 0o755 for rel in GUARD_FILES) and mode(version) == 0o755,
          "安裝版目錄與守衛檔 0755")
    check(mode(box.path(DROP_IN)) == 0o644 and mode(os.path.join(version, DROP_IN_NAME)) == 0o644, "安裝的 drop-in 0644")
    check_drop_in(box)
    line, code = box.status(box.first)
    check((line, code) == (f"UP-TO-DATE {box.first}", 0), f"安裝後 status → UP-TO-DATE exit 0（got {line!r} {code}）")
    line, code = box.status(box.first, owner_uid=0)
    check(code == 1 and f"versions/{box.first}:uid={os.getuid()}" in line,
          f"status 預設期望 uid 0：使用者擁有的安裝 → STALE（got {line[:120]!r}）")
    check_installed_guard(box)


def restage_upgrade_rollback(box):
    p = box.stage(box.first)
    command = check_root_command(p.stdout, "二次 stage", INSTALL_BINARIES)
    check(p.returncode == 0 and "/bin/cp -RP" not in command and "/bin/rm -Rf" not in command and "通過檢查" in p.stdout,
          "二次 stage 同 commit 且版本目錄乾淨：root 指令略過複製、不刪版本目錄")
    check("SAME hooks/bash_guard.py" in p.stdout and f"SAME {DROP_IN}" in p.stdout, "內容相同的檔印 SAME")
    check(run_as_user(command).returncode == 0 and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          "二次安裝後仍 UP-TO-DATE")

    with open(os.path.join(box.repo, "hooks", "reviewer_gate.py"), "a") as f:
        f.write(HOSTILE_LINE + "\n")
    git(box.repo, "commit", "-q", "-m", HOSTILE_SUBJECT, "--", "hooks/reviewer_gate.py")
    second = git(box.repo, "rev-parse", "HEAD")
    p = box.stage(second)
    installed = box.path("guards", "hooks", "reviewer_gate.py")
    check(p.returncode == 0 and f"--- {installed}" in p.stdout and "+# second version \\x1b[2K" in p.stdout,
          "新 commit 的 stage 印對已安裝版的 unified diff（控制字元轉義）")
    check(not any(c in p.stdout for c in "\x1b\u202e") and "guards v2 \\x1b[31m\\u202e" in p.stdout,
          "commit subject 與 diff 內容的非可列印字元轉義後才印")
    check(run_as_user(root_command(p.stdout)).returncode == 0 and box.status(second) == (f"UP-TO-DATE {second}", 0),
          "安裝第二版後 status 新版 UP-TO-DATE")
    line, code = box.status(box.first)
    check(code == 1 and line.startswith("STALE guards:指向=versions/"), f"對舊 commit 的 status → STALE（指向不符）（got {line!r}）")

    with open(box.path(DROP_IN), "a") as f:
        f.write(" ")
    p = box.run("rollback")
    command = check_root_command(p.stdout, "rollback", ROLLBACK_BINARIES)
    expected = (f'{SUDO} /bin/rm -f "{box.path(DROP_IN)}" && '
                f'{SUDO} /bin/cp -P "{box.version(box.first)}/{DROP_IN_NAME}" "{box.path(DROP_IN)}" && '
                f'{SUDO} /bin/ln -sfh "versions/{box.first}" "{box.prefix}/guards"; {SUDO} -k')
    check(p.returncode == 0 and command == expected, f"rollback 印切回第一版的指令（drop-in 一起切回）（got {command!r}）")
    proc = run_as_user(command)
    check(proc.returncode == 0 and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0)
          and read(box.path(DROP_IN)) == read(os.path.join(box.version(box.first), DROP_IN_NAME)),
          "執行 rollback 指令後 status 第一版 UP-TO-DATE，drop-in 換回該版自帶的那份")
    shown = box.status_output(box.first).stdout
    check(f"guards → versions/{box.first}" in shown and shown.split("\n")[2].endswith(f"{box.first} {second}"),
          f"status 印目前指向與安裝順序（got {shown!r}）")
    p = box.run("rollback")
    check(p.returncode == 2 and p.stdout == "",
          f"rollback 依安裝順序：已在最早安裝的一版 → exit 2，不跳回較新的第二版（got {p.returncode} {p.stdout!r}）")

    os.remove(box.path(DROP_IN))
    check(box.status(box.first) == (f"STALE {DROP_IN}:缺少", 1), "drop-in 被刪 → STALE（不是 UP-TO-DATE）")
    os.remove(box.path("guards"))
    check(box.status(box.first) == ("NOT-INSTALLED", 2), "guards 與 drop-in 都不在 → NOT-INSTALLED")


def symlinked_staging(root):
    box = Sandbox(root)
    p = box.stage(box.first)
    staged = os.path.join(box.staging, box.first)
    outside = os.path.join(root, "outside-file_guard.py")
    shutil.copy2(os.path.join(staged, "hooks", "file_guard.py"), outside)
    os.remove(os.path.join(staged, "hooks", "file_guard.py"))
    os.symlink(outside, os.path.join(staged, "hooks", "file_guard.py"))
    check(run_as_user(root_command(p.stdout)).returncode == 0, "staging 樹內檔換成 symlink 後 root 指令照樣執行")
    installed = os.path.join(box.version(box.first), "hooks", "file_guard.py")
    check(os.path.islink(installed), "cp -RP 不跟隨 symlink：symlink 原樣進版本樹")
    line, code = box.status(box.first)
    check(code == 1 and "hooks/file_guard.py:symlink" in line, f"版本樹含 symlink → status STALE（got {line!r}）")

    attacker = os.path.join(root, "attacker-version")
    p = box.stage(box.first)
    check("不乾淨" in p.stdout, "版本目錄不乾淨時 stage 註明會先移除")
    shutil.move(staged, attacker)
    os.symlink(attacker, staged)
    run_as_user(root_command(p.stdout))
    line, code = box.status(box.first)
    check(os.path.islink(box.version(box.first)) and code == 1 and f"versions/{box.first}:不是真目錄" in line,
          f"staging 整個 <hash> 目錄換成 symlink → 版本目錄是 symlink、status STALE（got {line!r}）")
    repair_from(box, "staging 換包後")


def repair_from(box, label):
    p = box.stage(box.first)
    command = check_root_command(p.stdout, f"{label}重新 stage", INSTALL_BINARIES)
    check(f'/bin/rm -f "{box.prefix}/guards"' in command and f'/bin/rm -Rf "{box.version(box.first)}"' in command
          and "/bin/cp -RP" in command,
          f"{label}重新 stage：guards 指向它時先移除 guards，再 rm -Rf 版本目錄、重新複製")
    proc = run_as_user(command)
    check(proc.returncode == 0 and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          f"{label}執行修復 root 指令後 status UP-TO-DATE（got {proc.stderr!r}）")


def broken_version(root):
    box = Sandbox(root)
    check(box.install(box.first), "壞版本目錄測資：先裝好")
    target = os.path.join(box.version(box.first), "hooks", "reviewer_gate.py")
    with open(target, "ab") as f:
        f.write(b"#")
    os.symlink("/etc/hosts", os.path.join(box.version(box.first), "bin", "evil"))
    check(box.status(box.first)[1] == 1, "版本目錄被改壞 → STALE")
    repair_from(box, "壞版本目錄")


def write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


def flip_last_byte(path):
    data = read(path)
    write_bytes(path, data[:-1] + bytes([data[-1] ^ 1]))
    return lambda: write_bytes(path, data)


def tamper_cases(box, version):
    target = os.path.join(version, "hooks", "file_guard.py")
    copy = os.path.join(box.root, "file_guard-copy.py")
    drop_in = box.path(DROP_IN)
    drop_in_copy = os.path.join(box.root, "drop-in-copy.json")
    real_dir = os.path.join(box.prefix, "versions", "real-tree")

    def symlink_file():
        shutil.copy2(target, copy)
        os.remove(target)
        os.symlink(copy, target)
        return lambda: (os.remove(target), shutil.copy2(copy, target))

    def extra_file():
        extra = os.path.join(version, "bin", "extra")
        write(extra, "x")
        return lambda: os.remove(extra)

    def extra_dir():
        extra = os.path.join(version, "hooks", "nested")
        os.mkdir(extra)
        return lambda: os.rmdir(extra)

    def fifo():
        pipe = os.path.join(version, "bin", "pipe")
        os.mkfifo(pipe)
        return lambda: os.remove(pipe)

    def missing_file():
        moved = os.path.join(box.root, "verify-run-moved")
        os.rename(os.path.join(version, "bin", "verify-run"), moved)
        return lambda: os.rename(moved, os.path.join(version, "bin", "verify-run"))

    def chmod(path, new_mode):
        old = mode(path)
        os.chmod(path, new_mode)
        return lambda: os.chmod(path, old)

    def absolute_link():
        os.remove(box.path("guards"))
        os.symlink(version, box.path("guards"))
        return lambda: (os.remove(box.path("guards")), os.symlink(f"versions/{box.first}", box.path("guards")))

    def version_is_symlink():
        os.rename(version, real_dir)
        os.symlink(real_dir, version)
        return lambda: (os.remove(version), os.rename(real_dir, version))

    def drop_in_symlink():
        shutil.copy2(drop_in, drop_in_copy)
        os.remove(drop_in)
        os.symlink(drop_in_copy, drop_in)
        return lambda: (os.remove(drop_in), shutil.copy2(drop_in_copy, drop_in))

    return [(symlink_file, "hooks/file_guard.py:symlink", "樹內檔換成內容相同的 symlink"),
            (lambda: flip_last_byte(target), "hooks/file_guard.py:內容不符", "樹內檔改 1 byte"),
            (extra_file, "bin/extra:多出", "樹內多一個檔"),
            (extra_dir, "hooks/nested:多出", "樹內多一個子目錄"),
            (fifo, "bin/pipe:不是一般檔", "樹內多一個 FIFO"),
            (missing_file, "bin/verify-run:缺少", "樹內少一個檔"),
            (lambda: chmod(target, 0o775), "hooks/file_guard.py:group/other可寫", "檔案 group 可寫"),
            (lambda: chmod(target, 0o700), "hooks/file_guard.py:權限不足=0o700", "檔案 group／other 不可讀不可執行"),
            (lambda: chmod(os.path.join(version, "hooks"), 0o744), "hooks:權限不足=0o744", "目錄 group／other 不可進入"),
            (lambda: chmod(box.path("managed-settings.d"), 0o777), "managed-settings.d:group/other可寫",
             "managed-settings.d 目錄 0777"),
            (absolute_link, "guards:指向=", "guards 改指絕對路徑（readlink 不精確相等）"),
            (version_is_symlink, f"versions/{box.first}:不是真目錄", "版本目錄換成指向真目錄的 symlink"),
            (drop_in_symlink, f"{DROP_IN}:不是一般檔", "drop-in 換成內容相同的 symlink"),
            (lambda: flip_last_byte(drop_in), f"{DROP_IN}:內容不符", "drop-in 改內容"),
            (lambda: chmod(drop_in, 0o600), f"{DROP_IN}:權限不足=0o600", "drop-in group／other 不可讀"),
            (lambda: flip_last_byte(os.path.join(version, DROP_IN_NAME)), f"{DROP_IN_NAME}:內容不符",
             "版本自帶的 drop-in 改內容")]


def strict_status(root):
    box = Sandbox(root)
    check(box.install(box.first) and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          "嚴格 status 測資：先裝好且 UP-TO-DATE")
    for tamper, reason, label in tamper_cases(box, box.version(box.first)):
        restore = tamper()
        line, code = box.status(box.first)
        reasons = line.split()[1:]
        check(code == 1 and line.startswith("STALE ") and any(r.startswith(reason) for r in reasons),
              f"status 嚴格檢查：{label} → STALE（got {line[:160]!r}）")
        restore()
        check(box.status(box.first) == (f"UP-TO-DATE {box.first}", 0), f"還原「{label}」後回到 UP-TO-DATE")


def loose_object_path(repo, oid):
    return os.path.join(repo, ".git", "objects", oid[:2], oid[2:])


def forged_object(root):
    box = Sandbox(root)
    check(box.install(box.first), "偽造 object 測資：先裝好")
    oid = git(box.repo, "rev-parse", f"{box.first}:hooks/reviewer_gate.py")
    path = loose_object_path(box.repo, oid)
    original = read(path)
    forged = b"print('forged')\n"
    os.chmod(path, 0o644)
    with open(path, "wb") as f:
        f.write(zlib.compress(b"blob %d\0" % len(forged) + forged))
    p = box.stage(box.first)
    check(p.returncode == 3 and "與 hash 不符" in p.stderr and SUDO not in p.stdout,
          f"偽造 loose blob（檔名不變、內容改寫）→ stage exit 3、不印 root 指令（got {p.returncode} {p.stderr[-160:]!r}）")
    p = box.status_output(box.first)
    check(p.returncode == 3 and "UP-TO-DATE" not in p.stdout and "與 hash 不符" in p.stderr,
          f"偽造 loose blob → status exit 3、不得 UP-TO-DATE（got {p.returncode} {p.stdout[:80]!r}）")
    with open(path, "wb") as f:
        f.write(original)


def symlinks_under(root):
    found = []
    for directory, subdirs, names in os.walk(root):
        found += [os.path.relpath(os.path.join(directory, n), root) for n in subdirs + names
                  if os.path.islink(os.path.join(directory, n))]
    return found


def drop_in_victim(root):
    box = Sandbox(root)
    victim = os.path.join(root, "victim.json")
    p = box.stage(box.first)
    staged_drop_in = os.path.join(box.staging, box.first, DROP_IN_NAME)
    os.remove(staged_drop_in)
    os.symlink(victim, staged_drop_in)
    first = run_as_user(root_command(p.stdout))
    check(first.returncode == 0 and os.path.islink(box.path(DROP_IN)) and not os.path.lexists(victim),
          f"第一輪：staging 的 drop-in 換成指向 victim 的 symlink → 原樣進 managed-settings.d，victim 未被建立（got {first.stderr!r}）")
    check(box.status(box.first)[1] == 1, "第一輪後 status STALE")
    p = box.stage(box.first)
    second = run_as_user(root_command(p.stdout))
    check(second.returncode == 0 and not os.path.lexists(victim),
          "第二輪（照文件重新 stage）：rm -f 先拿掉 symlink 再 cp，victim 未被建立或寫入")
    check(box.status(box.first) == (f"UP-TO-DATE {box.first}", 0), "第二輪後 status UP-TO-DATE")


def repaste_from_empty(root):
    box = Sandbox(root)
    p = box.stage(box.first)
    command = root_command(p.stdout)
    staged = os.path.join(box.staging, box.first)
    target = os.path.join(staged, "hooks", "file_guard.py")
    extra = os.path.join(staged, "bin", "extra")
    original = read(target)
    outside = os.path.join(root, "outside-file_guard.py")
    write_bytes(outside, original)
    os.remove(target)
    os.symlink(outside, target)
    write(extra, "x")
    check(run_as_user(command).returncode == 0, "第一次貼上（staging 內層檔是 symlink、多一個檔）")
    os.remove(target)
    write_bytes(target, original)
    os.chmod(target, 0o755)
    os.remove(extra)
    proc = run_as_user(command)
    version = box.version(box.first)
    check(proc.returncode == 0 and symlinks_under(version) == [] and not os.path.lexists(os.path.join(version, "bin", "extra"))
          and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          f"同一條指令第二次貼上（staging 已換回）：版本目錄從空目錄重建，無 symlink、無殘留檔、UP-TO-DATE（got {proc.stderr!r}）")


def unreadable_file(root):
    box = Sandbox(root)
    check(box.install(box.first), "不可讀測資：先裝好")
    target = os.path.join(box.version(box.first), "hooks", "reviewer_gate.py")
    os.chmod(target, 0)
    line, code = box.status(box.first)
    check(code == 1 and "hooks/reviewer_gate.py:不可讀" in line.split(), f"版本樹檔 chmod 000 → status STALE 不可讀（got {line[:160]!r}）")
    p = box.stage(box.first)
    command = root_command(p.stdout)
    check(p.returncode == 0 and f'/bin/rm -Rf "{box.version(box.first)}"' in command
          and "UNREADABLE hooks/reviewer_gate.py" in p.stdout,
          f"版本樹有不可讀檔：stage exit 0、diff 註明不可讀、指令含 rm -Rf（got {p.returncode} {p.stderr[-160:]!r}）")
    proc = run_as_user(command)
    check(proc.returncode == 0 and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          f"執行修復指令後 UP-TO-DATE（got {proc.stderr!r}）")


def guard_slot(version):
    target = os.path.join(version, "hooks", "reviewer_gate.py")
    os.remove(target)
    return target


def fifo_at_guard(version, scratch):
    os.mkfifo(guard_slot(version))


def directory_at_guard(version, scratch):
    os.mkdir(guard_slot(version))


def self_loop_at_guard(version, scratch):
    target = guard_slot(version)
    os.symlink(target, target)


def socket_link_at_guard(version, scratch):
    path = os.path.join(scratch, "s")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(path)
    os.symlink(path, guard_slot(version))


def unsearchable_subdir(version, scratch):
    os.chmod(os.path.join(version, "hooks"), 0o644)


def restore_search(version):
    hooks = os.path.join(version, "hooks")
    if os.path.isdir(hooks):
        os.chmod(hooks, 0o755)


NONREGULAR_CASES = (
    ("守衛檔換成 FIFO", fifo_at_guard, "hooks/reviewer_gate.py:不是一般檔", "NOT-REGULAR hooks/reviewer_gate.py", None),
    ("守衛檔換成目錄", directory_at_guard, "hooks/reviewer_gate.py:不是一般檔", "NOT-REGULAR hooks/reviewer_gate.py", None),
    ("守衛檔換成自我迴圈 symlink（ELOOP）", self_loop_at_guard, "hooks/reviewer_gate.py:symlink",
     "NOT-REGULAR hooks/reviewer_gate.py", None),
    ("守衛檔換成指向 UNIX socket 的 symlink（EOPNOTSUPP）", socket_link_at_guard, "hooks/reviewer_gate.py:symlink",
     "NOT-REGULAR hooks/reviewer_gate.py", None),
    ("hooks 子目錄 0644（可列不可進）", unsearchable_subdir, "hooks/reviewer_gate.py:不可讀",
     "UNREADABLE hooks/reviewer_gate.py", restore_search),
)


def nonregular_repairs(root):
    for index, case in enumerate(NONREGULAR_CASES):
        with tempfile.TemporaryDirectory() as scratch:
            repair_nonregular(Sandbox(os.path.join(root, str(index))), scratch, *case)


def repair_nonregular(box, scratch, label, tamper, reason, diff_tag, before_paste):
    check(box.install(box.first), f"{label}：先裝好")
    version = box.version(box.first)
    tamper(version, scratch)
    line, code = box.status(box.first)
    check(code == 1 and reason in line.split(), f"{label} → status STALE（got {line[:160]!r}）")
    p = box.cli_stage(box.first)
    command = root_command(p.stdout)
    check(p.returncode == 0 and diff_tag in p.stdout and f'/bin/rm -Rf "{version}"' in command,
          f"{label} → stage exit 0、diff 註明 {diff_tag.split()[0]}、指令含 rm -Rf（got {p.returncode} {p.stderr[-160:]!r}）")
    if before_paste:
        before_paste(version)
    proc = run_as_user(command)
    check(proc.returncode == 0 and box.status(box.first) == (f"UP-TO-DATE {box.first}", 0),
          f"{label} → 執行修復指令後 UP-TO-DATE（got {proc.stderr[-160:]!r}）")


def malformed_tree(root):
    box = Sandbox(root)
    tree = subprocess.run(["git", "-C", box.repo, "hash-object", "-t", "tree", "--literally", "-w", "--stdin"],
                          input=b"garbage", capture_output=True, check=True).stdout.decode().strip()
    commit = git(box.repo, "commit-tree", tree, "-m", "malformed tree")
    p = box.stage(commit)
    check(p.returncode == 3 and SUDO not in p.stdout,
          f"hash 正確但格式壞掉的 tree → ValueError 轉 exit 3（got {p.returncode} {p.stderr[-160:]!r}）")


def symlink_in_commit(root):
    box = Sandbox(root)
    gate = os.path.join(box.repo, "hooks", "reviewer_gate.py")
    os.remove(gate)
    os.symlink("bash_guard.py", gate)
    git(box.repo, "add", "hooks/reviewer_gate.py")
    git(box.repo, "commit", "-q", "-m", "symlinked guard")
    linked = git(box.repo, "rev-parse", "HEAD")
    p = box.stage(linked)
    check(p.returncode == 3 and "mode 120000" in p.stderr and SUDO not in p.stdout,
          f"commit 裡守衛檔是 symlink（120000）→ stage exit 3（got {p.returncode} {p.stderr[-160:]!r}）")
    check(box.status_output(linked).returncode == 3, "commit 裡守衛檔是 symlink → status exit 3")


def refuse_root(box):
    staging = os.path.join(box.root, "root-staging")
    argv = ["--prefix", box.prefix, "--source-repo", box.repo]
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        codes = [INSTALL_GUARDS.main(argv + sub, geteuid=lambda: 0) for sub in
                 (["stage", "--commit", box.first, "--staging", staging], ["status", "--commit", box.first], ["rollback"])]
    check(codes == [2, 2, 2] and out.getvalue() == "" and not os.path.exists(staging),
          f"euid 0 一律 exit 2、不印指令、不寫 staging（got {codes}）")


def refuse_unquotable(box):
    for char in UNQUOTABLE:
        prefix = os.path.join(box.root, f"bad{char}prefix")
        staging = os.path.join(box.root, "bad-staging")
        p = box.stage(box.first, prefix=prefix, staging=staging)
        check(p.returncode == 3 and SUDO not in p.stdout and not os.path.exists(staging),
              f"prefix 含 {char!r} → exit 3、不印 root 指令、不寫 staging（got {p.returncode}）")
    p = box.stage("0" * 40)
    check(p.returncode == 3 and SUDO not in p.stdout, f"不存在的 commit → exit 3（got {p.returncode}）")


def main():
    with tempfile.TemporaryDirectory() as root:
        box = Sandbox(os.path.join(root, "main"))
        first_install(box)
        restage_upgrade_rollback(box)
        refuse_root(box)
        refuse_unquotable(box)
        symlinked_staging(os.path.join(root, "symlinked"))
        broken_version(os.path.join(root, "broken"))
        strict_status(os.path.join(root, "strict"))
        forged_object(os.path.join(root, "forged"))
        symlink_in_commit(os.path.join(root, "symlink-commit"))
        drop_in_victim(os.path.join(root, "victim"))
        repaste_from_empty(os.path.join(root, "repaste"))
        unreadable_file(os.path.join(root, "unreadable"))
        malformed_tree(os.path.join(root, "malformed"))
        nonregular_repairs(os.path.join(root, "nonregular"))
    if FAILS:
        print(f"{FAILS} FAILED")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
