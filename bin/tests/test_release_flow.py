#!/usr/bin/env python3
"""bin/release-flow 的 seam 測試：只經 CLI（stdout、exit code、bare remote 的 ref／tag／commit、假 glab 的狀態檔）。"""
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
TODAY = "2026-12-13"
BASE_EPOCH = 1700000000

FAKE_GLAB = '''#!%(python)s
import json
import os
import shutil
import subprocess
import sys
import tempfile

STATE = os.environ["FAKE_GLAB_STATE"]
CALLS = os.environ["FAKE_GLAB_CALLS"]
VALUE_FLAGS = ("--target-branch", "--source-branch", "--title", "--message", "--per-page", "--push")


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def fail(text):
    print(text, file=sys.stderr)
    sys.exit(1)


def option(args, name):
    prefix = name + "="
    for arg in args:
        if arg.startswith(prefix):
            return arg[len(prefix):]
    return None


argv = sys.argv[1:]
with open(CALLS, "a") as handle:
    handle.write(json.dumps({"cwd": os.getcwd(), "argv": argv}) + "\\n")
for arg in argv:
    if arg in VALUE_FLAGS:
        fail("帶值旗標必須寫成 --旗標=值: " + arg)

remote = os.path.realpath(git("remote", "get-url", "origin").stdout.strip())
with open(STATE) as handle:
    state = json.load(handle)
repo = state.setdefault(remote, {"next_iid": 1, "mrs": []})


def save():
    with open(STATE, "w") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)


def find(iid):
    for mr in repo["mrs"]:
        if iid in (str(mr["iid"]), mr["source_branch"]):
            return mr
    fail("找不到 MR !" + str(iid))


if argv[:2] == ["mr", "list"]:
    target = option(argv, "--target-branch")
    wanted = "merged" if "--merged" in argv else "opened"
    listed = [m for m in repo["mrs"] if m["state"] == wanted and (target is None or m["target_branch"] == target)]
    print(json.dumps(listed))
elif argv[:2] == ["mr", "view"]:
    print(json.dumps(find(argv[2])))
elif argv[:2] == ["mr", "update"]:
    mr = find(argv[2])
    if "--ready" in argv:
        mr["draft"] = False
    if "--draft" in argv:
        mr["draft"] = True
    save()
elif argv[:2] == ["mr", "create"]:
    iid = repo["next_iid"]
    repo["next_iid"] += 1
    repo["mrs"].append({
        "iid": iid,
        "title": option(argv, "--title"),
        "source_branch": option(argv, "--source-branch"),
        "target_branch": option(argv, "--target-branch"),
        "draft": False,
        "state": "opened",
        "web_url": "https://gitlab.example/mr/%%d" %% iid,
        "has_conflicts": False,
        "force_remove_source_branch": False,
        "detailed_merge_status": "mergeable",
    })
    save()
    print("!%%d" %% iid)
elif argv[:2] == ["mr", "merge"]:
    mr = find(argv[2])
    if mr["state"] != "opened":
        fail("MR 不是 opened")
    if "--auto-merge=false" not in argv:
        fail("glab mr merge 沒帶 --auto-merge=false")
    if option(argv, "--sha") not in (None, git("ls-remote", remote, "refs/heads/" + mr["source_branch"]).stdout.split("\t")[0]):
        fail("409 SHA does not match HEAD of source branch")
    if mr.get("fail_merge"):
        fail("422 Branch cannot be merged")
    if mr.get("pipeline") == "running":
        fail("Pipeline 尚未完成，不能立刻合併")
    target, source = mr["target_branch"], mr["source_branch"]
    message = option(argv, "--message") or "Merge branch '%%s' into '%%s'" %% (source, target)
    work = tempfile.mkdtemp()
    try:
        if git("clone", "-q", "--branch", target, remote, work).returncode:
            fail("clone 失敗")
        merged = git("merge", "--no-ff", "-m", message, "origin/" + source, cwd=work)
        if merged.returncode:
            fail("合併失敗: " + merged.stdout)
        if git("push", "-q", "origin", target, cwd=work).returncode:
            fail("push 失敗")
        mr["merge_commit_sha"] = git("rev-parse", "HEAD", cwd=work).stdout.strip()
        if mr.get("force_remove_source_branch"):
            git("push", "-q", "origin", "--delete", source, cwd=work)
    finally:
        shutil.rmtree(work)
    mr["state"] = "merged"
    save()
else:
    fail("假 glab 不支援: " + " ".join(argv))
'''


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=GIT_ENV)
    if done.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


GIT_ENV = dict(
    os.environ,
    GIT_CONFIG_NOSYSTEM="1",
    GIT_AUTHOR_NAME="Tester",
    GIT_AUTHOR_EMAIL="tester@example.com",
    GIT_COMMITTER_NAME="Tester",
    GIT_COMMITTER_EMAIL="tester@example.com",
    GIT_TERMINAL_PROMPT="0",
)


