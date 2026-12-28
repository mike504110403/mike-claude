#!/usr/bin/env python3
"""e2e-run 與 verify-run --check-record --into 的測試；playwright 用假執行檔。"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

BIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E2E_RUN, VERIFY_RUN = os.path.join(BIN, "e2e-run"), os.path.join(BIN, "verify-run")
LOCAL = "http://127.0.0.1:5173"
PASSED = '{"expected":2,"unexpected":0,"flaky":0,"skipped":0}'
FAKE = """#!/bin/sh
echo "$BASE_URL $*" > "$FAKE_LOG"
[ -n "$FAKE_SLEEP" ] && sleep "$FAKE_SLEEP" && echo survived >> "$FAKE_LOG"
[ -n "$FAKE_TOUCH" ] && echo changed >> "$FAKE_TOUCH"
[ -n "$FAKE_STATS" ] && printf '{"stats":%s}' "$FAKE_STATS" > "$PLAYWRIGHT_JSON_OUTPUT_NAME"
exit "${FAKE_EXIT:-0}"
"""


class E2eCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = os.path.join(self.tmp, "app")
        self.runner = os.path.join(self.tmp, "runner")
        os.makedirs(os.path.join(self.runner, "specs", "app-x"))
        fake = os.path.join(self.runner, "node_modules", ".bin", "playwright")
        os.makedirs(os.path.dirname(fake))
        with open(fake, "w") as f:
            f.write(FAKE)
        os.chmod(fake, 0o755)
        self.log = os.path.join(self.tmp, "fake.log")
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.commit("README.md", "base")
        self.git("checkout", "-q", "-b", "feature/x")
        self.write_config({"e2e_paths": ["^src/"], "commands": [{"name": "ok", "cmd": "true"}]})

    def env(self, **extra):
        return dict(os.environ, HOME=self.tmp, E2E_RUNNER_DIR=self.runner, FAKE_LOG=self.log,
                    VERIFY_RUN_EVIDENCE=os.path.join(self.tmp, "evidence"),
                    VERIFY_RUN_CHECKS=os.path.join(self.tmp, "checks"),
                    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", **extra)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True,
                              env=self.env()).stdout.strip()

    def commit(self, path, body):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "a") as f:
            f.write(body + "\n")
        self.git("add", path)
        self.git("commit", "-qm", body)

    def write_config(self, data):
        path = os.path.join(self.tmp, "checks", "app", "verify.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)

    def cli(self, tool, *args, **extra):
        p = subprocess.run([sys.executable, tool, "--repo", self.repo, *args], capture_output=True, text=True,
                           env=self.env(**extra))
        return p.returncode, p.stdout + p.stderr

    def e2e(self, stats=PASSED, url=LOCAL, spec="app-x", **extra):
        return self.cli(E2E_RUN, "--spec", spec, "--base-url", url, FAKE_STATS=stats, **extra)

    def rows(self):
        path = os.path.join(self.tmp, "evidence", "app", "e2e.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    def check(self, *extra):
        return self.cli(VERIFY_RUN, "--check-record", "--ref", "feature/x", *extra)


class RecordCase(E2eCase):
    def test_pass_records_tree(self):
        code, out = self.e2e()
        self.assertEqual(code, 0, out)
        self.assertEqual([(r["tree"], r["kind"]) for r in self.rows()], [(self.git("rev-parse", "HEAD^{tree}"), "run")])
        with open(self.log) as f:
            self.assertEqual(f.read(), LOCAL + r" test specs/app\-x/ --reporter=list,json" + "\n")

    def test_results_that_do_not_count(self):
        for stats, exit_code in (('{"expected":0}', "0"), ('{"expected":2,"skipped":1}', "0"),
                                 ('{"expected":2,"flaky":1}', "0"), ('{"expected":2,"unexpected":1}', "1"),
                                 ('{"expected":2}', "1"), ("", "0")):
            code, out = self.e2e(stats, FAKE_EXIT=exit_code)
            self.assertEqual((code, self.rows()), (1, []), (stats, out))
            self.assertIn("NOT_RECORDED", out)

    def test_dirty_or_changed_worktree_is_not_recorded(self):
        self.assertEqual(self.e2e(FAKE_TOUCH=os.path.join(self.repo, "README.md"))[0], 1)
        self.assertEqual(self.e2e()[0], 1)
        self.assertEqual(self.cli(E2E_RUN, "--waive", "x")[0], 1)
        self.assertEqual(self.rows(), [])

    def test_only_local_addresses(self):
        for url in ("https://example.com", "http://8.8.8.8", "ftp://localhost", "localhost:5173",
                    "http://127.0.0.1.example.com", "http://localhost@example.com", "http://0.0.0.0",
                    "http://example.com\\@localhost", "http://[::ffff:8.8.8.8]", "http://localhost.example.com"):
            code, out = self.e2e(url=url)
            self.assertEqual(code, 2, (url, out))
        self.assertFalse(os.path.exists(self.log))
        for url in ("http://localhost:8082", "http://192.168.1.5:3000", "http://[::1]:3000", "http://m2.localhost:8088"):
            self.assertEqual(self.e2e(url=url)[0], 0, url)

    def test_bad_usage(self):
        for args in ((), ("--spec", "app-x"), ("--waive", "x", "--spec", "app-x", "--base-url", LOCAL), ("--waive", " "),
                     ("--spec", "../x", "--base-url", LOCAL), ("--spec", "none", "--base-url", LOCAL)):
            self.assertEqual(self.cli(E2E_RUN, *args)[0], 2, args)

    def test_broken_ledger_is_reported_not_appended_to(self):
        self.assertEqual(self.cli(E2E_RUN, "--waive", "x")[0], 0)
        path = os.path.join(self.tmp, "evidence", "app", "e2e.jsonl")
        with open(path, "a") as f:
            f.write('{"tree"')
        for args in (("--waive", "x"), ("--spec", "app-x", "--base-url", LOCAL)):
            code, out = self.cli(E2E_RUN, *args)
            self.assertEqual(code, 2, out)
            self.assertNotIn("RECORDED", out)
        self.assertFalse(os.path.exists(self.log))

    def test_missing_final_newline_does_not_join_rows(self):
        self.assertEqual(self.cli(E2E_RUN, "--waive", "x")[0], 0)
        path = os.path.join(self.tmp, "evidence", "app", "e2e.jsonl")
        with open(path, "rb+") as f:
            f.seek(-1, os.SEEK_END)
            f.truncate()
        self.assertEqual(self.cli(E2E_RUN, "--waive", "y")[0], 0)
        self.assertEqual([row["detail"] for row in self.rows()], ["x", "y"])

    def test_terminating_stops_the_browser_run(self):
        p = subprocess.Popen([sys.executable, E2E_RUN, "--repo", self.repo, "--spec", "app-x", "--base-url", LOCAL],
                             env=self.env(FAKE_STATS=PASSED, FAKE_SLEEP="2"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not os.path.exists(self.log) and time.monotonic() < deadline:
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=10), 128 + signal.SIGTERM)
        time.sleep(2.5)
        with open(self.log) as f:
            self.assertNotIn("survived", f.read())
        self.assertEqual(self.rows(), [])

    def test_waiver_keeps_the_reason(self):
        self.assertEqual(self.cli(E2E_RUN, "--waive", "後端  起不來")[0], 0)
        self.assertEqual([(r["kind"], r["detail"]) for r in self.rows()], [("waived", "後端 起不來")])


class GateCase(E2eCase):
    def record(self):
        code, out = self.cli(VERIFY_RUN, "--record")
        self.assertEqual(code, 0, out)

    def test_ui_change_needs_e2e_only_with_into(self):
        self.commit("src/a.vue", "ui")
        self.assertEqual(self.check("--into", "main")[0], 1)
        self.record()
        code, out = self.check("--into", "main")
        self.assertEqual(code, 4, out)
        self.assertIn("E2E_MISSING src/a.vue", out)
        self.assertEqual(self.check()[0], 0)
        self.assertEqual(self.e2e()[0], 0)
        self.assertEqual(self.check("--into", "main")[0], 0)
        self.commit("src/a.vue", "more")
        self.record()
        self.assertEqual(self.check("--into", "main")[0], 4)

    def test_regression_wants_that_spec_on_this_tree(self):
        self.commit("docs/a.md", "doc")
        self.assertEqual(self.check("--regression", "app-regression")[0], 1)
        self.record()
        os.makedirs(os.path.join(self.runner, "specs", "app-regression"))
        self.assertEqual(self.e2e()[0], 0)
        code, out = self.check("--regression", "app-regression")
        self.assertEqual(code, 4, out)
        self.assertIn("REGRESSION_MISSING app-regression", out)
        self.assertEqual(self.e2e(spec="app-regression")[0], 0)
        self.assertEqual(self.check("--regression", "app-regression")[0], 0)
        self.commit("docs/a.md", "more")
        self.record()
        self.assertEqual(self.check("--regression", "app-regression")[0], 4)
        self.assertEqual(self.cli(E2E_RUN, "--waive", "地端起不來")[0], 0)
        self.assertEqual(self.check("--regression", "app-regression")[0], 0)

    def test_regression_usage(self):
        self.record()
        for bad in ("", "../x", "a b"):
            self.assertEqual(self.check("--regression", bad)[0], 2, bad)
        self.assertEqual(self.cli(VERIFY_RUN, "--regression", "x")[0], 2)

    def test_other_paths_and_repos_without_e2e_paths_are_exempt(self):
        self.commit("docs/a.md", "doc")
        self.record()
        self.assertEqual(self.check("--into", "main")[0], 0)
        self.write_config({"commands": [{"name": "ok", "cmd": "true"}]})
        self.commit("src/a.vue", "ui")
        self.record()
        self.assertEqual(self.check("--into", "main")[0], 0)

    def test_moving_ui_out_counts(self):
        self.commit("src/a.vue", "ui")
        self.git("branch", "-f", "main", "feature/x")
        self.git("mv", "src/a.vue", "moved.vue")
        self.git("commit", "-qm", "move")
        self.record()
        self.assertEqual(self.check("--into", "main")[0], 4)

    def test_only_changes_of_the_branch_count(self):
        self.commit("docs/a.md", "doc")
        self.git("checkout", "-q", "main")
        self.commit("src/main.vue", "main moved")
        self.git("checkout", "-q", "feature/x")
        self.record()
        self.assertEqual(self.check("--into", "main")[0], 0)

    def test_released_work_of_others_is_not_charged_to_the_branch(self):
        self.git("checkout", "-q", "-b", "other", "main")
        self.commit("src/other.vue", "other")
        self.git("checkout", "-q", "-b", "online", "main")
        self.commit("docs/o.md", "online only")
        self.git("merge", "-q", "--no-ff", "-m", "other to online", "other")
        self.git("checkout", "-q", "-b", "prod", "main")
        self.commit("docs/p.md", "prod only")
        self.git("checkout", "-q", "other")
        self.git("checkout", "-q", "prod")
        self.git("merge", "-q", "--no-ff", "-m", "other to prod", "other")
        self.git("checkout", "-q", "-B", "feature/x", "prod")
        self.commit("docs/a.md", "doc")
        self.record()
        self.assertEqual(self.check("--into", "online")[0], 0)
        self.commit("src/mine.vue", "ui")
        self.record()
        code, out = self.check("--into", "online")
        self.assertEqual(code, 4)
        self.assertIn("E2E_MISSING src/mine.vue", out)

    def test_bad_config_and_usage(self):
        self.commit("src/a.vue", "ui")
        for bad in ("^src/", ["("], [1]):
            self.write_config({"e2e_paths": bad, "commands": [{"name": "ok", "cmd": "true"}]})
            self.assertEqual(self.check("--into", "main")[0], 2, bad)
        self.assertEqual(self.cli(VERIFY_RUN, "--into", "main")[0], 2)
        self.assertEqual(self.check("--into=-x")[0], 2)


if __name__ == "__main__":
    unittest.main()
