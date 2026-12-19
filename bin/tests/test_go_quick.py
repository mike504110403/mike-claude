#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "checks" / "go_quick.py"
DONE = "== go_quick uncovered done =="
WHOLE = "test -p 1 -timeout 9m -v ./small"
PICKED = "test -p 1 -timeout 9m -v -run ^({})$ ./big"
FAKE_GO = """#!/bin/sh
echo "$*" >> "$CALLS"
case "$*" in *" -run "*) exit "${SPLIT_RC:-0}";; esac
[ "${PKG_RC:-0}" = kill ] && kill -9 $$
exit "${PKG_RC:-0}"
"""


def go_test(*names):
    return "package p\n\nimport \"testing\"\n\n" + "".join(f"func {n}(t *testing.T) {{}}\n" for n in names)


BASE_FILES = {
    "go.mod": "module m\n",
    "small/a.go": "package p\n\nfunc A() {}\n",
    "small/a_test.go": go_test("TestA"),
    "bare/b.go": "package p\n",
    ".gitignore": "ignored_test.go\n",
    "big/order_refund.go": "package p\n\nfunc Refund() {}\n",
    "big/order_refund_test.go": go_test("TestRefund"),
    "big/query.go": "package p\n\nfunc List() {}\n",
    "big/noise_test.go": go_test("TestNoise") + "// List() of cases\nvar _ = \"List()\"\n",
    "big/help_test.go": go_test("TestHelp") + "\nfunc want() {}\n",
    "big/user_test.go": go_test("TestUser") + "\nfunc use() { want() }\n",
    "big/order.go": "package p\n\nfunc Order() {}\n",
    "big/order_test.go": go_test("TestOrder"),
    "big/order_mysql_test.go": go_test("TestOrderMySQL"),
    "big/orders_test.go": go_test("TestOrdersOther"),
    "big/wallet.go": "package p\n\nfunc Deposit() {}\nfunc Shared() {}\n",
    "big/shared.go": "package p\n\ntype s struct{}\n\nfunc (s) Shared() {}\n",
    "big/flow_test.go": go_test("TestFlow") + "\nfunc TestMain(m *testing.M) {}\n\nfunc flow() { Deposit(); Shared() }\n",
}


