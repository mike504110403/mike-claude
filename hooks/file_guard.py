#!/usr/bin/env python3
"""PreToolUse hook（Edit|Write|MultiEdit|NotebookEdit）：寫入 ~/.claude 的受保護路徑（PROTECTED_NAMES）→ deny，由大腦把新內容
寫到 scratchpad、貼 diff，再請 Mike 以 `! cp` 落地；改到系統 nginx 設定路徑 → ask。
受保護的只剩會讓守衛失效或偽造核准的路徑：state/（一次性核准紀錄、push-plan 快照）、bin/install-guards（系統層部署入口，
Mike 貼的 sudo 指令由它印出）、settings.json／settings.local.json（env 可改 hook 子行程的 HOME）。
bypassPermissions 下 ask 會被自動放行，只有 deny 擋得住；Mike 在輸入框以 `!` 執行的指令不經 hook。
repo 內的 migration、nginx 設定編輯不問——這類改動的把關在實際執行（bash_guard）與 push 前的證據檢查（bin/gate-evidence）。
本檔也是 bash_guard 的共用件：受保護名稱的唯一清單（PROTECTED_NAMES）、deny reason 格式（deny_reason、mike_runs）、
救援提示（RESCUE）與受保護路徑判定（protected_kind、protected_roots）。
問卷核准（approval.py）：Edit／Write／NotebookEdit 寫受保護路徑的 deny 可核准，題目含寫入內容與目標 realpath；MultiEdit 不可核准。
~/.claude/projects 下的 .jsonl 是對話紀錄、核准的來源（writes_transcript），寫入一律 deny、不可核准。"""
import functools
import json
import os
import re
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from approval import Denial, one_line, printable, settle  # noqa: E402

SYSTEM_NGINX_PREFIXES = ("/etc/nginx/", "/etc/nginx.conf", "/etc/nginx-", "/usr/local/etc/nginx/",
                         "/opt/homebrew/etc/nginx/", "/private/etc/nginx/", "/System/Volumes/Data/private/etc/nginx/",
                         "/usr/local/nginx/", "/usr/local/openresty/", "/www/server/nginx/")
CLAUDE_HOME = os.path.expanduser("~/.claude")
PROTECTED_NAMES = ("state", "bin/install-guards", "settings.json", "settings.local.json")
GUARDS_DROP_IN = "/Library/Application Support/ClaudeCode/managed-settings.d/50-mike-guards.json"
INSTALL_GUARDS = "/Library/Developer/CommandLineTools/usr/bin/python3 -I -S -B ~/.claude/bin/install-guards"
MASTER_SWITCH = f'/usr/bin/sudo /bin/rm "{GUARDS_DROP_IN}"; /usr/bin/sudo -k'
RESCUE = ("hook 壞了：repo 端請 Mike 執行 `! git -C ~/.claude log -3` 檢視後以 `! git -C ~/.claude revert <hash>` 回退，"
          f"再由大腦跑 `{INSTALL_GUARDS} stage --commit <hash>` 重新安裝；系統層守衛壞了：大腦跑 "
          f"`{INSTALL_GUARDS} rollback`，請 Mike 在終端機（Terminal.app）貼上它印出的指令；"
          f"hook 全擋時 Mike 在終端機貼總開關 `{MASTER_SWITCH}`，"
          "刪除後仍被擋就重開 session；總開關移除後完全沒有守衛，修好後立刻重新部署")
RESCUE_COMMAND = "git -C ~/.claude log -3"
PROTECTED_DENIAL = f"寫入受保護路徑（~/.claude 的 {'／'.join(PROTECTED_NAMES)}）"
TRANSCRIPTS_ROOT = os.path.join(CLAUDE_HOME, "projects")
TRANSCRIPT_SUFFIX = ".jsonl"
TRANSCRIPT_DENIAL = "寫入對話紀錄（~/.claude/projects 下的 .jsonl 是核准紀錄的來源，不可核准）"
TRANSCRIPT_NEXT_STEP = "對話紀錄不應被寫入；請大腦改寫其他路徑"
GUARD_NAME = "file_guard"
PATH_KEYS = {"NotebookEdit": "notebook_path"}
HANDOFF = "請大腦先把新內容寫到 scratchpad 並貼 diff，再請 Mike 執行 `! cp <scratchpad 檔> {}`；Mike 不必執行本次 Edit／Write"


