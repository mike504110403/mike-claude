#!/usr/bin/env python3
"""bin/release-flow 的 seam 測試：只經 CLI（stdout、exit code、bare remote 的 ref、假 glab 的狀態檔）。"""
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "release-flow")
BASE_EPOCH = 1700000000

FAKE_GLAB = '''#!%(python)s
import json
import os
import subprocess
import sys

STATE = os.environ["FAKE_GLAB_STATE"]
argv = sys.argv[1:]
with open(os.environ["FAKE_GLAB_CALLS"], "a") as handle:
    handle.write(json.dumps(argv) + "\\n")
url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip()
with open(STATE) as handle:
    state = json.load(handle)
mrs = state.get(os.path.realpath(url), [])


def find(iid):
    return next(mr for mr in mrs if str(mr["iid"]) == iid)


if argv[:2] == ["mr", "list"]:
    target = [arg.split("=", 1)[1] for arg in argv if arg.startswith("--target-branch=")][0]
    print(json.dumps([mr for mr in mrs if mr["state"] == "opened" and mr["target_branch"] == target]))
elif argv[:2] == ["mr", "view"]:
    print(json.dumps(find(argv[2])))
elif argv[:2] == ["mr", "update"] and argv[3:] == ["--draft"]:
    mr = find(argv[2])
    if mr.get("fail_update"):
        sys.exit("403 Forbidden")
    mr["draft"] = not mr.get("ignore_update")
    with open(STATE, "w") as handle:
        json.dump(state, handle)
else:
    sys.exit("假 glab 不支援: " + " ".join(argv))
'''

GIT_ENV = dict(
    os.environ,
    GIT_CONFIG_NOSYSTEM="1",
    GIT_AUTHOR_NAME="Tester",
    GIT_AUTHOR_EMAIL="tester@example.com",
    GIT_COMMITTER_NAME="Tester",
    GIT_COMMITTER_EMAIL="tester@example.com",
    GIT_TERMINAL_PROMPT="0",
)


def git(cwd, *args, **env):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=dict(GIT_ENV, **env))
    if done.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


class RepoFixture:
    def __init__(self, root, name, prod):
        self.name = name
        self.prod = prod
        self.bare = os.path.join(root, "remotes", name + ".git")
        self.work = os.path.join(root, "work", name)
        self.checkout = os.path.join(root, "checkouts", name)
        self.ticks = 0
        git(root, "init", "-q", "--bare", "-b", prod, self.bare)
        git(root, "clone", "-q", self.bare, self.work)
        self.commit("seed", "README.md")
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/" + prod)
        git(root, "clone", "-q", self.bare, self.checkout)

    def commit(self, message, path):
        with open(os.path.join(self.work, path), "w") as handle:
            handle.write(message)
        git(self.work, "add", "-A")
        self.ticks += 1
        stamp = "@%d +0000" % (BASE_EPOCH + self.ticks)
        git(self.work, "commit", "-q", "-m", message, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)

    def add_branch(self, branch, *messages):
        git(self.work, "checkout", "-q", "-B", branch, "origin/" + self.prod)
        for number, message in enumerate(messages):
            self.commit(message, "%s-%d.txt" % (branch.replace("/", "-"), number))
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/" + branch)

    def merge_to_prod(self, branch):
        git(self.work, "checkout", "-q", "-B", "landing", "origin/" + self.prod)
        git(self.work, "merge", "-q", "--no-ff", "-m", "Merge %s" % branch, "origin/" + branch)
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/" + self.prod)

    def tag(self, name):
        git(self.work, "tag", "-a", name, "-m", name, "origin/" + self.prod)
        git(self.work, "push", "-q", "origin", "refs/tags/" + name)

    def refs(self):
        return git(self.bare, "for-each-ref")

    def checkout_state(self):
        return git(self.checkout, "for-each-ref"), git(self.checkout, "status", "--porcelain", "--branch")


