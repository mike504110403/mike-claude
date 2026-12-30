#!/usr/bin/env python3
"""bash_guard 合併閘門與 push 閘門的 push-plan 段：在 tempfile 建的真 git repo＋本機 bare remote 上，
透過 subprocess 餵 hook payload 驗判定。verify-run 紀錄一律由真 `verify-run --record` 產生；
VERIFY_RUN_EVIDENCE、VERIFY_RUN_CHECKS、PUSH_PLAN_STATE、GATE_EVIDENCE_DIR、HOME 都指向臨時目錄。"""
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from approval_fixture import approve_offered

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "hooks", "bash_guard.py")
FILE_GUARD = os.path.join(ROOT, "hooks", "file_guard.py")
VERIFY_RUN = os.path.join(ROOT, "bin", "verify-run")
E2E_RUN = os.path.join(ROOT, "bin", "e2e-run")
PUSH_PLAN = os.path.join(ROOT, "bin", "push-plan")
PUSH = "git pu" + "sh"
REAL_GIT = shutil.which("git")
REPORT_DIFF_FIRST = "請大腦先把差異回報 Mike，經同意後才重跑 push-plan snapshot；Mike 不必執行"
EVIDENCE_FIRST = ("請大腦先補證據（依下列閘門說明跑 gate-evidence record，或親跑 ~/.claude/bin/gate-evidence check 確認）"
                  "後再判定；Mike 不必執行")
GATE_TIMEOUT_RETRY = ("閘門子行程逾時（多半是機器忙），請大腦稍後以單獨一條指令原樣重跑（不要加 sleep 等前綴）；連續逾時就親跑 `~/.claude/bin/gate-evidence check` "
                      "量耗時並回報 Mike；Mike 不必執行")
