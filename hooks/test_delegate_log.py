#!/usr/bin/env python3
"""delegate_log 與 bin/delegate-log 探針：DELEGATE_LOG_PATH 一律指向臨時目錄，不碰真實 ~/.claude/metrics。"""
import json
import os
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "delegate_log.py")
CLI = os.path.join(os.path.dirname(HERE), "bin", "delegate-log")
FAILS = 0


def check(cond, label):
    global FAILS
    FAILS += not cond
    print(f"{'OK  ' if cond else 'FAIL'} {label}")


def run_hook(log_path, payload, cwd=None):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    env = dict(os.environ, DELEGATE_LOG_PATH=log_path)
    return subprocess.run([sys.executable, HOOK], input=data, capture_output=True, text=True, env=env, timeout=30, cwd=cwd)


def run_cli(log_path, *args, cwd=None):
    env = dict(os.environ, DELEGATE_LOG_PATH=log_path)
    return subprocess.run([CLI, *args], capture_output=True, text=True, env=env, timeout=30, cwd=cwd)


def read_records(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_transcript(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for line in lines:
            f.write(json.dumps(line) + "\n")


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def cases_hook(root):
    log = os.path.join(root, "metrics", "delegate-log.jsonl")
    transcript = os.path.join(root, "sub", "agent-a1.jsonl")
    start = datetime(2026, 12, 7, 4, 0, 0, 500000, tzinfo=timezone.utc)
    write_transcript(transcript, [
        {"type": "user", "timestamp": iso(start), "message": {"role": "user", "content": "go"}},
        {"type": "assistant", "timestamp": iso(start + timedelta(seconds=10)), "message": {"model": "claude-sonnet-5-5", "role": "assistant"}},
        {"type": "attachment", "attachment": {"type": "x"}},
        {"type": "assistant", "timestamp": iso(start + timedelta(seconds=90)), "message": {"model": "claude-opus-4-7", "role": "assistant"}},
        {"type": "system", "timestamp": iso(start + timedelta(seconds=95.5))},
    ])
    full = {"session_id": "s1", "agent_id": "a1", "agent_type": "implementer", "cwd": "/w", "stop_hook_active": False,
            "hook_event_name": "SubagentStop", "agent_transcript_path": transcript, "last_assistant_message": "done"}
    proc = run_hook(log, full)
    check(proc.returncode == 0 and proc.stdout == "" and proc.stderr == "", f"欄位齊全 → exit 0 無輸出（got {proc.returncode}, {proc.stdout!r}, {proc.stderr!r}）")
    rec = read_records(log)[0]
    check(rec.get("kind") == "stop" and rec.get("session_id") == "s1" and rec.get("agent_id") == "a1"
          and rec.get("agent_type") == "implementer" and rec.get("cwd") == "/w", f"基本欄位（got {rec}）")
    check(rec.get("duration_s") == 95.5, f"duration_s 取首尾 timestamp 差（got {rec.get('duration_s')}）")
    check(rec.get("model") == "claude-opus-4-7", f"model 取最後一則 assistant（got {rec.get('model')}）")
    check(datetime.fromisoformat(rec["ts"].replace("Z", "+00:00")).tzinfo is not None, f"ts 為帶時區 ISO8601（got {rec.get('ts')}）")
    check(sorted(rec) == sorted(["kind", "ts", "session_id", "agent_id", "agent_type", "cwd", "duration_s", "model"]), f"鍵集合固定（got {sorted(rec)}）")
    mode = stat.S_IMODE(os.stat(os.path.dirname(log)).st_mode)
    check(mode == 0o700, f"自動建立的目錄為 0700（got {oct(mode)}）")

    proc = run_hook(log, dict(full, agent_id="a2"))
    check(len(read_records(log)) == 2 and proc.returncode == 0, "第二次觸發為 append 不覆蓋")

    log2 = os.path.join(root, "m2", "log.jsonl")
    proc = run_hook(log2, {"session_id": "s9", "agent_type": "Explore"})
    rec = read_records(log2)[0]
    check(proc.returncode == 0 and proc.stdout == "" and rec["session_id"] == "s9" and rec["agent_id"] is None and rec["agent_type"] == "Explore"
          and rec["cwd"] is None and rec["duration_s"] is None and rec["model"] is None, f"agent_type 以外欄位缺漏 → null（got {rec}）")

    for label, internal in (("空字串", dict(full, agent_type="")), ("缺值", {k: v for k, v in full.items() if k != "agent_type"}), ("null", dict(full, agent_type=None))):
        log_internal = os.path.join(root, "internal", "log.jsonl")
        proc = run_hook(log_internal, internal)
        check(proc.returncode == 0 and proc.stdout == "" and proc.stderr == "" and not os.path.exists(log_internal), f"agent_type {label} → 內部 agent 不落檔")

    log3 = os.path.join(root, "m3", "log.jsonl")
    proc = run_hook(log3, dict(full, agent_transcript_path=os.path.join(root, "nope", "x.jsonl")))
    rec = read_records(log3)[0]
    check(proc.returncode == 0 and proc.stdout == "" and rec["duration_s"] is None and rec["model"] is None and rec["agent_id"] == "a1",
          f"transcript 不存在 → duration_s／model 為 null（got {rec}）")

    garbage = os.path.join(root, "garbage.jsonl")
    with open(garbage, "w", encoding="utf-8") as f:
        f.write("not json\n{\"timestamp\": \"bad\"}\n\x00\x01\n")
    log4 = os.path.join(root, "m4", "log.jsonl")
    proc = run_hook(log4, dict(full, agent_transcript_path=garbage))
    check(proc.returncode == 0 and proc.stdout == "" and read_records(log4)[0]["duration_s"] is None, "transcript 內容壞 → null 不報錯")

    big = os.path.join(root, "big", "agent-big.jsonl")
    pad = "x" * 400
    lines = [{"type": "user", "timestamp": iso(start), "message": {"role": "user", "content": "go"}}]
    lines += [{"type": "attachment", "pad": pad} for _ in range(3000)]
    lines.append({"type": "assistant", "timestamp": iso(start + timedelta(seconds=600)), "message": {"model": "claude-haiku-4-5", "role": "assistant"}})
    write_transcript(big, lines)
    size = os.path.getsize(big)
    log5 = os.path.join(root, "m5", "log.jsonl")
    proc = run_hook(log5, dict(full, agent_transcript_path=big))
    rec = read_records(log5)[0]
    check(size > 1_000_000 and rec["duration_s"] == 600.0 and rec["model"] == "claude-haiku-4-5", f"大 transcript 只讀頭尾仍取得首尾（size={size}, got {rec}）")

    for bad in ("", "not json", "[]", "null", 5):
        log6 = os.path.join(root, "m6", "log.jsonl")
        proc = run_hook(log6, bad)
        check(proc.returncode == 0 and proc.stdout == "" and proc.stderr == "" and not os.path.exists(log6), f"壞 payload {bad!r} → exit 0 無輸出且不寫紀錄")

    cwd = os.path.join(root, "relcwd")
    os.makedirs(cwd)
    proc = run_hook("rel-log.jsonl", full, cwd=cwd)
    check(proc.returncode == 0 and proc.stdout == "" and proc.stderr == "" and os.path.exists(os.path.join(cwd, "rel-log.jsonl")),
          f"DELEGATE_LOG_PATH 無目錄部分 → 不 makedirs 仍寫入（got {proc.returncode}, {proc.stderr!r}）")

    blocker = os.path.join(root, "blocker")
    with open(blocker, "w", encoding="utf-8") as f:
        f.write("x")
    proc = run_hook(os.path.join(blocker, "sub", "log.jsonl"), full)
    check(proc.returncode == 0 and proc.stdout == "" and proc.stderr == "", "紀錄路徑無法建立 → 仍 exit 0 無輸出")


def stop(agent_id, agent_type, ts, duration):
    return {"kind": "stop", "ts": ts, "session_id": "s", "agent_id": agent_id, "agent_type": agent_type, "cwd": "/w", "duration_s": duration, "model": None}


def mark(agent_id, findings, accepted, ts="2026-12-07T05:00:00Z"):
    return {"kind": "mark", "ts": ts, "agent_id": agent_id, "findings": findings, "accepted": accepted, "note": None}


def write_log(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")


def table_rows(out):
    return {line.split()[0]: line.split() for line in out.strip().split("\n")[1:] if line.strip()}


def cases_cli(root):
    check(os.access(CLI, os.X_OK), "bin/delegate-log 可執行")
    missing = os.path.join(root, "cli0", "log.jsonl")
    proc = run_cli(missing, "report")
    check(proc.returncode == 0 and "尚無紀錄" in proc.stdout, f"檔案不存在 → 尚無紀錄 exit 0（got {proc.returncode}, {proc.stdout!r}）")
    empty = os.path.join(root, "cli1", "log.jsonl")
    write_log(empty, [])
    proc = run_cli(empty, "report")
    check(proc.returncode == 0 and "尚無紀錄" in proc.stdout, f"空檔 → 尚無紀錄 exit 0（got {proc.returncode}, {proc.stdout!r}）")

    log = os.path.join(root, "cli2", "log.jsonl")
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_log(log, [
        stop("i1", "implementer", recent, 100.0),
        stop("i2", "implementer", recent, 300.0),
        stop("i3", "implementer", recent, None),
        stop("r1", "code-reviewer", recent, 50.0),
        stop("o1", "implementer", old, 999.0),
        stop("n1", "", recent, 10.0),
        stop("i2", "implementer", recent, 9000.0),
        stop("o2", "implementer", old, 20.0),
        stop("o2", "implementer", recent, 8000.0),
    ])
    proc = run_cli(log, "mark", "i1", "--findings", "5", "--accepted", "1")
    check(proc.returncode == 0, f"mark 成功（got {proc.returncode}, {proc.stderr!r}）")
    proc = run_cli(log, "mark", "i1", "--findings", "4", "--accepted", "3", "--note", "重評")
    proc = run_cli(log, "mark", "i2", "--findings", "2", "--accepted", "2")
    proc = run_cli(log, "mark", "r1", "--findings", "10", "--accepted", "5")
    proc = run_cli(log, "mark", "o1", "--findings", "50", "--accepted", "50")
    proc = run_cli(log, "mark", "ghost", "--findings", "7", "--accepted", "7")

    marks = [r for r in read_records(log) if r["kind"] == "mark"]
    last = [m for m in marks if m["agent_id"] == "i1"][-1]
    check(len(marks) == 6 and last["findings"] == 4 and last["accepted"] == 3 and last["note"] == "重評" and "ts" in last, f"mark 追加到同一檔且帶 note／ts（got {last}）")

    before = len(read_records(log))
    bad = run_cli(log, "mark", "i1", "--findings", "1", "--accepted", "2")
    neg = run_cli(log, "mark", "i1", "--findings", "-1", "--accepted", "-2")
    check(bad.returncode == 2 and neg.returncode == 2 and len(read_records(log)) == before, "accepted > findings 或負數被拒且不寫入")

    proc = run_cli(log, "report")
    rows = table_rows(proc.stdout)
    impl = rows.get("implementer")
    rev = rows.get("code-reviewer")
    check(proc.returncode == 0 and impl is not None and rev is not None, f"report 依 agent_type 彙總（got {proc.stdout!r}）")
    if impl and rev:
        check(impl[1:] == ["3", "200.0", "6", "5", "83%"], f"implementer：同一 agent_id 多筆 stop 只算一次且 duration 取第一筆、首筆在窗外者不計；3 次、中位數 200.0、finding 4+2、成立 3+2、成立率 83%（多筆 mark 取最後一筆，窗外與 ghost 不計）（got {impl}）")
        check(rev[1:] == ["1", "50.0", "10", "5", "50%"], f"code-reviewer 列正確（got {rev}）")
    check("(none)" in proc.stdout, f"空 agent_type 以 (none) 顯示（got {proc.stdout!r}）")

    proc = run_cli(log, "report", "--days", "60")
    impl = table_rows(proc.stdout).get("implementer")
    check(impl is not None and impl[1] == "5" and impl[3] == "56", f"--days 60 納入較舊紀錄（got {impl}）")

    nomark = os.path.join(root, "cli3", "log.jsonl")
    write_log(nomark, [stop("x1", "Explore", recent, 5.0)])
    proc = run_cli(nomark, "report")
    row = table_rows(proc.stdout).get("Explore")
    check(row is not None and row[1:] == ["1", "5.0", "0", "0", "-"], f"無 mark → finding 0、成立率 -（got {row}）")

    with open(nomark, "a", encoding="utf-8") as f:
        f.write("garbage line\n")
    proc = run_cli(nomark, "report")
    check(proc.returncode == 0 and "Explore" in proc.stdout, "壞行略過")

    bad_log = os.path.join(root, "cli4", "log.jsonl")
    write_log(bad_log, [
        stop("g1", "Explore", recent, 5.0),
        stop(["x"], "Explore", recent, 1.0),
        stop({"a": 1}, "Explore", recent, 1.0),
        stop("b1", 5, recent, 1.0),
        stop("b2", ["Explore"], recent, 1.0),
        stop("b3", "Bad", "2026-12-01T00:00:00", 1.0),
        stop("b4", "Bad", 12345, 1.0),
        stop("b5", "Bad", None, 1.0),
        stop("b6", "Bad", recent, "abc"),
        {"kind": "stop", "ts": recent, "agent_id": "m1", "agent_type": "Bad"},
        {"kind": "stop", "ts": recent, "agent_id": "m2", "duration_s": 1.0},
        {"kind": "stop", "ts": recent, "agent_type": "Bad", "duration_s": 1.0},
        mark("g1", "3", 1),
        mark("g1", 3, True),
        mark(["g1"], 1, 1),
        mark("g1", 2, 1, ts="not a time"),
        [1, 2, 3],
        "string line",
    ])
    proc = run_cli(bad_log, "report")
    rows = table_rows(proc.stdout)
    check(proc.returncode == 0 and "Traceback" not in proc.stderr and proc.stderr == "", f"型別壞的行不丟 traceback（got {proc.returncode}, {proc.stderr[-200:]!r}）")
    check(rows.get("Explore") == ["Explore", "1", "5.0", "0", "0", "-"] and "Bad" not in rows, f"agent_id／agent_type／ts／mark 欄位型別錯的行全部略過（got {proc.stdout!r}）")

    cwd = os.path.join(root, "cli5")
    os.makedirs(cwd)
    proc = run_cli("rel-log.jsonl", "mark", "a1", "--findings", "1", "--accepted", "1", cwd=cwd)
    check(proc.returncode == 0 and os.path.exists(os.path.join(cwd, "rel-log.jsonl")), f"mark 的 DELEGATE_LOG_PATH 無目錄部分 → 不 makedirs 仍寫入（got {proc.returncode}, {proc.stderr!r}）")

    for days in ("0", "-3", "abc", "1.5"):
        proc = run_cli(log, "report", "--days", days)
        check(proc.returncode == 2 and proc.stdout == "", f"--days {days} 非正整數 → 拒絕 exit 2（got {proc.returncode}, {proc.stdout!r}）")


def main():
    with tempfile.TemporaryDirectory() as root:
        cases_hook(root)
        cases_cli(root)
    if FAILS:
        print(f"{FAILS} FAILED")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
