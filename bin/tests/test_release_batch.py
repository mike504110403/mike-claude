"""release-flow batch：一次核准整批發版。沿用 test_release_flow 的 bare remote 與假 glab。"""
import json
import os
import subprocess
import sys
import unittest

from test_release_flow import TODAY, Fixture, git

STATION = "m5-prod"
VERIFY_RUN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verify-run")
EARLY, MIDDLE, LATE = ("%sT0%d:00:00.000Z" % (TODAY, hour) for hour in (1, 2, 3))


class Batch(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture(self, "lottery", STATION, "release-branch", "m5", ["alpha", "beta", "gamma"])
        with open(self.fixture.config_path) as handle:
            config = json.load(handle)
        config["lottery"]["batch"] = {repo.checkout: [STATION, "m8-prod", "main"] for repo in self.fixture.repos}
        config["lottery"]["full_ci"] = [repo.checkout for repo in self.fixture.repos if repo.name != "gamma"]
        with open(self.fixture.config_path, "w") as handle:
            json.dump(config, handle)
        for repo in self.fixture.repos:
            repo.tag("m5-prod-2026-12-01.1")
            for station, tag in (("m8-prod", "m8-prod-2026-12-01.1"), ("main", "prod-2026-12-01.1")):
                git(repo.work, "push", "-q", "origin", "HEAD:refs/heads/" + station)
                repo.tag(tag)

    def tip(self, repo, branch=STATION):
        return git(repo.bare, "rev-parse", "refs/heads/" + branch)

    def release(self, name, station=STATION, **fields):
        repo = self.fixture[name]
        branch = "release/%s-%s" % (station, TODAY)
        repo.add_branch(branch, [("feat: %s 功能" % name, {name + ".txt": "x\n"})])
        iid = self.fixture.add_mr(repo, branch, "release: " + name, target=station)
        head = self.tip(repo, branch)
        self.fixture.update_mr(repo, iid, **{"sha": head, "head_pipeline": self.pipeline(head), **fields})
        return repo, iid, head

    def pipeline(self, sha, status="success", created=EARLY, finished=MIDDLE):
        return {"sha": sha, "status": status, "created_at": created, "finished_at": finished}

    def item(self, repo, iid, head, tag=".1", base=None, station=STATION):
        prefix = "prod" if station == "main" else station
        suffix = ":%s-%s%s" % (prefix, TODAY, tag) if tag else ""
        return "%s:%s@%s:mr%d@%s%s" % (repo.name, station, (base or self.tip(repo, station))[:12], iid, head[:12], suffix)

    def batch(self, *items, mode="--yes"):
        return self.fixture.run("batch", *items, mode)

    def merges(self):
        return [call["argv"] for call in self.fixture.glab_calls() if call["argv"][:2] == ["mr", "merge"]]

    def assertUntouched(self, done, before, reason):
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertIn(reason, done.stdout)
        self.assertEqual(before, self.fixture.snapshot())

    def test_whole_list_is_merged_and_tagged(self):
        alpha, beta = self.release("alpha"), self.release("beta")
        bases = [self.tip(alpha[0]), self.tip(beta[0])]
        done = self.batch(self.item(*alpha), self.item(*beta))
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        for (repo, iid, head), base in zip((alpha, beta), bases):
            tip = self.tip(repo)
            self.assertEqual([base, head], git(repo.bare, "rev-list", "--parents", "-n", "1", tip).split()[1:])
            tag = "m5-prod-%s.1" % TODAY
            self.assertEqual(tip, git(repo.bare, "rev-parse", tag + "^{commit}"))
            self.assertEqual("m5-prod 上線 %s.1\n\n- feat: %s 功能" % (TODAY, repo.name), repo.tag_message(tag))
        self.assertTrue(all("--sha=" + head in argv for argv, head in zip(self.merges(), (alpha[2], beta[2]))))

    def test_merge_now_and_tag_later(self):
        repo, iid, head = self.release("alpha")
        self.assertEqual(0, self.batch(self.item(repo, iid, head, tag=None)).returncode)
        self.assertEqual("", git(repo.bare, "tag", "-l", "*%s*" % TODAY))
        tip = self.tip(repo)
        done = self.batch("alpha:m5-prod@%s:tag:m5-prod-%s.1" % (tip[:12], TODAY))
        self.assertEqual(0, done.returncode, done.stdout)
        self.assertEqual(tip, git(repo.bare, "rev-parse", "m5-prod-%s.1^{commit}" % TODAY))
        self.assertIn("- feat: alpha 功能", repo.tag_message("m5-prod-%s.1" % TODAY))
        again = self.batch("alpha:m5-prod@%s:tag:m5-prod-%s.2" % (tip[:12], TODAY))
        self.assertIn("已經有 tag", again.stdout)

    def test_station_finished_by_ci_takes_no_tag(self):
        repo = self.fixture["alpha"]
        repo.add_branch("ci", [("ci: 收尾", {".gitlab-ci/release_finish.sh": "x\n"})])
        git(repo.work, "push", "-q", "origin", "refs/heads/ci:refs/heads/" + STATION)
        _, iid, head = self.release("alpha")
        before = self.fixture.snapshot()
        self.assertUntouched(self.batch(self.item(repo, iid, head)), before, "由 CI 在合併後自動打")
        done = self.batch(self.item(repo, iid, head, tag=None))
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        for command in ("ready", "release", "merge", "tag"):
            before = self.fixture.snapshot()
            refused = self.fixture.run(command, "--yes", "--pick=all")
            self.assertEqual(2, refused.returncode, refused.stdout + refused.stderr)
            self.assertIn("由 CI 打 tag", refused.stderr)
            self.assertEqual(before, self.fixture.snapshot())

    def test_release_that_brings_in_the_ci_finish_takes_no_tag(self):
        repo = self.fixture["alpha"]
        branch = "release/%s-%s" % (STATION, TODAY)
        repo.add_branch(branch, [("ci: 導入收尾", {".gitlab-ci/release_finish.sh": "x\n"})])
        iid, head = self.fixture.add_mr(repo, branch, "release: ci", target=STATION), self.tip(repo, branch)
        self.fixture.update_mr(repo, iid, sha=head, head_pipeline=self.pipeline(head))
        before = self.fixture.snapshot()
        self.assertUntouched(self.batch(self.item(repo, iid, head)), before, "由 CI 在合併後自動打")

    def test_dry_run_lists_without_changing_anything(self):
        alpha = self.release("alpha")
        before = self.fixture.snapshot()
        done = self.batch(self.item(*alpha), mode="--dry-run")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("feat: alpha 功能", done.stdout)
        self.assertEqual(before, self.fixture.snapshot())

    def test_one_bad_mr_stops_the_whole_batch_before_it_starts(self):
        alpha = self.release("alpha")
        repo, iid, head = self.release("beta")
        good = {"source_branch": "release/m5-prod-" + TODAY, "draft": False, "has_conflicts": False, "detailed_merge_status": "mergeable", "target_branch": STATION, "state": "opened", "squash": False,
                "sha": head, "head_pipeline": {"sha": head, "status": "success"}}
        for fields, reason in (
                ({"source_branch": "feature/beta"}, "只收 release/"), ({"source_branch": "release/m8-prod-x"}, "只收 release/"),
                ({"detailed_merge_status": "discussions_not_resolved"}, "discussions_not_resolved"),  ({"draft": True}, "Draft"), ({"has_conflicts": True}, "有衝突"), ({"target_branch": "online"}, "目標是 online"),
                ({"state": "closed"}, "closed"), ({"squash": True}, "squash"), ({"sha": "f" * 40}, "清單寫"),
                ({"head_pipeline": {"sha": head, "status": "failed"}}, "CI 是 failed"),
                ({"head_pipeline": {"sha": head, "status": "running"}}, "CI 是 running"),
                ({"head_pipeline": {"sha": "f" * 40, "status": "success"}}, "不是這顆"),
                ({"head_pipeline": None}, "沒有 CI")):
            with self.subTest(reason=reason):
                self.fixture.update_mr(repo, iid, **{**good, **fields})
                before = self.fixture.snapshot()
                self.assertUntouched(self.batch(self.item(*alpha), self.item(repo, iid, head)), before, reason)
        self.assertEqual([], self.merges())

    def test_moved_station_is_refused(self):
        repo, iid, head = self.release("alpha")
        old = self.tip(repo)
        self.land_directly(repo)
        self.assertUntouched(self.batch(self.item(repo, iid, head, base=old)), self.fixture.snapshot(), "目前是")

    def test_tag_must_be_todays_next_number(self):
        alpha = self.release("alpha")
        for tag in (".2", ".0", ".01"):
            with self.subTest(tag=tag):
                self.assertUntouched(self.batch(self.item(*alpha, tag=tag)), self.fixture.snapshot(), "tag 應為")
        git(alpha[0].checkout, "tag", "m5-prod-%s.1" % TODAY, "origin/" + STATION)
        self.assertUntouched(self.batch(self.item(*alpha)), self.fixture.snapshot(), "本機已有")

    def test_failure_midway_stops_the_rest(self):
        alpha, beta = self.release("alpha", fail_merge=True), self.release("beta")
        before = self.tip(beta[0])
        done = self.batch(self.item(*alpha), self.item(*beta))
        self.assertEqual(1, done.returncode)
        self.assertIn("停在 alpha", done.stdout)
        self.assertIn("沒做 beta", done.stdout)
        self.assertEqual(before, self.tip(beta[0]))
        self.assertEqual(1, len(self.merges()))

    def test_rejected_tag_push_leaves_no_local_tag(self):
        repo, iid, head = self.release("alpha")
        hook = os.path.join(repo.bare, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write("#!/bin/sh\nwhile read a b ref; do case $ref in refs/tags/*) exit 1;; esac; done\n")
        os.chmod(hook, 0o755)
        done = self.batch(self.item(repo, iid, head))
        self.assertEqual(1, done.returncode)
        self.assertIn("完成 alpha m5-prod：合併", done.stdout)
        self.assertIn("打 tag：", done.stdout)
        self.assertEqual("", git(repo.checkout, "tag", "-l", "*%s*" % TODAY))

    def land_directly(self, repo):
        repo.add_branch("other", [("feat: 別人的", {"other.txt": "x\n"})])
        git(repo.work, "push", "-q", "origin", "HEAD:refs/heads/" + STATION)

    def test_untagged_work_already_on_the_station_is_listed_and_in_the_tag(self):
        repo, iid, head = self.release("alpha")
        self.land_directly(repo)
        tag = "m5-prod-%s.1" % TODAY
        done = self.batch("alpha:m5-prod@%s:tag:%s" % (self.tip(repo)[:12], tag), mode="--dry-run")
        self.assertIn("- feat: 別人的", done.stdout)
        done = self.batch(self.item(repo, iid, head))
        self.assertEqual(0, done.returncode, done.stdout)
        self.assertIn("- feat: 別人的", done.stdout)
        self.assertIn("- feat: 別人的", repo.tag_message(tag))
        self.assertIn("- feat: alpha 功能", repo.tag_message(tag))

    def test_green_packaging_ci_is_not_enough_without_a_verify_record(self):
        repo, iid, head = self.release("gamma")
        before = self.fixture.snapshot()
        self.assertUntouched(self.batch(self.item(repo, iid, head)), before, "沒有完整驗收的通過紀錄")
        checks = os.path.join(self.fixture.env["HOME"], ".claude", "checks", "gamma")
        os.makedirs(checks)
        with open(os.path.join(checks, "verify.json"), "w") as handle:
            json.dump({"commands": [{"name": "t", "cmd": "true", "cwd": ".", "kind": "generic"}]}, handle)
        git(repo.work, "checkout", "-q", "--detach", head)
        made = subprocess.run([sys.executable, VERIFY_RUN, "--repo", repo.work, "--base", self.tip(repo), "--record"],
                              env=self.fixture.env, capture_output=True, text=True)
        self.assertIn("RECORDED", made.stdout, made.stdout + made.stderr)
        self.fixture.update_mr(repo, iid, head_pipeline=self.pipeline(head, "failed"))
        self.assertUntouched(self.batch(self.item(repo, iid, head)), self.fixture.snapshot(), "CI 是 failed")
        for pipeline in (None, self.pipeline(head)):
            self.fixture.update_mr(repo, iid, head_pipeline=pipeline)
            self.assertEqual(0, self.batch(self.item(repo, iid, head), mode="--dry-run").returncode)

    def test_m8_needs_the_m5_twin_green_and_unchanged(self):
        repo, iid, head = self.release("alpha", station="m8-prod")
        item = self.item(repo, iid, head, station="m8-prod")
        self.assertUntouched(self.batch(item), self.fixture.snapshot(), "同批 M5")
        _, twin, twin_head = self.release("alpha")
        for pipeline, allowed in ((self.pipeline(twin_head, "failed"), False), (self.pipeline(twin_head, created=LATE), False),
                                  (None, False), (self.pipeline(twin_head), True)):
            self.fixture.update_mr(repo, twin, head_pipeline=pipeline)
            self.assertEqual(0 if allowed else 1, self.batch(item, mode="--dry-run").returncode, pipeline)

    def test_one_repo_ships_to_three_stations(self):
        m5, m8, main = (self.release("alpha", station=station) for station in (STATION, "m8-prod", "main"))
        done = self.batch(self.item(*m5), self.item(*m8, station="m8-prod"), self.item(*main, station="main"))
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        for station, prefix in ((STATION, STATION), ("m8-prod", "m8-prod"), ("main", "prod")):
            tag = "%s-%s.1" % (prefix, TODAY)
            self.assertEqual(self.tip(m5[0], station), git(m5[0].bare, "rev-parse", tag + "^{commit}"))
            self.assertTrue(m5[0].tag_message(tag).startswith("%s 上線 %s.1" % (prefix, TODAY)))

    def test_title_cannot_forge_a_line(self):
        repo, iid, head = self.release("alpha")
        self.fixture.update_mr(repo, iid, title="x\n相符 beta m5-prod：假的")
        self.assertNotIn("\n相符 beta", self.batch(self.item(repo, iid, head), mode="--dry-run").stdout)

    def test_bad_lists_are_usage_errors(self):
        repo, iid, head = self.release("alpha")
        good = self.item(repo, iid, head)
        for items in ((), (good, good), (good.replace("alpha", "delta", 1),), (good.replace(STATION, "online", 1),),
                      ("alpha:m5-prod@abc:mr1@def",), (good + ":extra",)):
            with self.subTest(items=items):
                self.assertEqual(2, self.batch(*items).returncode)
        self.assertEqual(2, self.fixture.run("status", good).returncode)
        self.assertEqual(2, subprocess.run(self.fixture.tool_args(["batch", good]), env=self.fixture.env,
                                           stdin=subprocess.DEVNULL, capture_output=True).returncode)


if __name__ == "__main__":
    unittest.main()