GATE_DRIVER = """import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.environ["GUARD"]))
sys.argv = ["bash_guard.py"]
import bash_guard as bg

MODE = os.environ["MODE"]
real_run, real_cli, calls = subprocess.run, bg.run_cli, []


def run(argv, *args, **kwargs):
    calls.append({"gate": len(argv) > 2 and argv[2] == bg.GATE, "timeout": kwargs.get("timeout")})
    return real_run(argv, *args, **kwargs)


def cli(argv, budget, **kwargs):
    if MODE == "record":
        budget.deadline = bg.time.monotonic() + 5
    if len(argv) > 2 and argv[2] == bg.GATE:
        if MODE == "timeout":
            raise subprocess.TimeoutExpired(argv, 3.0)
        if MODE == "budget":
            budget.deadline = bg.time.monotonic()
        if MODE == "oserror":
            raise OSError("x")
    return real_cli(argv, budget, **kwargs)


subprocess.run, bg.run_cli = run, cli
try:
    bg.main()
finally:
    with open(os.environ["CALLS"], "w") as f:
        json.dump(calls, f)
"""
PUSH_HEADLINE = "Push 閘門：正式分支或判不出目的端的 push 由 Mike 執行或問卷核准（{}）"
OWNER_RELEASES = "12-10 起發版由負責人統一做，tag／刪遠端分支不由大腦執行"
OWNER_RELEASE_HEADLINE = "上線 tag／刪遠端分支：12-10 起發版由負責人統一做，問卷核准或 Mike `!`"
PROD_DELETE_HEADLINE = "刪遠端正式分支（或判不出是不是正式分支）：一律由 Mike 執行"
MIKE_RUNS = "請 Mike 在輸入框執行：! "
LINE_BREAKS = re.compile(r"\r\n|[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


def guard_tree(root, targets, policy=None):
    tree = os.path.join(root, "guard-tree")
    os.makedirs(os.path.join(tree, "hooks"))
    os.makedirs(os.path.join(tree, "bin"))
    for name in ("bash_guard.py", "file_guard.py", "approval.py", "push_command.py"):
        shutil.copy(os.path.join(ROOT, "hooks", name), os.path.join(tree, "hooks"))
    for name in ("gate-evidence", "push-plan", "verify-run"):
        shutil.copy(os.path.join(ROOT, "bin", name), os.path.join(tree, "bin"))
    if targets is not None:
        with open(os.path.join(tree, "hooks", "prod_targets.json"), "w", encoding="utf-8") as f:
            f.write(targets)
    if policy is None:
        shutil.copy(os.path.join(ROOT, "hooks", "branch_policy.json"), os.path.join(tree, "hooks"))
    else:
        with open(os.path.join(tree, "hooks", "branch_policy.json"), "w", encoding="utf-8") as f:
            f.write(policy)
    return os.path.join(tree, "hooks", "bash_guard.py")


def load_guard(path):
    sys.path.insert(0, os.path.dirname(path))
    spec = importlib.util.spec_from_file_location("bash_guard_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def local_remote_key(path):
    return "localhost/" + os.path.realpath(path).strip("/").removesuffix(".git").casefold()


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, text=True).stdout.strip()


class GateCase(unittest.TestCase):
    repo_name = "app"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bare = os.path.join(self.tmp, "origin.git")
        self.repo = os.path.join(self.tmp, self.repo_name)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.bare], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        git(self.repo, "remote", "add", "origin", self.bare)
        self.commit(self.repo, "README.md", "base")
        git(self.repo, "push", "-q", "origin", "main")
        self.extra_env = {}
        self.guard = GUARD

    def env(self):
        return dict(os.environ, HOME=self.tmp, GATE_EVIDENCE_DIR=os.path.join(self.tmp, "gate"),
                    VERIFY_RUN_EVIDENCE=os.path.join(self.tmp, "evidence"),
                    VERIFY_RUN_CHECKS=os.path.join(self.tmp, "checks"),
                    PUSH_PLAN_STATE=os.path.join(self.tmp, "push-plan"),
                    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                    **self.extra_env)

    def commit(self, repo, path, body):
        with open(os.path.join(repo, path), "a", encoding="utf-8") as f:
            f.write(body + "\n")
        git(repo, "add", path)
        git(repo, "commit", "-qm", body)
        return git(repo, "rev-parse", "HEAD")

    def config_path(self):
        return os.path.join(self.tmp, "checks", self.repo_name.lstrip("."), "verify.json")

    def write_config(self, body):
        os.makedirs(os.path.dirname(self.config_path()), exist_ok=True)
        with open(self.config_path(), "w", encoding="utf-8") as f:
            f.write(body)

    def cli(self, *argv):
        return subprocess.run([sys.executable, *argv], capture_output=True, text=True, env=self.env())

    def hook(self, cmd, cwd=None, with_cwd=True):
        payload = {"tool_input": {"command": cmd}}
        if with_cwd:
            payload["cwd"] = cwd or self.repo
        started = time.monotonic()
        p = subprocess.run([sys.executable, self.guard], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env())
        self.elapsed = time.monotonic() - started
        self.assertEqual(p.returncode, 0, p.stderr)
        if not p.stdout.strip():
            return "allow", ""
        spec = json.loads(p.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def bash_hook(self, cmd, cwd=None, guard=GUARD):
        payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd or self.repo,
                   "transcript_path": os.path.join(self.tmp, "t.jsonl")}
        p = subprocess.run([sys.executable, guard], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env())
        self.assertEqual(p.returncode, 0, p.stderr)
        if not p.stdout.strip():
            return "allow", ""
        spec = json.loads(p.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def slow_git(self, seconds):
        fake_bin = os.path.join(self.tmp, "fake-bin")
        os.makedirs(fake_bin, exist_ok=True)
        fake = os.path.join(fake_bin, "git")
        with open(fake, "w") as f:
            f.write(f"#!/bin/sh\nsleep {seconds}\nexec {REAL_GIT} \"$@\"\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        self.extra_env = {"PATH": fake_bin + os.pathsep + os.environ["PATH"]}


class FeatureBranchCase(GateCase):
    def setUp(self):
        super().setUp()
        self.write_config('{"commands":[{"name":"ok","cmd":"true"}]}')
        self.wt = os.path.join(self.tmp, "app-feature")
        git(self.repo, "worktree", "add", "-q", "-b", "feature/x", self.wt)
        self.commit(self.wt, "a.txt", "feature work")

    def record(self, worktree):
        p = self.cli(VERIFY_RUN, "--repo", worktree, "--record")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("RECORDED ", p.stdout)


class MainCheckoutGate(FeatureBranchCase):
    repo_name = ".claude"

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.repo, "bin"))
        self.commit(self.repo, "settings.json", "{}")
        self.commit(self.repo, "bin/install-guards", "orig")
        git(self.wt, "rebase", "-q", "main")

    def assertMikeRuns(self, cmd, *words, cwd=None, mike=None):
        decision, reason = self.hook(cmd, cwd)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertEqual(reason.split("\n")[1], mike or f"請 Mike 在輸入框執行：! cd {cwd or self.repo} && {cmd}", reason)
        for word in words:
            self.assertIn(word, reason, cmd)

    def assertNotDenied(self, cmd, cwd=None):
        decision, reason = self.hook(cmd, cwd)
        self.assertNotEqual(decision, "deny", (cmd, reason))

    def assertDeniedWithoutQuestion(self, cmd, *words, cwd=None):
        decision, reason = self.bash_hook(cmd, cwd)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertNotIn("核准碼", reason, cmd)
        for word in words:
            self.assertIn(word, reason, cmd)
        return reason

    def assertDeniedWithQuestion(self, cmd, *words, cwd=None):
        decision, reason = self.bash_hook(cmd, cwd)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertIn("核准碼", reason, cmd)
        for word in words:
            self.assertIn(word, reason, cmd)
        return reason

    def ff_merge(self, ref):
        return f"git -C {self.repo} merge --ff-only {ref}"

    def touching_branch(self, branch, path):
        worktree = os.path.join(self.tmp, branch.replace("/", "-"))
        git(self.repo, "worktree", "add", "-q", "-b", branch, worktree)
        self.commit(worktree, path, "tampered")
        self.record(worktree)

    def test_merge_without_record_is_denied_without_question(self):
        for cmd in (self.ff_merge("feature/x"), "git -C ~/.claude merge --ff-only feature/x"):
            self.assertDeniedWithoutQuestion(cmd, "verify-run --repo <wt> --record", cwd=self.tmp)

    def test_ff_only_merge_with_record_is_allowed(self):
        self.record(self.wt)
        for cmd in (self.ff_merge("feature/x"), "git -C ~/.claude merge --ff-only feature/x"):
            self.assertEqual(self.bash_hook(cmd, self.tmp), ("allow", ""), cmd)

    def test_ff_only_merge_without_verify_config_is_allowed(self):
        os.remove(self.config_path())
        self.assertEqual(self.bash_hook(self.ff_merge("feature/x"), self.tmp), ("allow", ""))

    def test_ff_only_merge_touching_guard_files_offers_a_question(self):
        for branch, path in (("feature/s", "settings.json"), ("feature/i", "bin/install-guards")):
            self.touching_branch(branch, path)
            decision, reason = self.bash_hook(self.ff_merge(branch), self.tmp)
            self.assertEqual(decision, "deny", (branch, reason))
            self.assertIn("settings.json", reason.split("\n")[0], branch)
            self.assertEqual(reason.split("\n")[1], f"請 Mike 在輸入框執行：! cd {self.tmp} && {self.ff_merge(branch)}")
            self.assertIn("核准碼", reason, branch)

    def branch_adding(self, branch, path):
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(self.tmp, "index-" + branch.replace("/", "-")))

        def plumb(*args, stdin=None):
            return subprocess.run(["git", "-C", self.repo, "-c", "core.ignorecase=false", *args], input=stdin, env=env,
                                  check=True, capture_output=True, text=True).stdout.strip()

        plumb("read-tree", "main")
        blob = plumb("hash-object", "-w", "--stdin", stdin="tampered\n")
        plumb("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
        tree = plumb("write-tree")
        commit = git(self.repo, "commit-tree", tree, "-p", "main", "-m", "tampered")
        git(self.repo, "branch", branch, commit)

    def test_ff_only_merge_adding_a_case_variant_or_state_path_offers_a_question(self):
        os.remove(self.config_path())
        for branch, path in (("feature/a", "Settings.Json"), ("feature/b", "BIN/install-guards"),
                             ("feature/c", "state/x"), ("feature/d", "SETTINGS.LOCAL.JSON"), ("feature/e", "State/y")):
            self.branch_adding(branch, path)
            self.assertIn(path, git(self.repo, "diff", "--name-only", "main", branch))
            decision, reason = self.bash_hook(self.ff_merge(branch), self.tmp)
            self.assertEqual(decision, "deny", (branch, reason))
            self.assertIn("settings.json", reason.split("\n")[0], branch)
            self.assertIn("核准碼", reason, branch)
        self.branch_adding("feature/f", "docs/settings.json")
        self.assertEqual(self.bash_hook(self.ff_merge("feature/f"), self.tmp), ("allow", ""))

    def test_ff_only_merge_that_cannot_be_diffed_is_denied_without_question(self):
        self.assertDeniedWithoutQuestion(self.ff_merge("nosuch"), "主 checkout", cwd=self.tmp)

    def test_ff_only_merge_of_anything_but_a_branch_is_denied_without_question(self):
        self.touching_branch("feature/s", "settings.json")
        git(self.repo, "fetch", "-q", ".", "main", "feature/s")
        git(self.repo, "tag", "v1", "feature/s")
        git(self.repo, "update-ref", "ORIG_HEAD", "feature/s")
        head = git(self.repo, "rev-parse", "feature/s")
        for ref in ("FETCH_HEAD", "ORIG_HEAD", head, head[:7], "v1"):
            reason = self.assertDeniedWithoutQuestion(self.ff_merge(ref), "主 checkout", cwd=self.tmp)
            self.assertIn("不是分支", reason.split("\n")[0], ref)

    def test_ff_only_merge_of_a_full_hex_name_is_denied_without_question(self):
        self.touching_branch("feature/s", "settings.json")
        self.touching_branch("feature/i", "bin/install-guards")
        os.remove(self.config_path())
        local, remote = git(self.repo, "rev-parse", "feature/s"), git(self.repo, "rev-parse", "feature/i")
        git(self.repo, "branch", local, "main")
        git(self.repo, "fetch", "-q", ".", f"main:refs/remotes/{remote}")
        git(self.repo, "branch", "a" * 64, "main")
        for name, full in ((local, f"refs/heads/{local}"), (remote, f"refs/remotes/{remote}"),
                           ("a" * 64, f"refs/heads/{'a' * 64}")):
            self.assertEqual(git(self.repo, "rev-parse", "--symbolic-full-name", name), full)
            reason = self.assertDeniedWithoutQuestion(self.ff_merge(name), "主 checkout", cwd=self.tmp)
            self.assertIn("不是分支", reason.split("\n")[0], name)

    def test_ff_only_merge_whose_name_and_branch_resolve_apart_is_denied_without_question(self):
        os.remove(self.config_path())
        fake_bin = os.path.join(self.tmp, "fake-bin")
        os.makedirs(fake_bin)
        fake = os.path.join(fake_bin, "git")
        with open(fake, "w") as f:
            f.write(f"#!/bin/sh\ncase \"$*\" in *\"rev-parse feature/x^{{commit}} refs/heads/feature/x^{{commit}}\")\n"
                    f"  printf '%s\\n%s\\n' {'a' * 40} {'b' * 40}; exit 0;;\nesac\nexec {REAL_GIT} \"$@\"\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        self.assertEqual(self.bash_hook(self.ff_merge("feature/x"), self.tmp), ("allow", ""))
        self.extra_env = {"PATH": fake_bin + os.pathsep + os.environ["PATH"]}
        reason = self.assertDeniedWithoutQuestion(self.ff_merge("feature/x"), "主 checkout", cwd=self.tmp)
        self.assertIn("refs/heads/feature/x", reason.split("\n")[0])

    def test_ff_only_merge_of_a_range_shows_only_the_first_resolved_line(self):
        self.touching_branch("feature/s", "settings.json")
        reason = self.assertDeniedWithoutQuestion(self.ff_merge("main..feature/s"), "不是分支", cwd=self.tmp)
        self.assertIn("解析為「refs/heads/feature/s…」", reason.split("\n")[0])

    def test_ff_only_merge_of_a_remote_tracking_branch_is_checked_like_a_branch(self):
        self.touching_branch("feature/s", "settings.json")
        os.remove(self.config_path())
        git(self.wt, PUSH.split()[1], "-q", "origin", "feature/x")
        git(self.repo, PUSH.split()[1], "-q", "origin", "feature/s")
        git(self.repo, "fetch", "-q", "origin")
        self.assertEqual(self.bash_hook(self.ff_merge("origin/feature/x"), self.tmp), ("allow", ""))
        decision, reason = self.bash_hook(self.ff_merge("origin/feature/s"), self.tmp)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("核准碼", reason)

    def test_ff_only_merge_must_name_the_main_checkout_root(self):
        self.record(self.wt)
        self.touching_branch("feature/s", "settings.json")
        merge_shape = "merge 只放行單段 `git -C <主checkout> merge --ff-only <分支>`"
        for cmd in (f"git -C {self.repo}/bin merge --ff-only feature/x", f"git -C {self.repo}/bin merge --ff-only feature/s"):
            self.assertDeniedWithoutQuestion(cmd, merge_shape, cwd=self.tmp)
        git(self.repo, "config", "diff.relative", "true")
        self.assertDeniedWithoutQuestion(f"git -C {self.repo}/bin merge --ff-only feature/s", merge_shape, cwd=self.tmp)
        decision, reason = self.bash_hook(self.ff_merge("feature/s"), self.tmp)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("settings.json", reason.split("\n")[0])
        self.assertIn("核准碼", reason)

    def test_undecidable_ff_only_merge_is_denied_without_question(self):
        self.record(self.wt)
        git(self.repo, "tag", "feature/x", "main~1")
        self.assertDeniedWithoutQuestion(self.ff_merge("feature/x"), "合併閘門無法判定", cwd=self.tmp)

    def test_recorded_no_ff_merges_offer_a_question(self):
        self.record(self.wt)
        r = self.repo
        for cmd in (f"git -C {r} merge --no-ff feature/x", f"git -C {r} merge --no-ff --no-edit feature/x",
                    f"git -C {r} merge -m msg --no-ff feature/x", f"git -C {r} merge --no-edit -m msg --no-ff feature/x",
                    "git -C ~/.claude merge --no-ff feature/x", f"git -C {r} merge --no-ff refs/heads/feature/x"):
            reason = self.assertDeniedWithQuestion(cmd, "主 checkout", "merge --no-ff", cwd=self.tmp)
            self.assertTrue(reason.split("\n")[0].endswith("問卷核准或 Mike `!`"), reason)
            self.assertEqual(reason.split("\n")[1], f"請 Mike 在輸入框執行：! cd {self.tmp} && {cmd}", cmd)

    def test_recorded_no_ff_merges_touching_guard_files_offer_a_question_naming_them(self):
        for branch, path in (("feature/s", "settings.json"), ("feature/i", "bin/install-guards")):
            self.touching_branch(branch, path)
            reason = self.assertDeniedWithQuestion(f"git -C {self.repo} merge --no-ff {branch}", cwd=self.tmp)
            self.assertIn(path, reason.split("\n")[0], branch)
            self.assertIn("merge --no-ff", reason.split("\n")[0], branch)

    def test_no_ff_merges_the_gate_does_not_pass_are_denied_without_question(self):
        cmd = f"git -C {self.repo} merge --no-ff feature/x"
        self.assertDeniedWithoutQuestion(cmd, "verify-run --repo <wt> --record", cwd=self.tmp)
        self.record(self.wt)
        os.remove(self.config_path())
        self.assertDeniedWithoutQuestion(cmd, "合併閘門沒過（閘門不檢查）", "沒有 verify-run 設定", cwd=self.tmp)

    def test_other_merge_shapes_are_denied_without_question(self):
        self.record(self.wt)
        self.touching_branch("feature/s", "settings.json")
        git(self.wt, PUSH.split()[1], "-q", "origin", "feature/x")
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "fetch", "-q", ".", "feature/x")
        git(self.repo, "tag", "v1", "feature/x")
        r, head = self.repo, git(self.repo, "rev-parse", "feature/x")
        for args in ("feature/x", "--squash feature/x", "--no-ff --squash feature/x", "--no-ff -X theirs feature/x",
                     "--no-ff -s ours feature/x", "--no-ff --no-verify feature/x", "--no-ff --no-ff feature/x",
                     "--no-ff feature/x feature/s", "--no-ff -m --squash feature/x", "--no-ff origin/feature/x",
                     "--no-ff FETCH_HEAD", "--no-ff v1", f"--no-ff {head}", f"--no-ff {head[:7]}", "--no-ff main..feature/x"):
            reason = self.assertDeniedWithoutQuestion(f"git -C {r} merge {args}", "主 checkout", cwd=self.tmp)
            self.assertNotIn("問卷核准", reason.split("\n")[0], args)
        for cmd, cwd in (("git merge --no-ff feature/x", self.repo), (f"cd {r} && git merge --no-ff feature/x", self.tmp),
                         (f"git -C {r}/bin merge --no-ff feature/x", self.tmp),
                         (f"git -C {r} fetch && git -C {r} merge --no-ff feature/x", self.tmp),
                         (f"nohup git -C {r} merge --no-ff feature/x", self.tmp),
                         (f"X=1 git -C {r} merge --no-ff feature/x", self.tmp)):
            self.assertDeniedWithoutQuestion(cmd, "主 checkout", cwd=cwd)

    def test_other_ff_only_merge_shapes_are_denied_without_question(self):
        self.record(self.wt)
        r = self.repo
        merge_shape = "merge 只放行單段 `git -C <主checkout> merge --ff-only <分支>`"
        for cmd in (f"git -C {r} merge --ff-only feature/x other", f"git -C {r} merge -m msg --ff-only feature/x",
                    "git merge --ff-only feature/x", f"cd {r} && git merge --ff-only feature/x",
                    f"cd {r} && {self.ff_merge('feature/x')}", f"git -C {r} fetch && {self.ff_merge('feature/x')}",
                    f"git --no-pager -C {r} merge --ff-only feature/x", f"nohup {self.ff_merge('feature/x')}"):
            reason = self.assertDeniedWithoutQuestion(cmd, "主 checkout", merge_shape,
                                                      cwd=self.repo if cmd.startswith("git merge") else self.tmp)
            self.assertTrue(reason.split("\n")[0].endswith("一律由 Mike 執行"), reason)

    def test_no_ff_merge_without_record_is_denied_without_question(self):
        self.assertDeniedWithoutQuestion(f"git -C {self.repo} merge --no-ff feature/x", "主 checkout", cwd=self.tmp)
        self.record(self.wt)
        self.assertDeniedWithQuestion(f"git -C {self.repo} merge --no-ff feature/x", "主 checkout", cwd=self.tmp)

    def test_shapes_mike_may_approve_offer_a_question(self):
        self.record(self.wt)
        self.commit(self.repo, "README.md", "more")
        for args in ("reset --hard", "reset --hard HEAD~1", "reset --hard feature/x", "revert HEAD", "revert --no-edit HEAD",
                     "merge --no-ff feature/x", "checkout -- README.md", "checkout main -- README.md",
                     "checkout feature/x -- a.txt", "restore README.md", "restore --staged --worktree README.md",
                     "restore --source=HEAD~1 -- README.md", "restore ."):
            cmd = f"git -C {self.repo} {args}"
            reason = self.assertDeniedWithQuestion(cmd, "主 checkout", cwd=self.tmp)
            self.assertTrue(reason.split("\n")[0].endswith("問卷核准或 Mike `!`"), reason)
            self.assertEqual(reason.split("\n")[1], f"請 Mike 在輸入框執行：! cd {self.tmp} && {cmd}", cmd)

    def test_other_shapes_stay_mike_only(self):
        for args in ("reset --soft HEAD~1", "reset --mixed HEAD~1", "reset README.md", "reset --hard --quiet",
                     "reset --hard HEAD~1 README.md", "rebase main", "switch x", "cherry-pick x", "checkout x",
                     "checkout --", "checkout main --", "checkout -b x --", "checkout -f main -- README.md",
                     "checkout a b -- README.md", "checkout main -- READ*", "checkout main -- :/README.md",
                     "restore", "restore -s main README.md", "restore --source= README.md", "restore -p README.md",
                     "restore --source=main --source=HEAD README.md", "restore --source=HEAD~1..HEAD README.md",
                     "revert --no-commit HEAD", "revert HEAD HEAD~1", "revert HEAD~1..HEAD", "revert ^HEAD",
                     "revert HEAD^!", "reset --hard HEAD~1..HEAD",
                     "update-ref refs/heads/x main", "branch -f main HEAD~1"):
            cmd = f"git -C {self.repo} {args}"
            reason = self.assertDeniedWithoutQuestion(cmd, "主 checkout", cwd=self.tmp)
            self.assertTrue(reason.split("\n")[0].endswith("一律由 Mike 執行"), reason)
        for cmd in (f"X=1 git -C {self.repo} reset --hard", f"nohup git -C {self.repo} revert HEAD",
                    f"nohup git -C {self.repo} reset --hard main"):
            self.assertDeniedWithoutQuestion(cmd, "主 checkout", cwd=self.tmp)
        self.assertDeniedWithoutQuestion(f"git -C {self.repo} {'sta' + 'sh'}", "硬擋", cwd=self.tmp)

    def test_overwriting_uncommitted_guard_files_is_denied_without_question(self):
        self.commit(self.repo, "README.md", "more")
        with open(os.path.join(self.repo, "settings.json"), "a", encoding="utf-8") as f:
            f.write("dirty\n")
        for args in ("reset --hard", "reset --hard main", "restore .", "restore settings.json", "checkout -- settings.json",
                     "checkout main -- .", f"restore --source=main {os.path.join(self.repo, 'settings.json')}"):
            reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)
            self.assertIn("會覆蓋 settings.json", reason.split("\n")[0], args)
        reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo}/bin restore ../settings.json", cwd=self.tmp)
        self.assertIn("會覆蓋 settings.json", reason.split("\n")[0])
        for args in ("checkout -- README.md", "restore README.md", "checkout main -- README.md", "revert HEAD"):
            self.assertDeniedWithQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)
        git(self.repo, "checkout", "--", "settings.json")
        guards = os.path.join(self.repo, "bin", "install-guards")
        with open(guards, encoding="utf-8") as f:
            committed = f.read()
        with open(guards, "a", encoding="utf-8") as f:
            f.write("staged\n")
        git(self.repo, "add", "bin/install-guards")
        with open(guards, "w", encoding="utf-8") as f:
            f.write(committed)
        self.assertEqual(git(self.repo, "diff", "--name-only"), "bin/install-guards")
        self.assertEqual(git(self.repo, "diff", "--cached", "--name-only"), "bin/install-guards")
        reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo} reset --hard", cwd=self.tmp)
        self.assertIn("會覆蓋 bin/install-guards", reason.split("\n")[0])

    def test_revisions_touching_guard_files_are_denied_without_question(self):
        self.touching_branch("feature/s", "settings.json")
        self.branch_adding("feature/st", "state/x")
        for args, hit in (("reset --hard feature/s", "settings.json"), ("checkout feature/s -- settings.json", "settings.json"),
                          ("checkout feature/s -- .", "settings.json"),
                          ("restore --source=feature/s settings.json", "settings.json"),
                          ("revert feature/st", "state"), ("reset --hard feature/st", "state")):
            reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)
            self.assertIn(f"會覆蓋 {hit}", reason.split("\n")[0], args)
        for args in ("checkout feature/s -- README.md", "restore --source=feature/s README.md"):
            self.assertDeniedWithQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)

    def test_overwrites_that_cannot_be_diffed_are_denied_without_question(self):
        for args in ("reset --hard nosuch", "revert nosuch", "checkout nosuch -- README.md", "restore --source=nosuch x"):
            reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)
            self.assertIn("判不出是否覆蓋受保護檔", reason.split("\n")[0], args)

    def test_overwrites_behind_global_options_other_than_c_are_denied_without_question(self):
        self.commit(self.repo, "bin/install-guards", "newer")
        self.commit(self.repo, "README.md", "more")
        r = self.repo
        for cmd in (f"git -C {r} --icase-pathspecs checkout HEAD~2 -- BIN/INSTALL-GUARDS",
                    f"git -C {r} --icase-pathspecs restore --source=HEAD~2 BIN/INSTALL-GUARDS",
                    f"git -C {r} --no-replace-objects reset --hard"):
            with self.subTest(cmd):
                self.assertDeniedWithoutQuestion(cmd, "主 checkout", cwd=self.tmp)
        self.assertDeniedWithQuestion(f"git -C {r} reset --hard", "主 checkout", cwd=self.tmp)

    def test_assume_unchanged_guard_files_are_denied_without_question(self):
        with open(os.path.join(self.repo, "settings.json"), "a", encoding="utf-8") as f:
            f.write("dirty\n")
        git(self.repo, "update-index", "--assume-unchanged", "settings.json")
        self.assertEqual(git(self.repo, "diff-index", "--name-only", "HEAD"), "")
        for args in ("reset --hard", "checkout -- settings.json", "restore settings.json", "-C bin reset --hard",
                     "-C bin restore ../settings.json"):
            with self.subTest(args):
                reason = self.assertDeniedWithoutQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)
                self.assertIn("判不出是否覆蓋受保護檔（Undetermined: settings.json 設了 assume-unchanged",
                              reason.split("\n")[0], args)

    def test_assume_unchanged_files_outside_the_guard_list_still_offer_a_question(self):
        with open(os.path.join(self.repo, "README.md"), "a", encoding="utf-8") as f:
            f.write("dirty\n")
        git(self.repo, "update-index", "--assume-unchanged", "README.md")
        for args in ("reset --hard", "checkout -- README.md", "restore README.md"):
            with self.subTest(args):
                self.assertDeniedWithQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)

    def test_a_recorded_no_ff_merge_checks_the_record_once(self):
        self.record(self.wt)
        guard = guard_tree(self.tmp, None)
        calls = os.path.join(self.tmp, "check-record-calls")
        with open(os.path.join(os.path.dirname(os.path.dirname(guard)), "bin", "verify-run"), "w", encoding="utf-8") as f:
            f.write(f"import os, sys\nwith open({calls!r}, 'a') as log:\n    log.write(' '.join(sys.argv[1:]) + '\\n')\n"
                    f"os.execv(sys.executable, [sys.executable, '-I', {VERIFY_RUN!r}, *sys.argv[1:]])\n")
        decision, reason = self.bash_hook(f"git -C {self.repo} merge --no-ff feature/x", self.tmp, guard)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("核准碼", reason)
        with open(calls, encoding="utf-8") as f:
            self.assertEqual(sum("--check-record" in line.split() for line in f), 1)

    def test_commands_outside_the_whitelist_are_denied_without_question(self):
        self.record(self.wt)
        for args in ("checkout feature/x", "reset --soft HEAD~1", "cherry-pick feature/x", "rebase feature/x", "pull",
                     "read-tree -u feature/x", "checkout-index -f -a", "sparse-checkout set hooks", "bisect start",
                     "switch feature/x", "am /tmp/x.patch", "apply /tmp/x.diff", "rm README.md",
                     "mv README.md x", "tag v1", "update-ref refs/heads/main feature/x", "symbolic-ref HEAD refs/heads/x",
                     "stash list", "submodule update", "gc", "lg"):
            cmd = f"git -C {self.repo} {args}"
            reason = self.assertDeniedWithoutQuestion(cmd, cwd=self.tmp)
            self.assertIn("主 checkout", reason.split("\n")[0], cmd)
            self.assertIn("子命令不在白名單（見 /guards）", reason.split("\n")[0], cmd)
            self.assertEqual(reason.split("\n")[1], f"請 Mike 在輸入框執行：! cd {self.tmp} && {cmd}", cmd)
        self.assertDeniedWithoutQuestion(f"git -C {self.repo} {'sta' + 'sh'}", "硬擋", cwd=self.tmp)

    def test_only_subcommands_that_could_breach_probe_for_the_main_checkout(self):
        guard = load_guard(GUARD)
        probed = []

        def record(argv, budget):
            probed.append(argv)
            return subprocess.CompletedProcess(argv, 0, guard.CLAUDE_HOME + "\n", "")

        guard.run_cli = record
        hooks = os.path.join(guard.CLAUDE_HOME, "hooks")
        for args in ("status", "log -1", "branch -d x", "fetch origin", "worktree list"):
            parsed = guard.parse(f"git -C {hooks} {args}", self.tmp)
            self.assertEqual(guard.main_checkout_calls(parsed, guard.Budget(guard.GATE_BUDGET)), [], args)
        self.assertEqual(probed, [])
        for args in ("checkout x", "branch -f x", "merge --ff-only x"):
            parsed = guard.parse(f"git -C {hooks} {args}", self.tmp)
            self.assertEqual(len(guard.main_checkout_calls(parsed, guard.Budget(guard.GATE_BUDGET))), 1, args)
        self.assertEqual(len(probed), 3)

    def test_branch_moves_inside_the_whitelist_are_denied(self):
        for args in ("branch -f main feature/x", "branch -m main x", "branch -M x main", "branch -c main x",
                     "branch --set-upstream-to=origin/main", "branch --force main feature/x", "branch --move main x"):
            self.assertDeniedWithoutQuestion(f"git -C {self.repo} {args}", "主 checkout", cwd=self.tmp)

    def test_other_whitelisted_ref_writes_are_not_restored(self):
        for args in ("fetch --update-head-ok origin", "reflog expire --all", f"worktree add -B side {self.tmp}/y",
                     f"worktree add -f {self.tmp}/z main"):
            self.assertNotDenied(f"git -C {self.repo} {args}", cwd=self.tmp)

    def test_undeterminable_repo_is_treated_as_the_main_checkout(self):
        reason = self.assertDeniedWithoutQuestion("cd $D && git reset --hard", "repo 判不出", cwd=self.tmp)
        self.assertIn("絕對路徑", reason.split("\n")[1])
        self.assertEqual(self.hook("cd $D && git status", self.tmp), ("allow", ""))

    def test_bookkeeping_stays_allowed(self):
        for cmd in ("git commit -m 'x'", "git add README.md", "git update-index --refresh", "git hash-object README.md",
                    f"git worktree add {self.tmp}/app-y -b feature/y main", f"git worktree remove {self.wt}",
                    "git worktree prune", "git worktree list", "git branch -d feature/x", "git log --oneline -3",
                    "git status", "git diff", "git show HEAD", "git fetch origin", "git config user.name x",
                    "git -c color.ui=never log -1", "git branch wt/new", "git reflog"):
            self.assertEqual(self.hook(cmd), ("allow", ""), cmd)

    def test_feature_worktree_keeps_its_own_rules(self):
        self.assertEqual(self.hook("git reset --soft HEAD~1", cwd=self.wt), ("allow", ""))
        self.assertEqual(self.hook("git reset --hard", cwd=self.wt)[0], "ask")

    def test_nested_repo_under_claude_home_is_not_the_main_checkout(self):
        nested = os.path.join(self.repo, "plugins", "x")
        subprocess.run(["git", "init", "-q", "-b", "main", nested], check=True)
        self.assertEqual(self.hook(f"git -C {nested} checkout -b y"), ("allow", ""))

    def test_only_guard_breaking_paths_stay_protected(self):
        for cmd in ("echo '{}' > settings.json", f"sed -i '' s/a/b/ {self.repo}/bin/install-guards",
                    "cp /tmp/a state/approvals/x"):
            self.assertMikeRuns(cmd, "受保護路徑")
        self.assertMikeRuns("cat <<'EOF' > ~/.claude/settings.local.json\n{}\nEOF", "受保護路徑",
                            mike="hook 未逐段判定此指令，不附可複製指令：請 Mike 檢視原指令後自行以 `!` 執行")
        for cmd in ("cp /tmp/a hooks/bash_guard.py", f"sed -i '' s/a/b/ {self.repo}/bin/x", "cp /tmp/a checks/k/verify.json",
                    "echo x > evidence/x", "echo x > .git/config", f"cp /tmp/a {self.wt}/hooks/x.py"):
            self.assertEqual(self.hook(cmd), ("allow", ""), cmd)

    def test_config_writes_from_a_linked_worktree_follow_the_key_whitelist(self):
        for cmd in (f"git -C {self.wt} config user.name x", f"git -C {self.wt} config --local user.name x",
                    f"git -C {self.wt} config --worktree user.name x", "git config set user.name x",
                    f"git -C {self.wt} config --get user.name", f"git -C {self.wt} config user.name", "git config -l"):
            self.assertEqual(self.hook(cmd, cwd=self.wt), ("allow", ""), cmd)
        for cmd in (f"git -C {self.wt} config core.pager less", "git config alias.x '!sh'"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))
            self.assertIn("安全白名單", reason.split("\n")[0], cmd)

    def test_ref_moving_commands_in_a_linked_worktree_are_not_denied(self):
        for cmd in ("git update-ref refs/heads/main HEAD", "git branch -f main HEAD", "git branch -m main x",
                    "git branch --set-upstream-to=origin/main", "git symbolic-ref HEAD refs/heads/main",
                    "git remote set-url origin /tmp/x", "git remote add evil /tmp/x", "git tag v1",
                    "git checkout -B main", "git switch -C main", "git checkout --ignore-other-worktrees main",
                    "git rebase --update-refs main", "git fetch . feature/x:main", "git fetch --update-head-ok origin",
                    "git reflog expire --all", f"git -C {self.wt} worktree add -B main /tmp/y", "git commit -qm x",
                    "git reset --soft HEAD~1", "git checkout -b feature/y", "git rebase main"):
            self.assertNotDenied(cmd, cwd=self.wt)

    def test_a_linked_worktree_has_no_subcommand_whitelist(self):
        for cmd in ("git fast-import < /dev/null", "git filter-branch --prune-empty HEAD", "git notes add -m x",
                    "git subtree split -P x", "git bundle unbundle /tmp/b", "git replay --onto main x",
                    "git frobnicate", "git checkout -f feature/z", "git worktree add /tmp/z feature/z",
                    "git update-index --cacheinfo 100644,0123456789012345678901234567890123456789,x",
                    "git revert --no-edit HEAD", "git stash list", "git pull --ff-only", "git checkout main -- settings.json",
                    "git reset --hard main", "git restore --source=main settings.json"):
            self.assertNotDenied(cmd, cwd=self.wt)

    def test_a_linked_worktree_on_the_main_branch_only_keeps_the_merge_gate(self):
        git(self.wt, "checkout", "-q", "--ignore-other-worktrees", "main")
        for cmd in ("git reset --soft HEAD~1", "git rebase feature/x"):
            self.assertNotDenied(cmd, cwd=self.wt)
        decision, reason = self.hook("git merge --ff-only feature/x", cwd=self.wt)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("verify-run --repo <wt> --record", reason)