class Fixture:
    def __init__(self, case, group="lottery", prod="m5-prod", names=("lottery-platform", "frontend")):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        root = os.path.realpath(tmp.name)
        self.group = group
        self.prod = prod
        self.repos = [RepoFixture(root, name, prod) for name in names]
        self.state_path = os.path.join(root, "glab-state.json")
        self.calls_path = os.path.join(root, "glab-calls.log")
        self.config_path = os.path.join(root, "release-flow.json")
        fake_bin = os.path.join(root, "fakebin")
        os.mkdir(fake_bin)
        glab = os.path.join(fake_bin, "glab")
        with open(glab, "w") as handle:
            handle.write(FAKE_GLAB % {"python": sys.executable})
        os.chmod(glab, 0o755)
        open(self.calls_path, "w").close()
        self.write_state({})
        with open(self.config_path, "w") as handle:
            json.dump({group: {"prod": prod, "repos": [repo.checkout for repo in self.repos]}}, handle)
        self.env = dict(
            GIT_ENV,
            PATH=fake_bin + os.pathsep + os.environ["PATH"],
            HOME=root,
            RELEASE_FLOW_CONFIG=self.config_path,
            FAKE_GLAB_STATE=self.state_path,
            FAKE_GLAB_CALLS=self.calls_path,
        )

    def read_state(self):
        with open(self.state_path) as handle:
            return json.load(handle)

    def write_state(self, state):
        with open(self.state_path, "w") as handle:
            json.dump(state, handle)

    def add_mr(self, repo, source, title, draft=False, **fields):
        state = self.read_state()
        mrs = state.setdefault(os.path.realpath(repo.bare), [])
        mrs.append(dict(iid=len(mrs) + 1, title=title, source_branch=source, target_branch=self.prod,
                        draft=draft, state="opened", **fields))
        self.write_state(state)

    def drafts(self, repo):
        return [mr["draft"] for mr in self.read_state()[os.path.realpath(repo.bare)]]

    def glab_calls(self):
        with open(self.calls_path) as handle:
            return [json.loads(line) for line in handle]

    def snapshot(self):
        return [repo.refs() for repo in self.repos], self.read_state()

    def argv(self, *args):
        return [sys.executable, TOOL, self.group, *args]

    def run(self, *args):
        return subprocess.run(self.argv(*args), capture_output=True, text=True, encoding="utf-8", env=self.env, stdin=subprocess.DEVNULL)

    def run_pty(self, args, script):
        master, slave = pty.openpty()
        proc = subprocess.Popen(self.argv(*args), stdin=slave, stdout=slave, stderr=slave, env=self.env, close_fds=True,
                                preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
        os.close(slave)
        transcript = ""
        steps = list(script)
        deadline = time.time() + 60
        while time.time() < deadline:
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                transcript += chunk.decode("utf-8", "replace")
            if steps and steps[0][0] in transcript:
                reply = steps.pop(0)[1]
                if reply is signal.SIGINT:
                    proc.send_signal(reply)
                else:
                    os.write(master, (reply + "\n").encode())
            if not ready and proc.poll() is not None:
                break
        proc.wait(timeout=30)
        os.close(master)
        if steps:
            raise AssertionError("提示沒有出現: %s\n%s" % (steps, transcript))
        return proc.returncode, transcript


class Retired(unittest.TestCase):
    def assert_refused(self, fixture):
        repo = fixture.repos[0]
        repo.add_branch("feature/a", "feat: a")
        repo.add_branch("release/2026-12-13", "feat: r")
        fixture.add_mr(repo, "feature/a", "A", draft=True)
        fixture.add_mr(repo, "feature/a", "A ready")
        fixture.add_mr(repo, "release/2026-12-13", "R")
        before = fixture.snapshot()
        local = [each.checkout_state() for each in fixture.repos]
        sha = git(repo.bare, "rev-parse", fixture.prod)
        item = "%s:%s@%s:tag:%s-2026-12-13.1" % (repo.name, fixture.prod, sha, fixture.prod)
        for command, *rest in (["ready"], ["release"], ["merge"], ["tag"], ["tag", "--summary=x"], ["batch"], ["batch", item]):
            for flags in ([], ["--yes"], ["--dry-run"], ["--pick=all", "--yes"], ["--pick=all", "--yes", "--dry-run"]):
                with self.subTest(command=command, rest=rest, flags=flags):
                    done = fixture.run(command, *rest, *flags)
                    self.assertEqual(2, done.returncode, done.stdout + done.stderr)
                    self.assertIn("%s 已停用" % command, done.stderr)
                    self.assertIn("負責人", done.stderr)
                    self.assertEqual("", done.stdout)
        self.assertEqual(before, fixture.snapshot())
        self.assertEqual(local, [each.checkout_state() for each in fixture.repos])
        self.assertEqual([], fixture.glab_calls())

    def test_lottery_release_commands_are_refused(self):
        self.assert_refused(Fixture(self, names=("lottery-platform",)))

    def test_gold_release_commands_are_refused(self):
        self.assert_refused(Fixture(self, "gold", "prod", ("gold-price",)))

    def test_refused_in_a_terminal_without_asking(self):
        fixture = Fixture(self, names=("lottery-platform",))
        code, transcript = fixture.run_pty(["release"], [])
        self.assertEqual(2, code, transcript)
        self.assertIn("release 已停用", transcript)

    def test_help_offers_only_status_and_draft(self):
        done = subprocess.run([sys.executable, TOOL, "--help"], capture_output=True, text=True)
        self.assertEqual(0, done.returncode)
        self.assertIn("{status,draft}", done.stdout)
        self.assertIn("已停用", done.stdout)


class Draft(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)
        self.platform, self.frontend = self.fx.repos
        self.platform.add_branch("feature/a", "feat: a1")
        self.platform.add_branch("other", "fix: x")
        self.frontend.add_branch("hotfix/c", "fix: c1")
        self.fx.add_mr(self.platform, "feature/a", "A")
        self.fx.add_mr(self.platform, "other", "不是功能分支")
        self.fx.add_mr(self.frontend, "hotfix/c", "C")

    def test_pick_all_marks_only_feature_and_hotfix_mrs(self):
        done = self.fx.run("draft", "--pick=all", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual([True, False], self.fx.drafts(self.platform))
        self.assertEqual([True], self.fx.drafts(self.frontend))
        self.assertIn("glab mr update 1 --draft", done.stdout)

    def test_pick_by_identity_only_touches_that_mr(self):
        done = self.fx.run("draft", "--pick=frontend:1", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual([False, False], self.fx.drafts(self.platform))
        self.assertEqual([True], self.fx.drafts(self.frontend))

    def test_already_draft_is_skipped(self):
        self.fx.run("draft", "--pick=all", "--yes")
        done = self.fx.run("draft", "--pick=all", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"frontend\s+SKIP 選到的 MR 已是 Draft")

    def test_bad_usage_exits_2_and_changes_nothing(self):
        before = self.fx.snapshot()
        for args in (["--pick=all"], ["--yes"], ["--pick=1", "--yes"], ["--pick=nope:9", "--yes"], ["--pick=all", "--yes", "--dry"],
                     ["--pick=all", "--yes", "extra"], ["--pick=all", "--yes", "--", "-h"], ["--pick", "-h"]):
            done = self.fx.run("draft", *args)
            self.assertEqual(2, done.returncode, (args, done.stdout, done.stderr))
        self.assertEqual(before, self.fx.snapshot())

    def test_dry_run_prints_commands_and_changes_nothing(self):
        before = self.fx.snapshot()
        done = self.fx.run("draft", "--pick=all", "--yes", "--dry-run")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("glab mr update 1 --draft", done.stdout)
        self.assertEqual(before, self.fx.snapshot())

    def test_interactive_pick_and_confirm(self):
        code, transcript = self.fx.run_pty(["draft"], [("輸入編號", "1 2"), ("y 確認", "y")])
        self.assertEqual(0, code, transcript)
        self.assertEqual([True, False], self.fx.drafts(self.platform))
        self.assertEqual([True], self.fx.drafts(self.frontend))

    def test_anything_but_y_or_an_empty_pick_changes_nothing(self):
        before = self.fx.snapshot()
        code, transcript = self.fx.run_pty(["draft"], [("輸入編號", "all"), ("y 確認", "yes")])
        self.assertEqual(1, code, transcript)
        code, transcript = self.fx.run_pty(["draft"], [("輸入編號", "")])
        self.assertEqual(0, code, transcript)
        self.assertEqual(before, self.fx.snapshot())

    def test_failed_or_ignored_update_fails_only_that_repo(self):
        for field, text in (("fail_update", "403 Forbidden"), ("ignore_update", "draft 是 False")):
            fixture = Fixture(self)
            for repo in fixture.repos:
                repo.add_branch("feature/a", "feat: a")
            fixture.add_mr(fixture.repos[0], "feature/a", "A", **{field: True})
            fixture.add_mr(fixture.repos[1], "feature/a", "A")
            done = fixture.run("draft", "--pick=all", "--yes")
            self.assertEqual(1, done.returncode, done.stdout + done.stderr)
            self.assertIn(text, done.stdout)
            self.assertRegex(done.stdout, r"lottery-platform\s+FAIL")
            self.assertRegex(done.stdout, r"frontend\s+OK")

    def test_repo_that_cannot_be_fetched_or_listed_does_not_stop_the_others(self):
        git(self.platform.checkout, "remote", "set-url", "origin", self.platform.bare + "-gone")
        for args, stream in ((("status",), "stderr"), (("draft", "--pick=all", "--yes"), "stdout")):
            done = self.fx.run(*args)
            self.assertEqual(1, done.returncode, done.stdout + done.stderr)
            self.assertRegex(getattr(done, stream), r"lottery-platform\s+(FAIL|失敗)")
        self.assertEqual([False, False], self.fx.drafts(self.platform))
        self.assertEqual([True], self.fx.drafts(self.frontend))

    def test_first_failure_stops_the_rest_of_that_repo(self):
        fixture = Fixture(self, names=("frontend",))
        fixture.repos[0].add_branch("feature/a", "feat: a")
        fixture.add_mr(fixture.repos[0], "feature/a", "A", fail_update=True)
        fixture.add_mr(fixture.repos[0], "feature/a", "B")
        self.assertEqual(1, fixture.run("draft", "--pick=all", "--yes").returncode)
        self.assertEqual([False, False], fixture.drafts(fixture.repos[0]))

    def test_ctrl_c_exits_130_and_says_so(self):
        code, transcript = self.fx.run_pty(["draft"], [("輸入編號", signal.SIGINT)])
        self.assertEqual(130, code, transcript)
        self.assertIn("已中斷", transcript)

    def test_mistyped_command_only_suggests_what_still_works(self):
        done = self.fx.run("statsu")
        self.assertEqual(2, done.returncode)
        self.assertIn("可用：status、draft", done.stderr)
        self.assertNotIn("release、", done.stderr)

    def test_titles_cannot_forge_lines_or_send_control_characters(self):
        self.fx.add_mr(self.platform, "feature/a", "x\n[ 9] 偽造\u2028\u202eevil\r\x1b[2J")
        done = self.fx.run("draft", "--pick=all", "--yes", "--dry-run")
        self.assertIn("x\\x0a[ 9] 偽造\\u2028\\u202eevil\\x0d\\x1b[2J", done.stdout)
        self.assertEqual(3, len([line for line in done.stdout.split("\n") if line.startswith("[")]))
        status = self.fx.run("status")
        self.assertNotIn("\x1b", status.stdout)


class Status(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)
        self.platform, self.frontend = self.fx.repos

    def test_lists_mrs_and_untagged_points_without_writing(self):
        self.platform.add_branch("feature/a", "feat: a1", "fix: a2")
        self.platform.add_branch("feature/b", "feat: b1")
        self.platform.add_branch("release/2026-12-13", "feat: r1")
        self.fx.add_mr(self.platform, "feature/a", "A")
        self.fx.add_mr(self.platform, "feature/b", "B", draft=True)
        self.fx.add_mr(self.platform, "release/2026-12-13", "R")
        before = self.fx.snapshot()
        done = self.fx.run("status")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("Ready（1）\n  !1 feature/a  A\n    - feat: a1\n    - fix: a2", done.stdout)
        self.assertIn("Draft（1）\n  !2 feature/b  B\n    - feat: b1", done.stdout)
        self.assertIn("開著的 release MR（1）\n  !3 release/2026-12-13  R", done.stdout)
        self.assertIn("P 上尚未打 tag 的合併點（1）", done.stdout)
        self.assertEqual("", done.stderr)
        self.assertEqual(before, self.fx.snapshot())

    def test_only_merges_after_the_last_tag_are_untagged(self):
        self.platform.tag("prod-2026-12-12.1")
        self.platform.add_branch("feature/a", "feat: a1")
        self.platform.merge_to_prod("feature/a")
        done = self.fx.run("status")
        self.assertIn("P 上尚未打 tag 的合併點（1）\n  %s Merge feature/a" % git(self.platform.bare, "rev-parse", self.fx.prod)[:8], done.stdout)
        self.platform.tag("prod-2026-12-13.1")
        self.assertIn("P 上尚未打 tag 的合併點（0）", self.fx.run("status").stdout)

    def test_fetch_keeps_local_tags_and_tracking_refs(self):
        self.platform.add_branch("feature/b", "feat: b1")
        git(self.platform.checkout, "fetch", "-q", "origin")
        git(self.platform.checkout, "tag", "local-only")
        git(self.platform.bare, "update-ref", "-d", "refs/heads/feature/b")
        self.assertEqual(0, self.fx.run("status").returncode)
        self.assertEqual("local-only", git(self.platform.checkout, "tag", "-l", "local-only"))
        self.assertIn("origin/feature/b", git(self.platform.checkout, "branch", "-r"))

    def test_local_only_prod_tag_fails_that_repo(self):
        git(self.platform.checkout, "tag", "prod-2026-12-13.1")
        done = self.fx.run("status")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertIn("lottery-platform 失敗：本機有、遠端沒有的 prod-* tag：prod-2026-12-13.1", done.stderr)
        self.assertNotIn("frontend 失敗", done.stderr)

    def test_unknown_group_exits_2(self):
        done = subprocess.run([sys.executable, TOOL, "nope", "status"], capture_output=True, text=True, env=self.fx.env, stdin=subprocess.DEVNULL)
        self.assertEqual(2, done.returncode)

    def test_shipped_config_loads(self):
        with open(os.path.join(os.path.dirname(HERE), "release-flow.json"), encoding="utf-8") as handle:
            config = json.load(handle)
        self.assertEqual({"lottery": "m5-prod", "gold": "prod"}, {name: group["prod"] for name, group in config.items()})
        for group in config.values():
            self.assertEqual({"prod", "repos"}, set(group))
            self.assertTrue(group["repos"])


if __name__ == "__main__":
    unittest.main()
