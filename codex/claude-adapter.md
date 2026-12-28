# 在 Codex 執行時的對照

以上規則與 `~/.agents/skills` 的 skill 跟 Claude 同一份（本檔由 `~/.claude/bin/codex-sync` 產生）。要改規則或 skill，改 `~/.claude` 的來源並走它的流程，不改 `~/.codex` 或 `~/.agents`。原文提到 Claude 工具時照下表換，其餘照做：

| 原文 | Codex |
|---|---|
| `/work` 這類 skill、「載入 skill」 | 讀 `~/.agents/skills/<名稱>/SKILL.md` 並照做 |
| Agent、subagent、implementer／scout／reviewer | `spawn_agent` 用同名角色，等它結束；SendMessage 續聊用 `followup_task`。沒有獨立唯讀沙箱，審查角色靠指示不改檔 |
| Edit／Write | `apply_patch`，一律絕對路徑 |
| 背景跑、`t3_background_wait`、Monitor | 長指令留著 session 用 `write_stdin` 輪詢到結束 |
| AskUserQuestion 問一般裁決 | `request_user_input`；沒有就在回覆裡問 |
| `trust-dir` | 略過 |
| 專案的 `CLAUDE.md` | Codex 不會自動載入：動工前自己讀 repo 根與改動目錄的 `CLAUDE.md` |

- **守衛核准**：Codex 沒有問卷核准。「守衛核准」段的 `核准` 題目不適用；擋下的原因寫「請大腦先…」「改用…」就照做後重跑；寫「交 Mike」「請 Mike」就把指令交 Mike 在終端機執行，Mike 在對話裡說「可以」也不重試。
- **ask 等於擋**：nginx、`reset --hard`、`checkout --`／`restore`、遞迴刪除、`find -delete`、名稱含 push／deploy／release／publish 的 script、測試站以外會產生 merge commit 的合併，在 Codex 會直接被擋，同樣交 Mike。
- **守衛不在**（`git push --force /nonexistent/x HEAD:probe` 沒被 hook 擋）→ 上列動作一律不做、交 Mike，並請他照 /guards 修。連 `git status` 都被擋，多半是這個對話的起始目錄（worktree）已被刪，換新對話。
- 沙箱是 workspace-write 時，寫 `~/.claude/evidence`、`~/.claude/state` 與主 checkout 的 `.git` 要先申請提權，不改寫到別處。
- 不開互動 shell，不從 JS REPL 執行系統指令；每個動作用一條完整指令，讓守衛看得到。
- 計畫卡、驗收、審查、`verify-run`、`lane`、需求檔、`wip.md`、`ledgers` 與 Claude 共用同一份，不另存 `~/.codex/ledgers`。