class MergeGate(FeatureBranchCase):

    def test_main_without_record_is_denied(self):
        decision, reason = self.hook("git merge feature/x")
        self.assertEqual(decision, "deny")
        self.assertIn("verify-run --repo <wt> --record", reason)
        self.assertIn("feature/x", reason)

    def test_main_with_matching_record_is_allowed(self):
        self.record(self.wt)
        self.assertEqual(self.hook("git merge -m 'merge x' feature/x"), ("allow", ""))
        self.assertEqual(self.hook(f"cd {self.repo} && git merge --ff-only feature/x", cwd=self.tmp),
                         ("allow", ""))
        self.assertEqual(self.hook(f"git -C {self.repo} merge --no-edit feature/x", cwd=self.tmp), ("allow", ""))

    def test_ui_change_without_e2e_record_is_denied(self):
        self.write_config('{"e2e_paths":["^src/"],"commands":[{"name":"ok","cmd":"true"}]}')
        self.record(self.wt)
        self.assertEqual(self.hook("git merge feature/x"), ("allow", ""))
        os.makedirs(os.path.join(self.wt, "src"))
        self.commit(self.wt, "src/a.vue", "ui")
        self.record(self.wt)
        decision, reason = self.hook("git merge feature/x")
        self.assertEqual(decision, "deny")
        self.assertIn("e2e-run", reason)
        self.assertNotIn("核准碼", reason)
        self.assertEqual(self.cli(E2E_RUN, "--repo", self.wt, "--waive", "no ui stack").returncode, 0)
        self.assertEqual(self.hook("git merge feature/x"), ("allow", ""))

    def test_no_ff_asks(self):
        self.record(self.wt)
        self.assertMergeAsks("git merge --no-ff feature/x", "--no-ff")

    def test_non_fast_forward_asks_unless_ff_only(self):
        self.record(self.wt)
        self.commit(self.repo, "m.txt", "main moved")
        self.assertMergeAsks("git merge feature/x", "merge commit")
        self.assertEqual(self.hook("git merge --ff-only feature/x"), ("allow", ""))

    def test_tilde_resolves_and_unresolvable_paths_are_denied(self):
        self.record(self.wt)
        elsewhere = os.path.join(self.tmp, "plain")
        os.makedirs(elsewhere)
        for cmd in ("git -C ~/app merge feature/x", "cd ~/app && git merge feature/x"):
            self.assertEqual(self.hook(cmd, cwd=elsewhere), ("allow", ""), cmd)
        self.assertMergeAsks(f"cd {self.tmp}/no-such-dir && git merge feature/x", "無法判定", cwd=elsewhere)
        for cmd in ("cd - && git merge feature/x", "cd $W && git merge feature/x"):
            decision, reason = self.hook(cmd, cwd=elsewhere)
            self.assertEqual(decision, "deny", (cmd, reason))
            self.assertIn("repo 判不出", reason.split("\n")[0], cmd)

    def test_missing_payload_cwd_is_denied_as_possibly_the_main_checkout(self):
        decision, reason = self.hook("git merge feature/x", with_cwd=False)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("repo 判不出", reason.split("\n")[0])

    def test_branch_spelled_as_full_ref_is_checked(self):
        for spelled in ("refs/heads/feature/x", "heads/feature/x"):
            self.assertEqual(self.hook(f"git merge {spelled}")[0], "deny", spelled)
        self.record(self.wt)
        self.assertEqual(self.hook("git merge refs/heads/feature/x"), ("allow", ""))

    def test_full_branch_ref_wins_over_a_same_named_tag(self):
        self.record(self.wt)
        git(self.repo, "tag", "amb", "feature/x")
        amb = os.path.join(self.tmp, "app-amb")
        git(self.repo, "worktree", "add", "-q", "-b", "amb", amb, "main")
        self.commit(amb, "amb.txt", "unverified")
        decision, reason = self.hook("git merge refs/heads/amb")
        self.assertEqual(decision, "deny", reason)

    def test_bare_name_resolving_to_a_tag_asks(self):
        amb = os.path.join(self.tmp, "app-amb")
        git(self.repo, "worktree", "add", "-q", "-b", "amb", amb, "main")
        self.commit(amb, "amb.txt", "verified branch")
        self.record(amb)
        other = os.path.join(self.tmp, "app-tagsrc")
        git(self.repo, "worktree", "add", "-q", "-b", "tagsrc", other, "main")
        git(self.repo, "tag", "amb", self.commit(other, "t.txt", "unverified tag target"))
        decision, reason = self.hook("git merge amb")
        self.assertEqual(decision, "ask", reason)
        self.assertIn("歧義", reason)

    def test_octopus_and_previous_branch_ask(self):
        self.record(self.wt)
        git(self.repo, "branch", "other")
        self.assertMergeAsks("git merge feature/x other", "無法判定")
        self.assertMergeAsks("git merge -", "無法判定")

    def assertMergeAsks(self, cmd, word, cwd=None):
        decision, reason = self.hook(cmd, cwd)
        self.assertEqual(decision, "ask", (cmd, reason))
        self.assertIn(word, reason, cmd)

    def test_record_for_an_older_tree_is_denied(self):
        self.record(self.wt)
        self.commit(self.wt, "a.txt", "more work")
        self.assertEqual(self.hook("git merge feature/x")[0], "deny")

    def test_repo_without_verify_config_is_allowed(self):
        os.remove(self.config_path())
        self.assertEqual(self.hook("git merge feature/x"), ("allow", ""))

    def test_merge_into_a_feature_branch_is_not_checked(self):
        other = os.path.join(self.tmp, "app-other")
        git(self.repo, "worktree", "add", "-q", "-b", "wt/z", other)
        self.commit(other, "b.txt", "worker")
        self.assertEqual(self.hook("git merge wt/z", cwd=self.wt), ("allow", ""))

    def test_safe_config_writes_in_an_unprotected_repo_are_allowed(self):
        for cmd in ("git config user.name y", f"git -C {self.wt} config --local user.email x@y", "git config unset user.name",
                    "git config --local core.filemode false"):
            self.assertEqual(self.hook(cmd, cwd=self.wt), ("allow", ""), cmd)

    def test_unsafe_config_writes_in_any_repo_are_denied(self):
        for cmd in ("git config alias.zz '!sh -c x'", "git config core.fsmonitor 'sh -c x'", "git config unset alias.zz",
                    "git config --remove-section alias", "git config --edit", "git config remote.origin.url /tmp/x"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))

    def test_remote_tracking_ref_is_not_checked(self):
        self.assertEqual(self.hook("git merge --ff-only origin/main"), ("allow", ""))

    def test_protected_branches_come_from_config(self):
        self.write_config('{"protected_branches":["develop"],"commands":[{"name":"ok","cmd":"true"}]}')
        self.assertEqual(self.hook("git merge feature/x"), ("allow", ""))
        develop = os.path.join(self.tmp, "app-develop")
        git(self.repo, "worktree", "add", "-q", "-b", "develop", develop, "main")
        self.assertEqual(self.hook("git merge feature/x", cwd=develop)[0], "deny")

    def test_check_record_error_asks(self):
        self.write_config("{not json")
        decision, reason = self.hook("git merge feature/x")
        self.assertEqual(decision, "ask")
        self.assertIn("合併閘門無法判定", reason)

    def test_slow_git_asks_within_budget(self):
        self.slow_git(2)
        decision, reason = self.hook("git merge feature/x")
        self.assertEqual(decision, "ask", reason)
        self.assertLess(self.elapsed, 9)


