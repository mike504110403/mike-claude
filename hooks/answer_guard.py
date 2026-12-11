#!/usr/bin/env python3
"""PreToolUse hook（matcher 見 bin/install-guards 的 MANAGED_HOOKS）：擋 agent 用 T3 Code 的 t3_pending_request respond 代答核准題。

T3 respond 代答留下的對話紀錄與 Mike 在 T3 介面親手作答欄位完全相同（entrypoint `t3-code`、
permissionDecision.source `user_temporary`、沒有 annotations），approval.py 無從分辨，只能在工具呼叫端擋下。
T3 的 answers 是以題目 id 為 key 的 object——Claude provider 的題目 id 就是題目全文，核准題開頭是 `核准碼 <code>：`——
值只收選項 label 字串、字串陣列或 `{"answers": [...]}`，沒有選項索引或選項 id 的替代形式。所以把整個 tool_input
序列化後出現「核准碼」或「放行」即視為碰到核准題，不論選哪個選項一律 deny。

T3 的 `tool_call` 代理工具以 `name`（T3 先 trim）與 `arguments` 呼叫任意 T3 MCP 工具，Claude 的 tools/list 看不到它、
tools/call 卻不受過濾：name 去掉頭尾空白與可能的 `mcp__<server>__` 前綴後是受管工具，就對 arguments 套同一套判定。
`t3_pending_request_respond` 是防禦性涵蓋：T3 目前沒有此工具名（只是 UI label key），出現時不看 action、一律當 respond。

對手模型：防手滑，以及 T3 系統指示鼓勵 agent 代答子 thread 的待答問題；不防刻意構造。
壞 payload 一律 deny：JSON 或 UTF-8 解不了、tool_name 不是字串、受管工具的 tool_input／arguments 不是 object、
action 不是字串、respond 的 answers 不是 object、任何未預期例外。與 reviewer_gate、remote_access_guard 相反：
本 hook 只匹配這幾個工具，誤擋的代價只是代答失敗。tool_call 的 tool_input 不是 object 或 name 不是字串時放行：
matcher 不限 server，其他 server 的同名工具形狀不同；T3 要求 name 為字串，這種呼叫到不了 t3_pending_request。

已知殘留（同 skills/guards 已接受殘留 (i)）：不受本機 managed hook 管轄的 thread——Codex、Cursor、Antigravity 等
非 Claude provider，以及 linked environment 上未裝守衛的機器——仍可用 t3_pending_request 代答；agent 直接呼叫 T3
本機 API 或其 MCP HTTP 端點、或以巢狀 claude 自架 stdio host 代答，也不經本 hook。"""
import json
import re
import sys

PENDING_REQUEST = "t3_pending_request"
RESPOND = "respond"
RESPOND_TOOL = f"{PENDING_REQUEST}_{RESPOND}"
GUARDED_TOOLS = (PENDING_REQUEST, RESPOND_TOOL)
PROXY_TOOL = "tool_call"
JS_TRIM = re.compile(r"^[\s\ufeff]+|[\s\ufeff]+$")
APPROVAL_MARKERS = ("核准碼", "放行")
REASON = "核准題只認 Mike 親手作答：不得用 t3_pending_request 代答\n請 Mike 在 T3 介面直接作答該題"


class BadPayload(Exception):
    pass


def touches_approval(tool_input):
    text = json.dumps(tool_input, ensure_ascii=False)
    return any(marker in text for marker in APPROVAL_MARKERS)


def t3_tool_name(name):
    return JS_TRIM.sub("", name).rpartition("__")[2]


def action_of(tool, tool_input):
    if tool == RESPOND_TOOL:
        return RESPOND
    action = tool_input.get("action")
    if not isinstance(action, str):
        raise BadPayload
    return action


def answers_approval(tool, tool_input):
    if tool not in GUARDED_TOOLS:
        return False
    if not isinstance(tool_input, dict):
        raise BadPayload
    if action_of(tool, tool_input) != RESPOND:
        return False
    if "answers" in tool_input and not isinstance(tool_input["answers"], dict):
        raise BadPayload
    return touches_approval(tool_input)


def proxied_answers_approval(tool_input):
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("name"), str):
        return False
    return answers_approval(t3_tool_name(tool_input["name"]), tool_input.get("arguments"))


def must_deny(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_name"), str):
        raise BadPayload
    _, server_separator, tool = payload["tool_name"].rpartition("__")
    if not server_separator:
        return False
    if tool == PROXY_TOOL:
        return proxied_answers_approval(payload.get("tool_input"))
    return answers_approval(tool, payload.get("tool_input"))


def deny_output():
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": REASON,
    }})


def main():
    try:
        deny = must_deny(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except Exception:
        deny = True
    if deny:
        sys.stdout.write(deny_output() + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
