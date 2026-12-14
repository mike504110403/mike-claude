# Skills 目錄說明

## 第三方來源（mattpocock/skills）

以下 skills 取自 https://github.com/mattpocock/skills （挑零件安裝，只拷 `.md`，不拷 Codex 用的 `agents/openai.yaml`）：

- 2026-07-23：`writing-great-skills`（現 repo 內叫 writing-for-agents 系）、`codebase-design`、`code-review`（雙軸版）、`tdd`、`diagnosing-bugs`、`setup-pre-commit`（僅 npm 系專案）
- 2026-07-24：`improve-codebase-architecture`、`grilling`、`domain-modeling`、`grill-with-docs`
- 2026-08-07：`research`、`prototype`、`resolving-merge-conflicts`

**不採用整包／plugin**：他的體系以單 agent + issue tracker 為中心（ask-matt、triage、to-spec、to-tickets、implement、wayfinder、wizard），與大腦-工人架構衝突；plugin 是唯讀整包，與挑零件策略衝突。

已封存至 `skills-archive/`（不載入）：`writing-great-skills`、`code-review`、`setup-pre-commit`、`grill-with-docs`，另有 `flutter-tester`、`owasp-mobile-security-checker`、`statusline-switch`。

2026-12-14 工作流 v2 封存（可 `git mv` 還原）：
- 併入 `/work`：`direct`、`dispatch`、`diagnose`、`brief`（含三份陷阱清單，精華併進 `/work`「精華陷阱」）、`review-chain`、`verify`、`tdd`（Go 規則）；`resolving-merge-conflicts` 併進 `/feature-flow` 一行。
- 一個月 0 次使用：`diagnosing-bugs`、`codebase-design`、`domain-modeling`、`improve-codebase-architecture`、`prototype`、`research`、`crawl4ai`、`pdf`（`bin/pdf2md` 留著）、`vue-ui-patterns`、`graft`（MCP 自帶說明）。
- agent：影子 brief 審查、UI 審查、雜活三個 agent 封存到 `skills-archive/_agents/`；取值與判讀兩個探路 agent 合併成 `agents/scout.md`。

**更新方式**：重新 clone repo 對照 diff 手動同步。

## 借鏡改造記錄

- `/office-hours` 併入 grilling 三原則（一次一題、附建議答案、事實自查）。
- `code-reviewer` agent 加入 Spec 軸 + Fowler 12 條 smell 基線。
- 回報風格借鏡 i-have-adhd。
