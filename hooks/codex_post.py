#!/usr/bin/env python3
"""Codex 的 PostToolUse（apply_patch）轉接層：把 patch 拆成逐檔的 Edit／Write payload，跑 Claude 的寫檔後 hook。

順序是格式化 → 寫入檢查 → 註解提醒，提醒合併成一則回給模型；檔案已寫入，不回滾。
用 additionalContext 而不是 decision=block：後者會讓 Codex 把這次 apply_patch 當成失敗（2026-12-28 實測）。
這是輔助檢查，任何錯誤都靜默結束，不干擾編輯。"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FORMATTER = ("format_on_save.py", 60)
CHECKERS = (("write_checks.py", 10), ("comment_check.py", 5))
SECTION = re.compile(r"\*\*\* (Add|Update|Delete) File: (.+)")
MOVE = re.compile(r"\*\*\* Move to: (.+)")
MAX_FILES = 20
WRITTEN = "檔案已寫入，以下是寫檔後檢查的結果："


def edits(patch, cwd):
    files = []
    for line in patch.splitlines():
        section, move = SECTION.fullmatch(line.strip()), MOVE.fullmatch(line.strip())
        if section:
            files.append({"kind": section.group(1), "path": os.path.join(cwd, section.group(2).strip()), "old": [], "new": []})
        elif move and files:
            files[-1]["path"] = os.path.join(cwd, move.group(1).strip())
        elif files and line.startswith("+"):
            files[-1]["new"].append(line[1:])
        elif files and line.startswith("-"):
            files[-1]["old"].append(line[1:])
    return [f for f in files if f["kind"] != "Delete" and os.path.isfile(f["path"])]


def as_claude(payload, edit):
    old, new = "\n".join(edit["old"]), "\n".join(edit["new"])
    if edit["kind"] == "Add":
        return dict(payload, tool_name="Write", tool_input={"file_path": edit["path"], "content": new})
    return dict(payload, tool_name="Edit", tool_input={"file_path": edit["path"], "old_string": old, "new_string": new})


def run(script, seconds, payload):
    proc = subprocess.run([sys.executable, os.path.join(HERE, script)], input=json.dumps(payload).encode("utf-8"),
                          capture_output=True, timeout=seconds)
    text = proc.stdout.decode("utf-8", "replace").strip()
    return json.loads(text) if text else {}


def main():
    payload = json.load(sys.stdin)
    reasons, messages = [], []
    for edit in edits(payload["tool_input"]["command"], payload["cwd"])[:MAX_FILES]:
        call = as_claude(payload, edit)
        run(*FORMATTER, call)
        for checker in CHECKERS:
            result = run(*checker, call)
            reasons += [result["reason"]] if result.get("decision") == "block" else []
            messages += [result["systemMessage"]] if result.get("systemMessage") else []
    output = {}
    if reasons:
        output["hookSpecificOutput"] = {"hookEventName": "PostToolUse", "additionalContext": "\n\n".join([WRITTEN, *reasons])}
    if messages:
        output["systemMessage"] = "\n".join(messages)
    if output:
        print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