class GoQuick(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo, self.calls = root / "repo", root / "calls"
        fake = root / "bin" / "go"
        fake.parent.mkdir()
        fake.write_text(FAKE_GO)
        fake.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{fake.parent}:{os.environ['PATH']}", CALLS=str(self.calls), GIT_CONFIG_GLOBAL="/dev/null")
        self.repo.mkdir()
        self.git("init", "-q")
        for path, text in BASE_FILES.items():
            self.write(path, text)
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True, env=self.env).stdout

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def touch(self, *paths):
        for path in paths:
            self.write(path, (self.repo / path).read_text() + "// x\n")

    def quick(self, mode, split="big", **env):
        self.calls.write_text("")
        command = [sys.executable, "-I", str(SCRIPT), mode, "--repo", str(self.repo), "--base-ref", self.base, "--split", split, "--timeout", "9m"]
        result = subprocess.run(command, capture_output=True, text=True, env=dict(self.env, **env))
        return result, self.calls.read_text().splitlines()

    def uncovered(self):
        result, calls = self.quick("uncovered")
        *found, last = result.stdout.splitlines()
        self.assertEqual((last, calls, result.returncode), (DONE, [], 1 if found else 0))
        return found

    def test_changed_package_runs_whole(self):
        self.touch("small/a.go")
        self.assertEqual(self.quick("run")[1], [WHOLE])

    def test_split_package_runs_same_name_and_prefixed_tests_only(self):
        self.touch("big/order.go")
        self.assertEqual(self.quick("run")[1], [PICKED.format("TestOrder|TestOrderMySQL")])

    def test_split_falls_back_to_tests_referencing_unique_functions(self):
        self.touch("big/wallet.go")
        self.assertEqual(self.quick("run")[1], [PICKED.format("TestFlow")])

    def test_function_name_declared_in_two_files_is_not_a_match(self):
        self.touch("big/shared.go")
        self.assertEqual(self.quick("run")[1], [])
        self.assertEqual(self.uncovered(), ["UNCOVERED big/shared.go"])

    def test_source_whose_prefix_is_shared_is_not_covered_by_the_other_sources_tests(self):
        self.write("big/payee.go", "package p\n")
        self.write("big/payee_code.go", "package p\n")
        self.write("big/payee_code_test.go", go_test("TestPayeeCode"))
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()
        self.touch("big/payee.go")
        self.assertEqual(self.quick("run")[1], [])
        self.assertEqual(self.uncovered(), ["UNCOVERED big/payee.go"])

    def test_names_in_comments_and_strings_are_not_calls(self):
        self.touch("big/query.go")
        self.assertEqual(self.uncovered(), ["UNCOVERED big/query.go"])

    def test_methods_count_only_with_multiword_names(self):
        self.write("big/guard.go", "package p\n\ntype g struct{}\n\nfunc (g) Scan() {}\n\nfunc (g) ScanAll() {}\n")
        self.write("big/one_test.go", go_test("TestOne") + "\nfunc one() { rows.Scan() }\n")
        self.write("big/two_test.go", go_test("TestTwo") + "\nfunc two() { g{}.ScanAll() }\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()
        self.touch("big/guard.go")
        self.assertEqual(self.quick("run")[1], [PICKED.format("TestTwo")])

    def test_changed_test_helper_runs_its_users(self):
        self.touch("big/help_test.go")
        self.assertEqual(self.quick("run")[1], [PICKED.format("TestHelp|TestUser")])

    def test_rename_counts_both_ends(self):
        self.git("mv", "big/order.go", "big/wallet_order.go")
        self.assertEqual(self.uncovered(), ["UNCOVERED big/order.go", "UNCOVERED big/wallet_order.go"])

    def test_build_tagged_file_is_uncovered(self):
        self.write("small/live_test.go", "//go:build live\n\n" + go_test("TestLive"))
        self.assertEqual(self.uncovered(), ["UNCOVERED small/live_test.go"])

    def test_source_tested_only_by_build_tagged_tests_is_uncovered(self):
        self.write("bare/b_test.go", "//go:build live\n\n" + go_test("TestLive"))
        self.write("big/query_test.go", "//go:build live\n\n" + go_test("TestQuery"))
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()
        self.touch("bare/b.go", "big/query.go")
        self.assertEqual(self.quick("run")[1], [])
        self.assertEqual(self.uncovered(), ["UNCOVERED bare/b.go", "UNCOVERED big/query.go"])

    def test_ignored_files_do_not_count(self):
        self.write("big/ignored_test.go", go_test("TestIgnored"))
        self.assertEqual(self.quick("run")[1], [])

    def test_listing_leaves_the_index_untouched(self):
        os.utime(self.repo / "small/a.go", (1, 1))
        before = (self.repo / ".git/index").read_bytes()
        self.assertEqual(self.uncovered(), [])
        self.assertEqual((self.repo / ".git/index").read_bytes(), before)

    def test_split_folder_is_normalized_and_must_exist(self):
        self.touch("big/order.go")
        self.assertEqual(self.quick("run", split="big/")[1], [PICKED.format("TestOrder|TestOrderMySQL")])
        result, calls = self.quick("run", split="bgi")
        self.assertEqual((result.returncode, calls), (2, []))
        self.assertIn("--split 目錄不存在：bgi", result.stderr)

    def test_changed_test_file_runs_its_own_tests(self):
        self.touch("big/orders_test.go")
        self.assertEqual(self.quick("run")[1], [PICKED.format("TestOrdersOther")])

    def test_committed_and_untracked_changes_count(self):
        self.touch("small/a.go")
        self.commit()
        self.write("big/new_test.go", go_test("TestNew"))
        self.assertEqual(self.quick("run")[1], [WHOLE, PICKED.format("TestNew")])

    def test_uncovered_lists_what_quick_cannot_verify(self):
        self.touch("bare/b.go", "go.mod", "small/a.go")
        (self.repo / "big/order.go").unlink()
        self.write("README.md", "x")
        self.write("bruno/x.bru", "x")
        self.assertEqual(self.uncovered(), ["UNCOVERED bare/b.go", "UNCOVERED big/order.go", "UNCOVERED go.mod"])

    def test_nothing_changed(self):
        result, calls = self.quick("run")
        self.assertEqual((result.returncode, calls), (0, []))
        self.assertEqual(self.uncovered(), [])

    def test_both_runs_finish_and_any_failure_fails(self):
        self.touch("small/a.go", "big/order.go")
        for env, code in (({"PKG_RC": "1"}, 1), ({"SPLIT_RC": "1"}, 1), ({"PKG_RC": "2", "SPLIT_RC": "1"}, 2), ({"PKG_RC": "kill", "SPLIT_RC": "1"}, -9 % 256), ({}, 0)):
            result, calls = self.quick("run", **env)
            self.assertEqual((result.returncode, len(calls)), (code, 2), env)

    def test_bad_base_exits_2(self):
        self.base = "nope"
        for mode in ("run", "uncovered"):
            result, calls = self.quick(mode)
            self.assertEqual((result.returncode, calls), (2, []))
            self.assertIn("go_quick: git diff-index", result.stderr)


if __name__ == "__main__":
    unittest.main()