class RepoFixture:
    def __init__(self, root, name, prod):
        self.name = name
        self.prod = prod
        self.bare = os.path.join(root, "remotes", name + ".git")
        self.work = os.path.join(root, "work", name)
        self.checkout = os.path.join(root, "checkouts", name)
        self.ticks = 0
        subprocess.run(["git", "init", "-q", "--bare", "-b", prod, self.bare], check=True, env=GIT_ENV)
        subprocess.run(["git", "clone", "-q", self.bare, self.work], check=True, capture_output=True, env=GIT_ENV)
        self.commit(self.work, "seed", {"README.md": "seed\n"})
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/" + prod)
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/online")
        subprocess.run(["git", "clone", "-q", self.bare, self.checkout], check=True, capture_output=True, env=GIT_ENV)
        git(self.checkout, "switch", "-q", "online")
        with open(os.path.join(self.checkout, "scratch.txt"), "w") as handle:
            handle.write("untracked\n")

    def commit(self, cwd, message, files):
        for path, content in files.items():
            os.makedirs(os.path.dirname(os.path.join(cwd, path)), exist_ok=True)
            with open(os.path.join(cwd, path), "w") as handle:
                handle.write(content)
        git(cwd, "add", "-A")
        self.ticks += 1
        stamp = "@%d +0000" % (BASE_EPOCH + self.ticks)
        subprocess.run(
            ["git", "commit", "-q", "-m", message],
            cwd=cwd, check=True, capture_output=True, env=dict(GIT_ENV, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp),
        )

    def add_branch(self, branch, commits):
        git(self.work, "fetch", "-q", "origin")
        git(self.work, "checkout", "-q", "-B", branch, "origin/" + self.prod)
        for message, files in commits:
            self.commit(self.work, message, files)
        git(self.work, "push", "-q", "origin", "HEAD:refs/heads/" + branch)

    def tag(self, name):
        git(self.work, "fetch", "-q", "origin")
        git(self.work, "tag", "-a", name, "-m", name, "origin/" + self.prod)
        git(self.work, "push", "-q", "origin", "refs/tags/" + name)

    def refs(self):
        return git(self.bare, "for-each-ref")

    def log(self, ref, *args):
        return git(self.bare, "log", "--format=%s", *args, ref).splitlines()

    def tag_message(self, tag):
        return git(self.bare, "for-each-ref", "--format=%(contents)", "refs/tags/" + tag)

    def checkout_state(self):
        return (git(self.checkout, "branch", "--show-current"), git(self.checkout, "status", "--porcelain"))

    def worktrees(self):
        return [line for line in git(self.checkout, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]


class Fixture:
    def __init__(self, case, group, prod, mode, tag_style, repo_names):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.case = case
        self.root = os.path.realpath(tmp.name)
        self.group = group
        self.prod = prod
        self.repos = [RepoFixture(self.root, name, prod) for name in repo_names]
        self.by_name = {repo.name: repo for repo in self.repos}
        self.state_path = os.path.join(self.root, "glab-state.json")
        self.calls_path = os.path.join(self.root, "glab-calls.log")
        self.config_path = os.path.join(self.root, "release-flow.json")
        fake_bin = os.path.join(self.root, "fakebin")
        os.mkdir(fake_bin)
        os.mkdir(os.path.join(self.root, "home"))
        glab = os.path.join(fake_bin, "glab")
        with open(glab, "w") as handle:
            handle.write(FAKE_GLAB % {"python": sys.executable})
        os.chmod(glab, 0o755)
        open(self.calls_path, "w").close()
        with open(self.state_path, "w") as handle:
            json.dump({}, handle)
        with open(self.config_path, "w") as handle:
            json.dump({group: {
                "prod": prod, "mode": mode, "tag_style": tag_style,
                "repos": [repo.checkout for repo in self.repos],
            }}, handle)
        self.env = dict(
            GIT_ENV,
            PATH=fake_bin + os.pathsep + os.environ["PATH"],
            HOME=os.path.join(self.root, "home"),
            RELEASE_FLOW_CONFIG=self.config_path,
            RELEASE_FLOW_TODAY=TODAY,
            FAKE_GLAB_STATE=self.state_path,
            FAKE_GLAB_CALLS=self.calls_path,
        )

    def __getitem__(self, name):
        return self.by_name[name]

    def read_state(self):
        with open(self.state_path) as handle:
            return json.load(handle)

    def write_state(self, state):
        with open(self.state_path, "w") as handle:
            json.dump(state, handle, indent=1, sort_keys=True)

    def update_mr(self, repo, iid, **fields):
        state = self.read_state()
        for mr in state[os.path.realpath(repo.bare)]["mrs"]:
            if mr["iid"] == iid:
                mr.update(fields)
        self.write_state(state)

    def add_mr(self, repo, source, title, draft=False, target=None):
        state = self.read_state()
        entry = state.setdefault(os.path.realpath(repo.bare), {"next_iid": 1, "mrs": []})
        iid = entry["next_iid"]
        entry["next_iid"] += 1
        entry["mrs"].append({
            "iid": iid, "title": title, "source_branch": source, "target_branch": target or self.prod,
            "draft": draft, "state": "opened", "web_url": "https://gitlab.example/mr/%d" % iid,
            "has_conflicts": False, "force_remove_source_branch": False, "detailed_merge_status": "mergeable",
        })
        self.write_state(state)
        return iid

    def mrs(self, repo):
        return self.read_state().get(os.path.realpath(repo.bare), {"mrs": []})["mrs"]

    def mr(self, repo, iid):
        return [m for m in self.mrs(repo) if m["iid"] == iid][0]

    def glab_calls(self):
        with open(self.calls_path) as handle:
            return [json.loads(line) for line in handle]

    def snapshot(self):
        with open(self.state_path) as handle:
            return ([repo.refs() for repo in self.repos], handle.read())

    def tool_args(self, args):
        return [sys.executable, TOOL, self.group, *args]

    def run(self, *args):
        before = [repo.checkout_state() for repo in self.repos]
        done = subprocess.run(
            self.tool_args(args), capture_output=True, text=True, encoding="utf-8", env=self.env, stdin=subprocess.DEVNULL,
        )
        self.assert_checkouts_untouched(before)
        return done

    def assert_checkouts_untouched(self, before):
        self.case.assertEqual(before, [repo.checkout_state() for repo in self.repos])
        for repo in self.repos:
            self.case.assertEqual(1, len(repo.worktrees()), "殘留臨時 worktree: %s" % repo.worktrees())

    def run_pty(self, args, script):
        before = [repo.checkout_state() for repo in self.repos]
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            self.tool_args(args), stdin=slave, stdout=slave, stderr=slave, env=self.env, close_fds=True,
        )
        os.close(slave)
        transcript = ""
        deadline = time.time() + 60
        steps = list(script)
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
                os.write(master, (steps.pop(0)[1] + "\n").encode())
                transcript += "\n<<sent>>\n"
            if not ready and proc.poll() is not None:
                break
        proc.wait(timeout=30)
        os.close(master)
        self.case.assertEqual([], steps, "提示沒有出現: %s\n%s" % (steps, transcript))
        self.assert_checkouts_untouched(before)
        return proc.returncode, transcript


