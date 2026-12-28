import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lane")
LOTTERY = "git@git.dnspod8.com:kabo/lottory/"


class Lane(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name
        self.state = os.path.join(self.root, "lane")
        self.env = dict(os.environ, LANE_STATE=self.state)

    def command(self, *args):
        return [sys.executable, SCRIPT, *args]

    def lane(self, *args):
        done = subprocess.run(self.command(*args), env=self.env, capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout + done.stderr

    def stack(self, action, need, *extra):
        return self.lane(action, "local-stack", "--need", need, *extra)

    def merge(self, action, need, repo):
        return self.lane(action, "merge", "--repo", repo, "--need", need)

    def repo(self, name, url=None):
        path = os.path.join(self.root, name)
        subprocess.run(["git", "init", "-q", path], check=True)
        if url:
            subprocess.run(["git", "-C", path, "remote", "add", "origin", url], check=True)
        return path

    def test_second_need_is_refused_and_sees_who_holds_it(self):
        self.assertEqual(self.stack("take", "first")[0], 0)
        code, out = self.stack("take", "second")
        self.assertEqual(code, 1)
        self.assertIn("first", out)

    def test_retake_by_the_same_need_keeps_it(self):
        self.stack("take", "first")
        code, out = self.stack("take", "first")
        self.assertEqual((code, out.split()[0]), (0, "HELD"))

    def test_only_the_holder_can_release(self):
        self.stack("take", "first")
        self.assertEqual(self.stack("release", "second")[0], 1)
        self.assertEqual(self.stack("take", "second")[0], 1)
        self.assertEqual(self.stack("release", "first")[0], 0)
        self.assertEqual(self.stack("take", "second")[0], 0)

    def test_lottery_repos_share_one_merge_lane(self):
        front, back = self.repo("frontend", LOTTERY + "frontend/frontend.git"), self.repo("forever", LOTTERY + "backend/forever.git")
        self.assertEqual(self.merge("take", "first", front)[0], 0)
        self.assertEqual(self.merge("take", "second", back)[0], 1)
        self.assertEqual(self.stack("take", "second")[0], 0)

    def test_other_repos_have_their_own_lane_shared_by_worktrees(self):
        dotted, other = self.repo(".claude"), self.repo("other")
        subprocess.run(["git", "-C", dotted, "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        tree = os.path.join(self.root, "tree")
        subprocess.run(["git", "-C", dotted, "worktree", "add", "-q", "--detach", tree], check=True)
        self.assertIn("merge-claude", self.merge("take", "first", dotted)[1])
        self.assertEqual(self.merge("take", "second", tree)[0], 1)
        self.assertEqual(self.merge("take", "second", other)[0], 0)

    def test_exactly_one_of_many_simultaneous_takers_wins(self):
        with ThreadPoolExecutor(12) as pool:
            codes = list(pool.map(lambda n: self.stack("take", f"need-{n}")[0], range(12)))
        self.assertEqual(sorted(codes), [0] + [1] * 11)

    def test_wait_gets_it_after_release(self):
        self.stack("take", "first")
        waiting = subprocess.Popen(self.command("take", "local-stack", "--need", "second", "--wait", "8"),
                                   env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(waiting.stdout.close)
        time.sleep(0.5)
        self.assertIsNone(waiting.poll())
        self.stack("release", "first")
        self.assertEqual(waiting.wait(timeout=20), 0)
        self.assertIn("second", self.lane("status")[1])

    def test_wait_gives_up_at_the_deadline(self):
        self.stack("take", "first")
        self.assertEqual(self.stack("take", "second", "--wait", "0.3")[0], 1)

    def test_broken_state_is_an_error_not_a_free_lane(self):
        self.merge("take", "first", self.repo("other"))
        for content in ("", "{", "[]"):
            with self.subTest(content=content):
                with open(os.path.join(self.state, "local-stack.json"), "w") as handle:
                    handle.write(content)
                self.assertEqual(self.stack("take", "first")[0], 2)
                code, out = self.lane("status")
                self.assertEqual(code, 2)
                self.assertIn("merge-other：first", out)

    def test_wrong_arguments_are_refused(self):
        self.assertEqual(self.stack("take", "../x")[0], 2)
        self.assertEqual(self.lane("take", "merge-lottery", "--need", "first")[0], 2)
        self.assertEqual(self.lane("take", "merge", "--need", "first")[0], 2)
        self.assertEqual(self.merge("take", "first", self.root)[0], 2)


if __name__ == "__main__":
    unittest.main()
