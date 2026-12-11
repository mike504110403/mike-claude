#!/usr/bin/env python3
"""SessionStart hook：Claude Code 會把 SessionStart 的 stdout 加進 context。
GUARDS_ALIVE_ROOT／GUARDS_ALIVE_UID 只供測試替換 ClaudeCode 目錄與期望擁有者，覆寫最多讓警告不出現。"""
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

OVERRIDES = ("GUARDS_ALIVE_ROOT", "GUARDS_ALIVE_UID")
DEPLOYED_TARGET = re.compile(r"versions/([0-9a-f]{40}|[0-9a-f]{64})")


def drop_in_unusable(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "缺少"
    except PermissionError:
        return "不可讀"
    if not stat.S_ISREG(st.st_mode):
        return "不是一般檔"
    if not os.access(path, os.R_OK):
        return "不可讀"
    return None


def foreign_owner(path, owner_uid):
    uid = os.lstat(path).st_uid
    return None if uid == owner_uid else f"擁有者 uid {uid} 不是 {owner_uid}"


def unresolvable(error):
    return f"無法解析（{type(error).__name__}）"


def guards_link_broken(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "缺少"
    if not stat.S_ISLNK(st.st_mode):
        return "不是 symlink"
    try:
        target = os.stat(path)
    except FileNotFoundError:
        return "指向不存在的目標"
    except OSError as e:
        return unresolvable(e)
    if not stat.S_ISDIR(target.st_mode):
        return "指向的不是目錄"
    return None


def status_line(install_guards, guards):
    try:
        deployed = DEPLOYED_TARGET.fullmatch(os.readlink(guards))
    except (OSError, ValueError):
        deployed = None
    if deployed:
        return f"確認狀態：`{install_guards} status --commit {deployed.group(1)}`"
    return f"確認狀態：`{install_guards} status --commit HEAD`（HEAD 領先已部署版時報版本不符屬預期）"


def failed(error):
    return f"警告：guards_alive 檢查失敗（{type(error).__name__}），視同沒有守衛：deny／硬擋類動作一律交 Mike `!`，先載入 /guards"


def problem_headline(drop_in, guards, master_switch):
    owner_uid = int(os.environ.get("GUARDS_ALIVE_UID", "0"))
    if problem := drop_in_unusable(drop_in):
        return (f"警告：managed 守衛未生效（{drop_in}：{problem}）——依 CLAUDE.md「沒有守衛的狀態」："
                "deny／硬擋類動作一律交 Mike `!`，先載入 /guards 修復後重新部署")
    if problem := guards_link_broken(guards):
        return (f"警告：managed hook 可能全擋（onFailure block；{guards}：{problem}）：確認 Bash 確實被 hook 錯誤擋下後，"
                f"照 /guards 救援請 Mike 在 Terminal.app 貼總開關 `{master_switch}`；總開關移除後完全沒有守衛，修好立刻重新部署")
    if problem := foreign_owner(drop_in, owner_uid):
        return f"警告：managed 守衛 STALE（權限不符；{drop_in}：{problem}）：載入 /guards 處理"
    return None


def checked(guards_drop_in, install_guards, master_switch):
    default_root = os.path.dirname(os.path.dirname(guards_drop_in))
    root = os.environ.get("GUARDS_ALIVE_ROOT", default_root)
    drop_in = os.path.join(root, os.path.relpath(guards_drop_in, default_root))
    guards = os.path.join(root, "guards")
    try:
        headline = problem_headline(drop_in, guards, master_switch)
    except Exception as e:
        headline = failed(e)
    return [headline, status_line(install_guards, guards)] if headline else []


def main():
    try:
        from file_guard import GUARDS_DROP_IN, INSTALL_GUARDS, MASTER_SWITCH
    except Exception as e:
        lines = [failed(e)]
    else:
        lines = checked(GUARDS_DROP_IN, INSTALL_GUARDS, MASTER_SWITCH)
    overridden = [name for name in OVERRIDES if name in os.environ]
    if overridden:
        lines.append(f"（guards_alive 使用測試覆寫：{'、'.join(overridden)}；本次結果不代表 live 守衛狀態）")
    if lines:
        sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
