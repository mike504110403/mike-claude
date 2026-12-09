#!/usr/bin/env python3
"""SubagentStop hook：每個 subagent 結束時往 JSONL 追加一筆 {"kind":"stop",...}，供 bin/delegate-log 彙總。

路徑 $DELEGATE_LOG_PATH，預設 ~/.claude/metrics/delegate-log.jsonl。
SubagentStop payload（官方 hooks 文件）：共通欄位 session_id、transcript_path、cwd、permission_mode、hook_event_name，
事件欄位 stop_hook_active、agent_id、agent_type、agent_transcript_path、last_assistant_message。
duration_s 與 model 取自 agent_transcript_path 的首尾各一段（不整檔載入）：首筆與末筆帶 timestamp 的紀錄相差秒數、
最後一則 assistant 訊息的 message.model；讀不到填 null。
同一 agent_id 續聊會再觸發 SubagentStop 並寫進同一份 transcript，所以同一 agent_id 可能有多筆 stop；彙總口徑見 bin/delegate-log。
agent_type 為空字串或缺值的是 Claude Code 內部 agent（沒有 transcript），不落紀錄。
已知限制：單行超過 WINDOW_BYTES 的紀錄會被頭尾窗口切掉。
永遠 exit 0、stdout 空，自身錯誤不影響 subagent 收尾。
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

DEFAULT_LOG = "~/.claude/metrics/delegate-log.jsonl"
WINDOW_BYTES = 256 * 1024
TIMESTAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")


def parse_timestamp(text):
    match = TIMESTAMP.match(text) if isinstance(text, str) else None
    if not match:
        return None
    base, fraction, zone = match.groups()
    zone = "+00:00" if zone in (None, "Z") else zone
    return datetime.fromisoformat(f"{base}.{(fraction or '0').ljust(6, '0')[:6]}{zone}")


def window_records(path, from_tail):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        truncated_front = from_tail and size > WINDOW_BYTES
        if truncated_front:
            f.seek(size - WINDOW_BYTES)
        data = f.read(WINDOW_BYTES)
    lines = data.split(b"\n")
    if truncated_front:
        lines = lines[1:]
    elif size > WINDOW_BYTES:
        lines = lines[:-1]
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def first_timestamp(records):
    return next((t for t in (parse_timestamp(r.get("timestamp")) for r in records) if t), None)


def last_model(records):
    for record in reversed(records):
        message = record.get("message")
        if isinstance(message, dict) and message.get("role") == "assistant" and isinstance(message.get("model"), str):
            return message["model"]
    return None


def transcript_stats(path):
    head = window_records(path, from_tail=False)
    tail = window_records(path, from_tail=True)
    start = first_timestamp(head)
    end = first_timestamp(list(reversed(tail)))
    duration = round((end - start).total_seconds(), 1) if start and end else None
    return duration, last_model(tail) or last_model(head)


def log_path():
    return os.path.expanduser(os.environ.get("DELEGATE_LOG_PATH") or DEFAULT_LOG)


def append_line(path, record):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def main():
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or not payload.get("agent_type"):
            return
        duration, model = None, None
        transcript = payload.get("agent_transcript_path")
        if isinstance(transcript, str) and transcript:
            try:
                duration, model = transcript_stats(os.path.expanduser(transcript))
            except (OSError, ValueError):
                pass
        append_line(log_path(), {
            "kind": "stop",
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session_id": payload.get("session_id"),
            "agent_id": payload.get("agent_id"),
            "agent_type": payload.get("agent_type"),
            "cwd": payload.get("cwd"),
            "duration_s": duration,
            "model": model,
        })
    except Exception:
        pass


if __name__ == "__main__":
    main()
