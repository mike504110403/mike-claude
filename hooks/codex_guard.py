#!/usr/bin/env python3
"""Codex 的 PreToolUse 轉接層：把 Codex 的 payload 轉給同目錄的 Claude 守衛判定，只回「擋」或不表態。

由 bin/install-guards 裝到系統層，以 /etc/codex/requirements.toml 掛上（受管 hook，使用者層關不掉）。

與 Claude 的差異（2026-12-28 以 codex-cli 0.174.0 實測）：
- hook 當掉、逾時、輸出壞掉或回 ask，Codex 都會照樣執行工具；只有 deny 與 exit 2 擋得住。
  所以守衛的 ask 一律轉成 deny，任何判不出的情況也 deny，並在 hook 逾時前自己收尾；直譯器起不來由掛載指令的 `|| exit 2` 接住。
- Codex 沒有問卷核准：不把 transcript_path 傳給守衛（對話紀錄格式不同，不能當核准來源），reason 裡的核准題目截掉。
- 改檔工具是 apply_patch，路徑在 patch 內文；逐一取出後以 Write 形狀交給 file_guard。
- 守衛回 allow 時不輸出，讓 Codex 自己的 sandbox／approval 照常作用。

已知殘留：write_stdin 不觸發 PreToolUse，所以直接開互動 shell 會擋；其他能讀 stdin 執行指令的程式不在此列。
JS REPL 類 MCP 工具只以字面擋 child_process，拼字串取得模組的寫法擋不到。"""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

GUARD_SECONDS = 9
SHELL_GUARDS = ("bash_guard.py", "remote_access_guard.py")
SHELL_TOOLS = ("Bash", "Monitor")
PATCH_TOOL = "apply_patch"
PATCH_BEGIN = "*** Begin Patch"
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
JS_TOOL = re.compile(r"mcp__\w*repl\w*__js")
PATCH_PATH = re.compile(r"\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)")
PATCH_HEADER = re.compile(r"\*\*\* (?:Add|Update|Delete|Move|Copy|Rename)\b")
INTERACTIVE_SHELL = re.compile(r"(?:exec\s+)?(?:\S*/)?(?:ba|z|da|k|fi)?sh(?:\s+-[a-zA-Z]*[il][a-zA-Z]*|\s+--login)*")
HANDOFF = "Codex 沒有問卷核准：這個動作交 Mike 在終端機執行，不改寫、不繞過"
SWITCH = "/usr/bin/sudo /bin/rm /etc/codex/requirements.toml; /usr/bin/sudo -k"
BROKEN = "codex_guard 無法判定（{}），一律擋下；全部指令都被擋時，請 Mike 在終端機貼：" + SWITCH


class Undecidable(Exception):
    pass


def ask_guard(script, payload):
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", os.path.join(HERE, script)],
                          input=json.dumps(payload).encode("utf-8"), capture_output=True, timeout=GUARD_SECONDS,
                          env=dict(os.environ, REMOTE_HOSTS_FILE=""))
    if proc.returncode != 0:
        raise Undecidable(f"{script} exit {proc.returncode}")
    text = proc.stdout.decode("utf-8").strip()
    if not text:
        return None
    output = json.loads(text)["hookSpecificOutput"]
    decision = output["permissionDecision"]
    if decision == "allow":
        return None
    if decision not in ("deny", "ask"):
        raise Undecidable(f"{script} 回 {decision!r}")
    return output["permissionDecisionReason"]


def without_questionnaire(reason):
    from approval import OFFER
    return reason.split("\n" + OFFER, 1)[0]


def patch_paths(patch, cwd):
    if not isinstance(patch, str) or not isinstance(cwd, str):
        raise Undecidable("apply_patch 的內容不是字串")
    paths = []
    for line in patch.splitlines():
        line = line.strip()
        found = PATCH_PATH.fullmatch(line)
        if found:
            paths.append(os.path.join(cwd, found.group(1).strip()))
        elif PATCH_HEADER.match(line):
            raise Undecidable("apply_patch 有不認得的檔頭")
    if not paths:
        raise Undecidable("apply_patch 找不到目標路徑")
    return list(dict.fromkeys(paths))


def checks(payload):
    tool, tool_input = payload["tool_name"], payload["tool_input"]
    if tool in SHELL_TOOLS:
        if INTERACTIVE_SHELL.fullmatch(tool_input["command"].strip()):
            return ["不開互動 shell：之後送進去的指令守衛看不到。請直接執行單一指令"], []
        if PATCH_BEGIN in tool_input["command"]:
            return ["shell 裡的 patch 看不出改到哪些檔：請改用 apply_patch 工具"], []
        return [], [(script, payload) for script in SHELL_GUARDS]
    if tool == PATCH_TOOL:
        return [], [("file_guard.py", dict(payload, tool_name="Write", tool_input={"file_path": path, "content": ""}))
                    for path in patch_paths(tool_input["command"], payload["cwd"])]
    if tool in FILE_TOOLS:
        return [], [("file_guard.py", payload)]
    if JS_TOOL.fullmatch(tool) and "child_process" in json.dumps(tool_input):
        return ["不從 JS REPL 執行系統指令：請改用 shell 工具，讓守衛判定"], []
    if tool.startswith("mcp__"):
        return [], [("answer_guard.py", payload)]
    return [], []


def denial(payload):
    payload = {key: value for key, value in payload.items() if key != "transcript_path"}
    reasons, calls = checks(payload)
    if calls:
        with ThreadPoolExecutor(max_workers=8) as pool:
            reasons += [r for r in pool.map(lambda call: ask_guard(*call), calls) if r]
    return f"{without_questionnaire(reasons[0])}\n{HANDOFF}" if reasons else None


def main():
    try:
        reason = denial(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except Exception as e:
        reason = BROKEN.format(e if isinstance(e, Undecidable) else type(e).__name__)
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
