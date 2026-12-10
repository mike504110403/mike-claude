#!/usr/bin/env python3
"""vs_base.py 的 CLI 測試：在臨時目錄 git init 假 repo，以會留下記號檔的假 cmd 驗證替換、過濾與 exit code。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "checks", "vs_base.py")

RECORDER = (
    "import json, os, sys\n"
    "marker, code = sys.argv[1], int(sys.argv[2])\n"
    "with open(marker, 'w') as f:\n"
    "    json.dump({'args': sys.argv[3:], 'cwd': os.path.realpath(os.getcwd())}, f)\n"
    "sys.exit(code)\n"
)


class VsBaseTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "repo")
        os.mkdir(self.root)
        self.marker = os.path.join(tmp.name, "marker.json")
        self.git("init", "-q")
        self.write("README.md", "x\n")
        self.git("add", "--all")
        self.git("commit", "-q", "-m", "fork")
        self.git("branch", "-M", "main")
        self.fork = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def write(self, rel, text="x\n"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def commit_all(self, message):
        self.git("add", "--all")
        self.git("commit", "-q", "-m", message)

    def advance_main(self):
        self.git("checkout", "-q", "main")
        self.write("main-only.txt")
        self.commit_all("main moves on")
        self.git("checkout", "-q", "feature")

    def run_tool(self, *cmd_args, globs=(), exit_code=0, base_branch="main", repo=None):
        argv = [sys.executable, "-I", TOOL, "--repo", repo or self.root, "--base-branch", base_branch]
        for pattern in globs:
            argv += ["--glob", pattern]
        argv += ["--", sys.executable, "-c", RECORDER, self.marker, str(exit_code), *cmd_args]
        return subprocess.run(argv, capture_output=True, text=True)

    def recorded(self):
        with open(self.marker, encoding="utf-8") as f:
            return json.load(f)


class BaseTokenTests(VsBaseTestCase):
    def test_base_token_is_replaced_with_merge_base_hash(self):
        self.advance_main()
        self.write("a.go")
        self.commit_all("feature work")
        result = self.run_tool("--new-from-rev", "{base}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.recorded()["args"], ["--new-from-rev", self.fork])

    def test_cmd_runs_in_repo_without_shell_interpretation(self):
        result = self.run_tool("a;b", "$HOME")
        self.assertEqual(result.returncode, 0, result.stderr)
        recorded = self.recorded()
        self.assertEqual(recorded["args"], ["a;b", "$HOME"])
        self.assertEqual(recorded["cwd"], os.path.realpath(self.root))

    def test_cmd_without_files_token_runs_even_when_nothing_changed(self):
        self.assertEqual(self.run_tool("{base}").returncode, 0)
        self.assertTrue(os.path.exists(self.marker))


class FilesTokenTests(VsBaseTestCase):
    def test_files_token_expands_to_changed_files_filtered_by_glob(self):
        self.write("a.vue")
        self.write("b.ts")
        self.write("c.md")
        self.write("src/deep/d.vue")
        self.commit_all("feature work")
        result = self.run_tool("{files}", globs=["*.vue", "*.ts"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.recorded()["args"], ["a.vue", "b.ts", "src/deep/d.vue"])

    def test_top_level_file_is_selected_by_directory_glob(self):
        self.write("src/App.vue")
        self.write("src/deep/B.vue")
        self.write("other/C.vue")
        self.commit_all("feature work")
        self.run_tool("{files}", globs=["src/*.vue"])
        self.assertEqual(self.recorded()["args"], ["src/App.vue", "src/deep/B.vue"])

    def test_untracked_files_are_included_and_hit_count_is_on_stderr(self):
        self.write("tracked.ts")
        self.commit_all("feature work")
        self.write("tracked.ts", "changed\n")
        self.write("new/untracked.ts")
        result = self.run_tool("{files}", globs=["*.ts"])
        self.assertEqual(self.recorded()["args"], ["new/untracked.ts", "tracked.ts"])
        self.assertIn("vs_base: 命中 2 檔", result.stderr)

    def test_repo_pointing_to_subdirectory_still_selects_files_relative_to_toplevel(self):
        self.write("sub/inner.ts")
        self.write("top.ts")
        self.commit_all("feature work")
        result = self.run_tool("{files}", repo=os.path.join(self.root, "sub"))
        self.assertEqual(result.returncode, 0, result.stderr)
        recorded = self.recorded()
        self.assertEqual(recorded["args"], ["sub/inner.ts", "top.ts"])
        self.assertEqual(recorded["cwd"], os.path.realpath(self.root))

    def test_paths_starting_with_dash_are_prefixed_so_cmd_cannot_read_them_as_options(self):
        self.write("-rf.ts")
        self.write("plain.ts")
        self.commit_all("feature work")
        self.run_tool("{files}")
        self.assertEqual(self.recorded()["args"], ["./-rf.ts", "plain.ts"])

    def test_touched_but_unchanged_tracked_files_are_not_listed(self):
        self.git("checkout", "-q", "main")
        self.write("svc/x.go")
        self.write("svc/y.ts")
        self.write("svc/real.ts")
        self.write("svc/tool.sh")
        self.commit_all("tracked on base")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--ff-only", "main")
        self.write("z.ts")
        self.write("svc/real.ts", "changed\n")
        os.chmod(os.path.join(self.root, "svc/tool.sh"), 0o755)
        for rel in ("svc/x.go", "svc/y.ts"):
            path = os.path.join(self.root, rel)
            stale = os.stat(path).st_mtime - 100
            os.utime(path, (stale, stale))
        result = self.run_tool("{files}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.recorded()["args"], ["svc/real.ts", "svc/tool.sh", "z.ts"])
        self.assertIn("vs_base: 命中 3 檔", result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "root 讀得到 chmod 000 的檔")
    def test_unreadable_stat_dirty_file_is_exit_2_not_silently_dropped(self):
        path = os.path.join(self.root, "README.md")
        self.write("README.md", "changed\n")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o644)
        result = self.run_tool("{files}")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(os.path.exists(self.marker))

    def test_error_messages_escape_control_characters(self):
        result = self.run_tool(base_branch="no-such\nforged: line\x1b[2K")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertNotIn("\x1b", result.stderr)

    def test_listing_changes_does_not_write_the_git_index(self):
        path = os.path.join(self.root, "README.md")
        stale = os.stat(path).st_mtime - 100
        os.utime(path, (stale, stale))
        index = os.path.join(self.root, ".git", "index")
        before = os.stat(index).st_mtime_ns
        result = self.run_tool("{files}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.stat(index).st_mtime_ns, before)

    def test_repo_config_fsmonitor_is_not_executed(self):
        self.write("a.ts")
        self.commit_all("feature work")
        self.write("a.ts", "changed\n")
        hooks = tempfile.TemporaryDirectory()
        self.addCleanup(hooks.cleanup)
        marker = os.path.join(hooks.name, "fsmonitor-ran")
        hook = os.path.join(hooks.name, "fsmonitor-hook.sh")
        with open(hook, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\ntouch '{marker}'\n")
        os.chmod(hook, 0o755)
        self.git("config", "core.fsmonitor", hook)
        result = self.run_tool("{files}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(marker))

    def test_without_glob_every_changed_file_is_passed(self):
        self.write("a.vue")
        self.write("c.md")
        self.commit_all("feature work")
        self.run_tool("{files}")
        self.assertEqual(self.recorded()["args"], ["a.vue", "c.md"])

    def test_uncommitted_modifications_are_included_and_deleted_files_are_not(self):
        self.write("keep.ts")
        self.write("gone.ts")
        self.commit_all("feature work")
        self.write("keep.ts", "changed\n")
        os.remove(os.path.join(self.root, "gone.ts"))
        self.run_tool("{files}", globs=["*.ts"])
        self.assertEqual(self.recorded()["args"], ["keep.ts"])

    def test_files_changed_only_on_base_branch_are_not_included(self):
        self.advance_main()
        self.write("mine.ts")
        self.commit_all("feature work")
        self.run_tool("{files}")
        self.assertEqual(self.recorded()["args"], ["mine.ts"])

    def test_no_changed_files_skips_cmd_and_exits_0(self):
        self.write("notes.md")
        self.commit_all("feature work")
        result = self.run_tool("{files}", globs=["*.ts"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("vs_base: 無改動檔，略過", result.stdout)
        self.assertFalse(os.path.exists(self.marker))


class ExitCodeTests(VsBaseTestCase):
    def test_cmd_exit_code_is_returned_as_is(self):
        self.assertEqual(self.run_tool(exit_code=7).returncode, 7)
        self.assertEqual(self.run_tool(exit_code=0).returncode, 0)

    def test_merge_base_failure_is_exit_2_with_reason_and_cmd_not_run(self):
        result = self.run_tool(base_branch="no-such-branch")
        self.assertEqual(result.returncode, 2)
        self.assertIn("merge-base", result.stderr)
        self.assertFalse(os.path.exists(self.marker))

    def test_git_listing_failure_is_exit_2_and_cmd_not_run(self):
        self.write("a.ts")
        self.commit_all("feature work")
        with open(os.path.join(self.root, ".git", "index"), "wb") as f:
            f.write(b"corrupt")
        result = self.run_tool("{files}")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(os.path.exists(self.marker))

    def test_repo_that_is_not_a_git_repo_is_exit_2(self):
        with tempfile.TemporaryDirectory() as plain:
            result = self.run_tool(repo=plain)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(os.path.exists(self.marker))

    def test_unlaunchable_cmd_is_exit_2(self):
        argv = [sys.executable, "-I", TOOL, "--repo", self.root, "--base-branch", "main", "--", "/no/such/binary"]
        self.assertEqual(subprocess.run(argv, capture_output=True, text=True).returncode, 2)

    def test_missing_separator_or_cmd_is_exit_2(self):
        no_separator = [sys.executable, "-I", TOOL, "--repo", self.root, "--base-branch", "main"]
        no_cmd = [*no_separator, "--"]
        self.assertEqual(subprocess.run(no_separator, capture_output=True, text=True).returncode, 2)
        self.assertEqual(subprocess.run(no_cmd, capture_output=True, text=True).returncode, 2)


if __name__ == "__main__":
    unittest.main()
