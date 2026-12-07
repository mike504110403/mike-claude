"""SubagentStop hook: append one {"kind":"stop",...} JSON line per finished subagent to a metrics log.

Log path: $DELEGATE_LOG_PATH when it expands to an absolute path, otherwise default $CODEX_HOME (or ~/.codex)/workflow/mike/metrics/delegate-log.jsonl.
Records use the same schema as the Claude side, so `DELEGATE_LOG_PATH=<this log> delegate-log mark|report` works on them.
SubagentStop payload (Codex hooks docs): common session_id, transcript_path, cwd, hook_event_name, model, permission_mode;
event fields turn_id, agent_id, agent_type, agent_transcript_path, stop_hook_active, last_assistant_message.
model is the payload's common field. duration_s is the gap between the first and last top-level "timestamp" found in
the head and tail windows of agent_transcript_path; null when unreadable or no timestamps (transcript format is not
documented by Codex).
The same agent_id can stop more than once when continued; aggregation is the reader's job.
The final path component is opened without following symlinks (parent directories are followed) and only written when it is a regular file.
SubagentStop requires JSON on stdout at exit 0, so this prints {}; any internal error still exits 0.
"""
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

WINDOW_BYTES = 256 * 1024
TIMESTAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")


def parse_timestamp(text):
    match = TIMESTAMP.match(text) if isinstance(text, str) else None
    if not match:
        return None
    base, fraction, zone = match.groups()
    zone = "+00:00" if zone in (None, "Z") else zone
    return datetime.fromisoformat("{}.{}{}".format(base, (fraction or "0").ljust(6, "0")[:6], zone))


def window_records(path, from_tail):
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        truncated_front = from_tail and size > WINDOW_BYTES
        if truncated_front:
            handle.seek(size - WINDOW_BYTES)
        data = handle.read(WINDOW_BYTES)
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


def transcript_duration(path):
    start = first_timestamp(window_records(path, from_tail=False))
    end = first_timestamp(reversed(window_records(path, from_tail=True)))
    return round((end - start).total_seconds(), 1) if start and end else None


def log_path():
    override = os.path.expanduser(os.environ.get("DELEGATE_LOG_PATH") or "")
    if os.path.isabs(override):
        return override
    home = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    return str(home / "workflow" / "mike" / "metrics" / "delegate-log.jsonl")


def append_line(path, record):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        os.write(fd, (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def main():
    try:
        payload = json.load(sys.stdin.buffer)
        if isinstance(payload, dict):
            duration = None
            transcript = payload.get("agent_transcript_path")
            if isinstance(transcript, str) and transcript:
                try:
                    duration = transcript_duration(os.path.expanduser(transcript))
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
                "model": payload.get("model"),
            })
    except Exception:
        pass
    print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
