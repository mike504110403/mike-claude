#!/usr/bin/env python3
"""report_clause 探針：以 subprocess 餵 SubagentStart payload，驗證注入的回報條款與 skills/work/SKILL.md「派工」的回報格式一致。"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report_clause.py")
FAILS = 0


def check(cond, label):
    global FAILS
    FAILS += not cond
    print(f"{'OK  ' if cond else 'FAIL'} {label}")


def run_hook(stdin):
    return subprocess.run([sys.executable, HOOK], input=stdin, capture_output=True, text=True, timeout=30)


def injected(proc):
    try:
        spec = json.loads(proc.stdout)["hookSpecificOutput"]
    except (ValueError, KeyError, TypeError):
        return None, None
    return spec.get("hookEventName"), spec.get("additionalContext")


def main():
    for agent_type in ("implementer", "code-reviewer", "general-purpose", None):
        payload = {"hook_event_name": "SubagentStart", "agent_id": "a1"}
        if agent_type is not None:
            payload["agent_type"] = agent_type
        proc = run_hook(json.dumps(payload))
        event, clause = injected(proc)
        label = agent_type or "缺 agent_type"
        check(proc.returncode == 0 and event == "SubagentStart" and clause,
              f"{label}：注入 SubagentStart additionalContext（got {proc.returncode}, {proc.stdout!r}）")
        clause = clause or ""
        check("有 SendMessage 工具（具名 teammate）就用它把完整報告送給 main" in clause,
              f"{label}：teammate 分支用 SendMessage 送 main（got {clause!r}）")
        check("沒有（subagent）則最終回覆就是完整報告，回覆前確認自足" in clause,
              f"{label}：subagent 分支以最終回覆為完整報告（got {clause!r}）")
        check("本 hook 只對 subagent 觸發" not in clause, f"{label}：不含未驗證的觸發範圍斷言（got {clause!r}）")
        check("把報告寫在最終輸出而不 SendMessage" not in clause and "一律視同未回報" not in clause,
              f"{label}：刪除「寫在最終輸出而不 SendMessage 視同未回報」（got {clause!r}）")
        check("實際執行輸出" in clause and "檔案:行號" in clause, f"{label}：保留實際輸出與行號要求（got {clause!r}）")

    for agent_type in ("claude-code-guide", "statusline-setup"):
        proc = run_hook(json.dumps({"hook_event_name": "SubagentStart", "agent_type": agent_type}))
        check(proc.returncode == 0 and proc.stdout == "", f"{agent_type}：唯讀內建 agent 不注入（got {proc.stdout!r}）")

    for not_object in ("[]", "null", '"x"', "1"):
        proc = run_hook(not_object)
        event, clause = injected(proc)
        check(proc.returncode == 0 and event == "SubagentStart" and clause
              and "沒有（subagent）則最終回覆就是完整報告" in clause,
              f"非物件 JSON {not_object!r}：照常注入條款（got {proc.returncode}, {proc.stdout!r}, {proc.stderr!r}）")

    for bad in ("not json", ""):
        proc = run_hook(bad)
        check(proc.returncode == 0 and proc.stdout == "", f"壞 payload {bad!r}：exit 0 不注入（got {proc.returncode}, {proc.stdout!r}）")

    if FAILS:
        print(f"{FAILS} FAILED")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
