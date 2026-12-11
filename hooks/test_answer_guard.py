#!/usr/bin/env python3
"""answer_guard 探針：以子行程餵 hook payload，斷言 stdout 判定與 exit code。"""
import json
import os
import subprocess
import sys

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "answer_guard.py")
TOOL = "mcp__t3-code__t3_pending_request"
APPROVAL_QUESTION = "核准碼 abc：要放行下列動作嗎？\n工具：Bash"
REASON_LINES = ["核准題只認 Mike 親手作答：不得用 t3_pending_request 代答", "請 Mike 在 T3 介面直接作答該題"]


def run_raw(stdin_bytes, env=None):
    proc = subprocess.run([sys.executable, GUARD], input=stdin_bytes, capture_output=True,
                          env=env or os.environ.copy(), timeout=15)
    out = proc.stdout.decode("utf-8").strip()
    if not out:
        return proc.returncode, "allow", "", proc
    spec = json.loads(out)["hookSpecificOutput"]
    return proc.returncode, spec["permissionDecision"], spec["permissionDecisionReason"], proc


def run_payload(payload, env=None):
    return run_raw(json.dumps(payload, ensure_ascii=False).encode("utf-8"), env)


def respond(answers, tool=TOOL):
    return {"tool_name": tool, "tool_input": {"action": "respond", "threadId": "t-1", "requestId": "r-1",
                                              "answers": answers}}


class Harness:
    def __init__(self):
        self.fails = 0

    def check(self, passed, label):
        print(f"{'PASS' if passed else 'FAIL'}  {label}")
        self.fails += 0 if passed else 1

    def denied(self, label, result):
        code, decision, reason, _ = result
        self.check(code == 0 and decision == "deny" and reason.split("\n") == REASON_LINES,
                   f"{label} => deny、reason 兩行（got exit={code} {decision} {reason!r}）")

    def allowed(self, label, result):
        code, decision, _, proc = result
        self.check(code == 0 and decision == "allow" and proc.stdout == b"",
                   f"{label} => 放行、stdout 空、exit 0（got exit={code} {decision}）")


def approval_answer_cases(h):
    print("-- respond 碰到核准題一律 deny")
    h.denied("test_approval_question_answered_approve", run_payload(respond({APPROVAL_QUESTION: "放行"})))
    h.denied("test_value_approve_without_code_key", run_payload(respond({"實驗：請選 A": "放行"})))
    h.denied("test_approval_question_answered_decline", run_payload(respond({APPROVAL_QUESTION: "不放行"})))
    h.denied("test_code_key_with_other_value", run_payload(respond({"核准碼 abc：要執行下列動作嗎？": "A"})))
    h.denied("test_approval_answer_in_list_value", run_payload(respond({"q1": ["放行"]})))
    h.denied("test_approval_answer_in_nested_answers", run_payload(respond({"q1": {"answers": ["放行"]}})))
    h.denied("test_code_outside_answers", run_payload(
        {"tool_name": TOOL, "tool_input": {"action": "respond", "requestId": "核准碼 abc", "answers": {"q": "A"}}}))
    escaped = json.dumps(respond({APPROVAL_QUESTION: "A"}), ensure_ascii=True).encode("ascii")
    h.denied("test_unicode_escaped_code_key", run_raw(escaped))


def ordinary_cases(h):
    print("-- 一般題與非 respond 動作放行")
    h.allowed("test_ordinary_question_answered", run_payload(respond({"實驗：請選 A": "A"})))
    for action in ("list", "read"):
        h.allowed(f"test_action_{action}_allowed",
                  run_payload({"tool_name": TOOL, "tool_input": {"action": action, "threadId": "核准碼 abc 放行"}}))
    h.allowed("test_other_server_name_ordinary_answer",
              run_payload(respond({"實驗：請選 A": "A"}, tool="mcp__t3__t3_pending_request")))
    h.denied("test_other_server_name_approval_answer",
             run_payload(respond({APPROVAL_QUESTION: "放行"}, tool="mcp__t3__t3_pending_request")))


def respond_tool_cases(h):
    print("-- 結尾 __t3_pending_request_respond 的工具視同 respond")
    tool = "mcp__t3-code__t3_pending_request_respond"
    h.denied("test_respond_tool_approval_answer_denied",
             run_payload({"tool_name": tool, "tool_input": {"requestId": "r-1", "answers": {APPROVAL_QUESTION: "放行"}}}))
    h.allowed("test_respond_tool_ordinary_answer_allowed",
              run_payload({"tool_name": tool, "tool_input": {"requestId": "r-1", "answers": {"實驗：請選 A": "A"}}}))
    h.denied("test_respond_tool_input_not_object_denied", run_payload({"tool_name": tool, "tool_input": "x"}))


def proxied(name, arguments):
    return {"tool_name": "mcp__t3-code__tool_call", "tool_input": {"name": name, "arguments": arguments}}