class PushPlanGate(GateCase):
    def setUp(self):
        super().setUp()
        targets = {"branch_patterns": [], "remotes": {local_remote_key(self.bare): ["main"]}}
        self.guard = guard_tree(self.tmp, json.dumps(targets))
        self.head = self.commit(self.repo, "a.txt", "pending")
        self.repo_word = shlex.quote(self.repo)

    def snapshot(self, branch="main", repo=None):
        p = self.cli(PUSH_PLAN, "snapshot", "--repo", repo or self.repo, "--branch", branch, "--no-fetch")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def hash_push(self, branch="main"):
        return f"請 Mike 在輸入框執行：! git -C {self.repo_word} push origin {git(self.repo, 'rev-parse', 'HEAD')}:{branch}"

    def snapshot_hint(self, branch="main"):
        return (f"請大腦先執行：~/.claude/bin/push-plan snapshot --repo {self.repo_word} --branch {branch}"
                "（盤點並回報 Mike 後再判定；Mike 不必執行）")

    def assertPushDenied(self, cmd, label, next_step, *words):
        decision, reason = self.hook(cmd)
        self.assertEqual(decision, "deny", (cmd, reason))
        first, second = reason.split("\n")[:2]
        self.assertIn(label, first, reason)
        self.assertEqual(second, next_step, reason)
        for word in words:
            self.assertIn(word, reason, cmd)
        return reason

    def assertNotBlockedByPushPlan(self, cmd):
        reason = self.assertPushDenied(cmd, "證據齊", self.hash_push())
        self.assertNotIn("push-plan", reason, cmd)

    def assertDeniedByPushPlan(self, cmd, *words, branch="main"):
        self.assertPushDenied(cmd, "證據缺", self.snapshot_hint(branch), *words)

    def assertPushPlanAsks(self, cmd, word, branch="main"):
        self.assertPushDenied(cmd, "無法判定", self.snapshot_hint(branch), word)

    def test_no_snapshot_is_denied_with_snapshot_hint(self):
        self.assertDeniedByPushPlan(f"{PUSH} origin main", "push-plan snapshot", f"--repo {self.repo_word}",
                                    "--branch main")

    def test_matching_snapshot_is_not_blocked(self):
        self.snapshot()
        self.assertNotBlockedByPushPlan(f"{PUSH} origin main")
        self.assertIn("快照一致（main），待推 commit：\n" + git(self.repo, "log", "-1", "--format=%h %s"),
                      self.hook(f"{PUSH} origin main")[1])

    def test_branch_names_are_quoted_in_handed_commands(self):
        git(self.repo, "branch", "feat;id")
        decision, reason = self.hook(f"{PUSH} origin 'feat;id'")
        self.assertEqual(decision, "deny", reason)
        self.assertIn(f"--repo {self.repo_word} --branch 'feat;id'", reason.split("\n")[1])

    def test_missing_evidence_with_matching_snapshot_gets_no_hash_command(self):
        os.makedirs(os.path.join(self.repo, "db", "migrations"))
        self.commit(self.repo, "db/migrations/1.sql", "create table x")
        self.snapshot()
        reason = self.assertPushDenied(f"{PUSH} origin main", "證據缺", EVIDENCE_FIRST, "db/migrations/1.sql")
        self.assertNotIn("請 Mike 在輸入框執行", reason)

    def test_commit_after_snapshot_is_denied(self):
        self.snapshot()
        self.commit(self.repo, "a.txt", "sneaked in")
        self.assertPushDenied(f"{PUSH} origin main", "證據缺", REPORT_DIFF_FIRST, "不一致", "回報 Mike", "新增")

    def test_hash_refspec_targets_its_destination(self):
        self.assertDeniedByPushPlan(f"{PUSH} origin {self.head}:main", "--branch main")
        self.snapshot()
        self.assertNotBlockedByPushPlan(f"{PUSH} origin {self.head}:main")
        self.assertNotBlockedByPushPlan(f"{PUSH} origin {self.head}:refs/heads/main")

    def test_head_destination_resolves_to_current_branch(self):
        self.assertDeniedByPushPlan(f"{PUSH} origin HEAD", "--branch main")
        self.snapshot()
        self.assertNotBlockedByPushPlan(f"{PUSH} origin HEAD")
        self.assertNotBlockedByPushPlan(f"{PUSH} origin HEAD:main")

    def test_rename_push_with_snapshot_asks_with_commit_list(self):
        git(self.repo, "branch", "feature/x", "main~1")
        self.commit_on_branch("feature/x")
        self.snapshot()
        reason = self.assertPushDenied(f"{PUSH} origin feature/x:main", "無法判定", self.snapshot_hint(), "改名推送")
        self.assertIn(git(self.repo, "log", "-1", "--format=%h %s", "feature/x"), reason)

    def test_rename_push_without_snapshot_is_denied(self):
        git(self.repo, "branch", "feature2", "main~1")
        self.commit_on_branch("feature2")
        self.assertDeniedByPushPlan(f"{PUSH} origin feature2:main", "push 前先跑", "--branch main")

    def test_src_ahead_of_an_up_to_date_branch_without_snapshot_is_denied(self):
        git(self.repo, "reset", "-q", "--hard", "origin/main")
        git(self.repo, "branch", "feature/x")
        self.commit_on_branch("feature/x")
        self.assertDeniedByPushPlan(f"{PUSH} origin feature/x:main", "push 前先跑", "--branch main")

    def test_worktree_head_to_main_without_snapshot_is_denied(self):
        side = os.path.join(self.tmp, "side-w")
        git(self.repo, "worktree", "add", "-q", "-b", "feature/w", side, "main~1")
        self.commit(side, "w.txt", "worktree work")
        decision, reason = self.hook(f"{PUSH} origin HEAD:main", cwd=side)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("證據缺", reason)
        self.assertIn("push 前先跑", reason)

    def test_destination_without_local_branch_and_snapshot_is_denied(self):
        git(self.repo, "push", "-q", "origin", "main~1:refs/heads/online")
        git(self.repo, "fetch", "-q", "origin")
        self.assertDeniedByPushPlan(f"{PUSH} origin main:online", "push 前先跑", "--branch online", branch="online")

    def test_destination_without_local_branch_but_with_snapshot_asks_with_commit_list(self):
        git(self.repo, "push", "-q", "origin", "main~1:refs/heads/online")
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "branch", "online", "main")
        self.snapshot("online")
        git(self.repo, "update-ref", "-d", "refs/heads/online")
        reason = self.assertPushDenied(f"{PUSH} origin main:online", "無法判定", self.snapshot_hint("online"),
                                       "目的端沒有本地分支")
        self.assertIn(git(self.repo, "log", "-1", "--format=%h %s", "main"), reason)

    def test_hash_other_than_local_destination_without_snapshot_is_denied(self):
        git(self.repo, "push", "-q", "origin", "main~1:refs/heads/online")
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "branch", "online", "main~1")
        self.assertDeniedByPushPlan(f"{PUSH} origin {self.head}:online", "push 前先跑", "--branch online",
                                    branch="online")

    def test_control_characters_in_subjects_are_escaped(self):
        self.commit(self.repo, "a.txt", "evil\x1b[31m subject")
        self.snapshot()
        reason = self.assertPushDenied(f"{PUSH} origin main", "證據齊", self.hash_push())
        self.assertNotIn("\x1b", reason)
        self.assertIn("evil\\x1b[31m subject", reason)

    def test_line_breaking_characters_cannot_forge_a_line(self):
        for evil in ("evil\rforged line", "evil\u2028forged line", "evil\x0bforged line", "evil\x85forged line"):
            self.commit(self.repo, "a.txt", evil)
        self.snapshot()
        reason = self.assertPushDenied(f"{PUSH} origin main", "證據齊", self.hash_push())
        for escaped in ("evil\\rforged", "evil\\u2028forged", "evil\\x0bforged", "evil\\x85forged"):
            self.assertIn(escaped, reason)
        self.assertFalse(any(line.startswith("forged") for line in LINE_BREAKS.split(reason)), reason)

    def tree_with_gate(self, script):
        tree = os.path.join(self.tmp, "tree")
        os.makedirs(os.path.join(tree, "hooks"))
        os.makedirs(os.path.join(tree, "bin"))
        guard = shutil.copy(GUARD, os.path.join(tree, "hooks"))
        shutil.copy(FILE_GUARD, os.path.join(tree, "hooks"))
        shutil.copy(os.path.join(ROOT, "hooks", "approval.py"), os.path.join(tree, "hooks"))
        shutil.copy(os.path.join(ROOT, "hooks", "push_command.py"), os.path.join(tree, "hooks"))
        shutil.copy(PUSH_PLAN, os.path.join(tree, "bin"))
        with open(os.path.join(tree, "bin", "gate-evidence"), "w") as f:
            f.write(script)
        return guard

    def hook_with(self, guard, cmd):
        payload = {"tool_input": {"command": cmd}, "cwd": self.repo}
        p = subprocess.run([sys.executable, guard], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env())
        spec = json.loads(p.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def test_gate_evidence_failure_still_runs_push_plan(self):
        guard = self.tree_with_gate("import time\n\ndef open_repo(path):\n    return path\n\n\n"
                                    "def is_mvp(repo, commit):\n    return False\n\n\n"
                                    "if __name__ == \"__main__\":\n    time.sleep(30)\n")
        decision, reason = self.hook_with(guard, f"{PUSH} origin main")
        self.assertEqual(decision, "deny", reason)
        self.assertIn("證據缺", reason)
        self.assertIn("push-plan snapshot", reason)

    def test_probe_timeout_reason_is_short_and_has_no_probe_source(self):
        guard = self.tree_with_gate("import time\ntime.sleep(30)\n")
        decision, reason = self.hook_with(guard, f"{PUSH} origin main")
        self.assertEqual(decision, "deny", reason)
        self.assertIn("無法判定", reason)
        self.assertIn("逾時", reason)
        self.assertNotIn("SourceFileLoader", reason)

    def test_probe_error_reason_is_truncated(self):
        guard = self.tree_with_gate("raise RuntimeError('x' * 5000)\n")
        decision, reason = self.hook_with(guard, f"{PUSH} origin main")
        self.assertEqual(decision, "deny", reason)
        self.assertIn("無法判定", reason)
        self.assertNotIn("x" * 300, reason)
        self.assertNotIn("SourceFileLoader", reason)

    def test_other_remote_than_snapshot_is_denied(self):
        other = os.path.join(self.tmp, "other.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        git(self.repo, "remote", "add", "other", other)
        git(self.repo, "push", "-q", "other", "main~1:refs/heads/main")
        git(self.repo, "fetch", "-q", "other")
        self.snapshot()
        self.assertPushDenied(f"{PUSH} other main", "證據缺", REPORT_DIFF_FIRST, "快照=origin 本次=other")

    def test_tag_destination_asks(self):
        git(self.repo, "tag", "v1")
        self.assertPushPlanAsks(f"{PUSH} origin v1", "不是可比對的分支", branch="v1")

    def test_refs_outside_heads_ask(self):
        self.assertPushPlanAsks(f"{PUSH} origin main:refs/tags/v2", "不是可比對的分支", branch="refs/tags/v2")

    def test_new_branch_without_tracking_ref_asks(self):
        git(self.repo, "branch", "newb")
        self.assertPushPlanAsks(f"{PUSH} origin newb", "新分支或首推", branch="newb")

    def test_nothing_to_push_skips_push_plan(self):
        git(self.repo, "reset", "-q", "--hard", "origin/main")
        self.assertNotBlockedByPushPlan(f"{PUSH} origin main")

    def test_mvp_repo_skips_push_plan(self):
        self.commit(self.repo, "CLAUDE.md", "stage: mvp")
        self.assertNotBlockedByPushPlan(f"{PUSH} origin main")

    def test_missing_remote_asks(self):
        self.assertPushPlanAsks(PUSH, "沒指定 remote")

    def test_unresolvable_src_asks(self):
        self.snapshot()
        self.assertPushPlanAsks(f"{PUSH} origin nosuchref:main", "push-plan 無法判定")

    def test_snapshot_of_another_repo_with_the_same_name_asks(self):
        twin_root = os.path.join(self.tmp, "twin")
        twin = os.path.join(twin_root, self.repo_name)
        os.makedirs(twin_root)
        subprocess.run(["git", "clone", "-q", self.bare, twin], check=True, capture_output=True)
        self.commit(twin, "t.txt", "twin pending")
        self.snapshot(repo=twin)
        self.assertPushPlanAsks(f"{PUSH} origin main", "快照 repo 與主 checkout 不一致")

    def test_slow_git_asks_within_budget(self):
        self.snapshot()
        self.slow_git(2)
        decision, reason = self.hook(f"{PUSH} origin main")
        self.assertEqual(decision, "deny", reason)
        self.assertIn("無法判定", reason)
        self.assertLess(self.elapsed, 9)

    def test_suggested_command_from_snapshot_passes_the_gate(self):
        p = self.cli(PUSH_PLAN, "snapshot", "--repo", self.repo, "--branch", "main", "--no-fetch")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        suggested = p.stdout.strip().split("\n")[-1]
        self.assertEqual(suggested, self.hash_push().split("! ", 1)[1])
        self.assertNotBlockedByPushPlan(suggested)
        self.assertIn("快照一致（main）", self.hook(suggested, cwd=self.tmp)[1])

    def commit_on_branch(self, branch):
        side = os.path.join(self.tmp, "side-" + branch.replace("/", "_"))
        git(self.repo, "worktree", "add", "-q", side, branch)
        self.commit(side, "s.txt", "side work")


class PushPlanGateWithSpacedPath(PushPlanGate):
    repo_name = "my app"


class PushShapeCase(GateCase):
    def setUp(self):
        super().setUp()
        self.head = self.commit(self.repo, "a.txt", "pending")

    def shaped(self, dst, src=None, repo=None):
        return f"git -C {repo or self.repo} {PUSH.split()[1]} origin {src or self.head}:{dst}"

    def assertAllowed(self, cmd, cwd=None, guard=GUARD):
        self.assertEqual(self.bash_hook(cmd, cwd, guard), ("allow", ""), cmd)

    def assertProduction(self, cmd, cwd=None, guard=GUARD):
        decision, reason = self.bash_hook(cmd, cwd, guard)
        self.assertEqual(decision, "deny", (cmd, reason))
        return reason

    def assertProductionHeadline(self, cmd, cwd=None, guard=GUARD):
        reason = self.assertProduction(cmd, cwd, guard)
        self.assertTrue(reason.split("\n")[0].startswith(PUSH_HEADLINE.split("（")[0] + "（"), (cmd, reason))
        return reason

    def with_remote_url(self, url):
        git(self.repo, "remote", "set-url", "origin", url)

    def add_migration(self):
        os.makedirs(os.path.join(self.repo, "db", "migrations"), exist_ok=True)
        self.head = self.commit(self.repo, "db/migrations/1.sql", "create table x")

    def track(self, branch):
        git(self.repo, PUSH.split()[1], "-q", "origin", f"main~1:refs/heads/{branch}")
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "branch", "-f", branch, "main")

    def snapshot(self, branch):
        p = self.cli(PUSH_PLAN, "snapshot", "--repo", self.repo, "--branch", branch, "--no-fetch")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def guard_tree(self, targets):
        shutil.rmtree(os.path.join(self.tmp, "guard-tree"), ignore_errors=True)
        return guard_tree(self.tmp, targets)

    def clone_as(self, name, url):
        clone = os.path.join(self.tmp, name)
        subprocess.run(["git", "clone", "-q", self.bare, clone], check=True, capture_output=True)
        git(clone, "remote", "set-url", "origin", url)
        return clone, self.commit(clone, "w.txt", "listed work")

    def failing_get_url(self):
        fake_bin = os.path.join(self.tmp, "fake-bin")
        os.makedirs(fake_bin, exist_ok=True)
        fake = os.path.join(fake_bin, "git")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" get-url "*) exit 128;; esac\nexec {REAL_GIT} "$@"\n')
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        self.extra_env = {"PATH": fake_bin + os.pathsep + os.environ["PATH"]}


