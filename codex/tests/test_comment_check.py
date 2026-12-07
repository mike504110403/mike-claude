"""comment_check PostToolUse hook: apply_patch payloads only; temp directories only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "assets" / "hooks" / "comment_check.py"
RULE = "全域寫法規則：新增的碼預設不寫註解。只保留解釋非顯而易見「為什麼」的承重註解，其餘刪掉；確定要保留就不用理會這則提醒。"


def patch(*sections):
    return "*** Begin Patch\n" + "\n".join(sections) + "\n*** End Patch"


def add(path, *lines):
    return "*** Add File: {}\n".format(path) + "\n".join("+" + line for line in lines)


def update(path, *lines):
    return "*** Update File: {}\n@@\n".format(path) + "\n".join(lines)


class CommentCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def run_raw(self, text):
        return subprocess.run([sys.executable, str(HOOK)], input=text, text=True, capture_output=True, cwd=str(self.root))

    def run_patch(self, command, **overrides):
        event = {"hook_event_name": "PostToolUse", "cwd": str(self.root), "tool_name": "apply_patch", "tool_input": {"command": command}}
        event.update(overrides)
        return self.run_raw(json.dumps(event))

    def context(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        value = json.loads(result.stdout)
        self.assertNotIn("decision", value)
        self.assertNotIn("permissionDecision", json.dumps(value))
        self.assertEqual(value["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        return value["hookSpecificOutput"]["additionalContext"]

    def assertSilent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_added_comment_reminds_with_expected_format(self):
        text = self.context(self.run_patch(patch(add("a.go", "x := 1", "// 設定 x"))))
        self.assertEqual(text, "本次寫入新增了 1 行註解（a.go）：\n// 設定 x\n" + RULE)

    def test_code_only_change_is_silent(self):
        self.assertSilent(self.run_patch(patch(add("a.go", "x := 1", "y := 2 // trailing", 'u := "http://a.b"'))))

    def test_removed_and_context_comment_lines_do_not_count(self):
        body = update("a.py", " # 舊註解", "-# 被刪註解", "-x = 1", "+x = 2")
        self.assertSilent(self.run_patch(patch(body)))

    def test_comment_added_in_update_hunk_counts(self):
        text = self.context(self.run_patch(patch(update("a.py", " x = 1", "+# 新註解", " y = 2"))))
        self.assertIn("本次寫入新增了 1 行註解（a.py）：\n# 新註解\n", text)

    def test_moved_comment_text_is_not_new(self):
        body = update("a.py", "-    # 舊", "+# 舊", "-x = 1", "+x = 2")
        self.assertSilent(self.run_patch(patch(body)))

    def test_comment_duplicated_once_more_counts_once(self):
        body = update("a.py", " # 舊", "+# 舊")
        self.assertIn("新增了 1 行註解", self.context(self.run_patch(patch(body))))

    def test_exemptions(self):
        for name, line in (("a.go", "//go:generate stringer"), ("a.go", "//nolint:errcheck"), ("a.go", "// @Router /x [get]"),
                           ("a.sh", "#!/usr/bin/env bash"), ("a.py", "# noqa: E501"), ("a.py", "# type: ignore"),
                           ("a.ts", "// eslint-disable-next-line no-console"), ("a.ts", "// @ts-ignore"), ("a.html", "<!-- prettier-ignore -->")):
            with self.subTest(line=line):
                self.assertSilent(self.run_patch(patch(add(name, "x", line))))
        text = self.context(self.run_patch(patch(add("a.go", "//nolint", "// 真註解"))))
        self.assertIn("新增了 1 行註解", text)
        self.assertIn("// @todo 補測試", self.context(self.run_patch(patch(add("a.go", "// @todo 補測試")))))

    def test_comment_styles_by_extension(self):
        for name, line in (("a.go", "// c"), ("a.go", "/* c */"), ("a.css", "/* c */"), ("a.tsx", "{/* c */}"), ("a.vue", "<!-- c -->"),
                           ("a.py", "# c"), ("a.yml", "# c"), ("a.less", "// c")):
            with self.subTest(name=name, line=line):
                self.context(self.run_patch(patch(add(name, "x", line))))
        for name, line in (("a.go", "*p = 1"), ("a.go", " * 續行"), ("a.css", "// x"), ("a.py", "// x"), ("a.go", "# x"), ("a.ts", "{/* c */}")):
            with self.subTest(name=name, line=line):
                self.assertSilent(self.run_patch(patch(add(name, "x", line))))

    def test_markdown_and_unlisted_extensions_are_skipped(self):
        for name in ("a.md", "a.json", "a.txt", "Makefile", "a.toml"):
            with self.subTest(name=name):
                self.assertSilent(self.run_patch(patch(add(name, "# 標題", "// c"))))

    def test_multi_file_patch_reports_each_file_with_one_rule(self):
        command = patch(add("a.go", "// 甲"), add("b.md", "# 標題"), update("sub/c.py", " x = 1", "+# 乙", "+# 丙"), add("d.go", "y := 1"))
        text = self.context(self.run_patch(command))
        self.assertEqual(text, "本次寫入新增了 1 行註解（a.go）：\n// 甲\n本次寫入新增了 2 行註解（c.py）：\n# 乙\n# 丙\n" + RULE)

    def test_deleted_file_content_is_ignored(self):
        self.assertSilent(self.run_patch(patch("*** Delete File: a.go")))

    def test_moved_file_uses_destination_extension(self):
        body = "*** Update File: a.txt\n*** Move to: a.py\n@@\n+# 新註解"
        self.assertIn("（a.py）", self.context(self.run_patch(patch(body))))

    def test_at_most_five_lines_of_120_chars_with_escaped_controls(self):
        text = self.context(self.run_patch(patch(add("a.go", *["// 註解 {}".format(i) for i in range(8)]))))
        self.assertIn("新增了 8 行註解", text)
        self.assertEqual(len([line for line in text.split("\n") if line.startswith("// 註解")]), 5)
        long_line = [line for line in self.context(self.run_patch(patch(add("a.go", "// " + "a" * 300)))).split("\n") if line.startswith("// aaa")]
        self.assertEqual([len(line) for line in long_line], [120])
        text = self.context(self.run_patch(patch(add("a.go", "// a\x1b[31mb\x07"))))
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)
        self.assertIn("\\x1b", text)
        self.assertIn("\\x07", text)

    def test_non_utf8_console_encoding_still_gets_ascii_json_reminder(self):
        event = {"hook_event_name": "PostToolUse", "cwd": str(self.root), "tool_name": "apply_patch", "tool_input": {"command": patch(add("a.go", "// 中文註解"))}}
        result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event, ensure_ascii=False).encode("utf-8"), capture_output=True,
                                env=dict(os.environ, PYTHONIOENCODING="cp1252"))
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.decode("ascii").strip())
        self.assertIn("// 中文註解", json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_file_names_are_escaped_too(self):
        text = self.context(self.run_patch(patch(add("a\x1b[31m.go", "// c"))))
        self.assertNotIn("\x1b", text)
        self.assertIn("a\\x1b[31m.go", text)

    def test_at_most_ten_files_are_listed_with_remainder_count(self):
        text = self.context(self.run_patch(patch(*[add("f{}.go".format(i), "// c") for i in range(13)])))
        self.assertEqual(text.count("本次寫入新增了 1 行註解"), 10)
        self.assertIn("（f9.go）", text)
        self.assertNotIn("（f10.go）", text)
        self.assertIn("\n另有 3 個檔\n" + RULE, text)

    def test_ten_files_have_no_remainder_line(self):
        text = self.context(self.run_patch(patch(*[add("f{}.go".format(i), "// c") for i in range(10)])))
        self.assertNotIn("另有", text)

    def test_unsafe_or_invalid_payloads_exit_zero_silently(self):
        for text in ("", "not json", "[]", "null", "{}", json.dumps({"hook_event_name": "PostToolUse"})):
            with self.subTest(text=text):
                self.assertSilent(self.run_raw(text))
        self.assertSilent(self.run_patch("not a patch"))
        self.assertSilent(self.run_patch(patch(add("../escape.go", "// c"))))
        self.assertSilent(self.run_patch(patch(add("a.go", "// c")), tool_name="Bash"))
        self.assertSilent(self.run_patch(patch(add("a.go", "// c")), hook_event_name="PreToolUse"))
        self.assertSilent(self.run_patch(patch(add("a.go", "// c")), cwd="relative"))
        self.assertSilent(self.run_patch(patch(add("a.go", "// c")), tool_input="oops"))

    def test_edit_and_write_payloads_without_patch_text_are_silent(self):
        for tool in ("Edit", "Write"):
            with self.subTest(tool=tool):
                event = {"hook_event_name": "PostToolUse", "cwd": str(self.root), "tool_name": tool, "tool_input": {"file_path": "a.go"}}
                self.assertSilent(self.run_raw(json.dumps(event)))


if __name__ == "__main__":
    unittest.main()