def respond(decision, reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }))
    sys.exit(0)


def mike_runs(command):
    return f"請 Mike 在輸入框執行：! {command}"


def deny_reason(headline, next_step, *details):
    """reason 的唯一出口：標題與下一步壓成單行，細節保留換行，三者都跳脫控制字元。"""
    return "\n".join([one_line(headline), one_line(next_step), *map(printable, details)])


def main():
    data = json.load(sys.stdin)
    raw_path = data["tool_input"][PATH_KEYS.get(data.get("tool_name"), "file_path")]
    path = os.path.normpath(raw_path)
    path = re.sub(r"^/+", "/", path).lower()  # normpath 保留開頭的 //
    prefixes = tuple(p.lower() for p in SYSTEM_NGINX_PREFIXES)

    kind = protected_kind(raw_path)
    denials = [Denial(deny_reason(kind, HANDOFF.format(raw_path)), True)] if kind else []
    if writes_transcript(raw_path):
        denials.append(Denial(deny_reason(TRANSCRIPT_DENIAL, TRANSCRIPT_NEXT_STEP), False))
    if denials:
        conclude(data, denials, [os.path.realpath(os.path.expanduser(raw_path))])

    if path.startswith(prefixes) or "sites-enabled" in path or "sites-available" in path:
        respond("ask", "全域規則：系統 nginx 設定的修改需 Mike 確認。")

    sys.exit(0)


class ProtectedRoot(NamedTuple):
    path: str
    denial: str


def protected_roots():
    return [ProtectedRoot(os.path.join(CLAUDE_HOME, name), PROTECTED_DENIAL) for name in PROTECTED_NAMES]


def existing_ancestors(path):
    while True:
        if os.path.exists(path):
            yield path
        parent = os.path.dirname(path)
        if parent == path:
            return
        path = parent


def same_location(path, root):
    try:
        return os.path.samefile(path, root)
    except OSError:
        return False


@functools.lru_cache(maxsize=16384)
def spellings(path):
    return frozenset({os.path.normpath(path).casefold(), os.path.realpath(path).casefold()})


def textually_under(path, root):
    candidates, bases = spellings(path), spellings(root)
    return any(c == b or c.startswith(b + os.sep) for c in candidates for b in bases)


@functools.lru_cache(maxsize=16384)
def under_root(raw_path, root):
    target = os.path.abspath(os.path.expanduser(raw_path))
    resolved = os.path.realpath(target)
    if textually_under(target, root) or textually_under(resolved, root):
        return True
    return os.path.exists(root) and any(same_location(ancestor, root) for path in (target, resolved)
                                        for ancestor in existing_ancestors(path))


def protected_kind(raw_path, tree=False):
    """寫入 raw_path 會改到受保護路徑時回傳 deny 標題；tree（整棵目錄的寫入）時，raw_path 是受保護根的上層也算。"""
    roots = protected_roots()
    if any(under_root(raw_path, root.path) for root in roots):
        return PROTECTED_DENIAL
    target = os.path.abspath(os.path.expanduser(raw_path))
    return PROTECTED_DENIAL if tree and any(textually_under(root.path, target) for root in roots) else None


def writes_transcript(raw_path, tree=False):
    target = os.path.abspath(os.path.expanduser(raw_path))
    paths = (target, os.path.realpath(target))
    if tree:
        return any(under_root(path, TRANSCRIPTS_ROOT) or textually_under(TRANSCRIPTS_ROOT, path) for path in paths)
    return any(path.casefold().endswith(TRANSCRIPT_SUFFIX) and under_root(path, TRANSCRIPTS_ROOT) for path in paths)


def conclude(payload, denials, targets):
    outcome = settle(payload, GUARD_NAME, denials, targets)
    if not outcome.approved:
        respond("deny", outcome.reason)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        respond("deny", deny_reason(f"file_guard 無法判定（{type(e).__name__}）", mike_runs(RESCUE_COMMAND), RESCUE))
