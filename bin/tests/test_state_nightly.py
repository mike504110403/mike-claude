#!/usr/bin/env python3
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$FAKE_LOG"
case "$1" in
  info) [ -z "$FAKE_ENGINE_DOWN" ] || exit 1 ;;
  run) [ -z "$FAKE_DOCKER_DOWN" ] || { echo "daemon down" >&2; exit 1; } ;;
esac
"""
FAKE_OSASCRIPT = """#!/bin/bash
[ -z "$FAKE_NOTIFY_BROKEN" ] || exit 1
echo "NOTIFY $3 | $4" >> "$FAKE_LOG"
"""


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.holder = tempfile.TemporaryDirectory()
        self.addCleanup(self.holder.cleanup)
        self.top = Path(self.holder.name).resolve()
        self.home = self.top / "claude"
        self.gitdir = self.top / "state.git"
        self.env = dict(os.environ, STATE_SYNC_HOME=str(self.home), STATE_SYNC_GIT=str(self.gitdir),
                        HOME=str(self.top), NIGHTLY_WAIT_SECONDS="0")
        (self.top / ".gitconfig").write_text("[user]\nname = t\nemail = t@example.invalid\n[init]\ndefaultBranch = main\n")
        self.put("checks/app/verify.json", "{}")
        self.put("ledgers/app.md", "ledger")
        self.put("devices/homes.json", "{}")
        self.put("devices/self", "here")
        self.put(".gitignore", "*\n")

    def put(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def tool(self, name, *args):
        return subprocess.run([sys.executable, str(BIN / name), *args], capture_output=True, text=True, env=self.env)

    def git(self, *args):
        return subprocess.run(["git", *args], capture_output=True, text=True, env=self.env, check=True).stdout


class StateSync(Sandbox):
    def saved(self):
        return set(self.git(f"--git-dir={self.gitdir}", "ls-tree", "-r", "--name-only", "HEAD").split())

    def test_saves_shared_state_and_nothing_else(self):
        self.put("checks/app/verify.json.bak-20260101", "old")
        self.put("ledgers/old.bak", "old")
        self.put("settings.json", "private")
        self.put("checks/app/.slots/slot-1.lock", "pid")
        self.put("checks/.state/seen.json", "{}")
        self.put("projects/-Users-mike/memory/MEMORY.md", "index")
        self.put("projects/-Users-mike/session.jsonl", "transcript")
        done = self.tool("state-sync", "save")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, r"^SAVED \w+ 4\n$")
        self.assertEqual(self.saved(), {"checks/app/verify.json", "ledgers/app.md", "devices/homes.json",
                                        "projects/-Users-mike/memory/MEMORY.md"})

    def test_only_the_lasting_regression_specs_are_saved(self):
        for name in ("_regression/lib.ts", "app-regression/walk.spec.ts", "app-feature/a.spec.ts"):
            self.put("e2e/specs/" + name, "x")
        self.tool("state-sync", "save")
        specs = {"e2e/specs/_regression/lib.ts", "e2e/specs/app-regression/walk.spec.ts"}
        self.assertEqual({name for name in self.saved() if name.startswith("e2e/")}, specs)
        for name in specs:
            (self.home / name).unlink()
            (self.home / name).parent.rmdir()
        self.assertEqual(self.tool("state-sync", "save").returncode, 0)
        self.assertEqual({name for name in self.saved() if name.startswith("e2e/")}, set())

    def test_edits_and_deletions_are_saved_once(self):
        self.tool("state-sync", "save")
        self.put("checks/app/verify.json", "{\"a\": 1}")
        (self.home / "ledgers" / "app.md").unlink()
        (self.home / "ledgers").rmdir()
        self.assertIn("ledgers/app.md", self.tool("state-sync", "status").stdout)
        self.assertRegex(self.tool("state-sync", "save").stdout, r"^SAVED \w+ 2\n$")
        self.assertNotIn("ledgers/app.md", self.saved())
        self.assertRegex(self.tool("state-sync", "save").stdout, r"^UNCHANGED ")

    def test_clone_restores_identical_files(self):
        self.tool("state-sync", "save")
        self.git("clone", "--quiet", str(self.gitdir), str(self.top / "copy"))
        for name in self.saved():
            self.assertEqual((self.top / "copy" / name).read_bytes(), (self.home / name).read_bytes())

    def test_private_and_inherited_git_env_is_ignored(self):
        self.env["GIT_DIR"] = str(self.top / "elsewhere.git")
        self.env["GIT_INDEX_FILE"] = str(self.top / "elsewhere.index")
        self.assertEqual(self.tool("state-sync", "save").returncode, 0)
        self.assertFalse((self.top / "elsewhere.index").exists())
        self.assertEqual(self.gitdir.stat().st_mode & 0o777, 0o700)
        self.gitdir.chmod(0o755)
        self.tool("state-sync", "save")
        self.assertEqual(self.gitdir.stat().st_mode & 0o777, 0o700)

    def test_public_repo_of_the_same_directory_is_untouched(self):
        self.git("init", "--quiet", str(self.home))
        self.put("tracked", "one")
        self.git("-C", str(self.home), "add", "--force", "tracked")
        before = (self.home / ".git" / "index").read_bytes()
        self.assertEqual(self.tool("state-sync", "save").returncode, 0)
        self.assertEqual((self.home / ".git" / "index").read_bytes(), before)

    def test_nested_repo_is_reported_instead_of_saved_empty(self):
        nested = self.home / "ledgers" / "nested"
        self.git("init", "--quiet", str(nested))
        self.git("-C", str(nested), "commit", "--quiet", "--allow-empty", "-m", "x")
        done = self.tool("state-sync", "save")
        self.assertEqual(done.returncode, 2)
        self.assertIn("ledgers/nested", done.stderr)

    def test_nothing_to_save_is_an_error(self):
        self.env["STATE_SYNC_HOME"] = str(self.top)
        self.assertEqual(self.tool("state-sync", "save").returncode, 2)


class Nightly(Sandbox):
    def setUp(self):
        super().setUp()
        fakes = self.top / "fakes"
        fakes.mkdir()
        for name, body in (("docker", FAKE_DOCKER), ("osascript", FAKE_OSASCRIPT)):
            (fakes / name).write_text(body)
            (fakes / name).chmod(0o755)
        self.log = self.top / "calls.log"
        self.log.write_text("")
        self.root = self.top / "nightly"
        self.env.update(PATH=f"{fakes}:{os.environ['PATH']}", FAKE_LOG=str(self.log), NIGHTLY_DIR=str(self.root),
                        VERIFY_RUN_CHECKS=str(self.home / "checks"))
        self.source = self.top / "source"
        self.git("init", "--quiet", "--initial-branch=dev", str(self.source))
        self.commit("green")
        self.config("grep -q green state")

    def commit(self, text):
        (self.source / "state").write_text(text)
        self.git("-C", str(self.source), "add", "state")
        self.git("-C", str(self.source), "commit", "--quiet", "-m", text)

    def config(self, cmd, **extra):
        service = {"name": "db", "image": "img", "publish": "127.0.0.1:1:1", "ready": ["true"]}
        self.put("checks/app/nightly.json", json.dumps({
            "remote": str(self.source), "branch": "dev", "services": [service],
            "commands": [{"name": "t", "cmd": f"echo ran >> {self.top}/ran; {cmd} || {{ echo '[FAIL] broken'; exit 1; }}"}], **extra}))

    def runs(self):
        path = self.top / "ran"
        return len(path.read_text().splitlines()) if path.exists() else 0

    def calls(self):
        return self.log.read_text()

    def assertClean(self):
        self.assertEqual(self.calls().splitlines()[-1 - self.calls().count("NOTIFY")], "rm --force --volumes nightly-app-db")
        self.assertFalse((self.root / "trees" / "app").exists())

    def test_pass_is_quiet_and_not_repeated(self):
        done = self.tool("nightly", "app")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("NIGHTLY app pass", done.stdout)
        self.assertClean()
        self.assertIn("NIGHTLY app unchanged", self.tool("nightly", "app").stdout)
        self.assertEqual(self.runs(), 1)
        self.assertNotIn("NOTIFY", self.calls())

    def test_new_remote_commit_runs_and_red_notifies_every_night(self):
        self.tool("nightly", "app")
        self.commit("red")
        self.assertEqual(self.tool("nightly", "app").returncode, 1)
        self.assertIn("NOTIFY app 夜跑紅了 | 測試失敗 1 項：t broken", self.calls())
        self.assertClean()
        self.assertEqual(self.tool("nightly", "app").returncode, 1)
        self.assertEqual(self.runs(), 3)

    def nested(self, *lines):
        printed = "; ".join(f"echo '{line}'" for line in lines)
        self.config("true", commands=[{"name": "full", "cmd": f"{printed}; exit 1",
                                       "fail_pattern": r"^((?:NEW_FAIL|SKIP_FAIL|UNPARSED_FAIL|NO_VERBOSE)\s+.*)$"}])
        return self.tool("nightly", "app")

    def test_notice_tells_skipped_from_failed(self):
        self.assertEqual(self.nested("SKIP_FAIL db TestA", "SKIP_FAIL db TestB", "SKIP_FAIL_TOTAL 2", "NEW_FAIL db TestC").returncode, 1)
        self.assertIn("NOTIFY app 夜跑紅了 | 沒跑到 2 項：db TestA、db TestB；測試失敗 1 項：db TestC", self.calls())

    def test_notice_names_unfinished_and_quiet_commands(self):
        self.assertEqual(self.nested("UNPARSED_FAIL db killed exit=1", "NO_VERBOSE db").returncode, 1)
        self.assertIn("夜跑紅了 | 沒跑完 1 項：db killed exit=1；沒跑到 1 項：db", self.calls())

    def test_broken_environment_is_an_error_even_when_nested(self):
        self.assertEqual(self.nested("ENV_FAIL db docker 沒開", "RESULT ENV").returncode, 2)
        self.assertIn("NOTIFY app 夜跑沒跑成 | NightlyError：環境壞 1 項：full db docker 沒開", self.calls())
        self.assertClean()

    def test_changed_config_runs_again(self):
        self.tool("nightly", "app")
        self.config("true")
        self.assertIn("NIGHTLY app pass", self.tool("nightly", "app").stdout)

    def test_error_after_pass_is_not_forgotten(self):
        self.tool("nightly", "app")
        self.commit("red")
        self.tool("nightly", "app")
        self.commit("green")
        self.assertIn("NIGHTLY app pass", self.tool("nightly", "app").stdout)

    def test_docker_down_is_an_error_not_a_red(self):
        self.env["FAKE_DOCKER_DOWN"] = "1"
        self.assertEqual(self.tool("nightly", "app").returncode, 2)
        self.assertIn("NOTIFY app 夜跑沒跑成", self.calls())
        self.assertEqual(self.runs(), 0)
        self.assertClean()

    def test_missing_docker_engine_is_an_error_before_any_container(self):
        self.env["FAKE_ENGINE_DOWN"] = "1"
        self.assertEqual(self.tool("nightly", "app").returncode, 2)
        self.assertNotIn("run --detach", self.calls())

    def test_unreachable_remote_and_broken_config_are_errors(self):
        self.config("true", remote=str(self.top / "missing"))
        self.assertEqual(self.tool("nightly", "app").returncode, 2)
        self.put("checks/app/nightly.json", "{")
        self.assertEqual(self.tool("nightly", "app").returncode, 2)
        self.assertEqual(self.calls().count("夜跑沒跑成"), 2)

    def test_leftovers_of_a_killed_run_are_replaced(self):
        leftover = self.root / "trees" / "app"
        leftover.mkdir(parents=True)
        (leftover / "junk").write_text("x")
        self.assertEqual(self.tool("nightly", "app").returncode, 0)
        lines = self.calls().splitlines()
        self.assertLess(lines.index("rm --force --volumes nightly-app-db"), next(i for i, x in enumerate(lines) if x.startswith("run ")))

    def test_leftover_registration_and_readonly_files_do_not_jam(self):
        self.config("mkdir -p locked/deep && chmod 500 locked/deep locked")
        self.assertEqual(self.tool("nightly", "app").returncode, 0)
        mirror = str(self.root / "repos" / "app.git")
        tree = self.root / "trees" / "app"
        self.git("-C", mirror, "worktree", "add", "--quiet", "--detach", str(tree), "nightly")
        self.git("-C", mirror, "worktree", "lock", str(tree))
        tree.rename(self.top / "gone")
        self.config("true")
        self.assertEqual(self.tool("nightly", "app").returncode, 0)

    def test_terminated_run_cleans_up_and_is_reported_next_time(self):
        self.config(f"cd /; touch {self.top}/started; sleep 3; touch {self.top}/survived; sleep 60")
        running = subprocess.Popen([sys.executable, str(BIN / "nightly"), "app"], env=self.env, stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while not (self.top / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        running.send_signal(signal.SIGTERM)
        self.assertEqual(running.wait(timeout=30), 143)
        self.assertClean()
        time.sleep(3)
        self.assertFalse((self.top / "survived").exists())
        self.config("true")
        self.assertEqual(self.tool("nightly", "app").returncode, 0)
        self.assertEqual(self.calls().count("NOTIFY app 夜跑沒跑成 | 上次跑到一半被中斷"), 1)
        self.tool("nightly", "app")
        self.assertEqual(self.calls().count("NOTIFY"), 1)

    def test_broken_history_line_and_stray_files_do_not_stop_the_night(self):
        self.tool("nightly", "app")
        with open(self.root / "history.jsonl", "a", encoding="utf-8") as sink:
            sink.write('{"key": "ap')
        for number in range(20):
            (self.root / "logs" / "app" / f"stray-{number}").write_text("x")
        done = self.tool("nightly", "app")
        self.assertIn("NIGHTLY app unchanged", done.stdout)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(json.loads((self.root / "history.jsonl").read_text().splitlines()[-1])["outcome"], "unchanged")

    def test_failing_notifier_or_state_sync_does_not_stop_the_others(self):
        self.put("checks/aaa/nightly.json", "{")
        self.env.update(FAKE_NOTIFY_BROKEN="1", STATE_SYNC_HOME=str(self.top))
        done = self.tool("nightly")
        self.assertEqual(done.returncode, 2)
        self.assertIn("NIGHTLY state-sync error", done.stdout)
        self.assertIn("NIGHTLY app pass", done.stdout)

    def test_red_whose_notice_was_lost_is_run_and_reported_again(self):
        self.config("false")
        self.env["FAKE_NOTIFY_BROKEN"] = "1"
        self.assertEqual(self.tool("nightly").returncode, 1)
        del self.env["FAKE_NOTIFY_BROKEN"]
        self.assertEqual(self.tool("nightly").returncode, 1)
        self.assertEqual(self.calls().count("NOTIFY app 夜跑紅了"), 1)
        self.assertNotIn("NIGHTLY app", self.tool("nightly").stdout)

    def test_containers_go_away_even_if_the_tree_cannot_be_removed(self):
        self.config("touch stuck && chflags uchg stuck")
        self.assertEqual(self.tool("nightly", "app").returncode, 2)
        stuck = self.root / "trees" / "app" / "stuck"
        subprocess.run(["chflags", "nouchg", str(stuck)], check=True)
        self.assertTrue(self.calls().splitlines()[-2].startswith("rm --force"))

    def test_broken_queue_module_is_reported_and_state_is_still_saved(self):
        self.addCleanup(setattr, sys.modules[__name__], "BIN", BIN)
        copy = self.top / "bin"
        shutil.copytree(BIN, copy)
        (copy / "verify-queue").write_text("def broken(")
        globals()["BIN"] = copy
        done = self.tool("nightly")
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stdout, r"^SAVED ")
        self.assertIn("NOTIFY app 夜跑沒跑成", self.calls())

    def test_second_attempt_of_the_day_only_retries_errors(self):
        self.put("checks/aaa/nightly.json", "{")
        self.config("false")
        self.tool("nightly")
        again = self.tool("nightly").stdout
        self.assertIn("NIGHTLY aaa error", again)
        self.assertNotIn("NIGHTLY app", again)
        self.assertEqual(self.runs(), 1)

    def test_without_arguments_saves_state_then_runs_every_config(self):
        done = self.tool("nightly")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"^SAVED \w+ 4\nNIGHTLY app pass")

    def test_one_broken_repo_does_not_stop_the_others(self):
        self.put("checks/aaa/nightly.json", "{")
        done = self.tool("nightly")
        self.assertEqual(done.returncode, 2)
        self.assertIn("NIGHTLY aaa error", done.stdout)
        self.assertIn("NIGHTLY app pass", done.stdout)


class Install(unittest.TestCase):
    def test_refuses_linked_worktree_and_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as top:
            env = dict(os.environ, HOME=top, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            repo, linked = f"{top}/repo", f"{top}/linked"
            Path(repo, "bin").mkdir(parents=True)
            Path(repo, "bin", "nightly-install").write_bytes((BIN / "nightly-install").read_bytes())
            for args in (["init", "-q", repo], ["-C", repo, "add", "bin"], ["-C", repo, "commit", "-qm", "x"],
                         ["-C", repo, "worktree", "add", "-q", "--detach", linked]):
                subprocess.run(["git", *args], check=True, env=env)
            call = [sys.executable, "bin/nightly-install", "install", "--dry-run"]
            self.assertEqual(subprocess.run(call, cwd=linked, env=env, capture_output=True).returncode, 2)
            done = subprocess.run(call, cwd=repo, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("<integer>4</integer>", done.stdout)
            self.assertIn("<string>/usr/bin/python3</string>", done.stdout)
            managed = Path(top, ".local", "share", "python-default", "bin", "python3")
            managed.parent.mkdir(parents=True)
            managed.symlink_to(sys.executable)
            self.assertIn(f"<string>{managed}</string>", subprocess.run(call, cwd=repo, env=env, capture_output=True, text=True).stdout)
            self.assertFalse(Path(top, "Library", "LaunchAgents").exists())


if __name__ == "__main__":
    unittest.main()
