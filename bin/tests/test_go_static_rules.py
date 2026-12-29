#!/usr/bin/env python3
"""go_static_rules.py 的 CLI 測試：在臨時目錄 git init 假 repo，造 base 與 HEAD，一律以 `python3 -I` 呼叫工具。"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS = os.path.join(os.path.dirname(HERE), "checks")
TOOL = os.path.join(CHECKS, "go_static_rules.py")
FIXTURES = os.path.join(CHECKS, "fixtures", "go_static_rules")

RULE_IDS = [
    "unchecked-commit",
    "money-float-input",
    "sprintf-quoted-sql",
    "modify-column-no-comment",
    "wallet-write-outside-tx",
]
FIXTURE_DEST = {rule_id: "svc/x.go" for rule_id in RULE_IDS}
FIXTURE_DEST["money-float-input"] = "dto/request/req.go"

COMMIT_VIOLATION = "package svc\n\nfunc settle(db *gorm.DB) error {\n\ttx := db.Begin()\n\ttx.Commit()\n\treturn nil\n}\n"
FLOAT_STRUCT = "type Req struct {\n\tAmount float64 `json:\"amount\"`\n}\n"
DTO = "dto/request/req.go"
TWO_FUNCS = "package svc\n\nfunc a(tx *gorm.DB) {\n\ttx.Commit()\n}\n\nfunc b(tx *gorm.DB) {\n\ttx.Commit()\n}\n"


def plant_fsmonitor_marker(testcase, repo):
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    marker = os.path.join(tmp.name, "fsmonitor-ran")
    hook = os.path.join(tmp.name, "fsmonitor-hook.sh")
    with open(hook, "w", encoding="utf-8") as f:
        f.write(f"#!/bin/sh\ntouch '{marker}'\n")
    os.chmod(hook, 0o755)
    repo.git("config", "core.fsmonitor", hook)
    return marker


def fixture_text(rule_id, kind):
    with open(os.path.join(FIXTURES, rule_id, f"{kind}.go"), encoding="utf-8") as f:
        return f.read()


class FakeRepo:
    def __init__(self, root):
        self.root = root
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def commit_all(self, message="c"):
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


def run_tool(*args, env=None):
    return subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True, env=env)


def git_spy_env(testcase):
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    log = os.path.join(tmp.name, "hash-object-calls")
    script = os.path.join(tmp.name, "git")
    with open(script, "w", encoding="utf-8") as f:
        f.write(f'#!/bin/sh\ncase " $* " in *" hash-object "*) echo called >> \'{log}\';; esac\nexec {shutil.which("git")} "$@"\n')
    os.chmod(script, 0o755)
    return dict(os.environ, PATH=tmp.name + os.pathsep + os.environ["PATH"]), log


def make_unreadable(testcase, path):
    os.chmod(path, 0)
    testcase.addCleanup(os.chmod, path, 0o644)


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = FakeRepo(tmp.name)
        self.repo.write("README.md", "x\n")
        self.base = self.repo.commit_all("base")

    def check_file(self, rel, *extra, base_ref=None):
        args = ["--file", os.path.join(self.repo.root, rel), "--repo", self.repo.root, *extra]
        if base_ref:
            args += ["--base-ref", base_ref]
        return run_tool(*args)

    def check_diff(self, *extra, base_ref=None):
        return run_tool("--repo", self.repo.root, "--base-ref", base_ref or self.base, *extra)

    def violation_lines(self, result):
        return [line for line in result.stdout.splitlines() if line.startswith("VIOLATION ")]


class RuleFixtureTests(RepoTestCase):
    def run_fixture(self, rule_id, kind):
        rel = FIXTURE_DEST[rule_id]
        self.repo.write(rel, fixture_text(rule_id, kind))
        return self.check_file(rel, "--rule", rule_id)

    def test_every_listed_rule_has_fixture_pair(self):
        listed = [line.split("\t")[0] for line in run_tool("--list-rules").stdout.splitlines()]
        self.assertCountEqual(listed, RULE_IDS)
        for rule_id in listed:
            for kind in ("bad", "good"):
                self.assertTrue(os.path.isfile(os.path.join(FIXTURES, rule_id, f"{kind}.go")), f"{rule_id}/{kind}.go")


def add_fixture_tests():
    for rule_id in RULE_IDS:
        def bad(self, rule_id=rule_id):
            result = self.run_fixture(rule_id, "bad")
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertEqual(len(self.violation_lines(result)), 1, result.stdout)
            self.assertIn(f"VIOLATION {rule_id} {FIXTURE_DEST[rule_id]}:", result.stdout)
            self.assertIn(f"RULE {rule_id}: ", result.stdout)

        def good(self, rule_id=rule_id):
            result = self.run_fixture(rule_id, "good")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, "")

        slug = rule_id.replace("-", "_")
        setattr(RuleFixtureTests, f"test_bad_is_red_{slug}", bad)
        setattr(RuleFixtureTests, f"test_good_is_green_{slug}", good)


add_fixture_tests()


class NewViolationTests(RepoTestCase):
    def test_line_drift_of_existing_violation_is_not_new(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.write("svc/x.go", COMMIT_VIOLATION.replace("package svc\n", "package svc\n\nvar a = 1\nvar b = 2\nvar c = 3\n"))
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_duplicate_in_same_function_is_new_and_reported_at_second_line(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.write("svc/x.go", COMMIT_VIOLATION.replace("\ttx.Commit()\n", "\ttx.Commit()\n\ttx.Commit()\n"))
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violation_lines(result)), 1, result.stdout)
        self.assertIn("svc/x.go:6 tx.Commit()", result.stdout)

    def test_same_text_in_other_function_is_new(self):
        self.repo.write("svc/x.go", TWO_FUNCS.replace("\ttx.Commit()\n}\n\nfunc b", "\ttx.Rollback()\n}\n\nfunc b"))
        base = self.repo.commit_all("only b violates")
        self.repo.write("svc/x.go", TWO_FUNCS)
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violation_lines(result)), 1, result.stdout)
        self.assertIn("svc/x.go:4 tx.Commit()", result.stdout)

    def test_file_missing_at_base_counts_every_violation_as_new(self):
        self.repo.write("svc/new.go", TWO_FUNCS)
        result = self.check_file("svc/new.go")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violation_lines(result)), 2, result.stdout)

    def test_violation_line_is_truncated_and_control_chars_escaped(self):
        sql = 'return fmt.Sprintf("SELECT * FROM t WHERE a = \'%s\' \x1b[31m ' + "x" * 200 + '", g)'
        self.repo.write("svc/x.go", f"package svc\n\nfunc q(g string) string {{\n\t{sql}\n}}\n")
        result = self.check_file("svc/x.go")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("\x1b", result.stdout)
        self.assertIn("\\x1b", result.stdout)
        text = self.violation_lines(result)[0].split(" ", 3)[3]
        self.assertLessEqual(len(text.replace("\\x1b", "?")), 120)

    def test_without_rule_option_every_rule_runs_and_only_hit_rules_get_message(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        result = self.check_file("svc/x.go")
        self.assertEqual(result.returncode, 1)
        messages = [line for line in result.stdout.splitlines() if line.startswith("RULE ")]
        self.assertEqual(len(messages), 1, result.stdout)
        self.assertTrue(messages[0].startswith("RULE unchecked-commit: "))


class IdentityStabilityTests(RepoTestCase):
    def commit_dto(self, text):
        self.repo.write(DTO, text)
        return self.repo.commit_all("dto")

    def test_gofmt_realignment_is_not_new(self):
        base = self.commit_dto("package request\n\n" + FLOAT_STRUCT)
        realigned = "package request\n\ntype Req struct {\n\tAmount        float64 `json:\"amount\"`\n\tLongFieldName string\n}\n"
        self.repo.write(DTO, realigned)
        result = self.check_file(DTO, "--rule", "money-float-input", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_trailing_line_comment_change_is_not_new_but_slashes_in_strings_count(self):
        base = self.commit_dto("package request\n\n" + FLOAT_STRUCT)
        self.repo.write(DTO, "package request\n\n" + FLOAT_STRUCT.replace("`\n", "` // 金額\n"))
        result = self.check_file(DTO, "--rule", "money-float-input", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.repo.write("svc/x.go", 'package svc\n\nfunc q(g string) string {\n\treturn fmt.Sprintf("SELECT 1 FROM t WHERE a = \'%s\' -- //", g)\n}\n')
        base = self.repo.commit_all("sql")
        self.repo.write("svc/x.go", 'package svc\n\nfunc q(g string) string {\n\treturn fmt.Sprintf("SELECT 1 FROM t WHERE a = \'%s\' -- //x", g)\n}\n')
        result = self.check_file("svc/x.go", "--rule", "sprintf-quoted-sql", base_ref=base)
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_inserting_a_method_before_existing_struct_is_not_new(self):
        base = self.commit_dto("package request\n\nfunc first() {}\n\n" + FLOAT_STRUCT)
        self.repo.write(DTO, "package request\n\nfunc first() {}\n\nfunc (r Req) Validate() error {\n\treturn nil\n}\n\n" + FLOAT_STRUCT)
        result = self.check_file(DTO, "--rule", "money-float-input", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_fixing_function_a_while_adding_same_text_in_new_function_b_is_new(self):
        self.repo.write("svc/x.go", "package svc\n\nfunc a(tx *gorm.DB) {\n\ttx.Commit()\n}\n")
        base = self.repo.commit_all("a violates")
        self.repo.write("svc/x.go", "package svc\n\nfunc a(tx *gorm.DB) error {\n\treturn tx.Commit().Error\n}\n\nfunc b(tx *gorm.DB) {\n\ttx.Commit()\n}\n")
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(result.returncode, 1)
        self.assertIn("svc/x.go:8 tx.Commit()", result.stdout)

    def test_braces_in_signature_do_not_end_the_function_early(self):
        self.repo.write("svc/x.go", "package svc\n\nfunc a(tx *gorm.DB) interface{} {\n\ttx.Commit()\n\treturn nil\n}\n")
        base = self.repo.commit_all("a violates")
        self.repo.write("svc/x.go", "package svc\n\nfunc a(tx *gorm.DB) interface{} {\n\treturn nil\n}\n\nfunc b(tx *gorm.DB) interface{} {\n\ttx.Commit()\n\treturn nil\n}\n")
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(self.violation_lines(result), ["VIOLATION unchecked-commit svc/x.go:8 tx.Commit()"])


class ScopeNamingTests(RepoTestCase):
    METHODS = "package svc\n\nfunc (m *A) Up(tx *gorm.DB) {\n\ttx.Commit()\n}\n\nfunc (m *B) Up(tx *gorm.DB) error {\n\treturn tx.Commit().Error\n}\n"

    def test_same_method_name_on_another_receiver_is_not_absorbed(self):
        self.repo.write("svc/m.go", self.METHODS)
        base = self.repo.commit_all("A.Up violates")
        self.repo.write("svc/m.go", self.METHODS.replace("\ttx.Commit()\n}", "\treturn nil\n}", 1).replace(
            "return tx.Commit().Error", "tx.Commit()\n\treturn nil"))
        result = self.check_file("svc/m.go", base_ref=base)
        self.assertEqual(self.violation_lines(result), ["VIOLATION unchecked-commit svc/m.go:8 tx.Commit()"])

    def test_receiver_variable_rename_is_not_new(self):
        self.repo.write("svc/m.go", self.METHODS)
        base = self.repo.commit_all("A.Up violates")
        self.repo.write("svc/m.go", self.METHODS.replace("(m *A)", "(a A[T])").replace("(m *B)", "(b *B)"))
        result = self.check_file("svc/m.go", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_multiline_type_parameters_do_not_make_the_function_bodyless(self):
        self.repo.write("svc/g.go", "package svc\n\nfunc Map[\n\tK comparable,\n](m map[K]V, db *gorm.DB) error {\n\ttx := db.Begin()\n\treturn InsertWalletRecord(tx, m)\n}\n")
        result = self.check_file("svc/g.go", "--rule", "wallet-write-outside-tx")
        self.assertEqual(self.violation_lines(result), ["VIOLATION wallet-write-outside-tx svc/g.go:7 return InsertWalletRecord(tx, m)"])

    def test_body_lines_of_multiline_generic_function_are_scoped_to_it(self):
        self.repo.write(DTO, "package request\n\n" + FLOAT_STRUCT)
        base = self.repo.commit_all("package-level field")
        self.repo.write(DTO, "package request\n\nfunc Map[\n\tK comparable,\n](m map[K]V) {\n\tAmount float64 `json:\"amount\"`\n}\n")
        result = self.check_file(DTO, "--rule", "money-float-input", base_ref=base)
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_multiline_receiver_with_trailing_comma_is_a_function(self):
        self.repo.write("svc/r.go", "package svc\n\nfunc (\n\tm *A,\n) Trailing(db *gorm.DB) error {\n\ttx := db.Begin()\n\treturn m.InsertWalletRecord(tx)\n}\n")
        result = self.check_file("svc/r.go", "--rule", "wallet-write-outside-tx")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_unparsable_function_declaration_is_exit_2_not_silently_skipped(self):
        self.repo.write("svc/bad.go", "package svc\n\nfunc  {\n}\n")
        result = self.check_file("svc/bad.go")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_wallet_call_before_package_level_begin_is_not_reported(self):
        self.repo.write("svc/w.go", "package svc\n\nfunc (r *R) record(rec int) error {\n\treturn r.InsertWalletRecord(rec)\n}\n\nvar tx = db.Begin()\n")
        result = self.check_file("svc/w.go", "--rule", "wallet-write-outside-tx")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_bodyless_declaration_ends_on_its_own_line(self):
        declaration = "package request\n\n//go:linkname nanotime runtime.nanotime\nfunc nanotime() int64\n\n"
        self.repo.write(DTO, declaration + FLOAT_STRUCT)
        base = self.repo.commit_all("bodyless then struct")
        self.repo.write(DTO, declaration + "func (r Req) Validate() error {\n\treturn nil\n}\n\n" + FLOAT_STRUCT)
        result = self.check_file(DTO, "--rule", "money-float-input", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)


class RenameTests(RepoTestCase):
    def test_pure_rename_with_existing_violation_is_not_new(self):
        self.repo.write("svc/old.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.git("mv", "svc/old.go", "svc/renamed.go")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rename_with_added_violation_reports_only_the_added_one(self):
        self.repo.write("svc/old.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.git("mv", "svc/old.go", "svc/renamed.go")
        self.repo.write("svc/renamed.go", COMMIT_VIOLATION + "\nfunc other(tx *gorm.DB) {\n\ttx.Commit()\n}\n")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.violation_lines(result), ["VIOLATION unchecked-commit svc/renamed.go:10 tx.Commit()"])

    def test_single_file_mode_follows_the_rename_source(self):
        self.repo.write("svc/old.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.git("mv", "svc/old.go", "svc/renamed.go")
        self.repo.write("svc/renamed.go", COMMIT_VIOLATION + "\nvar added = 1\n")
        result = self.check_file("svc/renamed.go", "--rule", "unchecked-commit", base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_uncheckable_rename_source_gives_no_credit_for_its_violations(self):
        self.repo.write("services/seed_test.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("violation in a test file")
        self.repo.git("mv", "services/seed_test.go", "services/seed.go")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("VIOLATION unchecked-commit services/seed.go:5", result.stdout)

    def test_rule_scope_at_rename_source_is_judged_by_the_old_path(self):
        self.repo.write("dto/response/w.go", "package response\n\n" + FLOAT_STRUCT)
        base = self.repo.commit_all("float outside dto/request")
        os.makedirs(os.path.join(self.repo.root, "dto", "request"))
        self.repo.git("mv", "dto/response/w.go", "dto/request/w.go")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("VIOLATION money-float-input dto/request/w.go:4", result.stdout)


class ScopeTests(RepoTestCase):
    FLOAT_DTO = "package request\n\ntype Req struct {\n\tAmount float64 `json:\"amount\"`\n}\n"

    def test_money_float_input_only_applies_under_dto_request(self):
        self.repo.write("dto/request/req.go", self.FLOAT_DTO)
        self.repo.write("dto/response/resp.go", self.FLOAT_DTO)
        self.assertEqual(self.check_file("dto/request/req.go", "--rule", "money-float-input").returncode, 1)
        self.assertEqual(self.check_file("dto/response/resp.go", "--rule", "money-float-input").returncode, 0)

    def test_test_files_and_vendor_are_skipped(self):
        for rel in ("svc/x_test.go", "vendor/pkg/x.go", "svc/vendor/x.go"):
            self.repo.write(rel, COMMIT_VIOLATION)
            result = self.check_file(rel)
            self.assertEqual(result.returncode, 0, f"{rel}: {result.stdout}")

    def test_test_files_and_vendor_are_skipped_in_diff_mode(self):
        for rel in ("svc/x_test.go", "vendor/pkg/x.go"):
            self.repo.write(rel, COMMIT_VIOLATION)
        result = self.check_diff()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_file_outside_repo_is_exit_2(self):
        with tempfile.TemporaryDirectory() as other:
            path = os.path.join(other, "x.go")
            with open(path, "w", encoding="utf-8") as f:
                f.write(COMMIT_VIOLATION)
            result = run_tool("--file", path, "--repo", self.repo.root)
        self.assertEqual(result.returncode, 2)


class DiffModeTests(RepoTestCase):
    def test_committed_change_since_base_is_reported(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        self.repo.commit_all("add violation")
        result = self.check_diff()
        self.assertEqual(result.returncode, 1)
        self.assertIn("VIOLATION unchecked-commit svc/x.go:5 tx.Commit()", result.stdout)

    def test_uncommitted_modification_is_reported(self):
        self.repo.write("svc/x.go", "package svc\n\nfunc settle(tx *gorm.DB) {\n\t_ = tx.Commit().Error\n}\n")
        base = self.repo.commit_all("clean")
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violation_lines(result)), 1, result.stdout)

    def test_untracked_file_is_reported(self):
        self.repo.write("svc/untracked.go", COMMIT_VIOLATION)
        result = self.check_diff()
        self.assertEqual(result.returncode, 1)
        self.assertIn("svc/untracked.go:5", result.stdout)

    def test_existing_violation_in_touched_file_is_not_reported(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("with violation")
        self.repo.write("svc/x.go", COMMIT_VIOLATION + "\nvar added = 1\n")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_untouched_file_with_violation_is_not_scanned(self):
        self.repo.write("svc/old.go", COMMIT_VIOLATION)
        base = self.repo.commit_all("old violation")
        self.repo.write("README.md", "changed\n")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_non_go_files_are_ignored(self):
        self.repo.write("docs/x.md", "tx.Commit()\n")
        result = self.check_diff()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_rule_option_limits_diff_mode(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        result = self.check_diff("--rule", "modify-column-no-comment")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_scanned_file_count_is_reported_on_stderr(self):
        self.repo.write("svc/a.go", "package svc\n")
        self.repo.write("svc/b_test.go", "package svc\n")
        self.repo.write("docs/x.md", "x\n")
        result = self.check_diff()
        self.assertIn("go_static_rules: 掃描 1 檔", result.stderr)

    def test_repo_pointing_to_subdirectory_resolves_toplevel(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        result = run_tool("--repo", os.path.join(self.repo.root, "svc"), "--base-ref", self.base)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("VIOLATION unchecked-commit svc/x.go:5", result.stdout)

    def test_git_diff_failure_is_exit_2(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        with open(os.path.join(self.repo.root, ".git", "index"), "wb") as f:
            f.write(b"corrupt")
        result = self.check_diff()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")


class UsageTests(RepoTestCase):
    def test_invalid_base_ref_is_exit_2_in_both_modes(self):
        path = self.repo.write("svc/x.go", COMMIT_VIOLATION)
        single = run_tool("--file", path, "--repo", self.repo.root, "--base-ref", "no-such-ref")
        diff = run_tool("--repo", self.repo.root, "--base-ref", "no-such-ref")
        self.assertEqual(single.returncode, 2, single.stdout + single.stderr)
        self.assertEqual(diff.returncode, 2, diff.stdout + diff.stderr)

    def test_missing_arguments_are_exit_2(self):
        self.assertEqual(run_tool("--repo", self.repo.root).returncode, 2)
        self.assertEqual(run_tool("--base-ref", "HEAD").returncode, 2)
        self.assertEqual(run_tool("--repo", self.repo.root, "--base-ref", "HEAD", "--rule", "nope").returncode, 2)

    def test_unreadable_file_is_exit_2(self):
        result = run_tool("--file", os.path.join(self.repo.root, "missing.go"), "--repo", self.repo.root)
        self.assertEqual(result.returncode, 2)

    def test_list_rules_format(self):
        result = run_tool("--list-rules")
        self.assertEqual(result.returncode, 0)
        rows = [line.split("\t") for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 5)
        for row in rows:
            self.assertEqual(len(row), 3, row)
            self.assertIn(row[0], RULE_IDS)
            self.assertEqual(row[1], "2026-12-07")
            self.assertTrue(row[2])
        sources = {row[0]: row[2] for row in rows}
        self.assertEqual(sources["sprintf-quoted-sql"], "ledgers/archive/lottery-platform-20261229.md:1032")
        self.assertEqual(sources["unchecked-commit"], "ledgers/archive/lottery-platform-20261229.md:1033")
        self.assertEqual(sources["money-float-input"], "ledgers/archive/lottery-platform-20261229.md:1034")

    def test_line_separators_and_bidi_marks_are_escaped_in_output(self):
        sql = 'return fmt.Sprintf("SELECT 1 FROM t WHERE a = \'%s\' \u2028\u2029\u200e\u200f\u061c", g)'
        self.repo.write("svc/x.go", f"package svc\n\nfunc q(g string) string {{\n\t{sql}\n}}\n")
        result = self.check_file("svc/x.go")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout.splitlines()), 2, result.stdout)
        for char, escaped in (("\u2028", "\\u2028"), ("\u2029", "\\u2029"), ("\u200e", "\\u200e"), ("\u200f", "\\u200f"), ("\u061c", "\\u061c")):
            self.assertNotIn(char, result.stdout)
            self.assertIn(escaped, result.stdout)

    def test_touched_but_unchanged_files_are_not_counted_as_scanned(self):
        self.repo.write("svc/x.go", "package svc\n")
        self.repo.write("svc/y.go", "package svc\n")
        self.repo.write("svc/real.go", "package svc\n")
        base = self.repo.commit_all("tracked")
        self.repo.write("svc/z.go", "package svc\n")
        self.repo.write("svc/real.go", "package svc\n\nvar changed = 1\n")
        for rel in ("svc/x.go", "svc/y.go"):
            path = os.path.join(self.repo.root, rel)
            stale = os.stat(path).st_mtime - 100
            os.utime(path, (stale, stale))
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("go_static_rules: 掃描 2 檔", result.stderr)

    def test_check_error_names_the_offending_file_in_diff_mode(self):
        self.repo.write("svc/ok.go", "package svc\n")
        self.repo.write("svc/bad.go", "package svc\n\nfunc  {\n}\n")
        result = self.check_diff()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("svc/bad.go", result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "root 讀得到 chmod 000 的檔")
    def test_single_file_mode_does_not_inspect_unrelated_unreadable_files(self):
        self.repo.write("svc/other.go", "package svc\n")
        base = self.repo.commit_all("tracked")
        other = self.repo.write("svc/other.go", "package svc\n\nvar changed = 1\n")
        make_unreadable(self, other)
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        result = self.check_file("svc/x.go", base_ref=base)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("VIOLATION unchecked-commit svc/x.go:5", result.stdout)

    @unittest.skipIf(os.geteuid() == 0, "root 讀得到 chmod 000 的檔")
    def test_unreadable_stat_dirty_file_makes_diff_mode_exit_2_instead_of_being_dropped(self):
        self.repo.write("svc/other.go", "package svc\n")
        base = self.repo.commit_all("tracked")
        make_unreadable(self, self.repo.write("svc/other.go", "package svc\n\nvar changed = 1\n"))
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_hash_object_runs_only_for_stat_dirty_modifications(self):
        self.repo.write("svc/a.go", "package svc\n")
        self.repo.write("svc/b.go", "package svc\n")
        base = self.repo.commit_all("tracked")
        path = self.repo.write("svc/a.go", "package svc\n\nvar committed = 1\n")
        self.repo.commit_all("modify a")
        settled = os.stat(path).st_mtime - 100
        os.utime(path, (settled, settled))
        self.repo.git("update-index", "--refresh")
        env, log = git_spy_env(self)
        result = run_tool("--repo", self.repo.root, "--base-ref", base, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(os.path.exists(log))
        untouched = os.path.join(self.repo.root, "svc/b.go")
        os.utime(untouched, (settled, settled))
        run_tool("--repo", self.repo.root, "--base-ref", base, env=env)
        self.assertTrue(os.path.exists(log))

    def test_base_resolution_failure_is_prefixed_with_base_ref_and_path(self):
        self.repo.write("svc/x.go", "package svc\n")
        base = self.repo.commit_all("tracked")
        blob = self.repo.git("rev-parse", f"{base}:svc/x.go")
        os.remove(os.path.join(self.repo.root, ".git", "objects", blob[:2], blob[2:]))
        self.repo.write("svc/x.go", "package svc\n\nvar changed = 1\n")
        result = self.check_diff(base_ref=base)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"{base}:svc/x.go：", result.stderr)

    def test_error_messages_escape_control_characters_in_paths_and_refs(self):
        self.repo.write("svc/bad\x1b[31m.go", "package svc\n\nfunc  {\n}\n")
        result = self.check_diff()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn("\x1b", result.stderr)
        self.assertIn("\\x1b", result.stderr)
        forged = run_tool("--repo", self.repo.root, "--base-ref", "no-such\nforged: line\x1b[2K")
        self.assertEqual(forged.returncode, 2)
        self.assertEqual(len(forged.stderr.splitlines()), 1, forged.stderr)
        self.assertNotIn("\x1b", forged.stderr)

    def test_scanning_does_not_write_the_git_index(self):
        self.repo.write("svc/x.go", "package svc\n")
        self.repo.commit_all("tracked")
        path = os.path.join(self.repo.root, "svc/x.go")
        stale = os.stat(path).st_mtime - 100
        os.utime(path, (stale, stale))
        index = os.path.join(self.repo.root, ".git", "index")
        before = os.stat(index).st_mtime_ns
        for result in (self.check_diff(base_ref="HEAD"), self.check_file("svc/x.go")):
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(os.stat(index).st_mtime_ns, before)

    def test_repo_config_fsmonitor_is_not_executed(self):
        self.repo.write("svc/x.go", COMMIT_VIOLATION)
        marker = plant_fsmonitor_marker(self, self.repo)
        for result in (self.check_diff(), self.check_file("svc/x.go")):
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse(os.path.exists(marker))

    def test_isolated_mode_still_imports_go_call_allowlist(self):
        result = subprocess.run([sys.executable, "-I", TOOL, "--list-rules"], capture_output=True, text=True, cwd="/")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ModuleNotFoundError", result.stderr)


if __name__ == "__main__":
    unittest.main()
