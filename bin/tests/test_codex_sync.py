#!/usr/bin/env python3
"""codex-sync 的測試：全部在暫存目錄，來源用本 worktree 的真檔。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "bin" / "codex-sync"


class CodexSync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(os.path.realpath(temp.name))
        self.source, self.home, self.skills = base / "source", base / "codex", base / "skills"
        self.source.mkdir()
        shutil.copy(ROOT / "CLAUDE.md", self.source)
        shutil.copytree(ROOT / "agents", self.source / "agents")
        (self.source / "codex").mkdir()
        shutil.copy(ROOT / "codex/claude-adapter.md", self.source / "codex")
        for name in ("work", "push"):
            (self.source / "skills" / name).mkdir(parents=True)
            shutil.copy(ROOT / "skills" / name / "SKILL.md", self.source / "skills" / name)
        self.home.mkdir()
        self.skills.mkdir()
        self.requirements = base / "requirements.toml"
        self.requirements.write_text("codex_guard.py")

    def run_tool(self, command):
        proc = subprocess.run([sys.executable, str(TOOL), command, "--source", str(self.source), "--codex-home", str(self.home),
                               "--skills-dir", str(self.skills), "--requirements", str(self.requirements)], capture_output=True, text=True)
        return proc.returncode, proc.stdout + proc.stderr

    def apply(self):
        code, out = self.run_tool("apply")
        self.assertEqual(code, 0, out)

    def backup(self):
        return next((self.home / "backups").iterdir())

    def test_apply_then_in_sync(self):
        self.assertEqual(self.run_tool("check")[0], 1)
        self.apply()
        self.assertEqual(self.run_tool("check"), (0, "IN-SYNC\n"))
        text = (self.home / "AGENTS.md").read_text()
        self.assertTrue(text.startswith((self.source / "CLAUDE.md").read_text().rstrip("\n")))
        self.assertIn("在 Codex 執行時的對照", text)
        self.assertEqual((self.skills / "work").resolve(), self.source / "skills/work")

    def test_refuses_until_the_guard_is_mounted(self):
        (self.home / "hooks.json").write_text("{}")
        for prepare in (self.requirements.unlink, lambda: self.requirements.write_text("[features]")):
            prepare()
            for command in ("check", "apply"):
                code, out = self.run_tool(command)
                self.assertEqual(code, 1)
                self.assertIn("codex_guard", out)
            self.assertEqual([p.name for p in self.home.iterdir()], ["hooks.json"])

    def test_rerun_after_a_partial_failure_keeps_other_hooks(self):
        hooks = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "node other.cjs"}]}],
                           "PreToolUse": [{"hooks": [{"type": "command", "command": f"python3 {self.home}/hooks/bash_guard.py"}]}]}}
        (self.home / "hooks.json").write_text(json.dumps(hooks))
        (self.skills / "feature").mkdir()
        self.skills.chmod(0o555)
        try:
            self.assertNotEqual(self.run_tool("apply")[0], 0)
        finally:
            self.skills.chmod(0o755)
        self.apply()
        self.assertEqual(json.loads((self.home / "hooks.json").read_text()), {"hooks": {"Stop": hooks["hooks"]["Stop"]}})

    def test_check_does_not_write(self):
        self.run_tool("check")
        self.assertEqual(list(self.home.iterdir()) + list(self.skills.iterdir()), [])

    def test_source_change_is_drift_and_skills_need_no_sync(self):
        self.apply()
        (self.source / "skills/work/SKILL.md").write_text("changed")
        self.assertEqual(self.run_tool("check")[0], 0)
        self.assertEqual((self.skills / "work/SKILL.md").read_text(), "changed")
        with (self.source / "CLAUDE.md").open("a") as f:
            f.write("\n- 新規則\n")
        code, out = self.run_tool("check")
        self.assertEqual(code, 1)
        self.assertIn("AGENTS.md", out)

    def test_replaced_and_retired_are_backed_up_others_kept(self):
        for name in ("work", "feature", "aws-iam"):
            (self.skills / name).mkdir()
            (self.skills / name / "SKILL.md").write_text("old " + name)
        (self.home / "agents").mkdir()
        (self.home / "agents/janitor.toml").write_text("old")
        (self.home / "agents/mine.toml").write_text("mine")
        (self.home / "AGENTS.md").write_text("old rules")
        self.apply()
        self.assertFalse((self.skills / "feature").exists())
        self.assertEqual((self.skills / "aws-iam/SKILL.md").read_text(), "old aws-iam")
        self.assertEqual((self.home / "agents/mine.toml").read_text(), "mine")
        self.assertFalse((self.home / "agents/janitor.toml").exists())
        for path, text in (("skills/work/SKILL.md", "old work"), ("skills/feature/SKILL.md", "old feature"),
                           ("codex-home/AGENTS.md", "old rules"), ("codex-home/agents/janitor.toml", "old")):
            self.assertEqual((self.backup() / path).read_text(), text)

    def test_removed_source_skill_drops_its_link(self):
        self.apply()
        shutil.rmtree(self.source / "skills/push")
        self.assertIn("應移除", self.run_tool("check")[1])
        self.apply()
        self.assertFalse(os.path.lexists(self.skills / "push"))

    def test_only_legacy_hooks_are_pruned(self):
        def group(command):
            return {"matcher": "x", "hooks": [{"type": "command", "command": command}]}
        old, other = group(f"python3 '{self.home}/hooks/bash_guard.py'"), group("node other.cjs")
        post = [group(f"python3 '{self.home}/hooks/format_on_save.py'"), other]
        (self.home / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [old, other], "SubagentStart": [old],
                                                                   "PostToolUse": post}}))
        self.apply()
        self.assertEqual(json.loads((self.home / "hooks.json").read_text()),
                         {"hooks": {"PreToolUse": [other], "PostToolUse": post}})

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib 需要 3.11")
    def test_agents_are_valid_toml(self):
        import tomllib
        self.apply()
        for path in (ROOT / "agents").glob("*.md"):
            data = tomllib.loads((self.home / "agents" / f"{path.stem}.toml").read_text())
            self.assertEqual(set(data), {"name", "description", "model_reasoning_effort", "developer_instructions"})
            self.assertEqual(data["name"], path.stem)
            self.assertIn(path.read_text().split("---\n", 2)[2].strip(), data["developer_instructions"])

    def test_oversized_rules_are_refused(self):
        (self.source / "CLAUDE.md").write_text("x" * 40000)
        code, out = self.run_tool("apply")
        self.assertEqual(code, 1)
        self.assertIn("bytes", out)
        self.assertFalse((self.home / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main()