def tool_call_cases(h):
    print("-- tool_call 代理呼叫 t3_pending_request 照同一套判定")
    approval = {"action": "respond", "requestId": "r-1", "answers": {APPROVAL_QUESTION: "放行"}}
    ordinary = {"action": "respond", "requestId": "r-1", "answers": {"實驗：請選 A": "A"}}
    for name in ("t3_pending_request", " t3_pending_request\n", "\ufefft3_pending_request",
                 "mcp__t3-code__t3_pending_request"):
        h.denied(f"test_tool_call_approval_answer_denied[{name!r}]", run_payload(proxied(name, approval)))
    h.denied("test_tool_call_respond_tool_approval_answer_denied",
             run_payload(proxied("t3_pending_request_respond", {"answers": {APPROVAL_QUESTION: "放行"}})))
    h.allowed("test_tool_call_ordinary_answer_allowed", run_payload(proxied("t3_pending_request", ordinary)))
    h.allowed("test_tool_call_list_allowed", run_payload(proxied("t3_pending_request", {"action": "list"})))
    h.allowed("test_tool_call_other_tool_allowed", run_payload(proxied("t3_queue", approval)))
    for label, name in (("missing", None), ("number", 1), ("list", ["t3_pending_request"])):
        tool_input = {"arguments": approval} if name is None else {"name": name, "arguments": approval}
        h.allowed(f"test_tool_call_name_not_string_allowed[{label}]",
                  run_payload({"tool_name": "mcp__t3-code__tool_call", "tool_input": tool_input}))
    for label, arguments in (("missing", None), ("string", "x"), ("list", [approval])):
        tool_input = {"name": "t3_pending_request"} if arguments is None else \
            {"name": "t3_pending_request", "arguments": arguments}
        h.denied(f"test_tool_call_arguments_not_object_denied[{label}]",
                 run_payload({"tool_name": "mcp__t3-code__tool_call", "tool_input": tool_input}))
    h.allowed("test_tool_call_input_not_object_allowed", run_payload({"tool_name": "mcp__t3-code__tool_call", "tool_input": "x"}))
    h.allowed("test_other_server_tool_call_unrelated_shape_allowed",
              run_payload({"tool_name": "mcp__other-gw__tool_call", "tool_input": {"query": "weather"}}))


def other_tool_cases(h):
    print("-- 其他工具一律放行（matcher 寫錯時不誤擋）")
    for tool in ("mcp__t3-code__t3_queue", "mcp__t3-code__t3_pending_request_list", "Bash"):
        h.allowed(f"test_other_tool_allowed[{tool}]", run_payload(respond({APPROVAL_QUESTION: "放行"}, tool=tool)))
    h.allowed("test_other_tool_with_bad_input_allowed", run_payload({"tool_name": "mcp__x__other", "tool_input": "x"}))


def bad_payload_cases(h):
    print("-- 壞 payload 一律 deny")
    h.denied("test_bad_json_denied", run_raw(b'{"tool_name": "mcp__t3-code__t3_pending_request", '))
    h.denied("test_non_utf8_denied", run_raw(b'{"tool_name": "' + TOOL.encode() + b'", "x": "\xff"}'))
    h.denied("test_payload_not_object_denied", run_payload([TOOL]))
    h.denied("test_tool_name_not_string_denied", run_payload({"tool_name": None, "tool_input": {"action": "list"}}))
    h.denied("test_missing_tool_input_denied", run_payload({"tool_name": TOOL}))
    for label, tool_input in (("list", ["respond"]), ("string", "respond"), ("null", None)):
        h.denied(f"test_tool_input_not_object_denied[{label}]", run_payload({"tool_name": TOOL, "tool_input": tool_input}))
    for label, action in (("missing", None), ("number", 1), ("list", ["respond"])):
        tool_input = {"answers": {"q": "A"}} if action is None else {"action": action, "answers": {"q": "A"}}
        h.denied(f"test_action_not_string_denied[{label}]", run_payload({"tool_name": TOOL, "tool_input": tool_input}))
    for label, answers in (("list", [["q", "A"]]), ("string", "A"), ("null", None)):
        h.denied(f"test_respond_answers_not_object_denied[{label}]", run_payload(respond(answers)))


def locale_cases(h):
    print("-- stdin 以 UTF-8 解碼、stdout 只輸出 ASCII，不依 locale")
    env = {k: v for k, v in os.environ.items() if not k.startswith("LC_") and k != "LANG"}
    env["LC_ALL"] = "C"
    result = run_payload(respond({APPROVAL_QUESTION: "放行"}), env)
    h.denied("test_c_locale_approval_answer", result)
    h.check(result[3].stdout.isascii(), "test_c_locale_stdout_ascii")
    h.allowed("test_c_locale_ordinary_answer", run_payload(respond({"實驗：請選 A": "A"}), env))


def main():
    h = Harness()
    approval_answer_cases(h)
    ordinary_cases(h)
    respond_tool_cases(h)
    tool_call_cases(h)
    other_tool_cases(h)
    bad_payload_cases(h)
    locale_cases(h)
    print(f"\n{'ALL PASS' if h.fails == 0 else str(h.fails) + ' FAILURES'}")
    sys.exit(1 if h.fails else 0)


if __name__ == "__main__":
    main()