class TestSiteGate(FeatureBranchCase):
    TARGETS = '{"branch_patterns": ["prod", "*-prod"], "remotes": {}}'

    def setUp(self):
        super().setUp()
        self.write_config('{"commands":[{"name":"ok","cmd":"true"}],"protected_branches":["online","dev"]}')
        git(self.repo, "checkout", "-q", "-b", "online")
        self.commit(self.repo, "t.txt", "test site only")
        git(self.repo, PUSH.split()[1], "-q", "origin", "online")
        self.use_policy(self.policy(self.bare))

    def policy(self, bare, test="online", **extra):
        return json.dumps({"repos": {local_remote_key(bare): {"test": test, "prod": "m5-prod", "forbidden_bases": [test], **extra}}})

    def e2e_row(self, tree_of, kind, detail):
        folder = os.path.join(self.tmp, "evidence", os.path.basename(self.repo))
        with open(os.path.join(folder, "e2e.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"tree": git(self.repo, "rev-parse", tree_of + "^{tree}"), "kind": kind, "detail": detail}) + "\n")

    def test_test_site_with_a_regression_group_needs_its_run(self):
        self.merged()
        self.use_policy(self.policy(self.bare, regression="app-regression"))
        self.assertDenied(self.push_cmd(), "沒有 verify-run 通過紀錄")
        self.record(self.repo)
        self.assertDenied(self.push_cmd(), "沒有回歸組 app-regression 的通過紀錄", "e2e-run --repo")
        self.assertDenied(f"{PUSH} origin online", "沒有回歸組 app-regression 的通過紀錄")
        self.e2e_row("HEAD", "run", "app-other http://127.0.0.1 expected=1")
        self.e2e_row("HEAD~1", "run", "app-regression http://127.0.0.1 expected=1")
        self.assertDenied(self.push_cmd(), "沒有回歸組")
        self.e2e_row("HEAD", "run", "app-regression http://127.0.0.1 expected=1")
        self.assertAllowed(self.push_cmd())
        self.assertAllowed(self.push_cmd("feature/x", "feature/x"))

    def test_regression_without_a_verify_config_denies(self):
        self.merged()
        self.use_policy(self.policy(self.bare, regression="app-regression"))
        os.remove(self.config_path())
        self.assertDenied(self.push_cmd(), "要求回歸組 app-regression", "找不到這個 repo 的 verify.json")

    def test_malformed_regression_name_denies(self):
        self.merged()
        self.record(self.repo)
        for name in ("", "../x", 1, ["x"], None):
            self.use_policy(self.policy(self.bare, regression=name))
            self.assertDenied(self.push_cmd(), "測試站閘門無法判定")

    def use_policy(self, policy):
        shutil.rmtree(os.path.join(self.tmp, "guard-tree"), ignore_errors=True)
        self.guard = guard_tree(self.tmp, self.TARGETS, policy)

    def merge_cmd(self, *flags):
        return " ".join(["git", "-C", self.repo, "merge", *(flags or ("--no-ff",)), "-m", "msg", "feature/x"])

    def push_cmd(self, dst="online", src=None):
        return f"git -C {self.repo} {PUSH.split()[1]} origin {src or git(self.repo, 'rev-parse', 'HEAD')}:{dst}"

    def merged(self):
        self.record(self.wt)
        git(self.repo, "merge", "-q", "--no-ff", "-m", "msg", "feature/x")

    def assertAllowed(self, cmd):
        self.assertEqual(self.hook(cmd, cwd=self.tmp), ("allow", ""), cmd)

    def assertMergeAsks(self, cmd):
        decision, reason = self.hook(cmd, cwd=self.tmp)
        self.assertEqual(decision, "ask", (cmd, reason))

    def assertDenied(self, cmd, *words):
        decision, reason = self.bash_hook(cmd, guard=self.guard)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertNotIn("核准碼", reason)
        for word in words:
            self.assertIn(word, reason, cmd)

    def test_recorded_branch_merges_into_the_test_site_without_asking(self):
        self.record(self.wt)
        for flags in (("--no-ff",), ("--no-ff", "--no-edit"), ("--no-edit",)):
            self.assertAllowed(self.merge_cmd(*flags))

    def test_unrecorded_branch_still_cannot_merge_into_the_test_site(self):
        self.assertDenied(self.merge_cmd(), "沒有 verify-run 通過紀錄")

    def test_merge_commits_on_other_protected_branches_still_ask(self):
        self.record(self.wt)
        git(self.repo, "checkout", "-q", "-b", "dev")
        for flag in ("--no-ff", "--no-edit"):
            self.assertMergeAsks(self.merge_cmd(flag))

    def test_merge_asks_when_the_policy_or_remote_cannot_be_read(self):
        self.record(self.wt)
        for policy in ("{", "{}", '{"repos": []}', '{"repos": {"h/x": {"prod": "p"}}}', '{"repos": {"h/x": {"test": 1}}}'):
            self.use_policy(policy)
            self.assertMergeAsks(self.merge_cmd())
        os.remove(os.path.join(os.path.dirname(self.guard), "branch_policy.json"))
        self.assertMergeAsks(self.merge_cmd())
        self.use_policy(self.policy(self.bare))
        git(self.repo, "remote", "remove", "origin")
        self.assertMergeAsks(self.merge_cmd())

    def test_merged_version_must_be_verified_before_it_reaches_the_test_site(self):
        self.merged()
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertDenied(self.push_cmd(), head, "online", "verify-run --repo", "--record", "請大腦先在要推的版本上跑完整驗收")
        self.record(self.repo)
        for src in (head, "online", "HEAD"):
            self.assertAllowed(self.push_cmd(src=src))

    def test_every_site_test_line_needs_a_record(self):
        self.merged()
        sites = {"m5": {"test": "online", "prod": "m5-prod"}, "m8": {"test": "m8-online", "prod": "m8-prod"}, "m9": {"test": None, "prod": "m9-prod"}}
        self.assertAllowed(self.push_cmd("m8-online"))
        self.use_policy(self.policy(self.bare, sites=sites))
        for dst in ("online", "m8-online", "M8-Online"):
            self.assertDenied(self.push_cmd(dst), "測試站閘門")
        self.record(self.repo)
        self.assertAllowed(self.push_cmd("m8-online"))
        for broken in ([], {}, {"m8": "x"}, {"m8": {"test": 1}}, {"m8": {"prod": "m8-prod"}}, {"m8": {"test": ""}},
                       {"m8": {"test": "m8-online "}}, None):
            self.use_policy(self.policy(self.bare, sites=broken))
            self.assertDenied(self.push_cmd("m8-online"), "測試站閘門無法判定")

    def test_other_site_test_line_is_protected_like_the_default_one(self):
        sites = {"m5": {"test": "online", "prod": "m5-prod"}, "m8": {"test": "m8-online", "prod": "m8-prod"}}
        self.use_policy(self.policy(self.bare, sites=sites))
        git(self.repo, "checkout", "-q", "-b", "m8-online")
        self.assertDenied(self.merge_cmd(), "沒有 verify-run 通過紀錄")
        self.record(self.wt)
        self.assertAllowed(self.merge_cmd())
        git(self.repo, "checkout", "-q", "-b", "scratch")
        self.assertAllowed(self.merge_cmd())

    def test_other_site_test_line_stays_open_when_the_default_one_is_open(self):
        self.write_config('{"commands":[{"name":"ok","cmd":"true"}],"protected_branches":["dev"]}')
        self.use_policy(self.policy(self.bare, sites={"m8": {"test": "m8-online", "prod": "m8-prod"}}))
        git(self.repo, "checkout", "-q", "-b", "m8-online")
        self.assertAllowed(self.merge_cmd())

    def test_a_commit_added_after_verification_is_denied(self):
        self.merged()
        self.record(self.repo)
        self.commit(self.repo, "late.txt", "late")
        self.assertDenied(self.push_cmd(), "沒有 verify-run 通過紀錄")

    def test_feature_branch_needs_no_record(self):
        self.assertAllowed(self.push_cmd("feature/x", "feature/x"))

    def test_test_site_is_matched_by_every_push_url_and_any_letter_case(self):
        self.merged()
        self.assertDenied(self.push_cmd("Online"), "測試站閘門")
        other = os.path.join(self.tmp, "other.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        git(self.repo, "remote", "set-url", "--add", "--push", "origin", other)
        self.assertAllowed(self.push_cmd())
        git(self.repo, "remote", "set-url", "--add", "--push", "origin", self.bare)
        self.assertDenied(self.push_cmd(), "測試站閘門")

    def test_repo_without_verify_config_or_policy_is_not_checked(self):
        self.merged()
        self.use_policy(self.policy(os.path.join(self.tmp, "elsewhere.git")))
        self.assertAllowed(self.push_cmd())
        self.use_policy(self.policy(self.bare))
        os.remove(self.config_path())
        self.assertAllowed(self.push_cmd())

    def test_unreadable_policy_or_record_denies(self):
        self.merged()
        self.record(self.repo)
        self.use_policy("{")
        self.assertDenied(self.push_cmd(), "測試站閘門無法判定")
        self.use_policy(self.policy(self.bare))
        with open(os.path.join(os.path.dirname(os.path.dirname(self.guard)), "bin", "verify-run"), "w") as f:
            f.write("import sys\nsys.exit(2)\n")
        self.assertDenied(self.push_cmd(), "測試站閘門無法判定")

    def test_missing_migration_evidence_is_reported_with_the_missing_record(self):
        os.makedirs(os.path.join(self.repo, "db", "migrations"))
        self.commit(self.repo, "db/migrations/1.sql", "create table x")
        self.assertDenied(self.push_cmd(), "db/migrations/1.sql", "測試站閘門", EVIDENCE_FIRST)

    def test_other_push_shapes_need_the_record_before_offering_a_question(self):
        self.merged()
        head = git(self.repo, "rev-parse", "HEAD")
        p = self.cli(PUSH_PLAN, "snapshot", "--repo", self.repo, "--branch", "online", "--no-fetch")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        in_repo, push = f"git -C {self.repo} {PUSH.split()[1]}", PUSH
        commands = (f"{in_repo} origin online", f"{push} origin online", f"cd {self.repo} && {push} origin {head}:online",
                    f"{in_repo} -u origin online:online", f"{push} origin HEAD", f"{push} origin",
                    f"{in_repo} origin {head}:refs/heads/online")
        for cmd in commands:
            self.assertDenied(cmd, "測試站閘門", "請大腦先在要推的版本上跑完整驗收")
        self.record(self.repo)
        for cmd in commands:
            decision, reason = self.bash_hook(cmd, guard=self.guard)
            self.assertEqual(decision, "deny", (cmd, reason))
            self.assertNotIn("測試站閘門", reason, cmd)
        self.assertIn("核准碼", self.bash_hook(commands[0], guard=self.guard)[1])

    def test_unreadable_policy_makes_production_pushes_unapprovable(self):
        self.merged()
        self.record(self.repo)
        self.use_policy("{")
        self.assertDenied(f"{PUSH} origin online", "測試站閘門無法判定")

    def test_production_branch_is_not_loosened(self):
        self.merged()
        self.record(self.repo)
        self.assertEqual(self.bash_hook(self.push_cmd("m5-prod"), guard=self.guard)[0], "deny")


class ProductionPushGate(PushShapeCase):
    PERMISSIVE = '{"branch_patterns": [], "remotes": {}}'
    WEDDING = "github.com/mike504110403/wedding"
    DRAW_API = "kabo/lottory/drawing-center/api"
    MAIN_ONLY = ("github.com/kay5124/RushPay", "159.138.24.198/apollo/tgbot_admin", "159.138.24.198/apollo/tgbot_front",
                 "git.dnspod8.com/secretcard/backend/secret-card-system",
                 "git.dnspod8.com/kabo/lottory/backend/m6-member-scraper", "git.dnspod8.com/kabo/lottory/line-entry",
                 "git.dnspod8.com/apollo/m6_web", "git.dnspod8.com/kabo/lottory/frontend/backend",
                 "git.dnspod8.com/kabo/lottory/frontend/frontend",
                 *(f"git.dnspod8.com/kabo/lottory/backend/{name}" for name in ("lottery-platform", "game-core", "game-hub-v2", "forever")))

    def test_nonprod_push_with_complete_evidence_is_allowed(self):
        for dst in ("dev", "main", "feature-x", "release/1.2", "online"):
            self.assertAllowed(self.shaped(dst))
        self.assertAllowed(f"cd {self.repo} && {self.shaped('feature-x', 'HEAD')}", cwd=self.tmp)

    def test_nonprod_push_actually_lands_on_the_bare_remote(self):
        git(self.repo, PUSH.split()[1], "-q", "origin", "main~1:refs/heads/dev")
        cmd = self.shaped("dev")
        self.assertAllowed(cmd)
        subprocess.run(shlex.split(cmd), check=True, capture_output=True)
        self.assertEqual(git(self.bare, "rev-parse", "refs/heads/dev"), self.head)

    def test_nonprod_push_with_missing_evidence_is_denied_without_question(self):
        self.add_migration()
        for cmd in (self.shaped("dev"), f"cd {self.repo} && {self.shaped('feature-x', 'HEAD')}"):
            decision, reason = self.bash_hook(cmd)
            self.assertEqual(decision, "deny", reason)
            self.assertIn("證據缺", reason.split("\n")[0], cmd)
            self.assertEqual(reason.split("\n")[1], EVIDENCE_FIRST, cmd)
            self.assertIn("db/migrations/1.sql", reason, cmd)
            self.assertNotIn("核准碼", reason, cmd)
            self.assertNotIn("push-plan", reason, cmd)

    def test_nonprod_push_with_undecidable_evidence_is_denied_without_question(self):
        guard = self.guard_tree('{"branch_patterns": ["prod"], "remotes": {}}')
        with open(os.path.join(os.path.dirname(os.path.dirname(guard)), "bin", "gate-evidence"), "w") as f:
            f.write("import sys\nsys.exit(2)\n")
        reason = self.assertProduction(self.shaped("dev"), guard=guard)
        self.assertIn("無法判定", reason.split("\n")[0])
        self.assertEqual(reason.split("\n")[1], EVIDENCE_FIRST)
        self.assertNotIn("核准碼", reason)

    def driven_hook(self, mode, cmd):
        driver = os.path.join(self.tmp, "gate_driver.py")
        calls = os.path.join(self.tmp, "calls.json")
        with open(driver, "w", encoding="utf-8") as f:
            f.write(GATE_DRIVER)
        payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo,
                   "transcript_path": os.path.join(self.tmp, "t.jsonl")}
        p = subprocess.run([sys.executable, driver], input=json.dumps(payload), capture_output=True, text=True,
                           env=dict(self.env(), GUARD=GUARD, MODE=mode, CALLS=calls))
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(calls, encoding="utf-8") as f:
            recorded = json.load(f)
        if not p.stdout.strip():
            return "allow", "", recorded
        spec = json.loads(p.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"], recorded

    def assertGateUndecided(self, mode, next_step, cause):
        decision, reason, _ = self.driven_hook(mode, self.shaped("dev"))
        lines = reason.split("\n")
        self.assertEqual(decision, "deny", reason)
        self.assertIn("非正式", lines[0])
        self.assertIn("無法判定", lines[0])
        self.assertEqual(lines[1], next_step)
        self.assertTrue(any(line.startswith(cause) for line in lines[2:]), reason)
        self.assertNotIn("核准碼", reason)

    def test_nonprod_push_with_gate_evidence_timeout_asks_to_retry(self):
        self.assertGateUndecided("timeout", GATE_TIMEOUT_RETRY, "gate-evidence 無法判定（子行程逾時（")

    def test_nonprod_push_with_exhausted_budget_asks_to_retry(self):
        self.assertGateUndecided("budget", GATE_TIMEOUT_RETRY, "gate-evidence 無法判定（BudgetExhausted: hook 時間預算剩")

    def test_nonprod_push_with_other_gate_evidence_error_keeps_the_evidence_next_step(self):
        self.assertGateUndecided("oserror", EVIDENCE_FIRST, "gate-evidence 無法判定（OSError: x）")

    def test_nonprod_gate_evidence_gets_the_remaining_budget_while_other_children_keep_the_cap(self):
        decision, reason, calls = self.driven_hook("record", self.shaped("dev"))
        self.assertEqual((decision, reason), ("allow", ""))
        gate = [c["timeout"] for c in calls if c["gate"]]
        others = [c["timeout"] for c in calls if not c["gate"]]
        self.assertEqual(len(gate), 1)
        self.assertGreater(gate[0], 3)
        self.assertTrue(others)
        self.assertLessEqual(max(others), 3)

    def test_production_gate_evidence_keeps_the_per_call_cap(self):
        _, _, calls = self.driven_hook("record", self.shaped("prod"))
        gate = [c["timeout"] for c in calls if c["gate"]]
        self.assertEqual(len(gate), 1)
        self.assertLessEqual(gate[0], 3)

    def test_production_branches_need_a_snapshot_and_offer_a_question(self):
        for dst in ("prod", "m5-prod", "x-prod", "production"):
            self.track(dst)
            reason = self.assertProduction(self.shaped(dst))
            self.assertIn("證據缺", reason.split("\n")[0], dst)
            self.assertIn(f"snapshot --repo {self.repo} --branch {dst}", reason, dst)
            self.assertNotIn("核准碼", reason, dst)
            self.snapshot(dst)
            reason = self.assertProduction(self.shaped(dst))
            self.assertIn("證據齊", reason.split("\n")[0], dst)
            self.assertIn("核准碼", reason, dst)

    def test_production_branches_match_without_case(self):
        for dst in ("Prod", "M5-PROD", "X-Prod", "PRODUCTION"):
            self.assertProduction(self.shaped(dst))

    def test_shapes_outside_the_whitelist_take_the_production_path(self):
        r, verb = self.repo, PUSH.split()[1]
        git(r, "tag", "release")
        git(r, "config", "remote.mirrored.url", self.bare)
        git(r, "config", "remote.mirrored.mirror", "false")
        for cmd in (PUSH, f"{PUSH} origin", f"{PUSH} origin HEAD", f"{PUSH} origin head", f"{PUSH} origin dev",
                    f"git -C {r} branch -m m5-prod && git -C {r} {verb} origin HEAD:dev",
                    f"git -C {r} config push.default upstream && git -C {r} {verb}",
                    f"git -C {r} {verb} origin HEAD:dev HEAD:feature-y", f"git -C {r} {verb} origin HEAD:refs/heads/dev",
                    f"git -C {r} {verb} origin HEAD:heads/dev", f"git -C {r} {verb} origin HEAD:HEAD",
                    f"git -C {r} {verb} origin HEAD:release", f"git -C {r} {verb} {self.bare} HEAD:dev",
                    f"git -C {r} {verb} example.com:x.git HEAD:dev", f"git -C {r} {verb} nosuch HEAD:dev",
                    f"git -C {r} {verb} mirrored HEAD:dev", f"git -C {r} {verb} -u origin HEAD:dev",
                    f"git -C {r} {verb} --no-verify origin HEAD:dev", f"git -C {r} {verb} origin HEAD:dev && echo ok",
                    f"git -C {r} {verb} origin HEAD:-dev", f"git -C {r} {verb} origin HEAD:dev/../prod",
                    f"git -C {r} {verb} origin HEAD:dev//x", f"git -C {r} {verb} origin HEAD:/dev",
                    f"git  -C {r} {verb} origin HEAD:dev", f"git -C app {verb} origin HEAD:dev",
                    f"git -C ~/{os.path.relpath(r, self.tmp)} {verb} origin HEAD:dev",
                    f"git -C {r} {verb} 'origin' HEAD:dev", f"git -C {r} {verb} origin HEAD:dev # x"):
            self.assertProductionHeadline(cmd, cwd=self.tmp if "-C app" in cmd else None)

    def test_a_shape_outside_the_whitelist_offers_a_question_once_the_snapshot_matches(self):
        cmd = f"git -C {self.repo} {PUSH.split()[1]} -u origin dev"
        self.track("dev")
        self.snapshot("dev")
        reason = self.assertProductionHeadline(cmd)
        self.assertEqual(reason.split("\n")[0], PUSH_HEADLINE.format("證據齊"), reason)
        self.assertIn("核准碼", reason)

    def test_listed_remote_main_is_production_under_any_directory_name_and_from_a_linked_worktree(self):
        listed, head = self.clone_as("renamed-checkout", f"https://git.dnspod8.com/{self.DRAW_API}.git")
        self.assertProduction(self.shaped("main", head, listed))
        self.assertAllowed(self.shaped("dev", head, listed))
        wt = os.path.join(self.tmp, "wt-of-listed")
        git(listed, "worktree", "add", "-q", "-b", "feature/w", wt)
        self.assertProduction(self.shaped("main", "HEAD", wt))

    def test_directory_names_do_not_decide_production(self):
        for name in ("wedding-invite", "draw-center"):
            wt = os.path.join(self.tmp, name)
            git(self.repo, "worktree", "add", "-q", "-b", f"feature/{name}", wt)
            self.assertAllowed(self.shaped("main", "HEAD", wt))

    def test_pushurl_to_a_listed_remote_is_production(self):
        git(self.repo, "config", "remote.origin.pushurl", f"git@git.dnspod8.com:{self.DRAW_API}.git")
        self.assertProduction(self.shaped("main"))
        self.assertAllowed(self.shaped("dev"))

    def test_any_of_several_push_urls_counts(self):
        git(self.repo, "config", "--add", "remote.origin.pushurl", self.bare)
        git(self.repo, "config", "--add", "remote.origin.pushurl", f"https://{self.WEDDING}")
        self.assertProduction(self.shaped("main"))

    def test_push_instead_of_rewriting_to_a_listed_remote_is_production(self):
        git(self.repo, "config", f"url.https://git.dnspod8.com/{self.DRAW_API}.git.pushInsteadOf", self.bare)
        self.assertProduction(self.shaped("main"))
        self.assertAllowed(self.shaped("dev"))

    def test_url_forms_and_case_of_the_same_remote_are_production(self):
        path = self.DRAW_API
        for index, url in enumerate((f"git@git.dnspod8.com:{path}.git", f"git.dnspod8.com:{path}",
                                     f"https://git.dnspod8.com/{path}", f"https://git.dnspod8.com/{path}.git/",
                                     f"ssh://git@git.dnspod8.com:22/{path}.git", f"git://git.dnspod8.com/{path}.git",
                                     f"http://deploy@git.dnspod8.com:8080/{path}.git",
                                     f"HTTPS://Git.Dnspod8.COM/{path.upper()}.GIT", f"git@GIT.dnspod8.com:{path.title()}")):
            listed, head = self.clone_as(f"form-{index}", url)
            self.assertProduction(self.shaped("main", head, listed))
            self.assertAllowed(self.shaped("dev", head, listed))

    def test_host_aliases_ips_and_other_domains_are_matched_by_path(self):
        for index, url in enumerate((f"prodalias:{self.DRAW_API}.git", f"git@10.1.2.3:{self.DRAW_API}.git",
                                     f"https://mirror.example.net/{self.DRAW_API}", f"ssh://prodalias/{self.DRAW_API}",
                                     f"https://10.1.2.3:8443/{self.DRAW_API}.git/")):
            listed, head = self.clone_as(f"alias-{index}", url)
            self.assertProduction(self.shaped("main", head, listed))
            self.assertAllowed(self.shaped("dev", head, listed))

    def test_a_different_path_is_not_a_listed_remote(self):
        for index, url in enumerate((f"git@git.dnspod8.com:{self.DRAW_API}-test.git",
                                     f"https://git.dnspod8.com/x/{self.DRAW_API}",
                                     f"https://git.dnspod8.com/{self.DRAW_API.rsplit('/', 1)[0]}")):
            other, head = self.clone_as(f"other-{index}", url)
            self.assertAllowed(self.shaped("main", head, other))

    def test_the_wedding_repo_is_production_on_every_branch(self):
        path = self.WEDDING.split("/", 1)[1]
        for index, url in enumerate((f"https://{self.WEDDING}.git", f"git@github.com:{path}.git")):
            listed, head = self.clone_as(f"wedding-{index}", url)
            for dst in ("main", "feature-x", "dev"):
                self.assertProduction(self.shaped(dst, head, listed))

    def test_urls_outside_the_strict_grammar_are_production_on_any_branch(self):
        base = "https://git.dnspod8.com/kabo/lottory/drawing-center"
        for url in (f"https::{base}/api.git", f"{base}/x/../api.git", f"{base}/./api.git", f"{base}/api.git/.",
                    f"{base}/ap%69.git", f"{base}//api.git", f"{base}/api.git?x=1", f"{base}/api.git#x",
                    f"{base}/api .git", f"{base}/api\\x.git", "https://user:token@git.dnspod8.com/kabo/api.git",
                    "ftp://git.dnspod8.com/kabo/api.git", "ext::sh -c touch% /tmp/x", "git@github.com:/kabo/api.git",
                    "git@github.com://kabo/api.git", "git.dnspod8.com:kabo/../api.git", "https://git.dnspod8.com/",
                    "https://[::1]/kabo/api.git", "relative/origin.git", "./origin.git", "../origin.git", "~/origin.git",
                    f"file://localhost{self.bare}", f"file://host{self.bare}", f"file:{self.bare}",
                    f"{self.tmp}/ori%67in.git", f"file://{self.tmp}/ori%67in.git", f"{self.bare} ",
                    f"{self.tmp}/x::origin.git", f"{self.bare}?x", f"{self.bare}#x", f"{self.tmp}\\origin.git"):
            self.with_remote_url(url)
            self.assertProduction(self.shaped("dev"))

    def test_control_characters_in_push_urls_are_production_on_any_branch(self):
        for separator in ("\n", "\r", "\x7f"):
            hidden = os.path.join(self.tmp, "a") + separator + self.bare
            git(self.repo, "config", "remote.origin.url", hidden)
            self.assertProductionHeadline(self.shaped("dev"))
            git(self.repo, "config", "remote.origin.url", self.bare)
            git(self.repo, "config", "remote.origin.pushurl", hidden)
            self.assertProductionHeadline(self.shaped("dev"))
            git(self.repo, "config", "--unset", "remote.origin.pushurl")
            self.assertAllowed(self.shaped("dev"))

    def test_pushes_that_may_recurse_into_submodules_are_production(self):
        for key, value in (("submodule.recurse", "true"), ("submodule.recurse", "1"),
                           ("push.recurseSubmodules", "on-demand"), ("push.recurseSubmodules", "check"),
                           ("push.recurseSubmodules", "only")):
            git(self.repo, "config", key, value)
            self.assertProductionHeadline(self.shaped("dev"))
            git(self.repo, "config", "--unset", key)

    def test_disabled_submodule_recursion_keeps_the_nonprod_verdict(self):
        for key, value in (("push.recurseSubmodules", "no"), ("push.recurseSubmodules", "NO"),
                           ("push.recurseSubmodules", "false"), ("submodule.recurse", "false"), ("submodule.recurse", "No")):
            git(self.repo, "config", key, value)
            self.assertAllowed(self.shaped("dev"))
            git(self.repo, "config", "--unset", key)

    def test_a_local_directory_holding_a_gitfile_is_production_on_any_branch(self):
        gitfile_dir = os.path.join(self.tmp, "pointer")
        os.makedirs(gitfile_dir)
        with open(os.path.join(gitfile_dir, ".git"), "w", encoding="utf-8") as f:
            f.write(f"gitdir: {self.bare}\n")
        wt = os.path.join(self.tmp, "bare-wt")
        git(self.bare, "worktree", "add", "-q", wt, "-b", "side", "main")
        for url in (gitfile_dir, "file://" + gitfile_dir, wt):
            self.with_remote_url(url)
            self.assertProduction(self.shaped("dev"))

    def test_strict_urls_of_other_repos_are_not_production(self):
        for url in ("https://github.com/someone/else.git", "git@github.com:someone/else.git",
                    "ssh://git@github.com:22/someone/else.git", "https://git.dnspod8.com/kabo/lottory/x.git/",
                    "file://" + self.bare, self.bare + "/"):
            self.with_remote_url(url)
            self.assertAllowed(self.shaped("dev"))

    def test_local_paths_resolve_dot_dot_symlinks_and_suffixes(self):
        kabo = os.path.join(self.tmp, "kabo")
        prod = os.path.join(kabo, "prod.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", prod], check=True)
        git(self.repo, PUSH.split()[1], "-q", prod, "main~1:refs/heads/main")
        os.makedirs(os.path.join(kabo, "x"))
        os.symlink(prod, os.path.join(kabo, "alias.git"))
        key = local_remote_key(prod)
        self.assertEqual(key, "localhost/" + os.path.realpath(prod).lstrip("/").casefold().removesuffix(".git"))
        guard = self.guard_tree(json.dumps({"branch_patterns": [], "remotes": {key: ["main"]}}))
        module = load_guard(guard)
        self.assertEqual(module.prod_targets().remotes, {key.partition("/")[2]: ["main"]})
        self.assertIn(key.partition("/")[2], module.remote_paths(os.path.join(kabo, "alias.git")))
        for url in (prod, os.path.join(kabo, "x", "..", "prod.git"), "file://" + os.path.join(kabo, "x", "..", "prod.git"),
                    os.path.join(kabo, "alias.git"), os.path.join(kabo, "alias"), os.path.join(kabo, "prod"),
                    prod + "/", "file://" + os.path.join(kabo, "alias.git")):
            self.with_remote_url(url)
            self.assertProduction(self.shaped("main"), guard=guard)
            self.assertAllowed(self.shaped("dev"), guard=guard)

    def test_keys_with_the_same_path_merge_their_branches(self):
        guard = self.guard_tree(json.dumps({"branch_patterns": [],
                                            "remotes": {"github.com/a/b": ["main"], "gitlab.com/a/b": ["release"]}}))
        self.with_remote_url("https://example.com/a/b.git")
        for dst in ("main", "release"):
            self.assertProduction(self.shaped(dst), guard=guard)
        self.assertAllowed(self.shaped("dev"), guard=guard)

    def test_a_branch_pattern_hit_is_production_without_any_git_call(self):
        guard = load_guard(GUARD)

        def no_git(argv, budget):
            raise AssertionError(f"不該呼叫 {argv}")

        guard.run_cli = no_git
        for dst in ("prod", "M5-PROD", "x-prod"):
            self.assertFalse(guard.nonprod_push(self.shaped(dst), guard.Budget(guard.GATE_BUDGET)), dst)
        with self.assertRaises(AssertionError):
            guard.nonprod_push(self.shaped("dev"), guard.Budget(guard.GATE_BUDGET))

    def test_a_local_path_ending_in_a_listed_path_is_not_a_listed_remote(self):
        local = os.path.join(self.tmp, *self.DRAW_API.split("/")) + ".git"
        subprocess.run(["git", "clone", "-q", "--bare", self.bare, local], check=True, capture_output=True)
        git(self.repo, "remote", "set-url", "origin", local)
        self.assertAllowed(self.shaped("main"))

    def test_failing_remote_get_url_makes_the_push_production(self):
        self.assertAllowed(self.shaped("dev"))
        self.failing_get_url()
        self.assertProduction(self.shaped("dev"))

    def test_missing_or_broken_target_list_makes_every_push_production(self):
        for targets in (None, "{not json", '{"branch_patterns": "prod", "remotes": {}}', '{"remotes": {}}', "[]",
                        '{"branch_patterns": [], "remotes": {"x": "main"}}',
                        '{"branch_patterns": [], "repos": {}}'):
            guard = self.guard_tree(targets)
            self.assertProduction(self.shaped("dev"), guard=guard)

    def test_target_list_is_read_only_from_the_guard_directory(self):
        guard = self.guard_tree(self.PERMISSIVE)
        self.assertAllowed(self.shaped("prod"), guard=guard)
        with open(os.path.join(ROOT, "hooks", "prod_targets.json"), encoding="utf-8") as f:
            guard = self.guard_tree(f.read())
        for where in (os.path.join(self.tmp, ".claude", "hooks"), self.repo, os.path.join(self.tmp, "hooks")):
            os.makedirs(where, exist_ok=True)
            with open(os.path.join(where, "prod_targets.json"), "w", encoding="utf-8") as f:
                f.write(self.PERMISSIVE)
        self.extra_env = {"PROD_TARGETS": os.path.join(self.repo, "prod_targets.json"),
                          "CLAUDE_CONFIG_DIR": os.path.join(self.tmp, ".claude")}
        self.assertProduction(self.shaped("prod"), guard=guard)

    def test_listed_main_only_remotes_are_production_on_main_alone(self):
        for key in self.MAIN_ONLY:
            git(self.repo, "config", "remote.origin.pushurl", f"https://{key}.git")
            self.assertProduction(self.shaped("main"))
            self.assertAllowed(self.shaped("dev"))


class PushOptionGate(PushShapeCase):
    OPEN_MR = "-o merge_request.create -o merge_request.target=main"
    REMOVE_SOURCE_BRANCH = "merge_request.remove_source_branch"

    def with_options(self, options, dst, src=None):
        return f"git -C {self.repo} {PUSH.split()[1]} {options} origin {src or self.head}:{dst}"

    def test_whitelisted_merge_request_options_keep_the_nonprod_verdict(self):
        for options in (self.OPEN_MR, "-o merge_request.create", "--push-option=merge_request.create",
                        "--push-option=merge_request.target=release/1.2"):
            self.assertAllowed(self.with_options(options, "feature-x"))
        self.assertAllowed(f"git -C {self.repo} {PUSH.split()[1]} origin {self.head}:feature-x {self.OPEN_MR}")
        self.assertAllowed(f"cd {self.repo} && {self.with_options(self.OPEN_MR, 'feature-x', 'HEAD')}", cwd=self.tmp)

    def test_options_outside_the_whitelist_take_the_production_path(self):
        for options in ("-o merge_request.merge_when_pipeline_succeeds", "-o merge_request.title=x",
                        "-o merge_request.description=x", "-o merge_request.label=x", "-o ci.skip",
                        "--push-option merge_request.create", "-omerge_request.create", "-o merge_request.target=",
                        "-o merge_request.target=refs/heads/main", "-o merge_request.target=HEAD",
                        "--push-option=merge_request.create=x", "-o MERGE_REQUEST.CREATE",
                        "--push-opt=merge_request.create", "-o merge_request.create -o merge_request.title=x"):
            self.assertProductionHeadline(self.with_options(options, "feature-x"))
        self.assertProductionHeadline(f"git -C {self.repo} {PUSH.split()[1]} origin {self.head}:feature-x -o")

    def test_option_values_are_stripped_by_position_only(self):
        verb = PUSH.split()[1]
        for cmd in (f"git -C {self.repo} {verb} origin feature/a:feature/a merge_request.title=x:m5-prod",
                    f"git -C {self.repo} {verb} origin feature/a:feature/a merge_request.create:m5-prod",
                    f"git -C {self.repo} {verb} origin merge_request.create:m5-prod",
                    f"git -C {self.repo} {verb} -o merge_request.create merge_request.create:m5-prod",
                    f"git -C {self.repo} {verb} origin -- -o merge_request.create {self.head}:feature-x"):
            self.assertProductionHeadline(cmd)

    def test_options_do_not_change_the_production_verdict(self):
        self.track("m5-prod")
        cmd = self.with_options(self.OPEN_MR, "m5-prod")
        reason = self.assertProductionHeadline(cmd)
        self.assertIn("證據缺", reason.split("\n")[0])
        self.snapshot("m5-prod")
        reason = self.assertProductionHeadline(cmd)
        self.assertEqual(reason.split("\n")[0], PUSH_HEADLINE.format("證據齊"), reason)
        self.assertIn("核准碼", reason)
        self.assertNotIn("merge_request", reason.split("\n")[1])

    def test_options_do_not_change_the_evidence_check(self):
        self.add_migration()
        decision, reason = self.bash_hook(self.with_options(self.OPEN_MR, "feature-x"))
        self.assertEqual(decision, "deny", reason)
        self.assertEqual(reason.split("\n")[1], EVIDENCE_FIRST)
        self.assertNotIn("核准碼", reason)

    def test_removing_the_source_branch_is_refused_without_a_question(self):
        self.track("m5-prod")
        self.snapshot("m5-prod")
        verb = PUSH.split()[1]
        for options, dst in ((f"-o {self.REMOVE_SOURCE_BRANCH}", "feature-x"),
                             (f"--push-option={self.REMOVE_SOURCE_BRANCH}", "feature-x"),
                             (f"{self.OPEN_MR} -o {self.REMOVE_SOURCE_BRANCH}", "feature-x"),
                             (f"-o{self.REMOVE_SOURCE_BRANCH}", "feature-x"),
                             (f"-o {self.REMOVE_SOURCE_BRANCH}=true", "feature-x"),
                             (f"{self.OPEN_MR} -o {self.REMOVE_SOURCE_BRANCH}", "m5-prod")):
            for cmd in (self.with_options(options, dst),
                        f"cd {self.repo} && git {verb} {options} origin HEAD:{dst}"):
                decision, reason = self.bash_hook(cmd, self.tmp)
                self.assertEqual(decision, "deny", (cmd, reason))
                self.assertIn(self.REMOVE_SOURCE_BRANCH, reason.split("\n")[0], cmd)
                self.assertIn(f"不帶 {self.REMOVE_SOURCE_BRANCH}", reason.split("\n")[1], cmd)
                self.assertNotIn("push-plan snapshot", reason, cmd)
                self.assertNotIn("核准碼", reason, cmd)

    def test_configured_push_options_take_the_production_path(self):
        for value in ("merge_request.merge_when_pipeline_succeeds", "merge_request.create", ""):
            git(self.repo, "config", "push.pushOption", value)
            for cmd in (self.shaped("dev"), self.with_options(self.OPEN_MR, "feature-x")):
                self.assertProductionHeadline(cmd)
            git(self.repo, "config", "--unset-all", "push.pushOption")
        self.assertAllowed(self.shaped("dev"))


class OwnerReleaseGate(GateCase):
    TAG = "prod-2026-12-09.1"

    def setUp(self):
        super().setUp()
        with open(os.path.join(ROOT, "hooks", "prod_targets.json"), encoding="utf-8") as f:
            self.guard = guard_tree(self.tmp, f.read())
        git(self.repo, "-c", "tag.gpgsign=false", "tag", "-a", self.TAG, "-m", self.TAG, "main")
        git(self.repo, "tag", "light", "main")
        git(self.repo, "branch", "feature/a", "main")
        git(self.repo, PUSH.split()[1], "-q", "origin", "feature/a")

    def tag_push(self, name=TAG):
        return f"git -C {self.repo} {PUSH.split()[1]} origin refs/tags/{name}:refs/tags/{name}"

    def deletion(self, name="feature/a"):
        return f"git -C {self.repo} {PUSH.split()[1]} origin --delete {name}"

    def payload(self, cmd):
        return {"tool_name": "Bash", "tool_input": {"command": cmd, "description": "release"}, "cwd": self.repo,
                "transcript_path": os.path.join(self.tmp, "t.jsonl")}

    def prod_main_guard(self):
        targets = {"branch_patterns": ["prod"], "remotes": {local_remote_key(self.bare): ["main"]}}
        return guard_tree(os.path.join(self.tmp, "prod-main"), json.dumps(targets))

    def assertApprovalOffered(self, cmd, cwd=None, guard=None):
        decision, reason = self.bash_hook(cmd, cwd, guard or self.guard)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertEqual(reason.split("\n")[0], OWNER_RELEASE_HEADLINE, (cmd, reason))
        runs = cmd if cmd.startswith("cd /") else f"cd {shlex.quote(cwd or self.repo)} && {cmd}"
        self.assertEqual(reason.split("\n")[1], MIKE_RUNS + runs, (cmd, reason))
        self.assertIn("核准碼", reason, cmd)
        self.assertNotIn("push-plan snapshot", reason, cmd)

    def assertCurrentVerdict(self, cmd, cwd=None):
        decision, reason = self.bash_hook(cmd, cwd, self.guard)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertTrue(reason.startswith(PUSH_HEADLINE.split("（")[0] + "（"), (cmd, reason))
        self.assertNotIn(OWNER_RELEASES, reason, cmd)

    def test_release_tag_pushes_offer_a_question(self):
        for name in (self.TAG, "light", "v1", "prod-2026-12-09.7"):
            self.assertApprovalOffered(self.tag_push(name))
        self.assertApprovalOffered(f"cd {self.tmp} && {self.tag_push()}", cwd=self.tmp)
        self.assertEqual(git(self.bare, "tag", "--list"), "")

    def test_remote_branch_deletions_offer_a_question(self):
        for name in ("feature/a", "main", "nosuch"):
            self.assertApprovalOffered(self.deletion(name))
        self.assertApprovalOffered(f"cd {self.tmp} && {self.deletion()}", cwd=self.tmp)
        self.assertEqual(git(self.bare, "branch", "--list", "feature/a"), "feature/a")

    def test_deleting_a_production_branch_is_denied_without_question(self):
        guard = self.prod_main_guard()
        for name in ("main", "prod", "refs/heads/feature/a", "HEAD"):
            decision, reason = self.bash_hook(self.deletion(name), guard=guard)
            self.assertEqual(decision, "deny", (name, reason))
            self.assertEqual(reason.split("\n")[0], PROD_DELETE_HEADLINE, (name, reason))
            self.assertEqual(reason.split("\n")[1], MIKE_RUNS + f"cd {self.repo} && {self.deletion(name)}", name)
            self.assertNotIn(OWNER_RELEASES, reason, name)
            self.assertNotIn("核准碼", reason, name)
        self.assertApprovalOffered(self.deletion("feature/a"), guard=guard)
        self.assertApprovalOffered(self.tag_push(), guard=guard)

    def test_approved_release_pushes_are_allowed(self):
        for cmd in (self.tag_push(), self.deletion()):
            self.assertEqual(approve_offered(self.guard, self.payload(cmd), self.env()), ("allow", ""), cmd)
        decision, reason = approve_offered(self.prod_main_guard(), self.payload(self.deletion("main")), self.env())
        self.assertEqual(decision, "deny", reason)
        self.assertNotIn("核准碼", reason)

    def test_prefixed_or_wrapped_release_pushes_offer_no_question(self):
        for cmd in (self.tag_push(), self.deletion()):
            for prefixed in (f"X=1 {cmd}", f"nohup {cmd}"):
                decision, reason = self.bash_hook(prefixed, guard=self.guard)
                self.assertEqual(decision, "deny", (prefixed, reason))
                self.assertNotIn("核准碼", reason, prefixed)

    def test_tag_refusal_needs_no_policy_and_no_git_call_while_deletion_fails_closed(self):
        fake_bin = os.path.join(self.tmp, "fake-bin")
        os.makedirs(fake_bin)
        fake = os.path.join(fake_bin, "git")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nexit 128\n")
        os.chmod(fake, 0o755)
        self.extra_env = {"PATH": fake_bin + os.pathsep + os.environ["PATH"]}
        os.remove(os.path.join(os.path.dirname(self.guard), "branch_policy.json"))
        self.assertApprovalOffered(self.tag_push())
        decision, reason = self.bash_hook(self.deletion(), guard=self.guard)
        self.assertEqual(decision, "deny", reason)
        self.assertEqual(reason.split("\n")[0], PROD_DELETE_HEADLINE, reason)
        self.assertNotIn("核准碼", reason)

    def test_other_tag_and_deletion_shapes_keep_their_verdict(self):
        verb, tag, r = PUSH.split()[1], self.TAG, self.repo
        for cmd in (f"git -C {r} {verb} origin {tag}:{tag}", f"git -C {r} {verb} origin refs/tags/{tag}",
                    f"git -C {r} {verb} origin {tag}", f"git -C {r} {verb} origin refs/tags/{tag}:{tag}",
                    f"git -C {r} {verb} origin refs/tags/{tag}:refs/tags/prod-2026-12-09.2",
                    f"git -C {r} {verb} -o merge_request.create origin refs/tags/{tag}:refs/tags/{tag}",
                    f"git -C {r} {verb} origin refs/tags/{tag}:refs/tags/{tag} refs/tags/{tag}:refs/tags/{tag}",
                    f"git -C {r} {verb} {self.bare} refs/tags/{tag}:refs/tags/{tag}",
                    f"git -C {r} {verb} origin --tags", f"git -C {r} {verb} -o refs/tags/{tag}:refs/tags/{tag}",
                    f"{self.tag_push()} && echo ok",
                    f"git -C {r} {verb} origin --delete feature/a main", f"git -C {r} {verb} origin :feature/a",
                    f"git -C {r} {verb} origin -d feature/a", f"git -C {r} {verb} --delete origin feature/a",
                    f"git -C {r} {verb} origin --del feature/a",
                    f"git -C {r} {verb} origin --delete feature/a -o merge_request.create",
                    f"git -C {r} {verb} -o --delete feature/a", f"git -C {r} {verb} {self.bare} --delete feature/a",
                    f"{self.deletion()} && echo ok"):
            self.assertCurrentVerdict(cmd)
        self.assertCurrentVerdict(f"git -C app {verb} origin refs/tags/{tag}:refs/tags/{tag}", cwd=self.tmp)
        self.assertCurrentVerdict(f"git -C app {verb} origin --delete feature/a", cwd=self.tmp)

    def test_a_forced_tag_push_is_hard_blocked(self):
        decision, reason = self.bash_hook(f"git -C {self.repo} {PUSH.split()[1]} origin "
                                          f"+refs/tags/{self.TAG}:refs/tags/{self.TAG}", guard=self.guard)
        self.assertEqual((decision, reason), ("deny", "硬擋：force push 被全域規則禁止。"))


class TagSourceGate(PushShapeCase):
    HEADLINE = "非正式分支 push 的來源是 tag 或判不出是不是 tag："

    def setUp(self):
        super().setUp()
        git(self.repo, "-c", "tag.gpgsign=false", "tag", "-a", "prod-x", "-m", "prod-x", "main")
        git(self.repo, "tag", "light", "main")
        self.tag_object = git(self.repo, "rev-parse", "refs/tags/prod-x")

    def assertMikeRuns(self, cmd, cause=""):
        decision, reason = self.bash_hook(cmd)
        lines = reason.split("\n")
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertEqual(lines[0], self.HEADLINE + OWNER_RELEASES, (cmd, reason))
        self.assertEqual(lines[1], f"{MIKE_RUNS}cd {self.repo} && {cmd}", (cmd, reason))
        self.assertGreater(len(lines), 2, (cmd, reason))
        self.assertIn(cause, "\n".join(lines[2:]), (cmd, reason))
        self.assertNotIn("核准碼", reason, cmd)

    def test_tag_sources_never_take_the_nonprod_path(self):
        for src in ("refs/tags/prod-x", "prod-x", "light", "refs/tags/light", self.tag_object, "nosuch"):
            for dst in ("rel-x", "feature-x"):
                self.assertMikeRuns(self.shaped(dst, src))
        self.assertEqual(git(self.bare, "for-each-ref", "refs/tags"), "")

    def test_denial_names_the_cause(self):
        self.assertMikeRuns(self.shaped("feature-x", "prod-x"), "prod-x 是 tag")
        self.assertMikeRuns(self.shaped("feature-x", "nosuch"), "失敗（exit 128）")

    def test_sources_that_do_not_resolve_to_one_branch_or_commit_hash_never_take_the_nonprod_path(self):
        git(self.repo, "remote", "set-head", "origin", "main")
        git(self.repo, "tag", "origin", "main")
        git(self.repo, "tag", "abcd", "main")
        git(self.repo, "branch", "abcd", "main")
        self.assertMikeRuns(self.shaped("feature/z", "abcd"), "abcd 是 tag")
        self.assertMikeRuns(self.shaped("feature/z", "origin"), "origin 是 tag")
        self.assertMikeRuns(self.shaped("feature/x", "HEAD~1"), "歧義")
        self.assertAllowed(self.shaped("feature-x", self.head))
        self.assertAllowed(self.shaped("feature-x", self.head[:12]))
        self.assertEqual(git(self.bare, "for-each-ref", "refs/tags"), "")

    def test_commit_sources_keep_the_nonprod_verdict(self):
        for src in (self.head, "HEAD", "main"):
            self.assertAllowed(self.shaped("feature-x", src))

    def test_tag_sources_on_the_production_path_keep_the_production_verdict(self):
        reason = self.assertProductionHeadline(self.shaped("m5-prod", "refs/tags/prod-x"))
        self.assertNotIn(OWNER_RELEASES, reason)


class IndirectPushGate(GateCase):
    REWRITE = "請改用 `git -C <主checkout> push <remote> <hash>:<分支>` 形狀，或 Mike `!`"

    def setUp(self):
        super().setUp()
        self.plugins = os.path.join(self.tmp, "plugins")
        os.makedirs(self.plugins)
        self.path = os.pathsep.join([self.plugins, os.path.dirname(REAL_GIT), "/bin"])
        self.extra_env = {"PATH": self.path}

    def install_plugin(self, name):
        plugin = os.path.join(self.plugins, f"git-{name}")
        with open(plugin, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(plugin, 0o755)

    def aliases(self, **values):
        for name, value in values.items():
            git(self.repo, "config", f"alias.{name}", value)

    def assertUndecidable(self, cmd, cwd=None):
        decision, reason = self.bash_hook(cmd, cwd)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertEqual(reason.split("\n")[:2], [PUSH_HEADLINE.format("無法判定"), self.REWRITE], (cmd, reason))
        self.assertNotIn("核准碼", reason, cmd)

    def assertAllowed(self, cmd):
        self.assertEqual(self.bash_hook(cmd), ("allow", ""), cmd)

    def recording_guard(self, listing=""):
        guard, calls = load_guard(GUARD), []

        def record(argv, budget):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0 if listing else 1, listing, "")

        guard.run_cli = record
        return guard, calls

    def forms(self, guard, cmd, cwd=None):
        with mock.patch.dict(os.environ, {"PATH": self.path}):
            return guard.push_forms(guard.parse(cmd, cwd or self.repo), guard.Budget(guard.GATE_BUDGET))

    def test_send_pack_and_http_push_are_undecidable(self):
        r = self.repo
        for cmd in (f"git -C {r} send-pack {self.bare} HEAD:refs/heads/dev", f"git -C {r} SEND-PACK {self.bare} HEAD:dev",
                    f"git-send-pack {self.bare} HEAD:refs/heads/dev",
                    f"git -C {r} http-push https://example.com/x.git HEAD:dev"):
            self.assertUndecidable(cmd)

    def test_remote_helpers_are_undecidable(self):
        r = self.repo
        for cmd in (f"printf 'push HEAD:refs/heads/dev\\n\\n' | git -C {r} remote-https origin https://example.com/x.git",
                    "git-remote-http origin https://example.com/x.git", f"git -C {r} remote-ext origin 'x %S'"):
            self.assertUndecidable(cmd)

    def test_subtree_push_and_a_push_beside_an_indirect_one_are_undecidable(self):
        r = self.repo
        self.assertUndecidable(f"git -C {r} subtree push --prefix=a origin dev")
        self.assertUndecidable(f"git -C {r} push origin HEAD:dev && git -C {r} send-pack {self.bare} HEAD:dev")

    def test_every_repo_alias_is_undecidable(self):
        self.aliases(p="push", sp="send-pack", rh="remote-https", st="status", a="b", b="push", q='pu""sh',
                     x="-p y", y="push", cfg="-c color.ui=never push", exe=f"--exec-path={self.plugins} push",
                     cenv="--config-env=color.ui=HOME push", cal="-c alias.zz=push zz", sub="subtree", g="!git",
                     rx='rebase -x "git push origin HEAD:refs/heads/rx-prod" HEAD~1')
        for args in ("p origin HEAD:dev", "P origin HEAD:dev", "sp origin HEAD:dev", "rh origin x", "st", "a origin dev",
                     "q origin HEAD:dev", "x origin HEAD:dev", "cfg origin HEAD:dev", "exe origin HEAD:dev",
                     "cenv origin HEAD:dev", "cal origin HEAD:dev", "sub push --prefix=a origin dev",
                     "g push origin HEAD:dev", "rx"):
            self.assertUndecidable(f"git -C {self.repo} {args}")

    def test_command_line_aliases_named_as_the_subcommand_are_undecidable(self):
        r = self.repo
        for cmd in (f"git -C {r} -c alias.x=push x origin HEAD:dev", f"git -C {r} -c Alias.X=log x",
                    f"git -C {r} --config-env=alias.x=EVIL x"):
            self.assertUndecidable(cmd)

    def test_command_line_aliases_of_builtins_are_left_to_the_config_injection_rule(self):
        decision, reason = self.bash_hook(f"git -C {self.repo} -c alias.status=log status")
        self.assertEqual(decision, "deny")
        self.assertNotIn("Push 閘門", reason.splitlines()[0])

    def test_included_and_global_aliases_are_read(self):
        included = os.path.join(self.tmp, "included.gitconfig")
        with open(included, "w", encoding="utf-8") as f:
            f.write("[alias]\n\tinc = push\n")
        git(self.repo, "config", "include.path", included)
        with open(os.path.join(self.tmp, ".gitconfig"), "w", encoding="utf-8") as f:
            f.write("[alias]\n\tgp = push\n")
        for sub in ("inc", "gp"):
            self.assertUndecidable(f"git -C {self.repo} {sub} origin HEAD:dev")

    def test_aliases_of_an_undeterminable_repo_count_as_pushes(self):
        other = os.path.join(self.tmp, "other")
        subprocess.run(["git", "init", "-q", other], check=True)
        self.assertUndecidable(f"git -C {self.repo} --git-dir={other}/.git p origin HEAD:dev")

    def test_an_uninstalled_plugin_name_can_be_an_alias(self):
        self.aliases(flow="push")
        self.assertUndecidable(f"git -C {self.repo} flow origin HEAD:dev")

    def test_autocorrect_makes_unknown_subcommands_undecidable(self):
        git(self.repo, "config", "help.autocorrect", "immediate")
        self.assertUndecidable(f"git -C {self.repo} puhs origin HEAD:dev")
        for value in ("0", "FALSE", "off", "no", "show", "never", "Prompt"):
            git(self.repo, "config", "help.autocorrect", value)
            self.assertAllowed(f"git -C {self.repo} puhs origin HEAD:dev")

    def test_a_changed_path_or_wrapper_skips_the_installed_plugin_shortcut(self):
        self.install_plugin("lfs")
        git(self.repo, "config", "help.autocorrect", "immediate")
        self.assertAllowed(f"git -C {self.repo} lfs origin HEAD:dev")
        for prefix in ("PATH=/usr/bin:/bin ", "env ", "env -i ", "env FOO=1 ", "export PATH=/usr/bin:/bin; ",
                       "path+=/opt/x; ", "PA\\\nTH=/usr/bin:/bin ", "export PA\\\nTH=/usr/bin:/bin; ",
                       "P\\\nATH=/usr/bin:/bin "):
            self.assertUndecidable(f"{prefix}git -C {self.repo} lfs origin HEAD:dev")

    def test_builtins_installed_plugins_and_unaliased_unknown_subcommands_are_allowed(self):
        self.install_plugin("lfs")
        self.aliases(status="push")
        for sub in ("status", "lfs ls-files", "frobnicate"):
            self.assertAllowed(f"git -C {self.repo} {sub}")

    def test_an_alias_named_as_an_installed_plugin_is_still_undecidable(self):
        self.install_plugin("lfs")
        self.aliases(lfs="push")
        self.assertUndecidable(f"git -C {self.repo} lfs origin HEAD:dev")

    def test_for_each_repo_glob_and_ansi_c_subcommands_are_undecidable(self):
        self.aliases(p="push")
        for cmd in (f"git -C {self.repo} for-each-repo --config=branch.tr.remote push origin HEAD:dev",
                    f"git -C {self.repo} $'p' origin HEAD:dev", f"git -C {self.repo} pu?h origin HEAD:dev",
                    f"git -C {self.repo} p* origin HEAD:dev", f"git -C {self.repo} $X origin HEAD:dev",
                    f"git -C {self.repo} (pu)sh origin HEAD:dev", f"git -C {self.repo} (p)ush origin HEAD:dev",
                    f"git -C {self.repo} (p) origin HEAD:dev"):
            self.assertUndecidable(cmd)

    def test_builtins_missing_from_older_git_are_checked_for_aliases(self):
        self.aliases(replay="push", backfill="push", refs="push", bisect="push")
        for sub in ("replay", "backfill", "refs", "bisect", "diff-pairs"):
            cmd = f"DEVELOPER_DIR=/Library/Developer/CommandLineTools git -C {self.repo} {sub} origin HEAD:dev"
            if sub == "diff-pairs":
                self.assertAllowed(cmd)
            else:
                self.assertUndecidable(cmd)

    def test_builtins_installed_plugins_and_push_like_subcommands_need_no_git_call(self):
        self.install_plugin("lfs")
        guard, calls = self.recording_guard()
        for cmd in ("git status", "git log --oneline", f"git -C {self.repo} diff", "git commit -m x", "git STATUS",
                    "git"):
            self.assertFalse(self.forms(guard, cmd), cmd)
        for cmd in (f"{PUSH} origin dev", "git send-pack x HEAD:dev", "git http-push x HEAD:dev",
                    "git remote-https origin x", "git subtree push --prefix=a origin dev", "git -c alias.x=log x",
                    "git for-each-repo --config=x push", "git $X", "git 'p*'"):
            self.assertTrue(self.forms(guard, cmd), cmd)
        self.assertEqual(calls, [])

    def test_an_unknown_subcommand_costs_exactly_one_unscoped_config_read(self):
        self.install_plugin("lfs")
        guard, calls = self.recording_guard()
        for cmd in ("git frobnicate", "PATH=/usr/bin:/bin git lfs", "env git lfs"):
            calls.clear()
            self.assertFalse(self.forms(guard, cmd), cmd)
            self.assertEqual([argv[3:] for argv in calls],
                             [["config", "-z", "--get-regexp", r"^(alias\..*|help\.autocorrect)$"]], cmd)

    def test_config_listing_marks_aliases_and_autocorrect(self):
        for listing, indirect in (("alias.frobnicate\nlog\0", True), ("alias.Frobnicate.command\nlog\0", True),
                                  ("alias.frob\npush\0", False), ("help.autocorrect\0", True),
                                  ("help.autocorrect\n1\0help.autocorrect\nnever\0", False),
                                  ("help.autocorrect\nnever\0help.autocorrect\n10\0", True)):
            guard, _ = self.recording_guard(listing)
            self.assertEqual(self.forms(guard, "git frobnicate"), {guard.PushForm.INDIRECT} if indirect else set(),
                             listing)

    def test_alias_lookup_failures_and_unknown_repos_count_as_pushes(self):
        guard = load_guard(GUARD)

        def git_error(argv, budget):
            return subprocess.CompletedProcess(argv, 128, "", "fatal")

        def timeout(argv, budget):
            raise subprocess.TimeoutExpired(argv, 3)

        for failure in (git_error, timeout):
            guard.run_cli = failure
            self.assertTrue(self.forms(guard, "git p"), failure.__name__)
        guard, calls = self.recording_guard()
        for cmd, cwd in (("git p", None), ("cd $X && git p", self.repo)):
            with mock.patch.dict(os.environ, {"PATH": self.path}):
                self.assertTrue(guard.push_forms(guard.parse(cmd, cwd), guard.Budget(guard.GATE_BUDGET)), cmd)
        self.assertEqual(calls, [])

    def test_static_builtins_are_real_builtins(self):
        listed = subprocess.run([REAL_GIT, "--list-cmds=builtins"], check=True, capture_output=True, text=True)
        self.assertLessEqual(load_guard(GUARD).GIT_BUILTINS, set(listed.stdout.split()))

    def test_static_builtins_exist_in_the_command_line_tools_git(self):
        clt = "/Library/Developer/CommandLineTools/usr/bin/git"
        if not os.path.exists(clt):
            self.skipTest("no Command Line Tools git")
        listed = subprocess.run([clt, "--list-cmds=builtins"], check=True, capture_output=True, text=True)
        self.assertLessEqual(load_guard(GUARD).GIT_BUILTINS, set(listed.stdout.split()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
