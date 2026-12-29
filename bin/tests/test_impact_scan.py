import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "impact-scan")
LATER = "2027-01-05T12:00:00"
EARLIER = "2026-12-01T12:00:00"


class ImpactScan(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = os.path.realpath(temporary.name)
        self.needs = os.path.join(self.root, "needs")
        os.makedirs(os.path.join(self.needs, "done"))
        self.repos = {}
        self.make("api", {"wallet.go": "ManualDeposit // 人工入款\n", "wallet_test.go": "ManualDeposit\n",
                          "other.go": "x\n", "README.md": "人工入款\n"}, ["prod", "m8-prod"])
        self.make("web", {"src/list.vue": "<p>人工入款</p>\n", "src/other.vue": "x\n"}, ["prod"])
        self.repos_file = os.path.join(self.root, "repos.json")
        self.save_repos()

    def save_repos(self):
        with open(self.repos_file, "w", encoding="utf-8") as handle:
            json.dump(self.repos, handle)

    def make(self, name, files, prod):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        self.repos[name] = {"path": path, "test": "online", "prod": prod}
        self.git(name, "init", "-q", "-b", "online")
        for file, text in files.items():
            self.write(name, file, text)
        self.commit(name, "起點")
        for branch in ["online", *prod]:
            self.publish(name, branch)

    def git(self, name, *args, date=LATER):
        env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        done = subprocess.run(["git", "-C", os.path.join(self.root, name), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               *args], check=True, capture_output=True, text=True, env=env)
        return done.stdout.strip()

    def write(self, name, file, text):
        target = os.path.join(self.root, name, file)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(text)

    def commit(self, name, message, date=LATER):
        self.git(name, "add", "-A")
        self.git(name, "commit", "-qm", message, date=date)

    def publish(self, name, branch, ref="HEAD"):
        self.git(name, "update-ref", "refs/remotes/origin/" + branch, ref)

    def branch(self, name, files, slug="demo", date=LATER):
        self.git(name, "checkout", "-q", "-b", "feature/" + slug, "refs/remotes/origin/prod")
        for file, text in files.items():
            self.write(name, file, text)
        self.commit(name, "feat: 改", date)

    def merge(self, name, slug="demo"):
        self.git(name, "checkout", "-q", "online")
        self.git(name, "merge", "-q", "--no-ff", "-m", f"Merge branch 'feature/{slug}' into online：改", "feature/" + slug)

    def run_tool(self, *args):
        env = dict(os.environ, IMPACT_SCAN_NEEDS=self.needs, IMPACT_SCAN_REPOS=self.repos_file)
        done = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env)
        return done.returncode, done.stdout + done.stderr

    def scan(self, *extra, slug="demo"):
        return self.run_tool("scan", slug, "--no-fetch", "--code", "ManualDeposit", *extra)

    def check(self, name):
        return self.run_tool("check", "--repo", os.path.join(self.root, name))

    def files(self, name, slug="demo"):
        with open(os.path.join(self.needs, slug + ".impact.json"), encoding="utf-8") as handle:
            return json.load(handle)["repos"][name]["files"]

    def ready(self):
        self.scan("--name", "人工入款")
        self.run_tool("mark", "demo", "改", "api:wallet.go", "web:src/*.vue")
        self.run_tool("mark", "demo", "不改", "--why", "只用常數名", "api:wallet_test.go")

    def test_code_name_only_misses_frontend_and_warns(self):
        code, out = self.scan()
        self.assertEqual(code, 0)
        self.assertIn("沒有給中文顯示名", out)
        self.assertEqual(self.files("web"), {})

    def test_chinese_name_finds_frontend_and_separates_tests(self):
        code, out = self.scan("--name", "人工入款")
        self.assertEqual(code, 0)
        self.assertNotIn("沒有給中文顯示名", out)
        self.assertEqual(set(self.files("web")), {"src/list.vue"})
        self.assertEqual(set(self.files("api")), {"wallet.go", "wallet_test.go"})
        self.assertIn("api：程式 1、測試 1", out)

    def test_every_production_branch_is_searched(self):
        self.git("api", "checkout", "-q", "-b", "m8")
        self.write("api", "m8_only.go", "manualdeposit\n")
        self.commit("api", "m8")
        self.publish("api", "m8-prod")
        self.scan()
        self.assertIn("m8_only.go", self.files("api"))

    def test_broken_repo_fails_and_saves_nothing(self):
        self.git("web", "update-ref", "-d", "refs/remotes/origin/prod")
        code, out = self.scan()
        self.assertEqual(code, 2)
        self.assertIn("web：找不到正式分支", out)
        self.assertEqual(os.listdir(self.needs), ["done"])

    def test_failed_fetch_is_not_zero_hits(self):
        code, out = self.run_tool("scan", "demo", "--name", "人工入款")
        self.assertEqual(code, 2)
        self.assertIn("fetch 失敗", out)

    def test_rescan_keeps_marks_and_adds_terms(self):
        self.scan()
        self.run_tool("mark", "demo", "不改", "--why", "無關", "api:*")
        self.run_tool("scan", "demo", "--no-fetch", "--name", "人工入款")
        self.assertEqual(self.files("api")["wallet.go"]["why"], "無關")
        self.assertEqual(self.files("web")["src/list.vue"]["do"], "")

    def test_mark_needs_reason_and_existing_file(self):
        self.scan()
        self.assertEqual(self.run_tool("mark", "demo", "不改", "api:wallet.go")[0], 2)
        self.assertEqual(self.run_tool("mark", "demo", "改", "api:wallet.go", "api:nope.go")[0], 2)
        self.assertEqual(self.files("api")["wallet.go"]["do"], "")

    def test_unmarked_file_in_another_repo_blocks(self):
        self.scan("--name", "人工入款")
        self.run_tool("mark", "demo", "改", "api:*")
        self.branch("api", {"wallet.go": "ManualDeposit 2\n", "wallet_test.go": "ManualDeposit 2\n"})
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] demo：web:src/list.vue 沒標", out)

    def test_marked_change_must_be_touched_here(self):
        self.ready()
        self.branch("api", {"other.go": "y\n"})
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("api:wallet.go 標了改，這條分支沒動到", out)

    def test_uncommitted_change_counts_on_feature_branch(self):
        self.ready()
        self.branch("api", {"other.go": "y\n"})
        self.write("api", "wallet.go", "ManualDeposit 2\n")
        self.assertEqual(self.check("api")[0], 0)

    def test_other_repo_is_a_note_on_feature_branch_and_blocks_on_test_branch(self):
        self.ready()
        self.branch("api", {"wallet.go": "ManualDeposit 2\n"})
        code, out = self.check("api")
        self.assertEqual(code, 0, out)
        self.assertIn("NOTE demo：web:src/list.vue 標了改，那邊的分支還沒開", out)
        self.merge("api")
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] demo：web:src/list.vue 標了改，那邊的分支還沒開", out)
        self.branch("web", {"src/other.vue": "y\n"})
        self.assertIn("那邊的分支沒動到", self.check("api")[1])
        self.write("web", "src/list.vue", "<p>人工入款 2</p>\n")
        self.commit("web", "fix: 補")
        self.assertEqual(self.check("api")[0], 0)

    def test_detached_checkout_still_finds_the_need(self):
        self.scan("--name", "人工入款")
        self.branch("api", {"other.go": "y\n"})
        self.git("api", "checkout", "-q", "--detach")
        self.assertEqual(self.check("api")[0], 1)
        self.merge("api")
        self.git("api", "checkout", "-q", "--detach")
        self.assertEqual(self.check("api")[0], 1)

    def test_new_hit_outside_the_list_blocks_unless_branch_touched_it(self):
        self.ready()
        self.branch("api", {"wallet.go": "ManualDeposit 2\n", "new.go": "ManualDeposit\n"})
        self.assertEqual(self.check("api")[0], 0)
        self.git("api", "checkout", "-q", "-b", "p", "refs/remotes/origin/prod")
        self.write("api", "later.go", "ManualDeposit\n")
        self.commit("api", "別人上線")
        self.publish("api", "prod")
        self.git("api", "checkout", "-q", "feature/demo")
        self.git("api", "merge", "-q", "--no-ff", "-m", "合 P", "p")
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("api:later.go 是清單外的命中", out)

    def test_missing_list_blocks_unless_exempt_or_started_earlier(self):
        self.branch("api", {"other.go": "y\n"})
        self.assertIn("沒有影響面清單", self.check("api")[1])
        note = os.path.join(self.needs, "demo.md")
        for text, expected in (("影響面：不適用（）\n", 1), ("影響面：不適用\n", 1), ("影響面：不適用（只改文案）\n", 0)):
            with open(note, "w", encoding="utf-8") as handle:
                handle.write("# 需求\n" + text)
            self.assertEqual(self.check("api")[0], expected, text)
        self.branch("web", {"src/other.vue": "y\n"}, slug="old", date=EARLIER)
        code, out = self.check("web")
        self.assertEqual(code, 0)
        self.assertIn("前動工，不查", out)

    def test_finished_need_is_read_from_done(self):
        self.ready()
        os.rename(os.path.join(self.needs, "demo.impact.json"), os.path.join(self.needs, "done", "demo.impact.json"))
        self.branch("api", {"other.go": "y\n"})
        self.assertIn("標了改，這條分支沒動到", self.check("api")[1])

    def test_test_branch_without_our_merge_passes(self):
        code, out = self.check("api")
        self.assertEqual(code, 0)
        self.assertIn("沒有對應到需求", out)
        self.assertIn("== impact-scan done ==", out)

    def test_unknown_repo_and_corrupt_list_are_errors(self):
        self.branch("api", {"other.go": "y\n"})
        with open(os.path.join(self.needs, "demo.impact.json"), "w", encoding="utf-8") as handle:
            handle.write("{")
        self.assertEqual(self.check("api")[0], 2)
        del self.repos["api"]
        self.save_repos()
        self.assertEqual(self.check("api")[0], 2)


if __name__ == "__main__":
    unittest.main()
