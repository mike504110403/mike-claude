#!/usr/bin/env python3
"""bin/rules-ttl 與 bin/rules-ttl-install 探針：一律走 CLI（subprocess），假 git repo、假 transcript、假 rejection-log 都建在臨時目錄。"""
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.dirname(HERE)
CLI = os.path.join(BIN, "rules-ttl")
INSTALL = os.path.join(BIN, "rules-ttl-install")
REAL_REPO = os.path.dirname(BIN)

TODAY = "2026-12-10"
OLD = "2026-01-01T12:00:00+0000"
NEW = "2026-12-01T12:00:00+0000"

DEFAULT_CONFIG = {
    "exempt_sections": [],
    "exempt_files": [],
    "risk_keywords": ["金流", "migration", "push", "deny"],
    "limit": 15,
    "days": 60,
    "skill_limit": 5,
}


def git(repo, *args, env=None):
    full_env = dict(os.environ, **(env or {}))
    subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, env=full_env,
    )


class FakeRepo:
    def __init__(self, root):
        self.path = os.path.join(root, "repo")
        os.makedirs(self.path)
        git(self.path, "init", "-q")

    def commit(self, date, files):
        for rel, content in files.items():
            full = os.path.join(self.path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(content)
            git(self.path, "add", rel)
        git(self.path, "commit", "-q", "-m", "c", env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.repo = FakeRepo(self.root)
        self.transcripts = os.path.join(self.root, "transcripts")
        os.makedirs(self.transcripts)
        self.out = os.path.join(self.root, "out")
        self.rejection_log = os.path.join(self.root, "rejection-log.md")
        with open(self.rejection_log, "w") as f:
            f.write("# log\n")
        self.config_path = os.path.join(self.root, "config.json")
        self.set_config()

    def set_config(self, **overrides):
        with open(self.config_path, "w") as f:
            json.dump(dict(DEFAULT_CONFIG, **overrides), f)

    def write_rejection_log(self, rows):
        header = "| 家族 | 累計 | 最近 | 規則源頭 |\n| --- | ---: | ----- | --- |\n"
        body = "".join("| %s | 1 | %s | %s |\n" % row for row in rows)
        with open(self.rejection_log, "w") as f:
            f.write("# log\n\n## 家族表\n\n" + header + body)

    def write_transcript(self, name, records):
        path = os.path.join(self.transcripts, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            for r in records:
                f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n")

    def run_scan(self, *extra, today=TODAY, env=None):
        return subprocess.run(
            [sys.executable, CLI, "scan", "--repo", self.repo.path, "--transcripts", self.transcripts,
             "--rejection-log", self.rejection_log, "--today", today, "--out", self.out,
             "--config", self.config_path, *extra],
            capture_output=True, text=True, env=dict(os.environ, **(env or {})),
        )

    def scan(self, *extra, today=TODAY, env=None):
        proc = self.run_scan(*extra, today=today, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        with open(os.path.join(self.out, "rules-ttl-%s.md" % today)) as f:
            return proc, f.read()

    def section(self, text, title):
        m = re.search(r"^## %s\n(.*?)(?=^## |\Z)" % re.escape(title), text, re.S | re.M)
        self.assertIsNotNone(m, "缺節 %s" % title)
        return m.group(1)

    def candidates(self, text):
        return re.findall(r"^### (\S+:\d+-\d+)$", self.section(text, "規則候選"), re.M)


def assistant(ts, *blocks, sidechain=False):
    return {"type": "assistant", "timestamp": ts, "isSidechain": sidechain, "message": {"role": "assistant", "content": list(blocks)}}


def skill_use(name):
    return {"type": "tool_use", "name": "Skill", "input": {"skill": name}}


def text_block(s):
    return {"type": "text", "text": s}


class TestCandidates(Case):
    def test_old_rule_without_evidence_is_candidate_and_new_rule_is_not(self):
        old_md = "# T\n\n- 舊規則甲\n"
        self.repo.commit(OLD, {"CLAUDE.md": old_md})
        self.repo.commit(NEW, {"CLAUDE.md": old_md + "- 新規則乙\n"})
        proc, text = self.scan()
        self.assertEqual(self.candidates(text), ["CLAUDE.md:3-3"])
        self.assertIn("rules-ttl-%s.md" % TODAY, proc.stdout)
        self.assertIn("候選數：1", proc.stdout)

    def test_age_boundary_is_strictly_more_than_days(self):
        self.repo.commit("2026-10-11T12:00:00+0000", {"CLAUDE.md": "- 剛好六十天\n"})
        self.repo.commit("2026-10-10T12:00:00+0000", {"agents/a.md": "- 六十一天\n"})
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/a.md:1-1"])

    def test_rule_age_is_latest_line_date_within_its_range(self):
        self.repo.commit(OLD, {"CLAUDE.md": "- 條目\n  續行\n"})
        self.repo.commit(NEW, {"CLAUDE.md": "- 條目\n  續行改過\n"})
        _, text = self.scan()
        self.assertEqual(self.candidates(text), [])

    def test_rule_units_skip_frontmatter_fence_table_scaffolding(self):
        md = "\n".join([
            "---", "name: x", "- 在 frontmatter 內", "---", "",
            "# 標題", "",
            "- 條列一", "  續行", "  - 巢狀歸入條列一", "- 條列二", "1. 編號項", "",
            "```", "- 在 fence 內", "```", "",
            "| 欄甲 | 欄乙 |", "| --- | --- |", "| 資料列 | 值 |", "",
        ])
        self.repo.commit(OLD, {"skills/s/SKILL.md": md})
        _, text = self.scan()
        self.assertEqual(
            self.candidates(text),
            ["skills/s/SKILL.md:8-10", "skills/s/SKILL.md:11-11", "skills/s/SKILL.md:12-12", "skills/s/SKILL.md:20-20"],
        )

    def test_scope_covers_claude_skills_agents_only(self):
        self.repo.commit(OLD, {
            "CLAUDE.md": "- 根\n", "skills/s/SKILL.md": "- 技能\n", "agents/a.md": "- 代理\n",
            "codex/x.md": "- c\n", "windows/CLAUDE.md": "- w\n", "skills-archive/s/SKILL.md": "- a\n",
            "skills/s/deep/N.md": "- 太深\n", "README.md": "- r\n",
        })
        _, text = self.scan()
        self.assertEqual(sorted(self.candidates(text)), ["CLAUDE.md:1-1", "agents/a.md:1-1", "skills/s/SKILL.md:1-1"])

    def test_candidate_entry_carries_heading_chain_text_age_and_blank_suggestion(self):
        long_text = "長" * 400
        self.repo.commit(OLD, {"CLAUDE.md": "# 甲\n\n## 乙\n\n### 丙\n\n- %s\n" % long_text})
        _, text = self.scan()
        block = self.section(text, "規則候選")
        self.assertIn("甲 > 乙 > 丙", block)
        self.assertIn("- " + "長" * 298 + "…", block)
        self.assertNotIn("長" * 299, block)
        self.assertIn("2026-01-01", block)
        self.assertIn("343 天", block)
        self.assertIn("初判：能力假設", block)
        self.assertIn("建議：（待大腦初判）", block)

    def test_fence_inside_list_item_does_not_truncate_the_rule(self):
        md = "- 條列一\n  說明\n  ```\n  - 假條列\n\n  code\n  ```\n  後續說明\n- 條列二\n"
        self.repo.commit(OLD, {"CLAUDE.md": md})
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["CLAUDE.md:1-8", "CLAUDE.md:9-9"])

    def test_file_deleted_in_worktree_is_still_scanned_from_head(self):
        self.repo.commit(OLD, {"agents/a.md": "- 甲\n"})
        os.remove(os.path.join(self.repo.path, "agents/a.md"))
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/a.md:1-1"])

    def test_symlinked_proposal_target_is_refused(self):
        self.repo.commit(OLD, {"agents/a.md": "- 甲\n"})
        victim = os.path.join(self.root, "victim.txt")
        with open(victim, "w") as f:
            f.write("keep")
        os.makedirs(self.out)
        os.symlink(victim, os.path.join(self.out, "rules-ttl-%s.md" % TODAY))
        proc = self.run_scan()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("symlink", proc.stderr)
        with open(victim) as f:
            self.assertEqual(f.read(), "keep")

    def test_header_reports_counts(self):
        self.repo.commit(OLD, {"CLAUDE.md": "- 甲\n- 乙\n"})
        self.repo.commit(NEW, {"CLAUDE.md": "- 甲\n- 乙\n- 丙\n"})
        _, text = self.scan()
        head = text.split("## 規則候選")[0]
        for needle in ("產生日：2026-12-10", "窗口：2026-10-11", "掃描規則總數：3", "過期數：2", "豁免數：0", "有活證據數：0", "候選數：2"):
            self.assertIn(needle, head)

    def test_same_day_rerun_overwrites(self):
        self.repo.commit(OLD, {"CLAUDE.md": "- 甲\n"})
        self.scan()
        _, text = self.scan()
        self.assertEqual(text.count("## 規則候選"), 1)


class TestExemptionsAndLimit(Case):
    def test_exempt_section_includes_subheadings_and_matches_prefix(self):
        md = "# 根\n\n### 硬排除（附註）\n\n- 豁免條\n\n#### 子節\n\n- 子節條\n\n### 別節\n\n- 非豁免\n"
        self.repo.commit(OLD, {"CLAUDE.md": md})
        self.set_config(exempt_sections=[{"file": "CLAUDE.md", "heading": "硬排除"}])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["CLAUDE.md:13-13"])
        self.assertIn("豁免數：2", text)

    def test_exempt_section_is_scoped_to_its_file(self):
        self.repo.commit(OLD, {"CLAUDE.md": "# 硬排除\n\n- 甲\n", "agents/a.md": "# 硬排除\n\n- 乙\n"})
        self.set_config(exempt_sections=[{"file": "CLAUDE.md", "heading": "硬排除"}])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/a.md:3-3"])

    def test_exempt_file_is_excluded_whole(self):
        self.repo.commit(OLD, {"skills/guards/SKILL.md": "- 守衛規則\n", "skills/x/SKILL.md": "- 其他\n"})
        self.set_config(exempt_files=["skills/guards/SKILL.md"])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/x/SKILL.md:1-1"])

    def test_risk_keyword_marks_but_does_not_exempt(self):
        self.repo.commit(OLD, {"CLAUDE.md": "- 涉及 金流 的規則\n- 普通規則\n"})
        _, text = self.scan()
        entries = re.split(r"^### ", self.section(text, "規則候選"), flags=re.M)[1:]
        by_line = {e.split("\n")[0]: e for e in entries}
        self.assertIn("初判：疑似風險控制", by_line["CLAUDE.md:1-1"])
        self.assertIn("初判：能力假設", by_line["CLAUDE.md:2-2"])

    def test_limit_keeps_oldest_first(self):
        self.repo.commit("2026-03-01T12:00:00+0000", {"agents/c.md": "- 中\n"})
        self.repo.commit("2026-01-01T12:00:00+0000", {"agents/a.md": "- 最舊\n"})
        self.repo.commit("2026-05-01T12:00:00+0000", {"agents/b.md": "- 較新\n"})
        _, text = self.scan("--limit", "2")
        self.assertEqual(self.candidates(text), ["agents/a.md:1-1", "agents/c.md:1-1"])
        self.assertIn("候選數：3", text.split("## 規則候選")[0])

    def test_config_limit_applies_and_cli_overrides(self):
        self.repo.commit(OLD, {"agents/a.md": "- 甲\n- 乙\n- 丙\n"})
        self.set_config(limit=1)
        _, text = self.scan()
        self.assertEqual(len(self.candidates(text)), 1)
        _, text = self.scan("--limit", "3")
        self.assertEqual(len(self.candidates(text)), 3)

    def test_days_override_changes_expiry(self):
        self.repo.commit(NEW, {"agents/a.md": "- 九天前\n"})
        _, text = self.scan("--days", "5")
        self.assertEqual(self.candidates(text), ["agents/a.md:1-1"])


class TestSkillCandidates(Case):
    def test_whole_skill_candidate_requires_all_rules_expired_and_not_exempt(self):
        self.repo.commit(OLD, {
            "skills/dead/SKILL.md": "- 甲\n", "skills/dead/B.md": "- 乙\n",
            "skills/mixed/SKILL.md": "- 舊\n", "skills/guards/SKILL.md": "- 守\n",
        })
        self.repo.commit(NEW, {"skills/mixed/SKILL.md": "- 舊\n- 新\n"})
        self.set_config(exempt_files=["skills/guards/SKILL.md"])
        _, text = self.scan()
        block = self.section(text, "整個 skill 候選")
        self.assertIn("skills/dead", block)
        self.assertIn("規則數 2", block)
        self.assertIn("2026-01-01", block)
        self.assertNotIn("skills/mixed", block)
        self.assertNotIn("skills/guards", block)

    def test_skill_limit(self):
        self.repo.commit(OLD, {"skills/s%d/SKILL.md" % i: "- r\n" for i in range(4)})
        self.set_config(skill_limit=2)
        _, text = self.scan()
        self.assertEqual(len(re.findall(r"^- skills/", self.section(text, "整個 skill 候選"), re.M)), 2)


class TestRejectionLogEvidence(Case):
    def setUp(self):
        super().setUp()
        self.repo.commit(OLD, {
            "skills/brief/BRAIN-CHECKLIST.md": "- 一\n- 二\n- 三\n  續\n",
            "skills/brief/SKILL.md": "- 技能規則\n", "skills/other/SKILL.md": "- 另一份\n",
            "agents/brief-reviewer.md": "- 審查規則\n",
            "codex/BRAIN-CHECKLIST.md": "- 鏡像\n",
        })

    def test_recent_family_hits_rule_by_basename_and_path_but_not_other_lines(self):
        self.write_rejection_log([("A", "12-01", "BRAIN-CHECKLIST:3；skills/brief/SKILL.md:1")])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/brief-reviewer.md:1-1", "skills/brief/BRAIN-CHECKLIST.md:1-1", "skills/brief/BRAIN-CHECKLIST.md:2-2", "skills/other/SKILL.md:1-1"])
        self.assertIn("有活證據數：2", text)

    def test_line_inside_multiline_rule_range_hits(self):
        self.write_rejection_log([("A", "12-01", "BRAIN-CHECKLIST:4")])
        _, text = self.scan()
        self.assertNotIn("skills/brief/BRAIN-CHECKLIST.md:3-4", self.candidates(text))

    def test_family_outside_window_does_not_save_rule(self):
        self.write_rejection_log([("A", "09-01", "BRAIN-CHECKLIST:3")])
        _, text = self.scan()
        self.assertIn("skills/brief/BRAIN-CHECKLIST.md:3-4", self.candidates(text))

    def test_year_wrap_treats_december_as_previous_year(self):
        self.repo.commit("2025-10-01T12:00:00+0000", {"agents/old.md": "- 去年\n"})
        _, without_evidence = self.scan(today="2026-01-05")
        self.assertEqual(self.candidates(without_evidence), ["agents/old.md:1-1"])
        self.write_rejection_log([("A", "12-20", "agents/old.md:1")])
        _, with_evidence = self.scan(today="2026-01-05")
        self.assertEqual(self.candidates(with_evidence), [])

    def test_columns_are_found_by_header_name_not_position(self):
        with open(self.rejection_log, "w") as f:
            f.write("## 家族表\n\n| 規則源頭 | 家族 | 最近 |\n| --- | --- | --- |\n| agents/brief-reviewer.md:1 | A | 12-05 |\n")
        _, text = self.scan()
        self.assertNotIn("agents/brief-reviewer.md:1-1", self.candidates(text))

    def test_fragments_not_fully_digested_are_listed_verbatim(self):
        fragments = [
            "skills/brief/FAKE-GUARDS.md（原標 FAKE-GUARDS.md）",
            "agents/code-reviewer.md Standards 軸",
            "X:30-35",
            "brief-reviewer §1",
            "hooks/bash_guard.py:694",
            "SKILL:3",
            "nope:9",
        ]
        self.write_rejection_log([
            ("A", "12-01", "；".join(fragments[:5]) + ";" + ";".join(fragments[5:])),
            ("B", "03-01", "BRAIN-CHECKLIST（§機械核對 (5)；(27)）；:33"),
        ])
        _, text = self.scan()
        block = self.section(text, "無法對應的規則源頭")
        for fragment in fragments + ["BRAIN-CHECKLIST（§機械核對 (5)；(27)）", ":33"]:
            self.assertIn("`%s`" % fragment, block)

    def test_placeholder_sources_are_not_listed(self):
        self.write_rejection_log([("A", "12-01", "無"), ("B", "12-01", "—")])
        _, text = self.scan()
        block = self.section(text, "無法對應的規則源頭")
        self.assertNotIn("`無`", block)
        self.assertNotIn("`—`", block)

    def test_annotated_citation_is_digested_not_listed(self):
        self.write_rejection_log([("A", "12-01", "BRAIN-CHECKLIST:3（原標 :33，已漂一行）")])
        _, text = self.scan()
        self.assertNotIn("skills/brief/BRAIN-CHECKLIST.md:3-4", self.candidates(text))
        self.assertNotIn("BRAIN-CHECKLIST:3", self.section(text, "無法對應的規則源頭"))

    def test_citations_joined_by_enumeration_comma_are_listed_whole_not_swallowed(self):
        self.repo.commit(OLD, {"agents/a.md": "- 一\n- 二\n- 三\n"})
        fragment = "agents/a.md:1（甲）、:3（丙）"
        self.write_rejection_log([("A", "12-01", fragment)])
        _, text = self.scan()
        self.assertIn("`%s`" % fragment, self.section(text, "無法對應的規則源頭"))
        self.assertIn("agents/a.md:1-1", self.candidates(text))

    def test_line_range_citation_hits_every_intersecting_rule(self):
        self.write_rejection_log([("A", "12-01", "BRAIN-CHECKLIST:2-3")])
        _, text = self.scan()
        brain = [c for c in self.candidates(text) if "BRAIN-CHECKLIST" in c]
        self.assertEqual(brain, ["skills/brief/BRAIN-CHECKLIST.md:1-1"])

    def test_leap_day_family_does_not_crash(self):
        self.repo.commit("2027-10-01T12:00:00+0000", {"agents/old.md": "- 舊\n"})
        self.write_rejection_log([("A", "02-29", "agents/old.md:1")])
        _, text = self.scan(today="2028-02-01")
        self.assertIn("agents/old.md:1-1", self.candidates(text))


class TestAgentLoadEvidence(Case):
    def test_agent_spawn_by_subagent_type_saves_that_agent_file_only(self):
        self.repo.commit(OLD, {"agents/code-reviewer.md": "- 審\n", "agents/ui-reviewer.md": "- 測\n"})
        spawn = {"type": "tool_use", "name": "Agent", "input": {"subagent_type": "code-reviewer", "prompt": "審"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", spawn)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/ui-reviewer.md:1-1"])

    def test_agent_spawn_outside_window_does_not_count(self):
        self.repo.commit(OLD, {"agents/code-reviewer.md": "- 審\n"})
        spawn = {"type": "tool_use", "name": "Task", "input": {"subagent_type": "code-reviewer", "prompt": "審"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-09-01T01:00:00.000Z", spawn)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["agents/code-reviewer.md:1-1"])


class TestSkillLoadEvidence(Case):
    def setUp(self):
        super().setUp()
        self.repo.commit(OLD, {"skills/dispatch/SKILL.md": "- 派工\n", "skills/dispatch/X.md": "- 附\n", "skills/other/SKILL.md": "- 其他\n"})

    def test_skill_tool_use_inside_window_saves_all_rules_of_that_skill(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", skill_use("dispatch"))])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])
        self.assertNotIn("skills/dispatch", self.section(text, "整個 skill 候選"))

    def test_load_outside_window_does_not_count(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-09-01T01:00:00.000Z", skill_use("dispatch"))])
        _, text = self.scan()
        self.assertIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))
        self.assertIn("skills/dispatch", self.section(text, "整個 skill 候選"))

    def test_sidechain_and_nested_directories_and_bad_lines(self):
        self.write_transcript("a/b/c/s.jsonl", ["{壞行", assistant("2026-12-05T01:00:00.000Z", skill_use("dispatch"), sidechain=True)])
        _, text = self.scan()
        self.assertNotIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))

    def test_command_name_in_user_message_counts(self):
        self.write_transcript("p/a.jsonl", [{"type": "user", "timestamp": "2026-12-05T01:00:00.000Z", "message": {"role": "user", "content": "<command-name>/dispatch</command-name>\n<command-args></command-args>"}}])
        _, text = self.scan()
        self.assertNotIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))

    def test_read_of_skill_file_inside_window_counts(self):
        read = {"type": "tool_use", "name": "Read", "input": {"file_path": "/Users/x/skills/dispatch/SKILL.md"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", read)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])

    def test_agent_prompt_slash_name_counts_only_at_word_boundaries(self):
        def spawn(prompt):
            return assistant("2026-12-05T01:00:00.000Z", {"type": "tool_use", "name": "Agent", "input": {"prompt": prompt}})

        self.write_transcript("p/a.jsonl", [spawn("請走 /dispatch，然後收工")])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])
        self.write_transcript("p/a.jsonl", [spawn("看 src/dispatch/x 與 /dispatcher 與 /dispatch-lane")])
        _, text = self.scan()
        self.assertIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))

    def test_write_and_edit_of_brief_file_count_slash_names_in_body(self):
        write = {"type": "tool_use", "name": "Write", "input": {"file_path": "/x/briefs/a.md", "content": "走 /dispatch 流程"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", write)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])
        edit = {"type": "tool_use", "name": "Edit", "input": {"file_path": "/x/briefs/a.md", "old_string": "舊", "new_string": "改走 /dispatch"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", edit)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])

    def test_brief_named_file_and_multiedit_count(self):
        def use(name, file_path, **fields):
            return assistant("2026-12-05T01:00:00.000Z", {"type": "tool_use", "name": name, "input": dict(file_path=file_path, **fields)})

        by_basename = use("Write", "/x/scratchpad/Brief-rebate.md", content="走 /dispatch")
        self.write_transcript("p/a.jsonl", [by_basename])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])
        edits = [{"old_string": "a", "new_string": "無關"}, {"old_string": "b", "new_string": "走 /dispatch"}]
        self.write_transcript("p/a.jsonl", [use("MultiEdit", "/x/briefs/a.md", edits=edits)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["skills/other/SKILL.md:1-1"])

    def test_write_outside_briefs_directory_does_not_count(self):
        write = {"type": "tool_use", "name": "Write", "input": {"file_path": "/x/notes/a.md", "content": "走 /dispatch 流程"}}
        edit = {"type": "tool_use", "name": "Edit", "input": {"file_path": "/x/notes/a.md", "old_string": "舊", "new_string": "走 /dispatch"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", write, edit)])
        _, text = self.scan()
        self.assertIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))

    def test_transcript_timestamp_is_compared_as_local_date(self):
        inside_locally = assistant("2026-10-10T20:00:00.000Z", skill_use("dispatch"))
        self.write_transcript("p/a.jsonl", [inside_locally])
        _, text = self.scan(env={"TZ": "Asia/Taipei"})
        self.assertNotIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))
        after_today_locally = assistant("2026-12-10T20:00:00.000Z", skill_use("dispatch"))
        self.write_transcript("p/a.jsonl", [after_today_locally])
        _, text = self.scan(env={"TZ": "Asia/Taipei"})
        self.assertIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))

    def test_old_transcript_file_by_mtime_is_skipped(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", skill_use("dispatch"))])
        stale = os.path.join(self.transcripts, "p", "a.jsonl")
        os.utime(stale, (1.0, 1.0))
        _, text = self.scan()
        self.assertIn("skills/dispatch/SKILL.md:1-1", self.candidates(text))


class TestLiteralCitationEvidence(Case):
    def setUp(self):
        super().setUp()
        self.repo.commit(OLD, {"CLAUDE.md": "- 無粗體甲\n- 含 **獨特片段甲乙** 的規則\n- 含 **短** 的規則\n- 無粗體丁\n"})

    def test_path_and_line_in_assistant_text_hits_rule(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", text_block("見 CLAUDE.md:1 的說明"))])
        _, text = self.scan()
        self.assertNotIn("CLAUDE.md:1-1", self.candidates(text))
        self.assertIn("CLAUDE.md:4-4", self.candidates(text))

    def test_path_and_line_in_tool_use_input_with_absolute_prefix_hits(self):
        call = {"type": "tool_use", "name": "Bash", "input": {"command": "sed -n 1,4p ~/.claude/CLAUDE.md:4"}}
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", call)])
        _, text = self.scan()
        self.assertNotIn("CLAUDE.md:4-4", self.candidates(text))

    def test_backticked_relative_path_and_repo_absolute_path_hit(self):
        text_a = text_block("看 `CLAUDE.md:1`")
        text_b = text_block("見 %s/CLAUDE.md:4" % self.repo.path)
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", text_a, text_b)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["CLAUDE.md:2-2", "CLAUDE.md:3-3"])

    def test_sibling_worktree_path_of_same_repo_hits(self):
        sibling = text_block("見 %s-wt/CLAUDE.md:1" % self.repo.path)
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", sibling)])
        _, text = self.scan()
        self.assertEqual(self.candidates(text), ["CLAUDE.md:2-2", "CLAUDE.md:3-3", "CLAUDE.md:4-4"])

    def test_citation_of_another_repo_file_does_not_count(self):
        foreign = text_block("見 /Users/x/projects/lottery/CLAUDE.md:2 與 lottery/CLAUDE.md:3 與 xCLAUDE.md:4")
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", foreign)])
        _, text = self.scan()
        self.assertEqual(len(self.candidates(text)), 4)

    def test_first_bold_fragment_in_assistant_text_hits(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", text_block("提到獨特片段甲乙了"))])
        _, text = self.scan()
        self.assertNotIn("CLAUDE.md:2-2", self.candidates(text))

    def test_bold_fragment_shorter_than_four_chars_is_not_used(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-12-05T01:00:00.000Z", text_block("短短短"))])
        _, text = self.scan()
        self.assertIn("CLAUDE.md:3-3", self.candidates(text))

    def test_citation_outside_window_does_not_count(self):
        self.write_transcript("p/a.jsonl", [assistant("2026-08-05T01:00:00.000Z", text_block("CLAUDE.md:1 獨特片段甲乙"))])
        _, text = self.scan()
        self.assertEqual(len(self.candidates(text)), 4)

    def test_user_message_citation_does_not_count(self):
        self.write_transcript("p/a.jsonl", [{"type": "user", "timestamp": "2026-12-05T01:00:00.000Z", "message": {"role": "user", "content": "CLAUDE.md:1"}}])
        _, text = self.scan()
        self.assertEqual(len(self.candidates(text)), 4)


class TestRealAssembly(unittest.TestCase):
    def test_scan_own_repo_produces_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = os.path.join(tmp, "empty")
            os.makedirs(empty)
            out = os.path.join(tmp, "out")
            proc = subprocess.run(
                [sys.executable, CLI, "scan", "--repo", REAL_REPO, "--transcripts", empty,
                 "--rejection-log", os.path.join(tmp, "missing.md"), "--today", TODAY, "--out", out],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(os.path.join(out, "rules-ttl-%s.md" % TODAY)) as f:
                text = f.read()
        for heading in ("## 規則候選", "## 整個 skill 候選", "## 無法對應的規則源頭", "掃描規則總數："):
            self.assertIn(heading, text)


class TestInstall(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.home = os.path.join(self.root, "home")
        self.fakebin = os.path.join(self.root, "fakebin")
        self.launchctl_log = os.path.join(self.root, "launchctl.log")
        os.makedirs(self.home)
        os.makedirs(self.fakebin)
        launchctl = os.path.join(self.fakebin, "launchctl")
        with open(launchctl, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "%s"\n' % self.launchctl_log)
        os.chmod(launchctl, 0o755)
        self.main = os.path.join(self.root, "main")
        os.makedirs(os.path.join(self.main, "bin"))
        for name in ("rules-ttl", "rules-ttl-install"):
            shutil.copy(os.path.join(BIN, name), os.path.join(self.main, "bin", name))
        git(self.main, "init", "-q")
        git(self.main, "add", "bin/rules-ttl", "bin/rules-ttl-install")
        git(self.main, "commit", "-q", "-m", "c")

    def run_install(self, checkout, *args):
        return subprocess.run(
            [sys.executable, os.path.join(checkout, "bin", "rules-ttl-install"), *args],
            capture_output=True, text=True,
            env=dict(os.environ, HOME=self.home, PATH=self.fakebin + os.pathsep + os.environ["PATH"]),
        )

    def assert_untouched(self):
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library", "LaunchAgents")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude")))
        self.assertFalse(os.path.exists(self.launchctl_log))

    def test_install_dry_run_prints_parsable_weekly_plist_and_launchctl_commands(self):
        proc = self.run_install(self.main, "install", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        plist = plistlib.loads(out[out.index("<?xml"):out.index("</plist>") + len("</plist>")].encode())
        self.assertEqual(plist["Label"], "com.mike.rules-ttl")
        self.assertEqual(plist["ProgramArguments"], ["/usr/bin/python3", "-I", os.path.realpath(os.path.join(self.main, "bin", "rules-ttl")), "scan"])
        self.assertEqual(plist["StartCalendarInterval"], {"Weekday": 1, "Hour": 9, "Minute": 0})
        log = os.path.join(self.home, ".claude", "proposals", "rules-ttl.log")
        self.assertEqual((plist["StandardOutPath"], plist["StandardErrorPath"]), (log, log))
        uid = os.getuid()
        self.assertIn("launchctl bootout gui/%d/com.mike.rules-ttl" % uid, out)
        self.assertIn("launchctl bootstrap gui/%d %s" % (uid, os.path.join(self.home, "Library", "LaunchAgents", "com.mike.rules-ttl.plist")), out)

    def test_install_prefers_the_managed_python_when_present(self):
        managed = os.path.join(self.home, ".local", "share", "python-default", "bin", "python3")
        os.makedirs(os.path.dirname(managed))
        os.symlink(sys.executable, managed)
        out = self.run_install(self.main, "install", "--dry-run").stdout
        plist = plistlib.loads(out[out.index("<?xml"):out.index("</plist>") + len("</plist>")].encode())
        self.assertEqual(plist["ProgramArguments"][0], managed)

    def test_dry_run_writes_nothing_and_runs_nothing(self):
        for action in ("install", "uninstall"):
            proc = self.run_install(self.main, action, "--dry-run")
            self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_untouched()

    def test_uninstall_dry_run_prints_bootout_and_plist_removal(self):
        out = self.run_install(self.main, "uninstall", "--dry-run").stdout
        self.assertIn("launchctl bootout gui/%d/com.mike.rules-ttl" % os.getuid(), out)
        self.assertIn("com.mike.rules-ttl.plist", out)

    def test_install_is_refused_from_linked_worktree_even_for_dry_run(self):
        linked = os.path.join(self.root, "linked")
        git(self.main, "worktree", "add", "-q", "-b", "side", linked)
        for args in (("install", "--dry-run"), ("install",)):
            proc = self.run_install(linked, *args)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("linked worktree", proc.stderr)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
