import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guard-stats")


def stamp(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def call(tool_use_id, command):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": tool_use_id, "name": "Bash", "input": {"command": command}}]}}


def deny(tool_use_id, headline, session="s1", days_ago=0):
    return {"type": "user", "sessionId": session, "timestamp": stamp(days_ago),
            "message": {"content": [{"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True}]},
            "toolUseResult": f"Error: PreToolUse:Bash hook error: {headline}\n第二行"}


def ask(tool_use_id, headline, decision="ask"):
    output = {"hookSpecificOutput": {"permissionDecision": decision, "permissionDecisionReason": headline}}
    return {"type": "attachment", "sessionId": "s1", "timestamp": stamp(), "attachment": {
        "type": "hook_success", "hookEvent": "PreToolUse", "toolUseID": tool_use_id, "stdout": json.dumps(output)}}


class GuardStats(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = holder.name

    def write(self, name, entries):
        path = os.path.join(self.root, "project", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as out:
            out.writelines((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)) + "\n" for e in entries)
        return path

    def run_script(self, *args):
        return subprocess.run([sys.executable, SCRIPT, "--root", self.root, *args], capture_output=True, text=True)

    def lines(self, *args):
        result = self.run_script(*args)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout.splitlines()

    def test_counts_by_headline_most_frequent_first(self):
        self.write("a.jsonl", [deny("t1", "甲"), deny("t2", "乙"), deny("t3", "乙", session="s2"), ask("t4", "丙")])
        out = self.lines()
        self.assertEqual(out[0], "deny 共 3 次、2 種標題")
        self.assertRegex(out[1], r"^ +2 +2 session .* 乙$")
        self.assertRegex(out[2], r"^ +1 +1 session .* 甲$")
        self.assertEqual(out[3], "ask 共 1 次、1 種標題")
        self.assertRegex(out[4], r"丙$")

    def test_record_copied_into_resumed_session_counts_once(self):
        self.write("a.jsonl", [deny("t1", "甲")])
        self.write("b.jsonl", [deny("t1", "甲", session="s2")])
        self.assertEqual(self.lines()[0], "deny 共 1 次、1 種標題")

    def test_window_uses_record_time(self):
        self.write("a.jsonl", [deny("t1", "舊", days_ago=20), deny("t2", "新")])
        self.assertEqual(self.lines("--days", "14")[0], "deny 共 1 次、1 種標題")
        self.assertEqual(self.lines("--days", "30")[0], "deny 共 2 次、2 種標題")

    def test_allow_output_broken_lines_and_quoted_text_are_ignored(self):
        quoted = deny("t1", "甲")
        quoted["toolUseResult"] = {"stdout": "Error: PreToolUse:Bash hook error: 甲"}
        self.write("a.jsonl", ["{PreToolUse", '["PreToolUse"]', quoted, ask("t2", "乙", decision="allow")])
        self.assertEqual(self.lines(), ["deny 共 0 次、0 種標題", "ask 共 0 次、0 種標題"])

    def test_examples_show_command_on_one_line(self):
        self.write("a.jsonl", [call("t1", "echo a\necho \x1b[31mb"), deny("t1", "甲類"), deny("t2", "甲類"), deny("t3", "乙")])
        out = self.lines("--examples", "甲")
        self.assertEqual(out[0], "命中 2 次，列最近 2 次")
        self.assertTrue(any(line.endswith("t1  echo a echo [31mb") for line in out[1:]))
        self.assertTrue(any("t2  （對話紀錄裡找不到這次呼叫）" in line for line in out[1:]))

    def test_source_is_untouched(self):
        path = self.write("a.jsonl", [deny("t1", "甲")])
        with open(path, "rb") as before:
            content = before.read()
        self.lines()
        with open(path, "rb") as after:
            self.assertEqual(after.read(), content)
        self.assertEqual(os.listdir(self.root), ["project"])

    def test_missing_root_fails(self):
        self.root = os.path.join(self.root, "none")
        self.assertEqual(self.run_script().returncode, 2)


if __name__ == "__main__":
    unittest.main()
