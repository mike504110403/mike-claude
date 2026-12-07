"""delegate_log SubagentStop hook and installer hook definitions; temp directories only."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_review_regressions import installer
from test_workflow import cli

HOOK = Path(__file__).resolve().parents[1] / "assets" / "hooks" / "delegate_log.py"


class DelegateLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.log = self.root / "metrics" / "delegate-log.jsonl"

    def tearDown(self):
        self.temp.cleanup()

    def run_hook(self, payload, log=None):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        environment = dict(os.environ, DELEGATE_LOG_PATH=str(log or self.log))
        return subprocess.run([sys.executable, str(HOOK)], input=text, text=True, capture_output=True, env=environment, cwd=str(self.root))

    def records(self, log=None):
        return [json.loads(line) for line in (log or self.log).read_text(encoding="utf-8").splitlines() if line.strip()]

    def transcript(self, name, stamps):
        path = self.root / name
        path.write_text("".join(json.dumps({"timestamp": stamp, "type": "x"}) + "\n" for stamp in stamps), encoding="utf-8")
        return path

    def payload(self, **fields):
        base = {"hook_event_name": "SubagentStop", "session_id": "s1", "cwd": "/w", "model": "gpt-x", "agent_id": "a1",
                "agent_type": "code-reviewer", "stop_hook_active": False, "agent_transcript_path": None, "last_assistant_message": "done"}
        base.update(fields)
        return base

    def test_stop_record_has_fixed_keys_and_json_stdout(self):
        start = datetime(2026, 12, 7, 4, 0, 0, tzinfo=timezone.utc)
        path = self.transcript("t.jsonl", [(start + timedelta(seconds=s)).isoformat() for s in (0, 10, 95.5)])
        result = self.run_hook(self.payload(agent_transcript_path=str(path)))
        self.assertEqual((result.returncode, result.stderr, json.loads(result.stdout)), (0, "", {}))
        record = self.records()[0]
        self.assertEqual(sorted(record), sorted(["kind", "ts", "session_id", "agent_id", "agent_type", "cwd", "duration_s", "model"]))
        self.assertEqual((record["kind"], record["session_id"], record["agent_id"], record["agent_type"], record["cwd"], record["model"]),
                         ("stop", "s1", "a1", "code-reviewer", "/w", "gpt-x"))
        self.assertEqual(record["duration_s"], 95.5)
        self.assertIsNotNone(datetime.fromisoformat(record["ts"]).tzinfo)

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_created_directory_and_log_are_private(self):
        self.run_hook(self.payload())
        self.assertEqual(self.log.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_non_utf8_console_encoding_keeps_unicode_payload(self):
        payload = json.dumps(self.payload(cwd="/工作"), ensure_ascii=False).encode("utf-8")
        environment = dict(os.environ, DELEGATE_LOG_PATH=str(self.log), PYTHONIOENCODING="cp1252")
        result = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, env=environment)
        self.assertEqual((result.returncode, result.stderr, result.stdout.strip()), (0, b"", b"{}"))
        self.assertEqual(self.records()[0]["cwd"], "/工作")

    def test_relative_log_path_falls_back_to_default_location(self):
        home = self.root / "codex-home"
        environment = dict(os.environ, DELEGATE_LOG_PATH="rel/log.jsonl", CODEX_HOME=str(home))
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps(self.payload()), text=True, capture_output=True, env=environment, cwd=str(self.root), check=True)
        self.assertFalse((self.root / "rel").exists())
        self.assertEqual(self.records(home / "workflow" / "mike" / "metrics" / "delegate-log.jsonl")[0]["agent_id"], "a1")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW") and hasattr(os, "symlink"), "POSIX symlink flags")
    def test_symlinked_log_is_not_followed(self):
        target = self.root / "victim.txt"
        target.write_text("keep", encoding="utf-8")
        self.log.parent.mkdir(parents=True)
        self.log.symlink_to(target)
        result = self.run_hook(self.payload())
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX fifo")
    def test_non_regular_log_is_not_written(self):
        self.log.parent.mkdir(parents=True)
        os.mkfifo(str(self.log))
        reader = os.open(str(self.log), os.O_RDONLY | os.O_NONBLOCK)
        try:
            result = self.run_hook(self.payload())
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(os.read(reader, 1), b"")
        finally:
            os.close(reader)

    def test_stop_records_feed_the_repo_delegate_log_report(self):
        cli_path = Path(__file__).resolve().parents[2] / "bin" / "delegate-log"
        if not cli_path.is_file():
            self.skipTest("bin/delegate-log not present")
        self.run_hook(self.payload())
        environment = dict(os.environ, DELEGATE_LOG_PATH=str(self.log))
        marked = subprocess.run([sys.executable, str(cli_path), "mark", "a1", "--findings", "2", "--accepted", "1"], text=True, capture_output=True, env=environment)
        self.assertEqual(marked.returncode, 0, marked.stderr)
        report = subprocess.run([sys.executable, str(cli_path), "report"], text=True, capture_output=True, env=environment)
        self.assertEqual(report.returncode, 0, report.stderr)
        row = next(line.split() for line in report.stdout.splitlines() if line.startswith("code-reviewer"))
        self.assertEqual(row[:2], ["code-reviewer", "1"])
        self.assertEqual(row[-1], "50%")

    def test_null_transcript_missing_fields_and_append(self):
        self.run_hook(self.payload())
        self.run_hook({"session_id": "s9"})
        first, second = self.records()
        self.assertIsNone(first["duration_s"])
        self.assertEqual((second["session_id"], second["agent_id"], second["agent_type"], second["model"], second["duration_s"]), ("s9", None, None, None, None))

    def test_unreadable_or_garbage_transcript_gives_null_duration(self):
        garbage = self.root / "g.jsonl"
        garbage.write_text('not json\n{"timestamp": "bad"}\n\x00\n', encoding="utf-8")
        for target in (str(garbage), str(self.root / "missing.jsonl")):
            result = self.run_hook(self.payload(agent_transcript_path=target))
            self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual([record["duration_s"] for record in self.records()], [None, None])

    def test_large_transcript_reads_only_head_and_tail(self):
        path = self.root / "big.jsonl"
        start = datetime(2026, 12, 7, 4, 0, 0, tzinfo=timezone.utc)
        with path.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps({"timestamp": start.isoformat()}) + "\n")
            for _ in range(3000):
                handle.write(json.dumps({"pad": "x" * 400}) + "\n")
            handle.write(json.dumps({"timestamp": (start + timedelta(seconds=600)).isoformat()}) + "\n")
        self.assertGreater(path.stat().st_size, 1000000)
        self.run_hook(self.payload(agent_transcript_path=str(path)))
        self.assertEqual(self.records()[0]["duration_s"], 600.0)

    def test_bad_payloads_exit_zero_without_log(self):
        for text in ("", "not json", "[]", "null", "5"):
            with self.subTest(text=text):
                result = self.run_hook(text)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertFalse(self.log.exists())

    def test_unwritable_log_does_not_fail_the_hook(self):
        blocker = self.root / "blocker"
        blocker.write_text("file", encoding="utf-8")
        result = self.run_hook(self.payload(), log=blocker / "log.jsonl")
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_default_path_follows_codex_home(self):
        home = self.root / "codex-home"
        environment = {key: value for key, value in os.environ.items() if key != "DELEGATE_LOG_PATH"}
        environment["CODEX_HOME"] = str(home)
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps(self.payload()), text=True, capture_output=True, env=environment, check=True)
        expected = home / "workflow" / "mike" / "metrics" / "delegate-log.jsonl"
        self.assertEqual(self.records(expected)[0]["agent_id"], "a1")


class HookDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.groups = installer().owned_groups(Path("/home/x/.codex"))

    def handlers(self, event):
        return [(group.get("matcher"), handler) for group in self.groups[event] for handler in group["hooks"]]

    def test_post_tool_use_has_format_changed_and_comment_check(self):
        by_script = {handler["statusMessage"]: (matcher, handler) for matcher, handler in self.handlers("PostToolUse")}
        self.assertEqual(sorted(by_script), ["Mike workflow: comment_check.py", "Mike workflow: format_changed.py"])
        matcher, handler = by_script["Mike workflow: comment_check.py"]
        self.assertEqual(matcher, "^(apply_patch|Edit|Write)$")
        self.assertEqual(handler["timeout"], 10)
        self.assertIn("comment_check.py", handler["command"])
        self.assertEqual(by_script["Mike workflow: format_changed.py"][1]["timeout"], 90)

    def test_subagent_stop_runs_delegate_log(self):
        (matcher, handler), = self.handlers("SubagentStop")
        self.assertIsNone(matcher)
        self.assertIn("delegate_log.py", handler["command"])
        self.assertEqual(handler["timeout"], 10)
        self.assertEqual(handler["statusMessage"], "Mike workflow: delegate_log.py")


class UpgradeTests(unittest.TestCase):
    def test_previous_package_hook_groups_are_replaced_exactly_once(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            args = ["--codex-home", root / "home", "--skills-dir", root / "skills", "--apply"]
            self.assertEqual(cli(*args).returncode, 0)
            hooks_path = root / "home" / "hooks.json"
            manifest_path = root / "home" / "workflow" / "mike" / "manifest.json"
            for path in (hooks_path, manifest_path):
                value = json.loads(path.read_text())
                table = value["hooks"] if path == hooks_path else value["hook_groups"]
                table.pop("SubagentStop")
                table["PostToolUse"] = table["PostToolUse"][:1]
                path.write_text(json.dumps(value))
            result = cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            table = json.loads(hooks_path.read_text())["hooks"]
            scripts = [group["hooks"][0]["statusMessage"] for event in table.values() for group in event]
            self.assertEqual(sorted(scripts), sorted("Mike workflow: " + s for s in (
                "guard.py", "format_changed.py", "comment_check.py", "delegate_log.py")))


if __name__ == "__main__":
    unittest.main()
