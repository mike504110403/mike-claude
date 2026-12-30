"""site-lines：在暫存目錄建真 git repo（origin 設成對照表內的網址），用 refs/remotes/origin/* 當遠端現況。"""
import os
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site-lines")
LINES = ("main", "m5-prod", "m8-prod", "online", "m8-online")
FINISH = ".gitlab-ci/release_finish.sh"


class SiteLines(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = temporary.name
        self.root = os.path.join(self.home, "lottery")
        self.needs = os.path.join(self.home, ".claude", "needs")
        os.makedirs(self.needs)
        self.make("game-core", "kabo/lottory/backend/game-core", LINES)

    def git(self, repo, *args, date=None):
        stamp = date or str(int(time.time())) + " +0000"
        env = dict(os.environ, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp, GIT_CONFIG_GLOBAL=os.devnull)
        done = subprocess.run(["git", "-C", os.path.join(self.root, repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True, env=env)
        return done.stdout.strip()

    def make(self, repo, path, lines):
        os.makedirs(os.path.join(self.root, repo))
        self.git(repo, "init", "-q", "-b", "seed")
        self.git(repo, "remote", "add", "origin", f"git@git.dnspod8.com:{path}.git")
        self.commit(repo, FINISH)
        for line in lines:
            self.git(repo, "update-ref", "refs/remotes/origin/" + line, "seed")
            if line.endswith("prod"):
                self.grow(repo, line)

    def commit(self, repo, name, date=None):
        target = os.path.join(self.root, repo, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("x\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", name, date=date)

    def grow(self, repo, line):
        """這條線多一顆別條線沒有的 commit。"""
        self.git(repo, "checkout", "-q", "--detach", "origin/" + line)
        self.commit(repo, f"only-{line}")
        self.git(repo, "update-ref", "refs/remotes/origin/" + line, "HEAD")

    def feature(self, slug, start, repo="game-core", date=None):
        self.git(repo, "checkout", "-q", "--detach", "origin/" + start)
        self.commit(repo, slug + ".txt", date)
        self.git(repo, "update-ref", "refs/remotes/origin/feature/" + slug, "HEAD")

    def merge(self, slug, *lines, repo="game-core"):
        for line in lines:
            self.git(repo, "checkout", "-q", "--detach", "origin/" + line)
            self.git(repo, "merge", "-q", "--no-ff", "-m", f"Merge branch 'feature/{slug}' into {line}：x", f"origin/feature/{slug}")
            self.git(repo, "update-ref", "refs/remotes/origin/" + line, "HEAD")

    def declare(self, slug, sites):
        with open(os.path.join(self.needs, slug + ".md"), "w", encoding="utf-8") as handle:
            handle.write(f"# x\n站別：{sites}\n")

    def run_tool(self, *args, fetch=False):
        env = dict(os.environ, HOME=self.home, SITE_LINES_ROOT=self.root, GIT_SSH_COMMAND="false")
        done = subprocess.run([sys.executable, "-I", SCRIPT, *args, *([] if fetch else ["--no-fetch"])], capture_output=True, text=True, env=env)
        return done.returncode, done.stdout + done.stderr

    def cells(self, out, repo="game-core"):
        rows = [line.split("  ") for line in out.splitlines() if line.startswith("  ") and "：" not in line]
        table = [[cell.strip() for cell in row if cell.strip()] for row in rows]
        return dict(zip(table[0][1:], next(row for row in table if row[0] == repo)[1:]))

    def test_wrong_start_shows_which_lines_reject_it(self):
        self.declare("zodiac", "兩站")
        self.feature("zodiac", "m5-prod")
        self.merge("zodiac", "online")
        code, out = self.run_tool("need", "zodiac")
        self.assertEqual(code, 1)
        self.assertEqual(self.cells(out), {"online": "有", "m8-online": "缺", "main": "夾帶 m5-prod", "m5-prod": "缺",
                                           "m8-prod": "夾帶 m5-prod"})
        self.assertIn("測試站：缺 game-core m8-online", out)

    def test_both_sites_done_only_when_every_line_has_it(self):
        self.declare("both", "兩站")
        self.feature("both", "main")
        self.merge("both", "online")
        self.assertEqual(self.run_tool("need", "both", "--want", "test")[0], 1)
        self.merge("both", "m8-online")
        self.assertEqual(self.run_tool("need", "both", "--want", "test")[0], 0)
        self.assertEqual(self.run_tool("need", "both")[0], 1)
        self.merge("both", "main", "m5-prod")
        self.assertEqual(self.run_tool("need", "both")[0], 1)
        self.merge("both", "m8-prod")
        code, out = self.run_tool("need", "both")
        self.assertEqual((code, set(self.cells(out).values())), (0, {"有"}), out)
        code, out = self.run_tool("need")
        self.assertEqual(code, 0)
        self.assertIn("另有 1 個需求", out)

    def test_single_site_need_ignores_the_other_site(self):
        self.declare("only8", "M8")
        self.feature("only8", "m8-prod")
        self.merge("only8", "m8-online", "m8-prod")
        code, out = self.run_tool("need", "only8")
        self.assertEqual((code, self.cells(out)), (0, {"m8-online": "有", "m8-prod": "有"}), out)

    def test_later_commits_are_reported_as_an_old_version(self):
        self.declare("late", "M5／M6")
        self.feature("late", "m5-prod")
        self.merge("late", "online")
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/late")
        self.commit("game-core", "late2.txt")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/late", "HEAD")
        code, out = self.run_tool("need", "late", "--want", "test")
        self.assertEqual((code, self.cells(out)["online"]), (1, "舊版"), out)

    def test_branch_deleted_after_release_is_found_in_merges(self):
        self.declare("gone", "M5／M6")
        self.feature("gone", "m5-prod")
        self.merge("gone", "online", "m5-prod")
        self.git("game-core", "update-ref", "-d", "refs/remotes/origin/feature/gone")
        code, out = self.run_tool("need", "gone")
        self.assertEqual((code, self.cells(out)), (0, {"online": "有", "m5-prod": "有"}), out)

    def test_reopened_branch_replaces_the_first_one(self):
        self.declare("redo", "兩站")
        self.feature("redo", "m5-prod")
        self.merge("redo", "online")
        self.feature("redo-v2", "main")
        _, out = self.run_tool("need", "redo")
        self.assertIn("看的是 feature/redo-v2", out)
        self.assertEqual(self.cells(out)["main"], "缺")
        self.assertEqual(self.cells(out)["online"], "缺")

    def test_undeclared_need_is_never_reported_as_done(self):
        self.feature("blank", "main")
        self.merge("blank", *LINES)
        code, out = self.run_tool("need", "blank")
        self.assertEqual(code, 1, out)
        self.assertIn("沒寫，只列現況", out)

    def test_pending_release_is_shown_and_finished_release_is_not(self):
        self.declare("ship", "M5／M6")
        self.feature("ship", "m5-prod")
        self.git("game-core", "update-ref", "refs/remotes/origin/release/m5-prod-2027-01-01", "refs/remotes/origin/feature/ship")
        self.assertIn("已排進 release/m5-prod-2027-01-01", self.run_tool("need", "ship")[1])
        self.merge("ship", "m5-prod")
        self.assertNotIn("已排進", self.run_tool("need", "ship")[1])

    def test_old_branches_are_left_out_of_the_overview_only(self):
        self.declare("old", "M5／M6")
        self.feature("old", "m5-prod", date="1600000000 +0000")
        self.assertEqual(self.run_tool("need"), (0, ""))
        self.assertEqual(self.run_tool("need", "old")[0], 1)
        self.assertEqual(self.run_tool("need", "--days", "99999")[0], 1)

    def test_repo_without_sites_uses_its_own_pair(self):
        self.make("draw-center", "kabo/lottory/drawing-center/api", ("main", "online"))
        self.declare("draw", "兩站")
        self.feature("draw", "main", repo="draw-center")
        self.merge("draw", "online", repo="draw-center")
        code, out = self.run_tool("need", "draw")
        self.assertEqual((code, self.cells(out, "draw-center")), (1, {"online": "有", "main": "缺"}), out)

    def test_lines_reports_missing_tag_and_missing_back_merge(self):
        code, out = self.run_tool("lines")
        self.assertEqual((code, out.count("缺")), (1, 4), out)
        for line, test in (("m5-prod", "online"), ("m8-prod", "m8-online")):
            self.git("game-core", "tag", f"{line}-2027-01-01.1", "origin/" + line)
            self.git("game-core", "update-ref", "refs/remotes/origin/" + test, "origin/" + line)
        code, out = self.run_tool("lines")
        self.assertEqual((code, out.count("缺")), (0, 0), out)
        self.git("game-core", "tag", "-d", "m8-prod-2027-01-01.1")
        self.git("game-core", "tag", "m8-prod-note", "origin/m8-prod")
        self.assertEqual(self.run_tool("lines")[0], 1)

    def test_unknown_slug_missing_line_and_failed_fetch(self):
        code, out = self.run_tool("need", "nobody")
        self.assertEqual(code, 1)
        self.assertIn("找不到分支：nobody", out)
        self.assertEqual(self.run_tool("need", fetch=True)[0], 2)
        self.git("game-core", "update-ref", "-d", "refs/remotes/origin/m8-online")
        code, out = self.run_tool("need")
        self.assertEqual(code, 2)
        self.assertIn("m8-online", out)


if __name__ == "__main__":
    unittest.main()
