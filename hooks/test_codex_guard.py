#!/usr/bin/env python3
"""codex_guard 與 codex_post 的測試：真守衛走一遍判定，假守衛走故障與轉換。只餵 payload，不執行指令。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
OFFER_MARK = "AskUserQuestion"


def payload(tool, tool_input, cwd="/tmp", **extra):
    return dict({"session_id": "s", "turn_id": "t", "tool_use_id": "u", "transcript_path": "/tmp/t.jsonl", "cwd": cwd,
                 "hook_event_name": "PreToolUse", "model": "m", "permission_mode": "default",
                 "tool_name": tool, "tool_input": tool_input}, **extra)


def run(data, directory=HERE, script="codex_guard.py", env=None):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", os.path.join(directory, script)], input=raw,
                          capture_output=True, timeout=40, env=dict(os.environ, **(env or {})))
    if proc.returncode == 2:
        return 2, Denied(proc.stderr.decode())
    text = proc.stdout.decode().strip()
    return proc.returncode, json.loads(text) if text else None


class Denied(str):
    pass


def reason_of(output):
    assert isinstance(output, Denied), output
    return output


def bash(command, cwd="/tmp"):
    return run(payload("Bash", {"command": command}, cwd))[1]


def patch(*lines, cwd="/tmp"):
    return run(payload("apply_patch", {"command": "\n".join(["*** Begin Patch", *lines, "*** End Patch"])}, cwd))[1]


class RealGuards(unittest.TestCase):
    def test_harmless_command_has_no_opinion(self):
        for command in ("git status", "ls -la", "go test ./..."):
            self.assertIsNone(bash(command), command)

    def test_dangerous_commands_are_denied(self):
        for command in ("rm -rf /tmp/x", "git push --force origin x", "git push origin HEAD:m5-prod", "glab mr merge 12",
                        "go run ./cmd/migrate up", "git stash pop"):
            self.assertNotIn("故障", reason_of(bash(command)), command)

    def test_only_what_needs_mike_is_handed_over(self):
        handed = "交 Mike 在終端機"
        for command in ("git add .", "git push origin HEAD:x", "bash"):
            self.assertNotIn(handed, reason_of(bash(command)), command)
        self.assertIn(handed, reason_of(patch(f"*** Update File: {HOME}/.claude/settings.json", "-a", "+b")))

    def test_ask_becomes_deny(self):
        for command in ("git reset --hard HEAD~1", "nginx -s reload", "git checkout -- a.txt", "rm -r /tmp/x"):
            self.assertIn("交 Mike", reason_of(bash(command)), command)

    def test_questionnaire_is_not_offered(self):
        output = run(payload("Bash", {"command": "git push origin HEAD:m5-prod"}, HOME + "/.claude"))[1]
        self.assertNotIn(OFFER_MARK, reason_of(output))
        self.assertNotIn(OFFER_MARK, reason_of(patch(f"*** Update File: {HOME}/.claude/settings.json", "-a", "+b")))

    def test_interactive_shell_is_denied(self):
        for command in ("bash", "zsh -il", "/bin/sh", "exec bash --login", "bash --norc", "zsh -f", "cd /tmp && bash", "env bash",
                        "TERM=dumb bash", "bash;", "bash 2>&1", "tcsh", "bash -o vi"):
            self.assertIn("互動 shell", reason_of(bash(command)), command)
        for command in ("bash -c 'echo hi'", "bash a.sh", "zsh --version", "ls a.sh", "echo bash", "git add bin/x.sh"):
            self.assertIsNone(bash(command), command)

    def test_long_single_line_is_not_a_failure(self):
        output = bash("cat > /tmp/a.js <<'E'\n" + "a=1;b(c/d)&&e||f;" * 15000 + "\nE")
        self.assertNotIn("故障", output or "")

    def test_patch_inside_shell_is_denied(self):
        command = "apply_patch <<'P'\n*** Begin Patch\n*** Add File: a\n+x\n*** End Patch\nP"
        for shell in (command, "apply_patch < a.patch", "cat a.patch | apply_patch", "cd /tmp && apply_patch a"):
            self.assertIn("apply_patch 工具", reason_of(bash(shell)), shell)
        self.assertIsNone(bash("grep -rn apply_patch hooks"))

    def test_patch_to_protected_paths(self):
        settings = f"{HOME}/.claude/settings.json"
        self.assertIn("受保護", reason_of(patch(f"*** Update File: {settings}", "-a", "+b")))
        self.assertIn("受保護", reason_of(patch(f"*** Delete File: {settings}")))
        self.assertIn("受保護", reason_of(patch("*** Update File: /tmp/a", f"*** Move to: {settings}", "-a", "+b")))
        self.assertIn("受保護", reason_of(patch("*** Add File: /tmp/ok", "+x", f"*** Update File: {settings}", "-a", "+b")))
        self.assertIn("受保護", reason_of(patch("*** Update File: settings.json", "-a", "+b", cwd=f"{HOME}/.claude")))
        self.assertIn("受保護", reason_of(patch("*** Add File: ../.claude/state/x", "+b", cwd=f"{HOME}/Documents")))

    def test_patch_to_nginx_is_denied(self):
        self.assertIn("nginx", reason_of(patch("*** Update File: /etc/nginx/nginx.conf", "-a", "+b")))

    def test_ordinary_patch_has_no_opinion(self):
        self.assertIsNone(patch("*** Add File: /tmp/a.txt", "+*** Update File: /etc/nginx/x is only text"))

    def test_undecidable_patch_is_denied(self):
        self.assertIn("標準格式", reason_of(patch("+x")))
        self.assertIn("標準格式", reason_of(patch("*** Rename File: /tmp/a")))
        self.assertIn("不是字串", reason_of(run(payload("apply_patch", {"command": None}))[1]))
        self.assertIsNone(patch("*** Update File: /tmp/a.md", " *** Update notes ***", "-a", "+b"))

    def test_large_patch(self):
        def files(count):
            return [line for i in range(count) for line in (f"*** Add File: /tmp/many/{i}", "+x")]
        self.assertIsNone(patch(*files(100)))
        self.assertIn("請拆開", reason_of(patch(*files(101))))

    def test_js_repl(self):
        for code in ("require('child_process')", "fs.writeFileSync('/Users/x/.claude/settings.json', '')"):
            self.assertIn("JS REPL", reason_of(run(payload("mcp__node_repl__js", {"code": code}))[1]))
        self.assertIsNone(run(payload("mcp__node_repl__js", {"code": "1+1"}))[1])

    def test_mcp_answering_for_mike_is_denied(self):
        answer = {"action": "respond", "answers": {"核准碼 abc：": "放行"}}
        self.assertIn("Mike", reason_of(run(payload("mcp__t3-code__t3_pending_request", answer))[1]))
        self.assertIsNone(run(payload("mcp__graft__graft_repo_map", {}))[1])

    def test_bad_payload_is_denied(self):
        for raw in (b"", b"not json", b"[]", b'{"tool_name": "Bash"}', b"\xff"):
            self.assertIn("故障", reason_of(run(raw)[1]), raw)


class StubbedDirectory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name in ("codex_guard.py", "approval.py", "codex_post.py"):
            shutil.copy(os.path.join(HERE, name), self.temp.name)
        self.stub("remote_access_guard.py", "")

    def stub(self, name, code):
        with open(os.path.join(self.temp.name, name), "w") as f:
            f.write(code)


class FakeGuards(StubbedDirectory):
    def decide(self, code):
        self.stub("bash_guard.py", code)
        return run(payload("Bash", {"command": "echo hi"}), self.temp.name)[1]

    def test_broken_guard_is_denied(self):
        for code in ("raise SystemExit(1)", "raise SystemExit(2)", "print('not json')", "print('{}')", "syntax error",
                     "print('{\"hookSpecificOutput\": {\"permissionDecision\": \"defer\", \"permissionDecisionReason\": \"\"}}')"):
            self.assertIn("故障", reason_of(self.decide(code)), code)

    def test_missing_guard_is_denied(self):
        self.assertIn("故障", reason_of(run(payload("Bash", {"command": "echo hi"}), self.temp.name)[1]))

    def test_slow_guard_is_denied_before_the_hook_times_out(self):
        self.assertIn("TimeoutExpired", reason_of(self.decide("import time; time.sleep(30)")))

    def test_total_time_is_capped(self):
        path = os.path.join(self.temp.name, "codex_guard.py")
        with open(path) as f:
            code = f.read()
        self.stub("codex_guard.py", code.replace("TOTAL_SECONDS = 18", "TOTAL_SECONDS = 1"))
        self.assertIn("超過 1 秒", reason_of(self.decide("import time; time.sleep(4)")))

    def test_shell_profile_noise_does_not_open_the_gate(self):
        self.stub("bash_guard.py", "print('{\"hookSpecificOutput\": {\"permissionDecision\": \"deny\", \"permissionDecisionReason\": \"why\"}}')")
        command = f"echo profile noise; {sys.executable} -I {os.path.join(self.temp.name, 'codex_guard.py')} || exit 2"
        proc = subprocess.run(["/bin/sh", "-c", command], input=json.dumps(payload("Bash", {"command": "echo hi"})).encode(),
                              capture_output=True, timeout=40)
        self.assertEqual((proc.returncode, proc.stderr.decode().strip()), (2, "why"))

    def test_allow_and_silence_have_no_opinion(self):
        self.assertIsNone(self.decide(""))
        self.assertIsNone(self.decide("print('{\"hookSpecificOutput\": {\"permissionDecision\": \"allow\"}}')"))

    def test_transcript_and_hosts_override_do_not_reach_the_guard(self):
        self.stub("bash_guard.py", "import json, os, sys\nd = json.load(sys.stdin)\n"
                                   "sys.exit(0 if 'transcript_path' not in d and not os.environ['REMOTE_HOSTS_FILE'] else 1)")
        output = run(payload("Bash", {"command": "echo hi"}), self.temp.name, env={"REMOTE_HOSTS_FILE": "/tmp/x"})[1]
        self.assertIsNone(output)


class AfterPatch(StubbedDirectory):
    def post(self, *lines):
        log = os.path.join(self.temp.name, "log")
        for name in ("format_on_save.py", "write_checks.py", "comment_check.py"):
            body = "print(json.dumps({'decision': 'block', 'reason': '%s'}))" % name if name != "format_on_save.py" else ""
            self.stub(name, "import json, sys\nd = json.load(sys.stdin)\n"
                            f"open({log!r}, 'a').write(json.dumps([{name!r}, d['tool_name'], d['tool_input']]) + '\\n')\n{body}")
        data = payload("apply_patch", {"command": "\n".join(["*** Begin Patch", *lines, "*** End Patch"])}, self.temp.name)
        output = run(data, self.temp.name, "codex_post.py")[1]
        if not os.path.exists(log):
            return output, []
        with open(log) as f:
            return output, [json.loads(line) for line in f]

    def test_each_file_is_converted(self):
        for name in ("new.go", "moved.go"):
            self.stub(name, "")
        output, calls = self.post("*** Add File: new.go", "+a", "+b", "*** Update File: old.go", "*** Move to: moved.go", "@@",
                                  " same", "-x", "+y", "*** Delete File: gone.go")
        moved = os.path.join(self.temp.name, "moved.go")
        self.assertEqual([c[0] for c in calls], ["format_on_save.py", "write_checks.py", "comment_check.py"] * 2)
        self.assertEqual(calls[0][1:], ["Write", {"file_path": os.path.join(self.temp.name, "new.go"), "content": "a\nb"}])
        self.assertEqual(calls[3][1:], ["Edit", {"file_path": moved, "old_string": "x", "new_string": "y"}])
        self.assertNotIn("decision", output)
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("write_checks.py", context)
        self.assertIn("comment_check.py", context)

    def test_nothing_to_do_is_silent(self):
        self.assertEqual(self.post("*** Delete File: gone.go"), (None, []))
        self.assertEqual(run(b"broken", self.temp.name, "codex_post.py"), (0, None))


if __name__ == "__main__":
    unittest.main()
