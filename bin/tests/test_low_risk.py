import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "low-risk")
GROUP = "git@git.dnspod8.com:kabo/lottory/"
ABOUT = "src/views/About.vue"


class LowRisk(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = temporary.name
        self.git("init", "-q", "-b", "online")
        self.git("remote", "add", "origin", GROUP + "frontend/backend.git")
        self.write(ABOUT, "<p>關於</p>\n")
        self.write("src/views/Panel.vue", "<p v-if=\"hasPermission\">x</p>\n")
        self.write("src/utils/a.test.mts", "assert.equal(1, 1)\nassert.equal(2, 2)\n")
        self.git("commit", "-qm", "起點")
        self.publish()

    def git(self, *args):
        done = subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def publish(self):
        self.git("update-ref", "refs/remotes/origin/online", "online")

    def write(self, path, text):
        target = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(text if isinstance(text, bytes) else text.encode())
        self.git("add", "--", path)

    def branch(self, name, files, message="feat: 文案", start="origin/online"):
        self.git("checkout", "-q", "-B", f"feature/{name}", start)
        for path, text in files.items():
            self.write(path, text)
        self.git("commit", "-qm", message)
        self.git("checkout", "-q", "online")

    def merge(self, name):
        self.git("merge", "-q", "--no-ff", "-m", f"Merge branch 'feature/{name}' into online：文案", f"feature/{name}")

    def need(self, files, message="feat: 文案"):
        self.git("checkout", "-q", "-B", "online", "origin/online")
        self.branch("a", files, message)
        self.merge("a")

    def judge(self, repo=None, line=None, **env):
        done = subprocess.run([sys.executable, SCRIPT, "--repo", repo or self.repo, *(["--line", line] if line else [])], env=dict(os.environ, **env),
                              capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def assertHigh(self, reason=""):
        code, out = self.judge()
        self.assertEqual(code, 1, out)
        self.assertIn(reason, out)

    def test_plain_copy_change_with_a_new_test_is_low(self):
        self.need({ABOUT: "<p>關於我們</p>\n", "src/utils/b.test.mts": "assert.equal(3, 3)\n",
                   "src/assets/logo.png": b"\x89PNG\x00\x01"})
        self.assertEqual(self.judge(), (0, "LOW\n"))

    def test_other_site_test_line_is_judged_on_its_own_batch(self):
        self.git("branch", "m8-online", "online")
        self.git("update-ref", "refs/remotes/origin/m8-online", "online")
        self.need({ABOUT: "<p>關於我們</p>\n"})
        self.assertEqual(self.judge(line="m8-online")[0], 2)
        self.git("checkout", "-q", "m8-online")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'feature/a' into m8-online：文案", "feature/a")
        self.assertEqual(self.judge(line="m8-online"), (0, "LOW\n"))
        self.assertEqual(self.judge(line="m8-prod")[0], 2)

    def test_sensitive_words_are_high_wherever_they_appear(self):
        for path, text, message in (
                (ABOUT, "<p>x</p>\n", "feat: 跨線划轉顯示"),
                (ABOUT, "<p>x</p>\n", "feat: 跨线划转显示"),
                ("src/views/BetSlip.vue", "<p>x</p>\n", "feat: 文案"),
                (ABOUT, "<p>{{ row.amount }}</p>\n", "feat: 文案"),
                (ABOUT, "<p>自開彩指定號</p>\n", "feat: 文案"),
                (ABOUT, "a\rrow.amount\n", "feat: 文案"),
                (ABOUT, "a\u2028row.amount\n", "feat: 文案"),
                ("src/views/test/Panel.vue", "row.amount\n", "feat: 文案"),
                ("src/views/Panel.vue", "<p>x</p>\n", "feat: 文案")):
            with self.subTest(path=path, text=text, message=message):
                self.need({path: text}, message)
                self.assertHigh("出現")

    def test_files_outside_product_source_are_high(self):
        for path in (".gitlab-ci/full-verify.yml", ".gitlab-ci/verify/allowed-skips.txt", "deploy/cd/run.sh",
                     "shell/sh_docker_dev.sh", "package.json", "vite.config.ts", ".env.online", "config/config-online.yml"):
            with self.subTest(path=path):
                self.need({path: "x\n"})
                self.assertHigh("不在產品原始碼目錄")

    def test_touching_existing_tests_is_high(self):
        self.need({"src/utils/a.test.mts": "assert.equal(1, 1)\n"})
        self.assertHigh("刪改既有測試")

    def test_unreadable_file_is_high(self):
        self.need({"src/assets/blob.bin": b"\x00\x01"})
        self.assertHigh("讀不了內容")

    def test_git_settings_cannot_hide_content(self):
        self.need({ABOUT: "<p>{{ row.amount }}</p>\n"})
        self.git("config", "color.ui", "always")
        self.git("config", "diff.relative", "true")
        self.assertHigh("amount")
        self.assertEqual(self.judge(os.path.join(self.repo, "src"), GIT_LITERAL_PATHSPECS="1")[0], 1)

    def test_two_needs_in_one_batch_are_high(self):
        self.need({ABOUT: "<p>甲</p>\n"})
        self.branch("b", {"src/views/B.vue": "<p>乙</p>\n"})
        self.merge("b")
        self.assertHigh("剛好一條")

    def test_branch_stacked_on_another_feature_is_high(self):
        self.branch("other", {"src/views/B.vue": "<p>乙</p>\n"})
        self.branch("a", {ABOUT: "<p>甲</p>\n"}, start="feature/other")
        self.merge("a")
        self.assertHigh("feature/other")

    def test_direct_commit_on_the_test_branch_is_high(self):
        self.write(ABOUT, "<p>甲</p>\n")
        self.git("commit", "-qm", "feat: 文案")
        self.assertHigh("剛好一條")

    def test_other_repos_and_split_push_targets_are_high(self):
        self.need({ABOUT: "<p>甲</p>\n"})
        self.git("remote", "set-url", "origin", GROUP + "backend/auto-bet.git")
        self.assertHigh("不在試跑範圍")
        self.git("remote", "set-url", "origin", GROUP + "frontend/backend.git")
        self.git("remote", "set-url", "--push", "origin", "git@git.dnspod8.com:gold-price/gold-price.git")
        self.assertHigh("不只一個")

    def test_nothing_to_push_or_diverged_is_undecided(self):
        self.assertEqual(self.judge()[0], 2)
        self.need({ABOUT: "<p>甲</p>\n"})
        self.git("checkout", "-q", "-B", "elsewhere", "origin/online")
        self.write("src/views/C.vue", "<p>丙</p>\n")
        self.git("commit", "-qm", "feat: 丙")
        self.git("update-ref", "refs/remotes/origin/online", "elsewhere")
        self.assertEqual(self.judge()[0], 2)


if __name__ == "__main__":
    unittest.main()
