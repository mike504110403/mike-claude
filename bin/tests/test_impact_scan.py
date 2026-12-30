import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "impact-scan")
DATE = "2027-01-05T12:00:00"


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

    def git(self, name, *args):
        env = dict(os.environ, GIT_AUTHOR_DATE=DATE, GIT_COMMITTER_DATE=DATE)
        done = subprocess.run(["git", "-C", os.path.join(self.root, name), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               *args], check=True, capture_output=True, text=True, env=env)
        return done.stdout.strip()

    def write(self, name, file, text):
        target = os.path.join(self.root, name, file)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(text)

    def commit(self, name, message):
        self.git(name, "add", "-A")
        self.git(name, "commit", "-qm", message)

    def publish(self, name, branch, ref="HEAD"):
        self.git(name, "update-ref", "refs/remotes/origin/" + branch, ref)

    def branch(self, name, files, slug="demo"):
        self.git(name, "checkout", "-q", "-b", "feature/" + slug, "refs/remotes/origin/prod")
        for file, text in files.items():
            self.write(name, file, text)
        self.commit(name, "feat: 改")

    def merge(self, name, slug="demo"):
        self.merge_ref(name, "feature/" + slug)

    def merge_ref(self, name, branch):
        self.git(name, "checkout", "-q", "online")
        self.git(name, "merge", "-q", "--no-ff", "-m", f"Merge branch '{branch}' into online：改", branch)

    def test_shared_line_and_other_test_line_do_not_count_as_own_changes(self):
        self.repos["api"]["also"] = ["main", "m8-online", "nowhere"]
        self.save_repos()
        self.git("api", "checkout", "-q", "-b", "main")
        self.write("api", "wallet.go", "ManualDeposit // 別人改的\n")
        self.commit("api", "別的需求")
        for line in ("main", "m8-online"):
            self.publish("api", line)
        self.git("api", "checkout", "-q", "-b", "feature/demo")
        self.write("api", "other.go", "y\n")
        self.commit("api", "feat: 改")
        self.assertEqual(self.scan()[0], 0)
        self.assertEqual(self.run_tool("mark", "demo", "改", "api:wallet.go")[0], 0)
        self.run_tool("mark", "demo", "不改", "--why", "x", "api:README.md", "web:src/list.vue")
        code, out = self.run_tool("check", "--repo", os.path.join(self.root, "api"))
        self.assertEqual(code, 1, out)
        self.assertIn("wallet.go", out)
        self.git("api", "checkout", "-q", "main")
        self.git("api", "checkout", "-q", "--detach")
        self.assertEqual(self.run_tool("check", "--repo", os.path.join(self.root, "api"))[0], 0)

    def test_second_site_is_still_checked_after_the_first_one_was_published(self):
        self.repos["api"]["also"] = ["main", "m8-online"]
        self.save_repos()
        self.git("api", "checkout", "-q", "-b", "feature/demo")
        self.write("api", "other.go", "y\n")
        self.commit("api", "feat: 改")
        self.assertEqual(self.scan()[0], 0)
        self.git("api", "branch", "main", "online")
        self.git("api", "branch", "m8-online", "online")
        for line in ("main", "m8-online"):
            self.git("api", "checkout", "-q", line)
            self.git("api", "merge", "-q", "--no-ff", "-m", f"Merge branch 'feature/demo' into {line}：改", "feature/demo")
            self.publish("api", line)
            self.merge_ref("api", "feature/demo")
            code, out = self.run_tool("check", "--repo", os.path.join(self.root, "api"))
            self.assertEqual(code, 1, (line, out))
            self.git("api", "reset", "-q", "--hard", "HEAD~1")
        self.git("api", "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into online", "main")
        code, out = self.run_tool("check", "--repo", os.path.join(self.root, "api"))
        self.assertEqual(code, 0, out)

    def test_unnamed_merge_and_detached_feature_are_still_checked(self):
        self.repos["api"]["also"] = ["m8-online"]
        self.save_repos()
        check = ("check", "--repo", os.path.join(self.root, "api"))
        self.git("api", "checkout", "-q", "-b", "feature/demo")
        self.write("api", "other.go", "y\n")
        self.commit("api", "feat: 改")
        self.assertEqual(self.scan()[0], 0)
        self.git("api", "checkout", "-q", "-b", "m8-online", "online")
        self.git("api", "merge", "-q", "--no-ff", "-m", "合併本批", "feature/demo")
        self.publish("api", "m8-online")
        self.git("api", "checkout", "-q", "--detach", "feature/demo")
        self.assertEqual(self.run_tool(*check)[0], 1)
        self.git("api", "checkout", "-q", "online")
        self.git("api", "merge", "-q", "--no-ff", "-m", "合併本批上測試站", "feature/demo")
        self.assertEqual(self.run_tool(*check)[0], 1)

    def test_reopened_and_per_site_branches_use_the_list_of_their_need(self):
        self.assertEqual(self.scan("--name", "人工入款")[0], 0)
        for marks in (("改", "api:wallet.go"), ("不改", "--why", "x", "api:wallet_test.go", "web:src/list.vue")):
            code, out = self.run_tool("mark", "demo", *marks)
            self.assertEqual(code, 0, out)
        self.branch("api", {"wallet.go": "ManualDeposit // 改\n"}, slug="demo-m5")
        check = ("check", "--repo", os.path.join(self.root, "api"))
        code, out = self.run_tool(*check)
        self.assertEqual((code, "demo-m5：沒有影響面清單" in out), (1, True), out)
        self.repos["api"]["split"] = True
        self.save_repos()
        code, out = self.run_tool(*check)
        self.assertEqual(code, 0, out)
        self.git("api", "branch", "-m", "feature/demo-m5", "feature/demo-v2")
        code, out = self.run_tool(*check)
        self.assertEqual(code, 0, out)
        self.run_tool("mark", "demo", "改", "web:src/list.vue")
        self.merge("api", "demo-v2")
        code, out = self.run_tool(*check)
        self.assertEqual((code, "還沒開" in out), (1, True), out)
        self.branch("web", {"src/list.vue": "<p>人工入款 改</p>\n"}, slug="demo-v2")
        code, out = self.run_tool(*check)
        self.assertEqual(code, 0, out)

    def test_repo_lines_come_from_the_branch_policy(self):
        loader = importlib.machinery.SourceFileLoader("impact_scan", SCRIPT)
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader("impact_scan", loader))
        loader.exec_module(module)
        lines = {name: (spec["test"], spec["prod"], spec["also"]) for name, spec in module.repos().items()}
        self.assertEqual(lines["game-core"], ("online", ["m5-prod", "m8-prod"], ["main", "m8-online"]))
        self.assertEqual(lines["m6_web"], ("online", ["prod", "m8-prod"], ["main", "m8-online"]))
        self.assertEqual(lines["frontend"], ("online", ["m5-prod"], []))
        self.assertEqual(lines["auto-bet"], ("online", ["m5-prod", "m8-prod"], []))
        with open(os.path.join(os.path.dirname(SCRIPT), "release-flow.json"), encoding="utf-8") as handle:
            batch = json.load(handle)["lottery"]["batch"]
        self.assertLessEqual({os.path.basename(path) for path in batch}, set(lines))
        for path, stations in batch.items():
            self.assertEqual(stations, lines[os.path.basename(path)][1], path)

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
        self.git("api", "update-ref", "-d", "refs/remotes/origin/m8-prod")
        code, out = self.scan()
        self.assertEqual(code, 2)
        self.assertIn("api：找不到正式分支 origin/m8-prod", out)
        self.assertFalse(os.path.exists(os.path.join(self.needs, "demo.impact.json")))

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

    def test_missing_list_blocks_unless_exempt(self):
        self.branch("api", {"other.go": "y\n"})
        self.assertIn("沒有影響面清單", self.check("api")[1])
        note = os.path.join(self.needs, "demo.md")
        for text, expected in (("影響面：不適用（）\n", 1), ("影響面：不適用\n", 1), ("影響面：不適用（原因）\n", 1), ("影響面：不適用（只改文案）\n", 0), ("- **影響面：不適用(只改文案)**\n", 0)):
            with open(note, "w", encoding="utf-8") as handle:
                handle.write("# 需求\n" + text)
            self.assertEqual(self.check("api")[0], expected, text)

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

    def test_queued_commit_is_recognised_after_branch_moved_or_squashed(self):
        self.scan("--name", "人工入款")
        for move in ("commit", "squash"):
            with self.subTest(move):
                self.branch("api", {"other.go": "y\n"}, slug=move)
                self.write("api", "other.go", "z\n")
                self.commit("api", "第二顆")
                queued = self.git("api", "rev-parse", "HEAD")
                if move == "commit":
                    self.write("api", "other.go", "w\n")
                    self.commit("api", "又一顆")
                else:
                    self.git("api", "reset", "-q", "--soft", "refs/remotes/origin/prod")
                    self.git("api", "commit", "-qm", "壓成一顆")
                self.git("api", "checkout", "-q", "--detach", queued)
                code, out = self.check("api")
                self.assertEqual(code, 1)
                self.assertIn(f"{move}：沒有影響面清單", out)

    def test_unrecognised_detached_commit_blocks_but_published_one_passes(self):
        self.git("api", "checkout", "-q", "--detach", "refs/remotes/origin/prod")
        self.assertEqual(self.check("api")[0], 0)
        self.write("api", "other.go", "y\n")
        self.commit("api", "沒有分支")
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("認不出這份內容屬於哪條分支", out)

    def test_merge_source_is_found_whatever_the_message_says(self):
        self.branch("api", {"other.go": "y\n"})
        for subject in ("Merge feature/demo into online：改", "Merge remote-tracking branch 'origin/feature/demo' into online",
                        "Merge branch 'feature/demo' into HEAD", "把 demo 合進來"):
            with self.subTest(subject):
                self.git("api", "checkout", "-q", "-B", "online", "refs/remotes/origin/online")
                self.git("api", "merge", "-q", "--no-ff", "-m", subject, "feature/demo")
                self.assertIn("demo：沒有影響面清單", self.check("api")[1])
        self.git("api", "checkout", "-q", "-B", "m8-online", "refs/remotes/origin/prod")
        self.git("api", "merge", "-q", "--no-ff", "-m", "Merge branch 'feature/demo' into m8-online", "feature/demo")
        self.assertEqual(self.check("api")[0], 1)
        self.git("api", "checkout", "-q", "-b", "release/1")
        self.assertEqual(self.check("api")[0], 0)

    def test_merge_from_unknown_source_blocks_and_production_merge_passes(self):
        self.git("api", "checkout", "-q", "--detach", "refs/remotes/origin/prod")
        self.write("api", "other.go", "y\n")
        self.commit("api", "來路不明")
        source = self.git("api", "rev-parse", "HEAD")
        self.git("api", "checkout", "-q", "online")
        self.git("api", "merge", "-q", "--no-ff", "-m", "合併", source)
        code, out = self.check("api")
        self.assertEqual(code, 1)
        self.assertIn("認不出是哪條分支", out)
        self.publish("api", "prod", source)
        self.assertEqual(self.check("api")[0], 0)

    def test_every_unpushed_need_is_checked_and_pushed_ones_are_not(self):
        for slug in ("one", "two"):
            self.branch("api", {slug + ".go": "y\n"}, slug=slug)
            self.merge("api", slug)
        out = self.check("api")[1]
        self.assertIn("one：沒有影響面清單", out)
        self.assertIn("two：沒有影響面清單", out)
        self.publish("api", "online", "online^1")
        self.assertNotIn("one：", self.check("api")[1])
        self.publish("api", "online")
        self.assertEqual(self.check("api")[0], 0)

    def test_branch_cut_from_another_feature_does_not_borrow_its_changes(self):
        self.branch("api", {"wallet.go": "ManualDeposit 2\n"}, slug="parent")
        self.git("api", "checkout", "-q", "-b", "feature/demo")
        self.write("api", "other.go", "y\n")
        self.commit("api", "feat: 子")
        self.ready()
        self.assertEqual(self.check("api")[0], 0)
        self.scan("--after", "parent")
        self.assertIn("wallet.go 標了改，這條分支沒動到", self.check("api")[1])

    def test_parent_branch_new_files_do_not_block_the_child(self):
        self.branch("api", {"parent_new.go": "ManualDeposit\n"}, slug="parent")
        self.git("api", "checkout", "-q", "-b", "feature/demo")
        self.write("api", "wallet.go", "ManualDeposit 2\n")
        self.commit("api", "feat: 子")
        self.ready()
        self.assertEqual(self.scan("--after", "parent")[0], 0)
        code, out = self.check("api")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.scan("--after", "typo")[0], 2)

    def test_shared_main_line_is_opened_up(self):
        self.git("api", "checkout", "-q", "-b", "main", "refs/remotes/origin/prod")
        self.write("api", "ci.yml", "x\n")
        self.commit("api", "共用設定")
        self.git("api", "checkout", "-q", "-b", "m8-online", "refs/remotes/origin/prod")
        self.git("api", "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into m8-online", "main")
        self.assertEqual(self.check("api")[0], 0)
        self.branch("api", {"other.go": "y\n"})
        self.git("api", "checkout", "-q", "main")
        self.git("api", "merge", "-q", "--no-ff", "-m", "Merge branch 'feature/demo' into main", "feature/demo")
        self.git("api", "checkout", "-q", "m8-online")
        self.git("api", "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into m8-online", "main")
        self.assertIn("demo：沒有影響面清單", self.check("api")[1])

    def test_merged_branch_wins_over_a_name_in_the_message(self):
        self.branch("api", {"other.go": "y\n"})
        self.git("api", "checkout", "-q", "online")
        self.git("api", "merge", "-q", "--no-ff", "-m", "合併，取代 feature/elsewhere", "feature/demo")
        self.assertIn("demo：沒有影響面清單", self.check("api")[1])

    def test_unreadable_content_is_an_error_not_zero_hits(self):
        blob = self.git("web", "rev-parse", "origin/prod:src/list.vue")
        path = os.path.join(self.root, "web", ".git", "objects", blob[:2], blob[2:])
        os.chmod(path, 0o600)
        os.remove(path)
        code, out = self.scan("--name", "人工入款")
        self.assertEqual(code, 2)
        self.assertIn("搜尋失敗", out)

    def test_released_branch_still_counts_as_done(self):
        self.ready()
        self.branch("api", {"wallet.go": "ManualDeposit 2\n"})
        self.merge("api")
        self.branch("web", {"src/list.vue": "<p>人工入款 2</p>\n"})
        self.git("web", "checkout", "-q", "-b", "release", "refs/remotes/origin/prod")
        self.git("web", "merge", "-q", "--no-ff", "-m", "上線", "feature/demo")
        for number in range(3):
            self.write("web", "src/other.vue", str(number))
            self.commit("web", "之後的上線")
        self.publish("web", "prod")
        code, out = self.check("api")
        self.assertEqual(code, 0, out)

    def test_branch_that_existed_before_rollout_is_listed_not_dated(self):
        self.branch("api", {"other.go": "y\n"}, slug="old")
        self.assertEqual(self.check("api")[0], 1)
        with open(os.path.join(self.needs, "_impact-exempt.txt"), "w", encoding="utf-8") as handle:
            handle.write("older\nold\n")
        self.assertEqual(self.check("api")[0], 0)
        self.git("api", "reset", "-q", "--soft", "refs/remotes/origin/prod")
        self.git("api", "commit", "-qm", "壓成一顆")
        self.assertEqual(self.check("api")[0], 0)

    def test_wildcard_never_overwrites_a_decision(self):
        self.scan()
        self.run_tool("mark", "demo", "改", "api:wallet.go")
        out = self.run_tool("mark", "demo", "不改", "--why", "無關", "api:*")[1]
        self.assertIn("1 個已標過的檔沒動", out)
        self.assertEqual(self.files("api")["wallet.go"]["do"], "改")
        self.run_tool("mark", "demo", "不改", "--why", "看錯", "api:wallet.go")
        self.assertEqual(self.files("api")["wallet.go"]["do"], "不改")

    def test_zero_hit_terms_are_called_out(self):
        out = self.scan("--name", "人工入款", "--name", "人工入賬")[1]
        self.assertIn("「人工入賬」0 筆", out)
        self.assertNotIn("「人工入款」0 筆", out)
        self.assertNotIn("「ManualDeposit」0 筆", out)

    def test_marked_change_survives_rescan_after_the_word_is_gone(self):
        self.ready()
        self.branch("web", {"src/list.vue": "<p>x</p>\n"})
        self.publish("web", "prod")
        self.scan()
        self.assertEqual(self.files("web")["src/list.vue"]["do"], "改")

    def test_renamed_file_counts_as_touched(self):
        self.ready()
        self.branch("api", {"other.go": "y\n"})
        self.git("api", "mv", "wallet.go", "renamed.go")
        self.assertEqual(self.check("api")[0], 0)

    def test_hotfix_and_remote_only_branch_are_found(self):
        self.ready()
        self.branch("api", {"wallet.go": "ManualDeposit 2\n"})
        self.git("api", "branch", "-m", "hotfix/demo")
        self.merge_ref("api", "hotfix/demo")
        self.branch("web", {"src/list.vue": "<p>人工入款 2</p>\n"})
        self.publish("web", "hotfix/demo")
        self.git("web", "checkout", "-q", "online")
        self.git("web", "update-ref", "-d", "refs/heads/feature/demo")
        code, out = self.check("api")
        self.assertEqual(code, 0, out)

    def test_parallel_marks_are_all_kept(self):
        names = [f"f{number}.go" for number in range(12)]
        for name in names:
            self.write("api", name, "ManualDeposit\n")
        self.commit("api", "多檔")
        self.publish("api", "prod")
        self.scan()
        env = dict(os.environ, IMPACT_SCAN_NEEDS=self.needs, IMPACT_SCAN_REPOS=self.repos_file)
        running = [subprocess.Popen([sys.executable, SCRIPT, "mark", "demo", "改", "api:" + name], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for name in names]
        self.assertEqual({process.wait() for process in running}, {0})
        self.assertEqual({self.files("api")[name]["do"] for name in names}, {"改"})


if __name__ == "__main__":
    unittest.main()
