import fcntl
import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent
QUEUE = BIN / "verify-queue"
VERIFY_RUN = BIN / "verify-run"
READONLY_LEFTOVER = "mkdir -p locked/deep; touch locked/deep/file; chmod 500 locked/deep locked"
CHECK = '''echo "start $$" >> "$TRACE"; if [ -f hold ]; then while [ ! -f "$RELEASE" ]; do sleep 0.1; done; fi
cat subject >> "$TRACE"; [ "$(cat verdict)" = green ] || { echo "[FAIL] red"; exit 1; }'''


def queue_module():
    loader = importlib.machinery.SourceFileLoader("verify_queue", str(QUEUE))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("verify_queue", loader))
    loader.exec_module(module)
    return module


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class VerifyQueue(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.top = Path(os.path.realpath(scratch.name))
        self.main = self.top / "app"
        self.trace = self.top / "trace"
        self.release = self.top / "release"
        self.state = self.top / "queue"
        self.tree = self.state / "trees" / "app"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(VERIFY_QUEUE_DIR=str(self.state), VERIFY_QUEUE_DEVICES=str(self.top / "devices"),
                        VERIFY_RUN_CHECKS=str(self.top / "checks"), VERIFY_RUN_EVIDENCE=str(self.top / "evidence"),
                        TRACE=str(self.trace), RELEASE=str(self.release))
        (self.top / "devices").mkdir()
        (self.top / "devices" / "self").write_text("laptop\n")
        self.homes({"app": "laptop"})
        (self.top / "checks" / "app").mkdir(parents=True)
        self.config(CHECK)
        self.main.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.commit(subject="first\n", verdict="green")
        self.addCleanup(self.drain)

    def drain(self):
        self.release.write_text("")
        for job in self.jobs():
            self.cli("cancel", job["id"])
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not self.runner_idle():
            time.sleep(0.1)

    def runner_idle(self):
        path = self.state / "runner.lock"
        if not path.exists():
            return True
        with open(path) as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    def homes(self, value):
        (self.top / "devices" / "homes.json").write_text(json.dumps(value))

    def config(self, cmd):
        (self.top / "checks" / "app" / "verify.json").write_text(json.dumps({"commands": [{"name": "unit", "cmd": cmd}]}))

    def git(self, *args, repo=None):
        done = subprocess.run(["git", "-C", str(repo or self.main), *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, repo=None, **files):
        repo = repo or self.main
        for name, text in files.items():
            (repo / name).write_text(text)
            self.git("add", name, repo=repo)
        self.git("commit", "-q", "-m", "x", repo=repo)
        return self.git("rev-parse", "HEAD", repo=repo)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(QUEUE), *args], capture_output=True, text=True, env=self.env, timeout=60)

    def submit(self, *args, repo=None):
        done = self.cli("submit", "--repo", str(repo or self.main), *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.splitlines()[-1].split()[1]

    def jobs(self):
        return [json.loads(path.read_text()) for path in self.state.glob("jobs/*/job.json")]

    def recorded(self, ref="HEAD"):
        return subprocess.run([sys.executable, str(VERIFY_RUN), "--check-record", "--repo", str(self.main), "--ref", ref],
                              capture_output=True, env=self.env).returncode == 0

    def starts(self):
        lines = self.trace.read_text().splitlines() if self.trace.exists() else []
        return [int(line.split()[1]) for line in lines if line.startswith("start ")]

    def until(self, ready):
        deadline = time.monotonic() + 30
        while not ready():
            self.assertLess(time.monotonic(), deadline, "等不到預期狀態")
            time.sleep(0.05)

    def until_started(self, times=1):
        self.until(lambda: len(self.starts()) >= times)

    def kill_matching(self, pattern, marker):
        found = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split()
        mine = [int(pid) for pid in found if marker in subprocess.run(
            ["ps", "eww", "-p", pid], capture_output=True, text=True).stdout]
        self.assertEqual(len(mine), 1)
        os.kill(mine[0], signal.SIGKILL)
        self.until(lambda: not alive(mine[0]))

    def kill_runner(self):
        self.kill_matching(f"{QUEUE} run", str(self.state))

    def subjects(self):
        return [line for line in self.trace.read_text().splitlines() if not line.startswith("start ")]

    def test_pass_is_accepted_by_merge_gate_and_tree_is_removed(self):
        done = self.cli("wait", self.submit())
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("RECORDED", done.stdout)
        self.assertTrue(self.recorded())
        self.assertFalse(self.tree.exists())
        self.assertNotIn(str(self.state), self.git("worktree", "list", "--porcelain"))

    def test_source_can_change_while_running(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        (self.main / "subject").write_text("edited\n")
        self.release.write_text("")
        self.assertEqual(self.cli("wait", job).returncode, 0)
        self.assertEqual(self.subjects(), ["first"])
        self.assertTrue(self.recorded())

    def test_red_leaves_no_record(self):
        self.commit(verdict="red")
        done = self.cli("wait", self.submit())
        self.assertEqual(done.returncode, 1)
        self.assertIn("NEW_FAIL", done.stdout)
        self.assertFalse(self.recorded())

    def test_exit_zero_without_record_is_not_a_pass(self):
        self.config("echo changed > subject")
        done = self.cli("wait", self.submit())
        self.assertIn("NOT_RECORDED", done.stdout)
        self.assertEqual(done.returncode, 1)

    def test_untracked_output_does_not_block_the_next_run(self):
        self.config("echo log > leftover")
        self.assertEqual(self.cli("wait", self.submit()).returncode, 0)
        self.commit(subject="second\n")
        self.assertEqual(self.cli("wait", self.submit()).returncode, 0)

    def test_new_commit_stops_running_one_on_same_branch(self):
        old_commit = self.commit(hold="")
        old = self.submit()
        self.until_started()
        self.git("rm", "-q", "hold")
        self.commit(subject="second\n")
        new = self.submit()
        self.assertEqual(self.cli("wait", old).returncode, 3)
        self.assertEqual(self.cli("wait", new).returncode, 0)
        self.assertEqual(self.subjects(), ["second"])
        self.assertFalse(self.recorded(old_commit))

    def test_other_branch_waits_its_turn_and_hotfix_goes_first(self):
        self.commit(hold="")
        running = self.submit()
        self.until_started()
        for name in ("normal", "urgent"):
            self.git("worktree", "add", "-q", "-b", name, str(self.top / name))
            self.commit(repo=self.top / name, subject=name + "\n")
        normal = self.submit(repo=self.top / "normal")
        urgent = self.submit("--hotfix", repo=self.top / "urgent")
        time.sleep(1.5)
        self.assertEqual(len(self.starts()), 1)
        self.release.write_text("")
        for job in (running, normal, urgent):
            self.assertEqual(self.cli("wait", job).returncode, 0)
        self.assertEqual(self.subjects(), ["first", "urgent", "normal"])

    def test_same_commit_is_not_queued_twice(self):
        self.commit(hold="")
        self.assertEqual(self.submit(), self.submit())

    def test_cancel_stops_running_job(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        self.cli("cancel", job)
        self.assertEqual(self.cli("wait", job).returncode, 3)
        self.assertFalse(self.tree.exists())

    def test_readonly_leftover_does_not_jam_the_queue(self):
        self.config(READONLY_LEFTOVER)
        for subject in ("second\n", "third\n"):
            self.commit(subject=subject)
            self.assertEqual(self.cli("wait", self.submit()).returncode, 0)
            self.assertFalse(self.tree.exists())

    def test_unreadable_tree_fails_once_then_recovers(self):
        self.config("chmod 000 .")
        self.assertEqual(self.cli("wait", self.submit()).returncode, 2)
        self.config(CHECK)
        self.assertEqual(self.cli("wait", self.submit()).returncode, 0)

    def test_shared_job_stops_only_when_every_branch_moved_on(self):
        self.commit(hold="")
        self.git("worktree", "add", "-q", "-b", "other", str(self.top / "other"))
        shared = self.submit()
        self.assertEqual(self.submit(repo=self.top / "other"), shared)
        self.until_started()
        self.commit(subject="second\n")
        self.submit()
        self.assertNotIn("stop_as", next(job for job in self.jobs() if job["id"] == shared))
        self.commit(repo=self.top / "other", subject="third\n")
        self.submit(repo=self.top / "other")
        self.assertEqual(self.cli("wait", shared).returncode, 3)

    def test_reworded_commit_keeps_the_running_job(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        self.git("commit", "-q", "--amend", "-m", "reworded")
        self.assertEqual(self.submit(), job)
        self.release.write_text("")
        self.assertEqual(self.cli("wait", job).returncode, 0)
        self.assertTrue(self.recorded())
        self.assertEqual(len(self.starts()), 1)

    def test_base_reaches_verify_run(self):
        base = self.git("rev-parse", "HEAD")
        self.commit(**{"a_test.go": 'os.Getenv("PROBE_DSN")\n'})
        self.assertIn("MISSING_ENV PROBE_DSN", self.cli("wait", self.submit("--base", base)).stdout)

    def test_base_is_not_lost_when_content_is_already_queued(self):
        base = self.git("rev-parse", "HEAD")
        self.commit(hold="", **{"a_test.go": 'os.Getenv("PROBE_DSN")\n'})
        plain = self.submit()
        based = self.submit("--base", base)
        self.release.write_text("")
        self.assertEqual(self.cli("wait", plain).returncode, 0)
        done = self.cli("wait", based)
        self.assertIn("MISSING_ENV PROBE_DSN", done.stdout)
        self.assertIn("REUSED", done.stdout)

    def test_unusable_lsof_is_an_error(self):
        module = queue_module()
        module.LSOF = "/usr/bin/false"
        with self.assertRaises(module.QueueError):
            module.reap(self.top)

    def test_linked_tree_is_left_alone(self):
        outside = self.top / "outside"
        outside.mkdir()
        (outside / "mine").write_text("keep")
        (outside / "private").mkdir(mode=0o500)
        self.tree.parent.mkdir(parents=True)
        self.tree.symlink_to(outside)
        self.assertEqual(self.cli("wait", self.submit()).returncode, 2)
        self.assertEqual((outside / "mine").read_text(), "keep")
        self.assertEqual((outside / "private").stat().st_mode & 0o777, 0o500)

    def test_broken_config_is_an_error_not_a_red(self):
        (self.top / "checks" / "app" / "verify.json").write_text("{")
        self.assertEqual(self.cli("wait", self.submit()).returncode, 2)

    def test_unreadable_job_is_skipped_and_reported_as_error(self):
        broken = self.state / "jobs" / "broken"
        broken.mkdir(parents=True)
        (broken / "job.json").write_text("")
        self.assertEqual(self.cli("wait", self.submit()).returncode, 0)
        self.assertEqual(self.cli("status").returncode, 0)
        self.assertEqual(self.cli("wait", "broken").returncode, 2)
        (broken / "job.json").unlink()

    def test_only_recent_finished_jobs_are_kept(self):
        for number in range(60):
            directory = self.state / "jobs" / f"old-{number:02}"
            directory.mkdir(parents=True)
            (directory / "job.json").write_text(json.dumps({"id": directory.name, "key": "app", "status": "pass", "created": number}))
        job = self.submit()
        self.cli("wait", job)
        self.until(self.runner_idle)
        kept = {each["id"] for each in self.jobs()}
        self.assertEqual(len(kept), 50)
        self.assertIn(job, kept)
        self.assertNotIn("old-00", kept)

    def test_finished_pass_outlives_a_late_stop_request(self):
        settle = queue_module().settle
        self.assertEqual([settle("pass", "superseded"), settle("fail", "superseded"), settle("fail", None)],
                         ["pass", "superseded", "fail"])

    def test_only_home_device_accepts(self):
        for homes in ({}, {"app": "mini"}):
            self.homes(homes)
            self.assertEqual(self.cli("submit", "--repo", str(self.main)).returncode, 2)
            self.assertEqual(self.jobs(), [])

    def test_new_runner_replaces_the_orphaned_run(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        self.kill_runner()
        self.cli("status")
        self.until_started(times=2)
        self.assertFalse(alive(self.starts()[0]))
        self.release.write_text("")
        self.assertEqual(self.cli("wait", job).returncode, 0)
        self.assertEqual(self.subjects(), ["first"])

    def test_second_runner_death_is_an_error(self):
        self.commit(hold="")
        job = self.submit()
        for times in (1, 2):
            self.until_started(times=times)
            self.kill_runner()
            self.cli("status")
        self.assertEqual(self.cli("wait", job).returncode, 2)
        self.assertFalse(any(alive(pid) for pid in self.starts()))

    def test_cancel_works_after_runner_death(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        self.kill_runner()
        self.cli("cancel", job)
        self.until(lambda: self.jobs()[0]["status"] == "cancelled")
        self.assertFalse(alive(self.starts()[0]))
        self.assertFalse(self.tree.exists())
        self.assertNotIn(str(self.state), self.git("worktree", "list", "--porcelain"))

    def test_killed_verify_run_leaves_nothing_running(self):
        self.commit(hold="")
        job = self.submit()
        self.until_started()
        self.kill_matching(f"{VERIFY_RUN} --repo {self.tree}", str(self.state))
        self.assertEqual(self.cli("wait", job).returncode, 2)
        self.assertFalse(alive(self.starts()[0]))
        self.assertFalse(self.tree.exists())


if __name__ == "__main__":
    unittest.main()
