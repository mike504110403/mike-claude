#!/usr/bin/env python3
"""Codex 的 PreToolUse 轉接層：把 Codex 的 payload 轉給同目錄的 Claude 守衛判定，只回「擋」或不表態。

由 bin/install-guards 裝到系統層，以 /etc/codex/requirements.toml 掛上（受管 hook，使用者層關不掉）。

與 Claude 的差異（2026-12-28 以 codex-cli 0.174.0 實測）：
- 沒設 onFailure 時，hook 當掉、逾時、輸出壞掉或回 ask，Codex 都會照樣執行工具。所以掛載設 onFailure = "block"，
  守衛的 ask 與任何判不出的情況一律擋，並用 TOTAL_SECONDS 在 hook 逾時前自己收尾。
- 擋下走 stderr 加 exit 2：Codex 以 login shell 跑 hook，shell 設定檔印到 stdout 的字會讓 JSON 解不開而放行。
- Codex 沒有問卷核准：不把 transcript_path 傳給守衛（對話紀錄格式不同，不能當核准來源），reason 裡的核准題目換成 HANDOFF。
  其他 deny 保留守衛寫的下一步，要大腦補證據或改寫的不會被推給 Mike。
- 改檔工具是 apply_patch，路徑在 patch 內文；逐一取出後以 Write 形狀交給 file_guard。
- 守衛回 allow 時不表態，讓 Codex 自己的 sandbox／approval 照常作用。

已知殘留見 skills/guards/residuals.md (r)。"""
import json
import os
import re
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

GUARD_SECONDS = 9
TOTAL_SECONDS = 18
MAX_PATCH_FILES = 100
SHELL_GUARDS = ("bash_guard.py", "remote_access_guard.py")
SHELL_TOOL = "Bash"
PATCH_TOOL = "apply_patch"
PATCH_IN_SHELL = re.compile(r"\*\*\* Begin Patch|(?:^|[;&|(\n])[ \t]*(?:[^\s;&|()]*/)?apply_patch(?:\s|$)")
PATCH_PATH = re.compile(r"\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)")
PATCH_HEADER = re.compile(r"\*\*\* (?:Add|Update|Delete|Move|Copy|Rename)\b")
JS_TOOL = re.compile(r"mcp__\w*repl\w*__js")
JS_FORBIDDEN = ("child_process", "/.claude", "nginx")
INTERACTIVE_SHELL = re.compile(
    r"(?:(?:exec|command|env|/usr/bin/env)\s+|\w+=\S*\s+)*"
    r"(?:[^\s;&|()]*/)?(?:ba|z|da|k|fi|c|tc)?sh"
    r"(?:\s+(?:-o\s+\w+|(?!--(?:version|help)\b)--?[\w-]+))*(?:\s+\d?>&?\s*\S+)*")
SEPARATOR = re.compile(r"&&|\|\||[;\n]")
HANDOFF = "Codex 沒有問卷核准：這個動作交 Mike 在終端機執行，不改寫、不繞過"
SWITCH = "/usr/bin/sudo /bin/rm /etc/codex/requirements.toml; /usr/bin/sudo -k"
BROKEN = "codex_guard 故障（{}），一律擋下。連 `git status` 都被擋時，請 Mike 在終端機貼：" + SWITCH


class Undecidable(Exception):
    pass


def handed_to_mike(reason):
    from approval import OFFER
    return reason.split("\n" + OFFER, 1)[0] + "\n" + HANDOFF


def ask_guard(script, payload):
    from approval import OFFER
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", os.path.join(HERE, script)],
                          input=json.dumps(payload).encode("utf-8"), capture_output=True, timeout=GUARD_SECONDS,
                          env=dict(os.environ, REMOTE_HOSTS_FILE=""))
    if proc.returncode != 0:
        raise RuntimeError(f"{script} exit {proc.returncode}")
    text = proc.stdout.decode("utf-8").strip()
    if not text:
        return None
    output = json.loads(text)["hookSpecificOutput"]
    decision = output["permissionDecision"]
    if decision == "allow":
        return None
    if decision not in ("deny", "ask"):
        raise RuntimeError(f"{script} 回 {decision!r}")
    reason = output["permissionDecisionReason"]
    return handed_to_mike(reason) if decision == "ask" or OFFER in reason else reason


def patch_paths(patch, cwd):
    if not isinstance(patch, str) or not isinstance(cwd, str):
        raise Undecidable("apply_patch 的內容不是字串")
    paths = []
    for line in patch.split("\n"):
        found = PATCH_PATH.fullmatch(line.strip())
        if found:
            paths.append(os.path.join(cwd, found.group(1).strip()))
        elif PATCH_HEADER.match(line):
            raise Undecidable("apply_patch 有不認得的檔頭，請改成標準格式")
    paths = list(dict.fromkeys(paths))
    if not paths:
        raise Undecidable("apply_patch 找不到目標路徑，請改成標準格式")
    if len(paths) > MAX_PATCH_FILES:
        raise Undecidable(f"一次 patch 超過 {MAX_PATCH_FILES} 個檔，請拆開")
    return paths


def last_segment(command):
    return SEPARATOR.split(command.strip("; \t\r\n"))[-1].strip()


def guard_calls(payload):
    tool, tool_input = payload["tool_name"], payload["tool_input"]
    if tool == SHELL_TOOL:
        command = tool_input["command"]
        if INTERACTIVE_SHELL.fullmatch(last_segment(command)):
            raise Undecidable("不開互動 shell，之後送進去的指令守衛看不到；請直接執行完整的單一指令")
        if PATCH_IN_SHELL.search(command):
            raise Undecidable("shell 裡的 patch 看不出改到哪些檔；請改用 apply_patch 工具")
        return [(script, payload) for script in SHELL_GUARDS]
    if tool == PATCH_TOOL:
        return [("file_guard.py", dict(payload, tool_name="Write", tool_input={"file_path": path, "content": ""}))
                for path in patch_paths(tool_input["command"], payload["cwd"])]
    if JS_TOOL.fullmatch(tool):
        code = json.dumps(tool_input, ensure_ascii=False)
        if any(word in code for word in JS_FORBIDDEN):
            raise Undecidable("不從 JS REPL 執行系統指令或改設定；請改用 shell 或 apply_patch 工具，讓守衛判定")
    return [("answer_guard.py", payload)] if tool.startswith("mcp__") else []


def denial(payload):
    payload = {key: value for key, value in payload.items() if key != "transcript_path"}
    calls = guard_calls(payload)
    with ThreadPoolExecutor(max_workers=8) as pool:
        return next(filter(None, pool.map(lambda call: ask_guard(*call), calls)), None)


def deny(reason):
    os.write(2, (reason + "\n").encode("utf-8", "replace"))
    os._exit(2)


def main():
    signal.signal(signal.SIGALRM, lambda *_: deny(BROKEN.format(f"超過 {TOTAL_SECONDS} 秒")))
    signal.alarm(TOTAL_SECONDS)
    try:
        reason = denial(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except Undecidable as e:
        reason = str(e)
    except Exception as e:
        reason = BROKEN.format(f"{type(e).__name__}：{e}" if isinstance(e, RuntimeError) else type(e).__name__)
    if reason:
        deny(reason)


if __name__ == "__main__":
    main()