def lottery(case, repo_names=("lottery-platform", "frontend")):
    return Fixture(case, "lottery", "m5-prod", "release-branch", "m5", repo_names)


def gold(case, repo_names=("gold-price", "gold_backend")):
    return Fixture(case, "gold", "prod", "per-mr", "plain", repo_names)


class HelpAndGuardTest(unittest.TestCase):
    def test_argparse_rejects_help_smuggled_as_value_or_after_double_dash(self):
        fx = lottery(self)
        for args in (["status", "--", "-h"], ["status", "--summary", "-h"], ["tag", "--pick", "-h"]):
            done = subprocess.run(
                [sys.executable, TOOL, "lottery", *args], capture_output=True, text=True, env=fx.env, stdin=subprocess.DEVNULL,
            )
            self.assertEqual(2, done.returncode, (args, done.stdout, done.stderr))

    def test_help_prints_usage(self):
        done = subprocess.run([sys.executable, TOOL, "lottery", "status", "--help"], capture_output=True, text=True)
        self.assertEqual(0, done.returncode)
        self.assertIn("release-flow", done.stdout)
        self.assertIn("--dry-run", done.stdout)

    def test_non_tty_without_yes_exits_2_and_changes_nothing(self):
        fx = lottery(self)
        repo = fx["lottery-platform"]
        repo.add_branch("feature/a", [("feat: a1", {"a.txt": "a\n"})])
        fx.add_mr(repo, "feature/a", "A", draft=True)
        before = fx.snapshot()
        done = fx.run("ready", "--pick=all")
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertEqual(before, fx.snapshot())

    def test_unknown_group_exits_2(self):
        fx = lottery(self)
        done = subprocess.run(
            [sys.executable, TOOL, "nope", "status"], capture_output=True, text=True, env=fx.env, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(2, done.returncode)


class ReadyDraftTest(unittest.TestCase):
    def setUp(self):
        self.fx = lottery(self)
        self.platform = self.fx["lottery-platform"]
        self.frontend = self.fx["frontend"]
        self.platform.add_branch("feature/a", [("feat: a1", {"a.txt": "a\n"})])
        self.frontend.add_branch("feature/c", [("feat: c1", {"c.txt": "c\n"})])
        self.platform.add_branch("online-fix", [("fix: x", {"x.txt": "x\n"})])
        self.a = self.fx.add_mr(self.platform, "feature/a", "A", draft=True)
        self.c = self.fx.add_mr(self.frontend, "feature/c", "C", draft=True)
        self.fx.add_mr(self.platform, "online-fix", "不是 feature 分支", draft=True)

    def test_ready_pick_all_marks_feature_mrs_ready_and_verifies(self):
        done = self.fx.run("ready", "--pick=all", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertFalse(self.fx.mr(self.platform, self.a)["draft"])
        self.assertFalse(self.fx.mr(self.frontend, self.c)["draft"])
        self.assertTrue(self.fx.mr(self.platform, 2)["draft"])
        self.assertIn("glab mr update %d --ready" % self.a, done.stdout)
        self.assertIn("lottery-platform", done.stdout)
        self.assertIn("frontend", done.stdout)

    def test_pick_by_number_only_touches_chosen_mr(self):
        done = self.fx.run("ready", "--pick=frontend:1", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertTrue(self.fx.mr(self.platform, self.a)["draft"])
        self.assertFalse(self.fx.mr(self.frontend, self.c)["draft"])

    def test_draft_flips_ready_mr_back(self):
        self.fx.run("ready", "--pick=all", "--yes")
        done = self.fx.run("draft", "--pick=lottery-platform:1", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertTrue(self.fx.mr(self.platform, self.a)["draft"])
        self.assertFalse(self.fx.mr(self.frontend, self.c)["draft"])

    def test_invalid_pick_exits_2_and_changes_nothing(self):
        before = self.fx.snapshot()
        done = self.fx.run("ready", "--pick=nope:9", "--yes")
        self.assertEqual(2, done.returncode)
        self.assertEqual(before, self.fx.snapshot())

    def test_interactive_pick_and_confirm_through_pty(self):
        code, transcript = self.fx.run_pty(["ready"], [("輸入編號", "1 2"), ("y 確認", "y")])
        self.assertEqual(0, code, transcript)
        self.assertFalse(self.fx.mr(self.platform, self.a)["draft"])
        self.assertFalse(self.fx.mr(self.frontend, self.c)["draft"])

    def test_confirm_with_anything_but_y_changes_nothing(self):
        before = self.fx.snapshot()
        code, transcript = self.fx.run_pty(["ready"], [("輸入編號", "all"), ("y 確認", "yes")])
        self.assertNotEqual(0, code, transcript)
        self.assertEqual(before, self.fx.snapshot())

    def test_dry_run_prints_commands_and_changes_nothing(self):
        before = self.fx.snapshot()
        done = self.fx.run("ready", "--pick=all", "--yes", "--dry-run")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("glab mr update", done.stdout)
        self.assertEqual(before, self.fx.snapshot())
        self.assertEqual([], [c for c in self.fx.glab_calls() if c["argv"][1] == "update"])


class LotteryFlowTest(unittest.TestCase):
    def setUp(self):
        self.fx = lottery(self)
        self.platform = self.fx["lottery-platform"]
        self.frontend = self.fx["frontend"]
        self.platform.add_branch("feature/a", [("feat: a1", {"a.txt": "a\n"}), ("fix: a2", {"a2.txt": "a2\n"})])
        self.platform.add_branch("feature/b", [("feat: b1", {"b.txt": "b\n"})])
        self.frontend.add_branch("feature/c", [("feat: c1", {"c.txt": "c\n"})])
        self.fx.add_mr(self.platform, "feature/a", "A", draft=True)
        self.fx.add_mr(self.platform, "feature/b", "B", draft=True)
        self.fx.add_mr(self.frontend, "feature/c", "C", draft=True)
        self.release = "release/" + TODAY

    def ok(self, *args):
        done = self.fx.run(*args)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done

    def release_mr(self, repo, branch=None):
        return [m for m in self.fx.mrs(repo) if m["source_branch"] == (branch or self.release)][0]

    def test_ready_release_merge_tag_end_to_end(self):
        self.ok("ready", "--pick=all", "--yes")

        self.ok("release", "--pick=all", "--yes")
        for repo in (self.platform, self.frontend):
            self.assertIn("refs/heads/" + self.release, repo.refs())
            self.assertEqual("release: %s 發版" % TODAY, self.release_mr(repo)["title"])
            self.assertEqual("m5-prod", self.release_mr(repo)["target_branch"])
        self.assertEqual(
            ["Merge branch 'feature/b' into " + self.release, "Merge branch 'feature/a' into " + self.release, "seed"],
            self.platform.log(self.release, "--first-parent"),
        )
        self.assertEqual(
            ["Merge branch 'feature/c' into " + self.release, "seed"], self.frontend.log(self.release, "--first-parent"),
        )
        self.assertEqual([], [c for c in self.fx.glab_calls() if c["argv"][1] == "merge"])

        self.ok("merge", "--pick=all", "--yes")
        for repo in (self.platform, self.frontend):
            self.assertEqual("Merge branch '%s' into 'm5-prod'" % self.release, repo.log("m5-prod", "--first-parent")[0])
            self.assertIn("refs/heads/" + self.release, repo.refs())
            self.assertEqual("merged", self.release_mr(repo)["state"])
        merge_calls = [c["argv"] for c in self.fx.glab_calls() if c["argv"][1] == "merge"]
        self.assertEqual(2, len(merge_calls))
        for argv in merge_calls:
            self.assertNotIn("--squash", argv)
            self.assertNotIn("--remove-source-branch", argv)
            self.assertIn("--auto-merge=false", argv)
            self.assertFalse([arg for arg in argv if arg.startswith("--message")])

        done = self.ok("tag", "--yes")
        tag = "prod-%s.1" % TODAY
        self.assertEqual(
            "M5 正式上線：feat: a1、fix: a2、feat: b1\n\n- feat: a1\n- fix: a2\n- feat: b1",
            self.platform.tag_message(tag),
        )
        self.assertEqual("M5 正式上線：feat: c1\n\n- feat: c1", self.frontend.tag_message(tag))
        for repo in (self.platform, self.frontend):
            self.assertEqual("tag", git(repo.bare, "for-each-ref", "--format=%(objecttype)", "refs/tags/" + tag))
            self.assertEqual(git(repo.bare, "rev-parse", "m5-prod"), git(repo.bare, "rev-parse", tag + "^{commit}"))
        self.assertIn(tag, done.stdout)

    def test_tag_summary_override(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        self.ok("tag", "--yes", "--summary=M6 六合玩法")
        self.assertEqual("M5 正式上線：M6 六合玩法\n\n- feat: c1", self.frontend.tag_message("prod-%s.1" % TODAY))

    def test_tag_interactive_summary_prompt_replaces_default(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        code, transcript = self.fx.run_pty(["tag"], [("輸入新的摘要", "M6 六合玩法"), ("y 確認", "y")])
        self.assertEqual(0, code, transcript)
        self.assertEqual("M5 正式上線：M6 六合玩法\n\n- feat: c1", self.frontend.tag_message("prod-%s.1" % TODAY))

    def test_push_rejected_fails_that_repo_and_cleans_up(self):
        hook = os.path.join(self.platform.bare, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write("#!/bin/sh\nexit 1\n")
        os.chmod(hook, 0o755)
        self.ok("ready", "--pick=all", "--yes")
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertNotIn("refs/heads/" + self.release, self.platform.refs())
        self.assertEqual([], [m for m in self.fx.mrs(self.platform) if m["source_branch"] == self.release])
        self.assertIn("refs/heads/" + self.release, self.frontend.refs())

    def test_release_only_includes_ready_mrs(self):
        self.ok("ready", "--pick=lottery-platform:1,frontend:1", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.assertEqual(
            ["Merge branch 'feature/a' into " + self.release, "seed"], self.platform.log(self.release, "--first-parent"),
        )

    def test_existing_release_branch_makes_second_batch(self):
        self.platform.add_branch(self.release, [("chore: earlier batch", {"e.txt": "e\n"})])
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        second = "release/%s.2" % TODAY
        self.assertIn("refs/heads/" + second, self.platform.refs())
        self.assertIn("refs/heads/" + second, self.frontend.refs())
        self.assertEqual("release: %s 第二批發版" % TODAY, self.release_mr(self.platform, second)["title"])
        self.assertEqual("release: %s 第二批發版" % TODAY, self.release_mr(self.frontend, second)["title"])
        self.assertEqual(
            ["Merge branch 'feature/b' into " + second, "Merge branch 'feature/a' into " + second, "seed"],
            self.platform.log(second, "--first-parent"),
        )

    def test_rerun_release_does_not_merge_push_or_open_mr_again(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        refs = [repo.refs() for repo in self.fx.repos]
        state = self.fx.read_state()
        done = self.ok("release", "--pick=all", "--yes")
        self.assertEqual(refs, [repo.refs() for repo in self.fx.repos])
        self.assertEqual(state, self.fx.read_state())
        self.assertIn("release/" + TODAY, done.stdout)
        self.assertNotIn("%s.2" % TODAY, done.stdout)

    def test_rerun_tag_does_not_tag_again(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        self.ok("tag", "--yes")
        refs = [repo.refs() for repo in self.fx.repos]
        self.ok("tag", "--yes")
        self.assertEqual(refs, [repo.refs() for repo in self.fx.repos])

    def test_second_tag_of_the_day_gets_next_number(self):
        for number in (1, 2):
            branch = "feature/r%d" % number
            self.platform.add_branch(branch, [("feat: r%d" % number, {"r%d.txt" % number: "r\n"})])
            self.fx.add_mr(self.platform, branch, "R%d" % number)
            self.ok("release", "--pick=all", "--yes")
            self.ok("merge", "--pick=all", "--yes")
            self.ok("tag", "--yes")
        tags = git(self.platform.bare, "for-each-ref", "--format=%(refname:short)", "refs/tags").splitlines()
        self.assertEqual(["prod-%s.1" % TODAY, "prod-%s.2" % TODAY], tags)
        self.assertTrue(self.platform.tag_message("prod-%s.2" % TODAY).startswith("M5 正式上線：feat: r2"))
        self.assertTrue(self.platform.tag_message("prod-%s.1" % TODAY).startswith("M5 正式上線：feat: r1"))

    def test_merge_conflict_fails_only_that_repo(self):
        self.platform.add_branch("feature/x", [("feat: x", {"shared.txt": "x\n"})])
        self.platform.add_branch("feature/y", [("feat: y", {"shared.txt": "y\n"})])
        self.fx.add_mr(self.platform, "feature/x", "X")
        self.fx.add_mr(self.platform, "feature/y", "Y")
        self.ok("ready", "--pick=all", "--yes")
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertNotIn("refs/heads/" + self.release, self.platform.refs())
        self.assertIn("refs/heads/" + self.release, self.frontend.refs())
        self.assertEqual([], [m for m in self.fx.mrs(self.platform) if m["source_branch"] == self.release])
        self.assertEqual("release: %s 發版" % TODAY, self.release_mr(self.frontend)["title"])
        summary = done.stdout[done.stdout.index("== 結果 =="):]
        self.assertRegex(summary, r"lottery-platform\s+FAIL")
        self.assertRegex(summary, r"frontend\s+OK")

    def test_dry_run_changes_nothing(self):
        self.ok("ready", "--pick=all", "--yes")
        before = self.fx.snapshot()
        done = self.ok("release", "--pick=all", "--dry-run", "--yes")
        self.assertIn("worktree add", done.stdout)
        self.assertIn("mr create", done.stdout)
        self.assertEqual(before, self.fx.snapshot())
        self.ok("release", "--pick=all", "--yes")
        before = self.fx.snapshot()
        for command, expected in ((["release", "--pick=all"], "dry-run"), (["merge", "--pick=all"], "mr merge"), (["tag"], "tag -a")):
            done = self.ok(*command, "--dry-run", "--yes")
            self.assertIn(expected, done.stdout)
            self.assertEqual(before, self.fx.snapshot())

    def test_release_interactive_default_selects_all(self):
        self.ok("ready", "--pick=all", "--yes")
        code, transcript = self.fx.run_pty(["release"], [("輸入編號", ""), ("y 確認", "y")])
        self.assertEqual(0, code, transcript)
        self.assertIn("refs/heads/" + self.release, self.platform.refs())
        self.assertIn("refs/heads/" + self.release, self.frontend.refs())

    def test_status_lists_ready_draft_release_and_untagged_points(self):
        self.ok("ready", "--pick=lottery-platform:1", "--yes")
        done = self.ok("status")
        self.assertIn("Ready（1）\n  !1 feature/a  A\n    - feat: a1\n    - fix: a2", done.stdout)
        self.assertIn("Draft（1）\n  !2 feature/b  B\n    - feat: b1", done.stdout)
        self.assertIn("開著的 release MR（0）", done.stdout)
        self.assertIn("P 上尚未打 tag 的合併點（1）", done.stdout)
        self.assertEqual("", done.stderr)

    def test_fetch_keeps_local_only_tags(self):
        git(self.platform.checkout, "tag", "local-only")
        self.ok("status")
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        self.ok("tag", "--yes")
        self.assertEqual("local-only", git(self.platform.checkout, "tag", "-l", "local-only"))

    def test_dry_run_with_every_mutating_command_changes_nothing(self):
        for command in (["ready", "--pick=all"], ["release", "--pick=all"]):
            before = self.fx.snapshot()
            self.assertEqual(0, self.fx.run(*command, "--dry-run", "--yes").returncode)
            self.assertEqual(before, self.fx.snapshot())
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=lottery-platform:3", "--yes")
        calls = len(self.fx.glab_calls())
        for command in (["ready", "--pick=all"], ["draft", "--pick=all"], ["release", "--pick=all"], ["merge", "--pick=all"], ["tag"]):
            before = self.fx.snapshot()
            done = self.fx.run(*command, "--dry-run", "--yes")
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertEqual(before, self.fx.snapshot(), command)
        written = [c["argv"][:2] for c in self.fx.glab_calls()[calls:] if c["argv"][1] in ("update", "create", "merge")]
        self.assertEqual([], written)

    def test_release_branch_deleted_on_remote_is_pushed_again_despite_stale_tracking_ref(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        for repo in (self.platform, self.frontend):
            git(repo.bare, "update-ref", "-d", "refs/heads/" + self.release)
        state = self.fx.read_state()
        for entry in state.values():
            for mr in entry["mrs"]:
                if mr["source_branch"] == self.release:
                    mr["state"] = "closed"
        self.fx.write_state(state)
        self.assertIn("origin/" + self.release, git(self.platform.checkout, "branch", "-r"))
        self.ok("release", "--pick=all", "--yes")
        for repo in (self.platform, self.frontend):
            self.assertIn("refs/heads/" + self.release, repo.refs())
            self.assertEqual("opened", [m for m in self.fx.mrs(repo) if m["source_branch"] == self.release][-1]["state"])
        self.assertNotIn("refs/heads/%s.2" % self.release, self.platform.refs())

    def test_fetch_does_not_prune_remote_tracking_refs(self):
        git(self.platform.checkout, "fetch", "-q", "origin")
        git(self.platform.bare, "update-ref", "-d", "refs/heads/feature/b")
        self.ok("status")
        self.assertIn("origin/feature/b", git(self.platform.checkout, "branch", "-r"))

    def test_merge_with_pipeline_running_fails_that_repo_with_retry_hint(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        state = self.fx.read_state()
        for mr in state[os.path.realpath(self.platform.bare)]["mrs"]:
            if mr["source_branch"] == self.release:
                mr["pipeline"] = "running"
        self.fx.write_state(state)
        done = self.fx.run("merge", "--pick=all", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertEqual("opened", self.release_mr(self.platform)["state"])
        self.assertEqual("merged", self.release_mr(self.frontend)["state"])
        summary = done.stdout[done.stdout.index("== 結果 =="):]
        self.assertRegex(summary, r"lottery-platform\s+FAIL")
        self.assertIn("pipeline 未完成，稍後重跑", summary)
        self.assertRegex(summary, r"frontend\s+OK")

    def test_pick_rejects_screen_numbers_and_unknown_identities(self):
        before = self.fx.snapshot()
        done = self.fx.run("ready", "--pick=1", "--yes")
        self.assertEqual(2, done.returncode)
        self.assertIn("lottery-platform:", done.stderr)
        self.assertEqual(2, self.fx.run("ready", "--pick=lottery-platform:99", "--yes").returncode)
        self.assertEqual(before, self.fx.snapshot())

    def test_non_interactive_release_and_merge_need_explicit_pick(self):
        self.ok("ready", "--pick=all", "--yes")
        before = self.fx.snapshot()
        self.assertEqual(2, self.fx.run("release", "--yes").returncode)
        self.assertEqual(2, self.fx.run("merge", "--yes").returncode)
        self.assertEqual(before, self.fx.snapshot())

    def test_abbreviated_options_are_rejected(self):
        self.ok("ready", "--pick=all", "--yes")
        before = self.fx.snapshot()
        for flag in ("--dry", "--su=x", "--pi=all"):
            done = self.fx.run("release", flag, "--pick=all", "--yes")
            self.assertEqual(2, done.returncode, (flag, done.stdout, done.stderr))
        self.assertEqual(before, self.fx.snapshot())

    def test_control_characters_are_escaped_before_printing(self):
        self.platform.add_branch("feature/esc", [("feat: \x1b[31mred", {"esc.txt": "e\n"})])
        self.fx.add_mr(self.platform, "feature/esc", "title \x1b[2Jboom", draft=True)
        done = self.ok("ready", "--pick=all", "--yes", "--dry-run")
        self.assertNotIn("\x1b", done.stdout)
        self.assertIn("title \\x1b[2Jboom", done.stdout)
        self.ok("ready", "--pick=lottery-platform:3", "--yes")
        status = self.ok("status")
        self.assertNotIn("\x1b", status.stdout)
        self.assertIn("feat: \\x1b[31mred", status.stdout)

    def test_newlines_and_unicode_format_characters_in_titles_cannot_forge_lines(self):
        self.fx.add_mr(self.platform, "feature/a", "x\n[ 9] 偽造一行 ‮evil\r", draft=True)
        done = self.ok("ready", "--pick=all", "--yes", "--dry-run")
        self.assertFalse([line for line in done.stdout.splitlines() if line.startswith("[ 9]")])
        self.assertEqual(4, len([line for line in done.stdout.split("\n") if line.startswith("[")]))
        self.assertIn("x\\x0a[ 9] 偽造一行\\u2028\\u202eevil\\x0d", done.stdout)
        self.assertNotIn("\r", done.stdout)
        self.assertNotIn("‮", done.stdout)

    def test_batch_is_not_reused_when_one_repo_already_merged_and_deleted_it(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.fx.update_mr(self.frontend, 2, force_remove_source_branch=True)
        self.ok("merge", "--pick=frontend:2", "--yes")
        self.assertNotIn("refs/heads/" + self.release, self.frontend.refs())
        self.assertIn("refs/heads/" + self.release, self.platform.refs())
        self.frontend.add_branch("feature/d", [("feat: d1", {"d.txt": "d\n"})])
        iid = self.fx.add_mr(self.frontend, "feature/d", "D")
        self.ok("release", "--pick=lottery-platform:1,frontend:%d" % iid, "--yes")
        second = "release/%s.2" % TODAY
        self.assertIn("refs/heads/" + second, self.frontend.refs())
        self.assertNotIn("refs/heads/" + self.release, git(self.frontend.bare, "for-each-ref", "--format=%(refname)").splitlines())
        self.assertEqual("release: %s 第二批發版" % TODAY, self.release_mr(self.frontend, second)["title"])

    def test_merge_announces_and_follows_force_remove_source_branch(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.fx.update_mr(self.platform, 3, force_remove_source_branch=True)
        dry = self.ok("merge", "--pick=all", "--yes", "--dry-run")
        self.assertIn("!3 合併後 GitLab 會刪除來源分支 %s" % self.release, dry.stdout)
        self.assertEqual(1, dry.stdout.count("合併後 GitLab 會刪除來源分支"))
        self.assertIn("refs/heads/" + self.release, self.platform.refs())
        self.ok("merge", "--pick=all", "--yes")
        self.assertNotIn("refs/heads/" + self.release, self.platform.refs())
        self.assertIn("refs/heads/" + self.release, self.frontend.refs())

    def test_second_batch_after_morning_batch_merged_and_branch_deleted(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.fx.update_mr(self.platform, 3, force_remove_source_branch=True)
        self.fx.update_mr(self.frontend, 2, force_remove_source_branch=True)
        self.ok("merge", "--pick=all", "--yes")
        self.assertNotIn("refs/heads/" + self.release, self.platform.refs())
        self.platform.add_branch("feature/d", [("feat: d1", {"d.txt": "d\n"})])
        iid = self.fx.add_mr(self.platform, "feature/d", "D")
        self.ok("release", "--pick=lottery-platform:%d" % iid, "--yes")
        second = "release/%s.2" % TODAY
        self.assertIn("refs/heads/" + second, self.platform.refs())
        self.assertNotIn("refs/heads/" + self.release, git(self.platform.bare, "for-each-ref", "--format=%(refname)").splitlines())
        self.assertEqual("release: %s 第二批發版" % TODAY, self.release_mr(self.platform, second)["title"])

    def test_second_batch_is_also_found_from_merged_mr_when_merge_point_is_missing(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.fx.update_mr(self.platform, 3, state="merged")
        git(self.platform.bare, "update-ref", "-d", "refs/heads/" + self.release)
        self.platform.add_branch("feature/d", [("feat: d1", {"d.txt": "d\n"})])
        iid = self.fx.add_mr(self.platform, "feature/d", "D")
        self.ok("release", "--pick=lottery-platform:%d" % iid, "--yes")
        self.assertIn("refs/heads/release/%s.2" % TODAY, self.platform.refs())

    def test_local_only_prod_tag_fails_that_repo_and_names_the_tag(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        leftover = "prod-%s.1" % TODAY
        git(self.platform.checkout, "tag", leftover)
        done = self.fx.run("tag", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        summary = done.stdout[done.stdout.index("== 結果 =="):]
        self.assertRegex(summary, r"lottery-platform\s+FAIL.*本機有、遠端沒有的 prod-\* tag：" + leftover)
        self.assertRegex(summary, r"frontend\s+OK")
        self.assertEqual("", git(self.platform.bare, "for-each-ref", "refs/tags"))
        self.assertEqual(leftover, git(self.frontend.bare, "for-each-ref", "--format=%(refname:short)", "refs/tags"))

    def test_sigint_during_push_removes_temporary_worktree(self):
        self.ok("ready", "--pick=all", "--yes")
        hook = os.path.join(self.platform.bare, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write("#!/bin/sh\nsleep 8\nexit 0\n")
        os.chmod(hook, 0o755)
        before = [repo.checkout_state() for repo in self.fx.repos]
        proc = subprocess.Popen(
            self.fx.tool_args(["release", "--pick=all", "--yes"]), env=self.fx.env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
        )
        deadline = time.time() + 30
        while len(self.platform.worktrees()) < 2 and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(2, len(self.platform.worktrees()), "worktree 沒有建立")
        time.sleep(1.5)
        os.killpg(proc.pid, signal.SIGINT)
        proc.communicate(timeout=60)
        self.assertEqual(130, proc.returncode)
        self.fx.assert_checkouts_untouched(before)
        self.assertNotIn("refs/heads/" + self.release, self.platform.refs())

    def test_tag_push_rejected_rolls_back_local_tag_and_rerun_pushes(self):
        self.ok("ready", "--pick=all", "--yes")
        self.ok("release", "--pick=all", "--yes")
        self.ok("merge", "--pick=all", "--yes")
        hook = os.path.join(self.platform.bare, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write('#!/bin/sh\nwhile read old new ref; do case "$ref" in refs/tags/*) exit 1;; esac; done\nexit 0\n')
        os.chmod(hook, 0o755)
        done = self.fx.run("tag", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertIn("同 repo 已完成：無", done.stdout)
        self.assertEqual("", git(self.platform.checkout, "tag", "-l", "prod-*"))
        os.remove(hook)
        self.ok("tag", "--yes")
        self.assertEqual("prod-%s.1" % TODAY, git(self.platform.bare, "for-each-ref", "--format=%(refname:short)", "refs/tags"))

    def test_merge_refused_in_per_mr_mode(self):
        done = gold(self).run("merge", "--pick=all", "--yes")
        self.assertEqual(2, done.returncode)


class GoldFlowTest(unittest.TestCase):
    def setUp(self):
        self.fx = gold(self)
        self.price = self.fx["gold-price"]

    def add_features(self, *names, draft=()):
        for name in names:
            self.price.add_branch("feature/" + name, [("feat: " + name, {name + ".txt": name + "\n"})])
            self.fx.add_mr(self.price, "feature/" + name, name, draft=name in draft)

    def merge_points(self):
        return git(self.price.bare, "rev-list", "--first-parent", "--merges", "--reverse", "prod").splitlines()

    def test_release_merges_ready_mrs_with_ray_message(self):
        self.price.add_branch("feature/one", [("fix: one-a", {"1a.txt": "1\n"}), ("chore: one-b", {"1b.txt": "1\n"})])
        self.fx.add_mr(self.price, "feature/one", "one")
        self.add_features("two", "three", draft=("three",))
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual([
            "Merge branch 'feature/two' into prod（%s 上線批次）：feat: two" % TODAY,
            "Merge branch 'feature/one' into prod（%s 上線批次）：fix: one-a 等 2 項" % TODAY,
            "seed",
        ], self.price.log("prod", "--first-parent"))
        self.assertEqual(
            "- fix: one-a\n- chore: one-b", git(self.price.bare, "log", "-1", "--format=%b", self.merge_points()[0]),
        )
        states = {m["source_branch"]: m["state"] for m in self.fx.mrs(self.price)}
        self.assertEqual({"feature/one": "merged", "feature/two": "merged", "feature/three": "opened"}, states)
        self.assertIn("refs/heads/feature/one", self.price.refs())
        for argv in [c["argv"] for c in self.fx.glab_calls() if c["argv"][1] == "merge"]:
            self.assertNotIn("--squash", argv)
            self.assertNotIn("--remove-source-branch", argv)

    def test_three_mrs_get_tags_one_to_three_on_their_merge_points(self):
        self.price.tag("prod-2026-12-01.1")
        self.add_features("one", "two", "three")
        self.assertEqual(0, self.fx.run("release", "--pick=all", "--yes").returncode)
        points = self.merge_points()
        self.assertEqual(3, len(points))
        done = self.fx.run("tag", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        for number, point in enumerate(points, 1):
            tag = "prod-%s.%d" % (TODAY, number)
            self.assertEqual(point, git(self.price.bare, "rev-parse", tag + "^{commit}"))
            self.assertEqual("prod 上線 %s.%d\n\n- feat: %s" % (TODAY, number, ("one", "two", "three")[number - 1]), self.price.tag_message(tag))

    def test_existing_tag_of_today_makes_next_number_two(self):
        self.price.tag("prod-%s.1" % TODAY)
        self.add_features("one")
        self.assertEqual(0, self.fx.run("release", "--pick=all", "--yes").returncode)
        self.assertEqual(0, self.fx.run("tag", "--yes").returncode)
        self.assertEqual(
            self.merge_points()[0], git(self.price.bare, "rev-parse", "prod-%s.2^{commit}" % TODAY),
        )

    def test_missing_source_branch_fails_only_that_repo(self):
        backend = self.fx["gold_backend"]
        self.add_features("one")
        self.fx.add_mr(backend, "feature/ghost", "ghost")
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertEqual("merged", self.fx.mr(self.price, 1)["state"])
        self.assertEqual("opened", self.fx.mr(backend, 1)["state"])
        summary = done.stdout[done.stdout.index("== 結果 =="):]
        self.assertRegex(summary, r"gold_backend\s+FAIL")
        self.assertRegex(summary, r"gold-price\s+OK")

    def test_glab_merge_failure_lists_iids_already_merged_in_that_repo(self):
        backend = self.fx["gold_backend"]
        for name in ("one", "two"):
            backend.add_branch("feature/" + name, [("feat: " + name, {name + ".txt": name + "\n"})])
            self.fx.add_mr(backend, "feature/" + name, name)
        self.fx.update_mr(backend, 2, pipeline="running")
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertEqual("merged", self.fx.mr(backend, 1)["state"])
        self.assertEqual("opened", self.fx.mr(backend, 2)["state"])
        summary = done.stdout[done.stdout.index("== 結果 =="):]
        self.assertIn("pipeline 未完成，稍後重跑", summary)
        self.assertIn("同 repo 已完成：!1", summary)

    def test_message_of_later_mr_leaves_out_commits_of_earlier_merged_branch(self):
        self.price.add_branch("feature/one", [("feat: one", {"1.txt": "1\n"})])
        git(self.price.work, "checkout", "-q", "-B", "feature/two")
        self.price.commit(self.price.work, "feat: two-extra", {"2.txt": "2\n"})
        git(self.price.work, "push", "-q", "origin", "HEAD:refs/heads/feature/two")
        self.fx.add_mr(self.price, "feature/one", "one")
        self.fx.add_mr(self.price, "feature/two", "two")
        done = self.fx.run("release", "--pick=all", "--yes")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual(
            "Merge branch 'feature/two' into prod（%s 上線批次）：feat: two-extra" % TODAY, self.price.log("prod", "--first-parent")[0],
        )

    def test_without_any_prod_tag_only_latest_commit_is_tagged(self):
        self.add_features("one", "two")
        self.assertEqual(0, self.fx.run("release", "--pick=all", "--yes").returncode)
        self.assertEqual(0, self.fx.run("tag", "--yes").returncode)
        tags = git(self.price.bare, "for-each-ref", "--format=%(refname:short)", "refs/tags").splitlines()
        self.assertEqual(["prod-%s.1" % TODAY], tags)
        self.assertEqual(git(self.price.bare, "rev-parse", "prod"), git(self.price.bare, "rev-parse", "prod-%s.1^{commit}" % TODAY))


if __name__ == "__main__":
    unittest.main()
