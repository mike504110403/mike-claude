import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone

import approval

CLT_PYTHON = "/Library/Developer/CommandLineTools/usr/bin/python3"
OFFER = ("或請大腦用 AskUserQuestion 原封不動問下列題目（單選，選項「放行」「不放行」）；"
         "Mike 選放行後原樣重跑同一個工具呼叫（10 分鐘內、一次有效）：")
DESCRIPTIONS = {"放行": "執行上列動作", "不放行": "不執行"}


def stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def now():
    return datetime.now(timezone.utc)


def offered_question(reason):
    _, found, question = reason.partition(f"\n{OFFER}\n")
    return question if found else None


def ask_record(tool_use_id, question, name="AskUserQuestion", labels=("放行", "不放行"), multi_select=False,
               extra_input=None, header="核准", descriptions=None):
    shown = {**DESCRIPTIONS, **(descriptions or {})}
    asked = {"question": question, "header": header, "multiSelect": multi_select,
             "options": [{"label": label, "description": shown.get(label, label)} for label in labels]}
    tool_input = {"questions": [asked], **(extra_input or {})}
    return {"type": "assistant", "isSidechain": False,
            "message": {"role": "assistant", "content": [{"type": "tool_use", "id": tool_use_id, "name": name,
                                                          "input": tool_input}]}}


def answer_record(tool_use_id, question, moment, answer="放行", sidechain=False, extra_result=None, entrypoint="cli",
                  source="user_temporary"):
    result = {"questions": [{"question": question}], "answers": {question: answer}, "annotations": {},
              **(extra_result or {})}
    decision = {"decision": "accept", "source": source, "grantScope": "once", "reasonCode": "unknown"}
    return {"type": "user", "isSidechain": sidechain, "entrypoint": entrypoint, "userType": "external",
            "timestamp": stamp(moment), "permissionDecision": decision, "toolUseResult": result,
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use_id,
                                                     "content": f"User has answered: {answer}"}]}}


def approval_lines(question, moment, ask=None, answer=None, ask_id="toolu_approval", answer_id=None):
    return [json.dumps(ask_record(ask_id, question, **(ask or {})), ensure_ascii=False),
            json.dumps(answer_record(answer_id or ask_id, question, moment, **(answer or {})), ensure_ascii=False)]


def append_approval(path, question, moment=None, ask_id=None, **variants):
    lines = approval_lines(question, moment or now(), ask_id=ask_id or f"toolu_{uuid.uuid4().hex}", **variants)
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def run_in_process(guard, payload, env, **patches):
    environ, stdin, out = dict(os.environ), sys.stdin, io.StringIO()
    os.environ.clear()
    os.environ.update(env)
    sys.modules.pop("file_guard", None)
    try:
        spec = importlib.util.spec_from_file_location(f"in_process_{uuid.uuid4().hex}", guard)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name, value in patches.items():
            setattr(module, name, value)
        sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode("utf-8")), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            try:
                module.main()
            except SystemExit:
                pass
    finally:
        sys.stdin = stdin
        os.environ.clear()
        os.environ.update(environ)
        sys.modules.pop("file_guard", None)
    return out.getvalue()


def captured_request(guard, payload, env):
    captured = []

    def spy(payload_, guard_name, denials, targets=()):
        captured.append(approval.approval_request(payload_, denials, targets))
        return approval.Outcome(False, denials[0].reason)

    run_in_process(guard, payload, env, settle=spy)
    if not captured:
        raise LookupError(f"{os.path.basename(guard)} 在呼叫 settle 前就決定了，取不到核准題目；改用 approve_without_guard_context")
    return captured[0]


def approve_captured(guard, payload, env, **variants):
    request = captured_request(guard, payload, env)
    append_approval(payload["transcript_path"], approval.approval_question(request), **variants)


def approve_without_guard_context(payload, **variants):
    append_approval(payload["transcript_path"], approval.approval_question(approval.Request(payload)), **variants)


def pad_transcript(path, size):
    filler = json.dumps({"type": "user", "message": {"role": "user", "content": "x" * 1000}}) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(filler * (size // len(filler) + 1))


def hook_decision(guard, payload, env, python=sys.executable, flags=()):
    proc = subprocess.run([python, *flags, guard], input=json.dumps(payload), capture_output=True, text=True, env=env,
                          timeout=30)
    out = proc.stdout.strip()
    if not out:
        return ("allow", "") if proc.returncode == 0 else ("error", proc.stderr)
    spec = json.loads(out)["hookSpecificOutput"]
    return spec["permissionDecision"], spec["permissionDecisionReason"]


def approve_offered(guard, payload, env, **variants):
    decision, reason = hook_decision(guard, payload, env)
    question = offered_question(reason)
    if decision != "deny" or question is None:
        return decision, reason
    append_approval(payload["transcript_path"], question, **variants)
    return hook_decision(guard, payload, env)
