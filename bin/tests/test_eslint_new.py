#!/usr/bin/env python3
"""eslint_new 的測試；eslint 用假執行檔：每出現一次 BAD 算一個 no-bad error，FATAL 讓它 exit 2。"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "checks", "eslint_new.py")
FAKE = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if "--stdin" in args:
    inputs = [(os.path.join(os.getcwd(), args[args.index("--stdin-filename") + 1]), sys.stdin.read())]
else:
    inputs = [(os.path.join(os.getcwd(), p), open(p).read()) for p in args[args.index("--") + 1:]]
if any("FATAL" in text for _, text in inputs):
    sys.exit(2)
out = [{"filePath": p, "messages": [{"ruleId": "no-bad", "severity": 2}] * t.count("BAD")
        + [{"ruleId": "soft", "severity": 1}] * t.count("SOFT")} for p, t in inputs]
print(json.dumps(out))
sys.exit(1 if any(m["severity"] == 2 for r in out for m in r["messages"]) else 0)
"""


class EslintNew(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = os.path.join(self.tmp, "app")
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.write(".gitignore", "node_modules\n")
        self.write("node_modules/.bin/eslint", FAKE)
        os.chmod(os.path.join(self.repo, "node_modules/.bin/eslint"), 0o755)
        self.write("src/old.vue", "BAD\n" + "line\n" * 20)
        self.write("src/far.ts", "BAD BAD\n")
        self.commit()
        self.git("checkout", "-q", "-b", "feature/x")

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, env=env)

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_tool(self, *branches):
        bases = [arg for branch in branches or ("main",) for arg in ("--base-branch", branch)]
        p = subprocess.run([sys.executable, "-B", TOOL, "--repo", self.repo, *bases], capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def test_existing_errors_pass(self):
        self.write("src/old.vue", "BAD\nmore SOFT\n" + "line\n" * 20)
        code, out = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assertIn("改到 1 檔，既有 error 1", out)
        self.assertIn("== eslint_new done ==", out)

    def test_added_errors_fail(self):
        self.write("src/old.vue", "BAD BAD\n" + "line\n" * 20)
        self.write("src/new.ts", "BAD\n")
        code, out = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] src/old.vue no-bad +1", out)
        self.assertIn("[FAIL] src/new.ts no-bad +1", out)

    def test_renamed_file_keeps_its_baseline(self):
        self.git("mv", "src/old.vue", "src/moved.vue")
        self.commit()
        self.assertEqual(self.run_tool()[0], 0)

    def test_nearest_base_wins(self):
        self.write("src/other.ts", "BAD\n")
        self.commit()
        self.git("branch", "online")
        self.write("src/mine.ts", "ok\n")
        self.commit()
        self.assertEqual(self.run_tool()[0], 1)
        self.assertEqual(self.run_tool("main", "online")[0], 0)

    def test_nothing_changed_and_other_files(self):
        self.write("README.md", "BAD\n")
        self.assertEqual(self.run_tool()[0], 0)

    def test_broken_eslint_or_ref_is_exit_2(self):
        self.write("src/new.ts", "FATAL\n")
        self.assertEqual(self.run_tool()[0], 2)
        self.assertEqual(self.run_tool("nope")[0], 2)
        os.remove(os.path.join(self.repo, "node_modules/.bin/eslint"))
        self.assertEqual(self.run_tool()[0], 2)


if __name__ == "__main__":
    unittest.main()
