#!/usr/bin/env python3
"""bash_guard 合併閘門與 push 閘門的 push-plan 段：在 tempfile 建的真 git repo＋本機 bare remote 上，
透過 subprocess 餵 hook payload 驗判定。verify-run 紀錄一律由真 `verify-run --record` 產生；
VERIFY_RUN_EVIDENCE、VERIFY_RUN_CHECKS、PUSH_PLAN_STATE、GATE_EVIDENCE_DIR、HOME 都指向臨時目錄。"""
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "hooks", "bash_guard.py")
FILE_GUARD = os.path.join(ROOT, "hooks", "file_guard.py")
VERIFY_RUN = os.path.join(ROOT, "bin", "verify-run")
PUSH_PLAN = os.path.join(ROOT, "bin", "push-plan")
PUSH = "git pu" + "sh"
REAL_GIT = shutil.which("git")
REPORT_DIFF_FIRST = "請大腦先把差異回報 Mike，經同意後才重跑 push-plan snapshot；Mike 不必執行"
EVIDENCE_FIRST = ("請大腦先補證據（依下列閘門說明跑 gate-evidence record，或親跑 ~/.claude/bin/gate-evidence check 確認）"
                  "後再判定；Mike 不必執行")
LINE_BREAKS = re.compile(r"\r\n|[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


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
        p = subprocess.run([sys.executable, GUARD], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env())
        self.elapsed = time.monotonic() - started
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

    def assertMikeRuns(self, cmd, *words, cwd=None, mike=None):
        decision, reason = self.hook(cmd, cwd)
        self.assertEqual(decision, "deny", (cmd, reason))
        self.assertEqual(reason.split("\n")[1], mike or f"請 Mike 在輸入框執行：! cd {cwd or self.repo} && {cmd}", reason)
        for word in words:
            self.assertIn(word, reason, cmd)

    def test_merge_without_record_is_denied_with_missing_evidence(self):
        self.assertMikeRuns(f"git -C {self.repo} merge --ff-only feature/x", "證據缺", "verify-run --repo <wt> --record",
                            cwd=self.tmp)

    def test_merge_with_record_is_denied_with_complete_evidence(self):
        self.record(self.wt)
        self.assertMikeRuns(f"git -C {self.repo} merge --ff-only feature/x", "證據齊", cwd=self.tmp)
        self.assertMikeRuns("git merge --ff-only feature/x", "證據齊")
        self.assertMikeRuns(f"git -C {self.repo} fetch && git -C {self.repo} merge --ff-only feature/x", "證據齊",
                            "其餘段未判定",
                            mike=f"請 Mike 在輸入框執行：! cd {self.repo} && git -C {self.repo} merge --ff-only feature/x")
        self.assertMikeRuns("git -C ~/.claude merge --ff-only feature/x", "證據齊", cwd=self.tmp)

    def test_merge_without_verify_config_says_gate_does_not_apply(self):
        os.remove(self.config_path())
        self.assertMikeRuns("git merge feature/x", "閘門不檢查")

    def test_undecidable_merge_is_denied_as_undecided(self):
        self.record(self.wt)
        git(self.repo, "branch", "other")
        self.assertMikeRuns("git merge feature/x other", "無法判定")
        self.assertMikeRuns("git merge --squash feature/x", "無法判定")

    def test_working_tree_mutations_are_denied(self):
        for cmd in ("git pull", "git checkout feature/x", "git switch feature/x", "git reset --soft HEAD~1",
                    "git reset --hard", "git restore --staged README.md", "git rebase feature/x",
                    "git cherry-pick feature/x", "git revert HEAD", "git am /tmp/x.patch", "git apply /tmp/x.diff",
                    "git read-tree HEAD", "git checkout-index -a", f"git -C {self.repo}/sub checkout main"):
            self.assertMikeRuns(cmd, "主 checkout")

    def test_bookkeeping_stays_allowed(self):
        for cmd in ("git commit -m 'x'", "git add README.md", "git update-index --refresh", "git hash-object README.md",
                    f"git worktree add {self.tmp}/app-y -b feature/y main", f"git worktree remove {self.wt}",
                    "git worktree prune", "git worktree list", "git branch -d feature/x", "git log --oneline -3",
                    "git status", "git diff", "git show HEAD", "git fetch origin"):
            self.assertEqual(self.hook(cmd), ("allow", ""), cmd)

    def test_feature_worktree_keeps_its_own_rules(self):
        self.assertEqual(self.hook("git reset --soft HEAD~1", cwd=self.wt), ("allow", ""))
        self.assertEqual(self.hook("git reset --hard", cwd=self.wt)[0], "ask")

    def test_nested_repo_under_claude_home_is_not_the_main_checkout(self):
        nested = os.path.join(self.repo, "plugins", "x")
        subprocess.run(["git", "init", "-q", "-b", "main", nested], check=True)
        self.assertEqual(self.hook(f"git -C {nested} checkout -b y"), ("allow", ""))

    def test_writes_to_protected_paths_are_denied(self):
        for cmd in ("cp /tmp/a hooks/bash_guard.py", "echo '{}' > settings.json", f"sed -i '' s/a/b/ {self.repo}/bin/x"):
            self.assertMikeRuns(cmd, "受保護路徑")
        self.assertMikeRuns("cat <<'EOF' > ~/.claude/settings.local.json\n{}\nEOF", "受保護路徑",
                            mike="hook 未逐段判定此指令，不附可複製指令：請 Mike 檢視原指令後自行以 `!` 執行")
        self.assertEqual(self.hook(f"cp /tmp/a {self.wt}/hooks/x.py"), ("allow", ""))

    def test_config_writes_from_a_linked_worktree_land_in_the_main_git_dir(self):
        for cmd in (f"git -C {self.wt} config user.name x", f"git -C {self.wt} config --local user.name x",
                    f"git -C {self.wt} config --worktree user.name x", "git config set user.name x"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))
            self.assertIn("受保護路徑", reason.split("\n")[0], cmd)
        for cmd in (f"git -C {self.wt} config --get user.name", f"git -C {self.wt} config user.name", "git config -l"):
            self.assertEqual(self.hook(cmd, cwd=self.wt), ("allow", ""), cmd)

    def test_ref_moving_commands_in_a_linked_worktree_are_denied(self):
        for cmd in ("git update-ref refs/heads/main HEAD", "git branch -f main HEAD", "git branch -m main x",
                    "git branch --set-upstream-to=origin/main", "git symbolic-ref HEAD refs/heads/main",
                    "git remote set-url origin /tmp/x", "git remote add evil /tmp/x", "git tag v1",
                    "git checkout -B main", "git switch -C main", "git checkout --ignore-other-worktrees main",
                    "git rebase --update-refs main", "git fetch . feature/x:main", "git fetch --update-head-ok origin",
                    "git reflog expire --all", f"git -C {self.wt} worktree add -B main /tmp/y"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))
        for cmd in ("git commit -qm x", "git reset --soft HEAD~1", "git checkout -b feature/y", "git status",
                    "git fetch origin", "git branch -d feature/old", "git rebase main"):
            self.assertEqual(self.hook(cmd, cwd=self.wt), ("allow", ""), cmd)

    def test_a_linked_worktree_allows_only_current_branch_and_read_only_commands(self):
        for cmd in ("git fast-import < /dev/null", "git filter-branch --prune-empty HEAD", "git notes add -m x",
                    "git subtree split -P x", "git bundle unbundle /tmp/b", "git replay --onto main x",
                    "git frobnicate", "git checkout -f feature/z", "git worktree add /tmp/z feature/z",
                    "git update-index --cacheinfo 100644,0123456789012345678901234567890123456789,x"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))
            self.assertIn("共用的 ref", reason.split("\n")[0], cmd)
        for cmd in ("git revert --no-edit HEAD", "git cherry-pick x", "git am /tmp/x.patch", "git worktree list",
                    "git worktree add -b wt/z /tmp/z", "git worktree prune", "git add a.txt", "git rm a.txt",
                    "git mv a.txt b.txt", "git restore --staged a.txt", "git stash list", "git log -1", "git diff",
                    "git show HEAD", "git merge-base HEAD main", "git switch feature/z", "git pull --ff-only"):
            self.assertEqual(self.hook(cmd, cwd=self.wt), ("allow", ""), cmd)

    def test_a_linked_worktree_on_the_main_branch_follows_main_checkout_rules(self):
        git(self.wt, "checkout", "-q", "--ignore-other-worktrees", "main")
        for cmd in ("git reset --soft HEAD~1", "git merge --ff-only feature/x", "git rebase feature/x"):
            decision, reason = self.hook(cmd, cwd=self.wt)
            self.assertEqual(decision, "deny", (cmd, reason))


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
            self.assertIn("無法判定", reason, cmd)

    def test_missing_payload_cwd_is_denied_as_possibly_the_main_checkout(self):
        decision, reason = self.hook("git merge feature/x", with_cwd=False)
        self.assertEqual(decision, "deny", reason)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
