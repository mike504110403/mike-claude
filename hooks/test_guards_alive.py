#!/usr/bin/env python3
"""guards_alive 探針：以臨時目錄代替 /Library/Application Support/ClaudeCode，斷言 stdout 與 exit code。"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "guards_alive.py")

DROP_IN = os.path.join("managed-settings.d", "50-mike-guards.json")
MASTER_SWITCH = ('/usr/bin/sudo /bin/rm "/Library/Application Support/ClaudeCode/managed-settings.d/50-mike-guards.json"; '
                 '/usr/bin/sudo -k')
INSTALL_GUARDS = "/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B ~/.claude/bin/install-guards"
STATUS_HEAD = f"確認狀態：`{INSTALL_GUARDS} status --commit HEAD`（HEAD 領先已部署版時報版本不符屬預期）"
HASH_40 = "52c8ab5ba8effe906544020b8c1cbd4f1c4eb68f"
HASH_64 = "0123456789abcdef" * 4
BOTH_OVERRIDES = "（guards_alive 使用測試覆寫：GUARDS_ALIVE_ROOT、GUARDS_ALIVE_UID；本次結果不代表 live 守衛狀態）"
NO_GUARDS = ("警告：managed 守衛未生效（", "沒有守衛的狀態", "交 Mike `!`", "/guards", "重新部署")
BLOCK_ALL = ("警告：managed hook 可能全擋（", "onFailure block", "確認 Bash 確實被 hook 錯誤擋下後", "/guards",
             "Terminal.app", f"`{MASTER_SWITCH}`", "總開關移除後完全沒有守衛，修好立刻重新部署")
STALE = ("警告：managed 守衛 STALE（權限不符", "/guards")
FAILS = 0


def check(passed, label):
    global FAILS
    FAILS += not passed
    print(f"{'PASS' if passed else 'FAIL'}  {label}")


def status_for(commit):
    return f"確認狀態：`{INSTALL_GUARDS} status --commit {commit}`"


def failed(error_name):
    return f"警告：guards_alive 檢查失敗（{error_name}），視同沒有守衛：deny／硬擋類動作一律交 Mike `!`，先載入 /guards"


def run_hook(root, uid=None, hook=HOOK, env_names=("GUARDS_ALIVE_ROOT", "GUARDS_ALIVE_UID"), extra_env=None):
    overrides = {"GUARDS_ALIVE_ROOT": root, "GUARDS_ALIVE_UID": str(os.getuid() if uid is None else uid)}
    env = {k: v for k, v in os.environ.items() if k not in overrides}
    env.update({name: overrides[name] for name in env_names})
    env.update(extra_env or {})
    proc = subprocess.run([sys.executable, hook], input=b"{}", capture_output=True, env=env, timeout=15)
    return proc.returncode, proc.stdout.decode("utf-8")


def healthy_root(base, version="v1"):
    root = os.path.join(base, "ClaudeCode")
    os.makedirs(os.path.join(root, "versions", version))
    os.makedirs(os.path.join(root, "managed-settings.d"))
    with open(os.path.join(root, DROP_IN), "w") as f:
        f.write("{}")
    os.symlink(os.path.join("versions", version), os.path.join(root, "guards"))
    return root


def guards(root):
    return os.path.join(root, "guards")


def replace_with_dir(path):
    os.remove(path)
    os.mkdir(path)


def replace_with_link(path, target):
    os.remove(path)
    os.symlink(target, path)


def assert_warns(label, rc, out, kind, *fragments, status=STATUS_HEAD, override_line=BOTH_OVERRIDES):
    lines = out.splitlines()
    first = lines[0] if lines else ""
    headline, *required = kind
    check(rc == 0 and len(lines) == 3 and first.startswith(headline) and all(r in first for r in required)
          and all(f in first for f in fragments) and lines[1] == status and lines[2] == override_line,
          f"{label} → {headline.rstrip('（')}（got rc={rc}, {out!r}）")


def assert_check_failed(label, rc, out, error_name, *extra):
    check(rc == 0 and out.splitlines() == [failed(error_name), *extra, BOTH_OVERRIDES],
          f"{label} → exit 0、檢查失敗視同沒有守衛（got rc={rc}, {out!r}）")


def with_root(mutate, uid=None, version="v1", extra_env=None):
    with tempfile.TemporaryDirectory() as base:
        root = healthy_root(base, version)
        mutate(root)
        return run_hook(root, uid, extra_env=extra_env)


def healthy_cases():
    rc, out = with_root(lambda root: None)
    check(rc == 0 and out.splitlines() == [BOTH_OVERRIDES],
          f"drop-in 是一般檔、guards 指向目錄 → 只印測試覆寫行（got rc={rc}, {out!r}）")


def no_guards_cases():
    rc, out = with_root(lambda root: os.remove(os.path.join(root, DROP_IN)))
    assert_warns("drop-in 缺少", rc, out, NO_GUARDS, "50-mike-guards.json", "缺少")

    rc, out = with_root(lambda root: replace_with_dir(os.path.join(root, DROP_IN)))
    assert_warns("drop-in 是目錄", rc, out, NO_GUARDS, "50-mike-guards.json", "不是一般檔")

    def link_to_owned_regular(root):
        real = os.path.join(root, "real.json")
        with open(real, "w") as f:
            f.write("{}")
        replace_with_link(os.path.join(root, DROP_IN), real)
    rc, out = with_root(link_to_owned_regular)
    assert_warns("drop-in 是指向存在、屬期望 uid 一般檔的 symlink", rc, out, NO_GUARDS, "50-mike-guards.json", "不是一般檔")

    rc, out = with_root(lambda root: os.chmod(os.path.join(root, DROP_IN), 0o000))
    assert_warns("drop-in 不可讀", rc, out, NO_GUARDS, "50-mike-guards.json", "不可讀")

    rc, out = with_root(lambda root: os.chmod(os.path.join(root, "managed-settings.d"), 0o000))
    assert_warns("drop-in 所在目錄不可進入", rc, out, NO_GUARDS, "50-mike-guards.json", "不可讀")


def block_all_cases():
    rc, out = with_root(lambda root: os.remove(guards(root)))
    assert_warns("guards 缺少", rc, out, BLOCK_ALL, "guards", "缺少")

    rc, out = with_root(lambda root: replace_with_dir(guards(root)))
    assert_warns("guards 是真目錄、不是 symlink", rc, out, BLOCK_ALL, "guards", "不是 symlink")

    rc, out = with_root(lambda root: replace_with_link(guards(root), os.path.join("versions", "gone")))
    assert_warns("guards 指向不存在的目標", rc, out, BLOCK_ALL, "guards", "指向不存在的目標")

    rc, out = with_root(lambda root: replace_with_link(guards(root), DROP_IN))
    assert_warns("guards 指向一般檔", rc, out, BLOCK_ALL, "guards", "指向的不是目錄")

    rc, out = with_root(lambda root: replace_with_link(guards(root), "guards"))
    assert_warns("guards 是 symlink 迴圈", rc, out, BLOCK_ALL, "guards", "無法解析（OSError）")

    rc, out = with_root(lambda root: replace_with_link(guards(root), os.path.join(DROP_IN, "x")))
    assert_warns("guards 路徑中段是一般檔", rc, out, BLOCK_ALL, "guards", "無法解析（NotADirectoryError）")

    def locked_target(root):
        os.makedirs(os.path.join(root, "locked", "v1"))
        replace_with_link(guards(root), os.path.join("locked", "v1"))
        os.chmod(os.path.join(root, "locked"), 0o000)
    rc, out = with_root(locked_target)
    assert_warns("guards 目標所在目錄不可進入", rc, out, BLOCK_ALL, "guards", "無法解析（PermissionError）")


def stale_cases():
    rc, out = with_root(lambda root: None, uid=os.getuid() + 1)
    assert_warns("drop-in 擁有者不是期望 uid", rc, out, STALE, "50-mike-guards.json", "擁有者")

    with tempfile.TemporaryDirectory() as base:
        rc, out = run_hook(healthy_root(base), env_names=("GUARDS_ALIVE_ROOT",))
    assert_warns("只覆寫根目錄時期望 uid 為 0", rc, out, STALE, "不是 0",
                 override_line="（guards_alive 使用測試覆寫：GUARDS_ALIVE_ROOT；本次結果不代表 live 守衛狀態）")


def priority_cases():
    def both_missing(root):
        os.remove(os.path.join(root, DROP_IN))
        os.remove(os.path.join(root, "guards"))
    rc, out = with_root(both_missing)
    assert_warns("drop-in 與 guards 都缺少 → 只出沒有守衛", rc, out, NO_GUARDS, "50-mike-guards.json")

    rc, out = with_root(lambda root: os.remove(os.path.join(root, "guards")), uid=os.getuid() + 1)
    assert_warns("guards 缺少且 drop-in 擁有者不符 → 只出全擋", rc, out, BLOCK_ALL, "guards", "缺少")


def status_cases():
    rc, out = with_root(lambda root: os.remove(os.path.join(root, DROP_IN)), version=HASH_40)
    assert_warns("guards 指向 versions/<40 位 hash> → status 帶已部署 hash", rc, out, NO_GUARDS, "缺少",
                 status=status_for(HASH_40))

    rc, out = with_root(lambda root: None, uid=os.getuid() + 1, version=HASH_64)
    assert_warns("guards 指向 versions/<64 位 hash> → status 帶已部署 hash", rc, out, STALE, "擁有者",
                 status=status_for(HASH_64))

    rc, out = with_root(lambda root: None, uid=os.getuid() + 1, version=HASH_40[:12])
    assert_warns("guards 目標不是完整 hash → status 退回 HEAD 並註明", rc, out, STALE, "擁有者")


def encoding_cases():
    rc, out = with_root(lambda root: os.remove(os.path.join(root, DROP_IN)), extra_env={"PYTHONIOENCODING": "ascii"})
    assert_warns("PYTHONIOENCODING=ascii 仍以 UTF-8 輸出警告", rc, out, NO_GUARDS, "缺少")


def exception_cases():
    rc, out = with_root(lambda root: None, uid="not-a-uid")
    assert_check_failed("期望 uid 不是整數", rc, out, "ValueError", STATUS_HEAD)

    with tempfile.TemporaryDirectory() as base, tempfile.TemporaryDirectory() as lonely:
        shutil.copy(HOOK, lonely)
        rc, out = run_hook(healthy_root(base), hook=os.path.join(lonely, "guards_alive.py"))
    assert_check_failed("載不到 file_guard", rc, out, "ModuleNotFoundError")


def main():
    healthy_cases()
    no_guards_cases()
    block_all_cases()
    stale_cases()
    priority_cases()
    status_cases()
    encoding_cases()
    exception_cases()
    print(f"\n{'ALL PASS' if FAILS == 0 else str(FAILS) + ' FAILURES'}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
