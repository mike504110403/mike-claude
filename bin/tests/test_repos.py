import contextlib
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "repos")
COMPANY_URL = "git@git.dnspod8.com:kabo/lottory/backend/forever.git"
PERSONAL_URL = "https://example.com/me/personal.git"


def load_script():
    loader = importlib.machinery.SourceFileLoader("repos_script", SCRIPT)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("repos_script", loader))
    loader.exec_module(module)
    return module


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


def make_repo(root, name, integration, url):
    repo = os.path.join(root, name)
    os.makedirs(repo)
    run("git", "init", "-q", "-b", integration, repo)
    run("git", "-C", repo, "config", "user.email", "t@example.com")
    run("git", "-C", repo, "config", "user.name", "t")
    run("git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "base")
    run("git", "-C", repo, "remote", "add", "origin", url)
    return repo


def add_worktree(repo, root, branch, commits=1):
    path = os.path.join(root, branch.replace("/", "-"))
    run("git", "-C", repo, "worktree", "add", "-q", "-b", branch, path)
    for index in range(commits):
        run("git", "-C", path, "commit", "-q", "--allow-empty", "-m", "%s-%d" % (branch, index))
    return path


def publish(repo, branch, ref):
    run("git", "-C", repo, "update-ref", "refs/remotes/origin/" + branch, ref)


def merge_into(repo, branch):
    run("git", "-C", repo, "merge", "-q", "--ff-only", branch)


def rows(output):
    return {line.split()[1]: line for line in output.splitlines()[1:] if line and not line.startswith(("git ", "建議"))}


class ReposTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def sweep(self, target):
        return run(SCRIPT, "sweep", target, "--no-fetch")

    def test_personal_repo_merged_worktree_suggests_remove_and_branch_delete(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        merged = add_worktree(repo, self.root, "feature/done")
        merge_into(repo, "feature/done")
        publish(repo, "dev", "dev")
        out = self.sweep(repo)
        self.assertIn("git -C %s worktree remove %s" % (repo, merged), out)
        self.assertIn("git -C %s branch -d feature/done" % repo, out)

    def test_personal_repo_falls_back_to_main(self):
        repo = make_repo(self.root, "personal", "main", PERSONAL_URL)
        add_worktree(repo, self.root, "feature/done")
        merge_into(repo, "feature/done")
        publish(repo, "main", "main")
        self.assertIn("origin/main", rows(self.sweep(repo))["feature/done"])

    def test_unmerged_dirty_and_locked_worktrees_are_kept(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        publish(repo, "dev", "dev")
        add_worktree(repo, self.root, "feature/wip")
        dirty = add_worktree(repo, self.root, "feature/dirty", commits=0)
        with open(os.path.join(dirty, "x.txt"), "w") as handle:
            handle.write("x")
        locked = add_worktree(repo, self.root, "feature/locked")
        merge_into(repo, "feature/locked")
        publish(repo, "dev", "dev")
        run("git", "-C", repo, "worktree", "lock", locked)
        table = rows(self.sweep(repo))
        self.assertIn("未合：留", table["feature/wip"])
        self.assertIn("有未提交改動：留", table["feature/dirty"])
        self.assertIn("locked：留", table["feature/locked"])
        self.assertNotIn("worktree remove", self.sweep(repo))

    def test_unstarted_branch_from_prod_tip_is_kept(self):
        repo = make_repo(self.root, "forever", "online", COMPANY_URL)
        publish(repo, "online", "online")
        publish(repo, "m5-prod", "online")
        path = os.path.join(self.root, "fresh")
        run("git", "-C", repo, "worktree", "add", "-q", "-b", "feature/fresh", path, "origin/m5-prod")
        out = self.sweep(repo)
        self.assertIn("未開工：留", rows(out)["feature/fresh"])
        self.assertNotIn("worktree remove", out)

    def test_detached_worktree_never_suggests_branch_delete(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        add_worktree(repo, self.root, "feature/done")
        merge_into(repo, "feature/done")
        run("git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "later")
        publish(repo, "dev", "dev")
        detached = os.path.join(self.root, "detached")
        run("git", "-C", repo, "worktree", "add", "-q", "--detach", detached, "feature/done")
        out = self.sweep(repo)
        self.assertIn("worktree remove %s" % detached, out)
        self.assertNotIn("branch -d (detached)", out)
        self.assertIn("可清", rows(out)["(detached)"])

    def test_missing_worktree_path_suggests_prune_only(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        gone = add_worktree(repo, self.root, "feature/gone")
        os.rename(gone, gone + "-moved")
        out = self.sweep(repo)
        self.assertIn("git -C %s worktree prune" % repo, out)
        self.assertNotIn("branch -d", out)

    def test_company_repo_keeps_local_branch(self):
        repo = make_repo(self.root, "forever", "online", COMPANY_URL)
        merged = add_worktree(repo, self.root, "feature/shipped")
        merge_into(repo, "feature/shipped")
        publish(repo, "online", "online")
        publish(repo, "m5-prod", "online")
        out = self.sweep(repo)
        self.assertIn("worktree remove %s" % merged, out)
        self.assertNotIn("branch -d", out)

    def test_company_url_shapes_are_recognized(self):
        shapes = [
            "ssh://git@git.dnspod8.com:2222/kabo/lottory/backend/forever.git",
            "https://git.dnspod8.com:8443/kabo/lottory/backend/forever.git",
            "git@GIT.dnspod8.com:Kabo/lottory/backend/forever.git/",
            "git@git.dnspod8.com:kabo/unregistered/repo.git",
            "/tmp/local-only.git",
        ]
        for index, url in enumerate(shapes):
            with self.subTest(url=url):
                repo = make_repo(self.root, "r%d" % index, "dev", url)
                add_worktree(repo, self.root, "feature/s%d" % index)
                merge_into(repo, "feature/s%d" % index)
                publish(repo, "dev", "dev")
                publish(repo, "online", "dev")
                publish(repo, "m5-prod", "dev")
                out = self.sweep(repo)
                self.assertIn("worktree remove", out)
                self.assertNotIn("branch -d", out)

    def test_linked_worktree_path_resolves_to_main_checkout(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        linked = add_worktree(repo, self.root, "feature/here")
        merge_into(repo, "feature/here")
        publish(repo, "dev", "dev")
        out = self.sweep(linked)
        self.assertIn("git -C %s worktree remove %s" % (repo, linked), out)
        status = run(SCRIPT, "status", linked, "--no-fetch")
        self.assertIn("personal", status)
        self.assertIn(" dev ", status)

    def test_status_reports_ahead_behind_and_pending_without_merges(self):
        repo = make_repo(self.root, "forever", "online", COMPANY_URL)
        publish(repo, "m5-prod", "online")
        side = add_worktree(repo, self.root, "feature/side")
        run("git", "-C", repo, "merge", "-q", "--no-ff", "-m", "merge side", "feature/side")
        publish(repo, "online", "online")
        run("git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "local only")
        out = run(SCRIPT, "status", repo, "--no-fetch")
        row = next(line for line in out.splitlines() if line.startswith("forever"))
        cells = row.split()
        self.assertIn("online +1/-0", row)
        self.assertEqual(cells[cells.index("m5-prod") + 2], "1")
        self.assertTrue(os.path.isdir(side))

    def test_missing_direct_path_exits(self):
        done = subprocess.run([SCRIPT, "status", os.path.join(self.root, "nope"), "--no-fetch"], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("路徑不存在", done.stderr)

    def test_missing_group_path_is_listed(self):
        module = load_script()
        missing = os.path.join(self.root, "gone")
        repos = module.resolve_repos(["grp"], {"grp": {"repos": [missing]}})
        self.assertEqual(repos, [(missing, False)])
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            module.cmd_status(repos, {})
            module.cmd_sweep(repos, {})
        self.assertEqual(buffer.getvalue().count("路徑不存在"), 2)

    def test_detached_at_target_tip_is_kept(self):
        repo = make_repo(self.root, "personal", "dev", PERSONAL_URL)
        publish(repo, "dev", "dev")
        baseline = os.path.join(self.root, "baseline")
        run("git", "-C", repo, "worktree", "add", "-q", "--detach", baseline, "origin/dev")
        out = self.sweep(repo)
        self.assertIn("在 origin/dev tip：留", out)
        self.assertNotIn("worktree remove", out)


if __name__ == "__main__":
    unittest.main()
