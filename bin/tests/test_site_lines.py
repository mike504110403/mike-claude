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

    def pick(self, slug, source, start, repo="game-core"):
        """從 start 重開 slug，把 source 的最後一顆 cherry-pick 過來。"""
        self.git(repo, "checkout", "-q", "--detach", "origin/" + start)
        self.git(repo, "cherry-pick", "origin/feature/" + source, date="1700000000 +0000")
        self.git(repo, "update-ref", "refs/remotes/origin/feature/" + slug, "HEAD")

    def revert(self, line, commit, *flags, repo="game-core"):
        self.git(repo, "checkout", "-q", "--detach", "origin/" + line)
        self.git(repo, "revert", "--no-edit", *flags, commit)
        self.git(repo, "update-ref", "refs/remotes/origin/" + line, "HEAD")

    def test_reopened_branch_with_the_same_content_is_not_missing(self):
        self.declare("same", "兩站")
        self.feature("same", "m5-prod")
        self.merge("same", "online")
        self.pick("same-v2", "same", "main")
        cells = self.cells(self.run_tool("need", "same")[1])
        self.assertEqual((cells["online"], cells["m8-online"], cells["main"]), ("有（內容相同）", "缺", "缺"))
        self.merge("same-v2", "m8-online")
        self.assertEqual(self.run_tool("need", "same", "--want", "test")[0], 0)
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/same-v2")
        self.commit("game-core", "more.txt")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/same-v2", "HEAD")
        self.assertEqual(self.cells(self.run_tool("need", "same")[1])["online"], "缺")

    def test_branch_that_only_took_in_its_base_afterwards_is_not_an_old_version(self):
        self.declare("base", "M5／M6")
        self.feature("base", "m5-prod")
        self.merge("base", "online")
        self.grow("game-core", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/base")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "Merge branch 'm5-prod' into feature/base", "origin/m5-prod")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/base", "HEAD")
        self.assertEqual(self.cells(self.run_tool("need", "base")[1])["online"], "有（內容相同）")
        self.revert("online", "origin/online", "-m", "1")
        self.assertEqual(self.cells(self.run_tool("need", "base")[1])["online"], "舊版")

    def test_reverted_need_is_not_reported_as_live(self):
        self.declare("rev", "M5／M6")
        self.feature("rev", "m5-prod")
        self.merge("rev", "online", "m5-prod")
        self.assertEqual(self.run_tool("need", "rev")[0], 0)
        self.revert("m5-prod", "origin/m5-prod", "-m", "1")
        code, out = self.run_tool("need", "rev")
        self.assertEqual((code, self.cells(out)), (1, {"online": "有", "m5-prod": "已退版"}), out)
        self.pick("rev-v2", "rev", "m8-prod")
        self.assertNotIn("有", self.cells(self.run_tool("need", "rev")[1])["m5-prod"])
        self.git("game-core", "update-ref", "-d", "refs/remotes/origin/feature/rev-v2")
        self.revert("m5-prod", "origin/m5-prod")
        self.assertEqual(self.run_tool("need", "rev")[0], 0)

    def test_revert_inside_the_branch_is_not_a_rollback(self):
        self.declare("inner", "M5／M6")
        self.feature("inner", "m5-prod")
        self.git("game-core", "revert", "--no-edit", "HEAD")
        self.commit("game-core", "again.txt")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/inner", "HEAD")
        self.merge("inner", "online", "m5-prod")
        self.assertEqual(self.run_tool("need", "inner")[0], 0, self.run_tool("need", "inner")[1])

    def test_branch_without_commits_is_not_done(self):
        self.declare("fresh", "M5／M6")
        self.git("game-core", "update-ref", "refs/remotes/origin/online", "origin/m5-prod")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/fresh", "origin/m5-prod")
        code, out = self.run_tool("need", "fresh")
        self.assertEqual((code, set(self.cells(out).values())), (1, {"沒有改動"}), out)

    def move(self, ref, repo="game-core"):
        self.git(repo, "update-ref", "refs/remotes/origin/" + ref, "HEAD")

    def advance(self, slug, name, text, start=None):
        """在 slug（或 start）上加一顆只寫 name 的 commit。"""
        self.git("game-core", "checkout", "-q", "--detach", "origin/" + (start or "feature/" + slug))
        with open(os.path.join(self.root, "game-core", name), "w", encoding="utf-8") as handle:
            handle.write(text)
        self.git("game-core", "add", "-A")
        self.git("game-core", "commit", "-qm", name)
        self.move("feature/" + slug)

    def pick_onto(self, line, commit):
        self.git("game-core", "checkout", "-q", "--detach", "origin/" + line)
        self.git("game-core", "cherry-pick", commit, date="1700000000 +0000")
        self.move(line)

    def test_reopened_branch_with_a_changed_commit_is_missing(self):
        self.declare("demo", "兩站")
        self.advance("demo", "a.txt", "bug\n", start="main")
        self.advance("demo", "b.txt", "b\n")
        self.merge("demo", "online")
        self.advance("demo-v2", "a.txt", "fixed\n", start="main")
        self.merge("demo-v2", "m8-online")
        self.advance("demo-v2", "b.txt", "b\n")
        self.merge("demo-v2", "m8-online")
        self.assertEqual(self.cells(self.run_tool("need", "demo")[1])["online"], "缺")

    def test_content_from_a_side_branch_must_be_there_too(self):
        self.declare("side", "M5／M6")
        self.feature("side", "m5-prod")
        self.feature("part", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/side")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "Merge part", "origin/feature/part")
        self.move("feature/side")
        self.pick_onto("m5-prod", "origin/feature/side^1")
        self.assertEqual(self.cells(self.run_tool("need", "side")[1])["m5-prod"], "缺")

    def test_content_changed_while_merging_the_base_is_an_old_version(self):
        self.declare("evil", "M5／M6")
        self.feature("evil", "m5-prod")
        self.merge("evil", "online")
        self.grow("game-core", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/evil")
        self.git("game-core", "merge", "-q", "--no-ff", "--no-commit", "origin/m5-prod")
        self.commit("game-core", "evil.txt")
        self.move("feature/evil")
        code, out = self.run_tool("need", "evil", "--want", "test")
        self.assertEqual((code, self.cells(out)["online"]), (1, "舊版"), out)

    def test_part_that_only_reached_the_shared_line_still_counts(self):
        self.declare("steps", "兩站")
        self.feature("steps", "main")
        self.merge("steps", "main")
        self.advance("steps", "second.txt", "2\n")
        self.pick_onto("m8-prod", "origin/feature/steps")
        self.assertEqual(self.cells(self.run_tool("need", "steps")[1])["m8-prod"], "缺")

    def test_repo_that_does_not_serve_the_site_is_a_gap(self):
        self.make("frontend", "kabo/lottory/frontend/frontend", ("m5-prod", "online"))
        self.declare("ui", "M8")
        self.feature("ui", "m5-prod", repo="frontend")
        code, out = self.run_tool("need", "ui")
        self.assertEqual(code, 1, out)
        self.assertIn("frontend（這個 repo 只給 m5", out)

    def test_revert_message_naming_an_unknown_commit_is_ignored(self):
        self.declare("ghost", "M5／M6")
        self.feature("ghost", "m5-prod")
        self.merge("ghost", "online", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/online")
        text = f"x\n\nThis reverts commit {'a' * 40}, reversing\nchanges made to {self.git('game-core', 'rev-parse', 'seed')}."
        self.git("game-core", "commit", "-q", "--allow-empty", "-m", text)
        self.move("online")
        code, out = self.run_tool("need", "ghost")
        self.assertEqual(code, 0, out)

    def test_branch_that_took_in_dev_is_reported(self):
        self.git("game-core", "update-ref", "refs/remotes/origin/dev", "seed")
        self.grow("game-core", "dev")
        self.declare("usesdev", "M5／M6")
        self.feature("usesdev", "dev")
        self.assertEqual(self.cells(self.run_tool("need", "usesdev")[1])["m5-prod"], "夾帶 dev")

    def test_fast_forwarded_branch_is_not_taken_for_an_empty_one(self):
        self.declare("ff", "兩站")
        self.feature("ff", "main")
        self.merge("ff", "online")
        self.git("game-core", "update-ref", "refs/remotes/origin/main", "origin/feature/ff")
        cells = self.cells(self.run_tool("need", "ff")[1])
        self.assertEqual((cells["online"], cells["main"], cells["m8-prod"]), ("有", "有", "缺"))

    def test_need_file_is_looked_up_like_the_guard_does(self):
        self.declare("twice", "M5／M6")
        self.declare("twice-v2", "兩站")
        self.feature("twice", "m5-prod")
        self.feature("twice-v2", "main")
        self.merge("twice-v2", "online", "main", "m5-prod")
        for slug in ("twice", "twice-v2"):
            code, out = self.run_tool("need", slug)
            self.assertEqual((code, self.cells(out).get("m8-prod")), (1, "缺"), out)

    def test_branch_that_took_in_a_test_line_is_reported(self):
        self.grow("game-core", "online")
        self.declare("mix", "兩站")
        self.feature("mix", "main")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "x", "origin/online")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/mix", "HEAD")
        self.assertEqual(self.cells(self.run_tool("need", "mix")[1])["m5-prod"], "夾帶 online")

    def test_shared_line_content_is_not_foreign(self):
        self.declare("shared", "兩站")
        self.grow("game-core", "main")
        self.git("game-core", "checkout", "-q", "--detach", "origin/m8-prod")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "x", "origin/main")
        self.git("game-core", "update-ref", "refs/remotes/origin/m8-prod", "HEAD")
        self.feature("shared", "main")
        self.assertEqual(self.cells(self.run_tool("need", "shared")[1])["m5-prod"], "缺")

    def test_remote_tracking_merge_counts_as_an_old_version(self):
        self.declare("track", "M5／M6")
        self.feature("track", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/online")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "Merge remote-tracking branch 'origin/feature/track' into online",
                 "origin/feature/track")
        self.git("game-core", "update-ref", "refs/remotes/origin/online", "HEAD")
        self.git("game-core", "checkout", "-q", "--detach", "origin/feature/track")
        self.commit("game-core", "track2.txt")
        self.git("game-core", "update-ref", "refs/remotes/origin/feature/track", "HEAD")
        self.assertEqual(self.cells(self.run_tool("need", "track")[1])["online"], "舊版")

    def test_repo_without_a_shared_line_takes_one_branch_per_site(self):
        self.make("auto-bet", "kabo/lottory/backend/auto-bet", ("m5-prod", "m8-prod", "online"))
        self.declare("bet", "兩站")
        self.feature("bet-m5", "m5-prod", repo="auto-bet")
        self.merge("bet-m5", "online", "m5-prod", repo="auto-bet")
        code, out = self.run_tool("need", "bet")
        self.assertEqual(code, 1, out)
        self.assertIn("正式站：缺 auto-bet m8-prod（還沒開 m8 的分支）", out)
        self.feature("bet-m8", "m8-prod", repo="auto-bet")
        self.merge("bet-m8", "m8-prod", repo="auto-bet")
        self.assertEqual(self.run_tool("need", "bet")[0], 0, self.run_tool("need", "bet")[1])
        self.assertEqual(self.run_tool("need", "bet-m8")[0], 0)
        self.feature("bet-v2-m8", "m8-prod", repo="auto-bet")
        code, out = self.run_tool("need", "bet")
        self.assertEqual(code, 1, out)
        self.assertIn("auto-bet 看的是 feature/bet-v2-m8", out)

    def test_odd_merge_titles_do_not_break_the_tool(self):
        self.declare("odd", "M5／M6")
        self.feature("odd", "m5-prod")
        self.merge("odd", "online", "m5-prod")
        self.git("game-core", "checkout", "-q", "--detach", "origin/online")
        self.git("game-core", "merge", "-q", "--no-ff", "-m", "one\u2028two", "origin/m8-prod")
        broken = os.path.join(self.home, "message")
        with open(broken, "wb") as handle:
            handle.write(b"Merge \xa4\xa4\xa4\xe5\n")
        self.git("game-core", "merge", "-q", "--no-ff", "-F", broken, "origin/m5-prod")
        self.git("game-core", "update-ref", "refs/remotes/origin/online", "HEAD")
        self.assertEqual(self.run_tool("need", "odd")[0], 0, self.run_tool("need", "odd")[1])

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

    def test_lines_checks_that_main_reached_every_test_line_and_accepts_a_version_bump(self):
        for line, test in (("m5-prod", "online"), ("m8-prod", "m8-online")):
            self.git("game-core", "tag", f"{line}-2027-01-01.1", "origin/" + line)
            self.git("game-core", "checkout", "-q", "--detach", "origin/" + line)
            self.git("game-core", "commit", "-q", "--allow-empty", "-m", "chore: bump APP_VERSION 1")
            self.git("game-core", "update-ref", "refs/remotes/origin/" + line, "HEAD")
            self.git("game-core", "update-ref", "refs/remotes/origin/" + test, "HEAD")
        code, out = self.run_tool("lines")
        self.assertEqual(code, 0, out)
        self.grow("game-core", "main")
        code, out = self.run_tool("lines")
        self.assertEqual(code, 1, out)
        self.assertIn("缺 online、m8-online", out)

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
