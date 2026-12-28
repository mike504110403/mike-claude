---
name: feature-flow
description: 分支與 worktree 生命週期：主 checkout 恆站整合分支（公司 repo 為測試站分支，其餘為 dev），每個需求一個 feature worktree、多工人各一個 wt/ worktree，合併、重驗與清理；公司 repo 的上測試站／上正式站也在此。所有工程任務都走這個拓撲。
---

# /feature-flow — 分支 / worktree 生命週期

## 拓撲不變式

- **主 checkout 永遠站整合分支**（雙站公司 repo 為 T，其餘為 dev；`~/.claude` 為 main）：只做 /sync-dev 與合併，不切換、不改 code（`~/.claude` 的 git 白名單見 /guards）。
- **每個需求一個 feature worktree**（小改也在裡面做）；同一波 ≥2 個 implementer 才各開 wt/ worktree。任何 checkout 的 HEAD 從開到收都不變。
- 多需求並行＝多個 feature worktree 並存；**合併回整合分支（含 T）一次一線**：動主 checkout 的分支前先 `~/.claude/bin/lane take merge --repo <主checkout> --need <slug>`，做完 `lane release`；中途要停下等人也先還原再放。
- 派 Agent 不帶 `isolation: "worktree"`，worktree 由本 skill 開收。

## 分支政策（開需求前先判 repo 類型）

| 類型 | 判定 | 走法 |
| --- | --- | --- |
| 雙站公司 repo | origin URL 正規化 path 在 `~/.claude/hooks/branch_policy.json` 的 `repos` 內；T＝`test`（測試站）、P＝`prod`（正式站）、`forbidden_bases`＝禁用分支（含 T） | `company.md`「公司 repo（雙站）」取代階段一第 1～3 步與階段四；階段二、三照舊 |
| 單站公司 repo | 不在上表、但 `hooks/prod_targets.json` 的 `remotes` 把主線列為正式（例：RushPay、tgbot_admin、tgbot_front） | `company.md`「公司 repo（單站）」 |
| 其他（個人 repo、`~/.claude`） | 以上皆非 | 階段一～四原文 |

## 階段一：開需求

1. /sync-dev 把 dev 拉到最新。
2. `git worktree add ../<repo名>-feature-<需求slug> -b feature/<需求slug> dev`，接著：
   - `~/.claude/bin/trust-dir <worktree>`（否則裡面的 claude 卡在 trust dialog）。
   - **未追蹤檔補齊**（wt/ worktree 同樣各做一次）：主 checkout 有 `graft/.graph/wiring.json` → 新 worktree 內 `graft build --lsp --no-gitignore --no-ignore .`；主 checkout 有未 tracked 的 `docs/domain.md` → 確認被 ignore（沒有就在 `.git/info/exclude` 補 `/docs/domain.md`）後 `mkdir -p <worktree>/docs && ln -s <主checkout 絕對路徑>/docs/domain.md <worktree>/docs/domain.md`。
3. 在 `wip.md`「進行中」記一行（多需求並行時必記；彩票群改記需求檔，見 /work）：需求、feature 分支、**切自 hash**（`git -C <主checkout> rev-parse dev`；公司 repo 為起點 ref）。
4. 個人 repo 的 feature 分支不推 remote。前端專案依 lock 檔裝依賴（`pnpm install --frozen-lockfile`），確認 `node_modules/.bin/` 有驗證工具。

## 階段二：多工人時每人一個 worktree

```
git worktree add ../<repo名>-wt-<task-slug> -b wt/<需求slug>/<task-slug> feature/<需求slug>
```

開完照階段一第 2、4 步再派工。單工人波次不開 wt/；後來加派第二個工人才開，第一個不搬。

## 階段三：整併、合併回 feature、清工人 worktree（工人驗收通過即做；單工人跳過）

1. **一任務一顆**：`git -C <工人worktree> status` 確認乾淨 → `git -C <工人worktree> reset --soft $(git -C <工人worktree> merge-base HEAD feature/<需求slug>)` → `git -C <工人worktree> commit -m "<type>: <任務描述>"`；本來就一顆則跳過。
2. **在 feature worktree 合併**：`git -C <feature worktree> branch --show-current` 確認 → `git -C <feature worktree> merge wt/<需求slug>/<task-slug>`。衝突逐塊解，保留兩邊意圖，解不掉回報 Mike。
3. **立即清工人 worktree**：`worktree remove` → `git -C <feature worktree> branch -d wt/...`→ `worktree prune`。被擋不 force，先查明。

## 階段四：壓一顆、合併回 dev、重驗、三清（個人 repo 與 `~/.claude`）

1. **壓成一顆**：`git -C <feature worktree> status` 乾淨 → `git -C <feature worktree> reset --soft $(git -C <feature worktree> merge-base HEAD dev)` → `git -C <feature worktree> commit`，訊息依下方規則。
2. dev 自切出後前進過 → `git -C <feature worktree> rebase dev`（衝突解法同階段三第 2 步）。
3. **合併閘門證據**（repo 有 `~/.claude/checks/<key>/verify.json`）：在 feature worktree 跑 `~/.claude/bin/verify-run --repo <feature worktree> --record`，要 `RESULT PASS` 且印 `RECORDED` 或 `REUSED`（壓顆後 tree 沒變即沿用 /work 驗收的紀錄，不重跑）。設定有 `e2e_paths` 而本分支改到，另要同 tree 的 `e2e-run` 紀錄。
4. 主 checkout 確認在 dev → `git -C <主checkout> merge --ff-only feature/<需求slug>`（不能 ff 就停下查）。`~/.claude` 必須是 `git -C /Users/mike/.claude merge --ff-only feature/<需求slug>` 單段形狀；缺第 3 步紀錄被 deny → 先補；改到守衛或 settings 要核准（/guards）。
5. **合併後重驗**：dev 前進過 → 在主 checkout 重跑本需求改動面的整套驗收（/work「驗收」；`verify-run --check-record --repo <主checkout> --ref HEAD` exit 0 時 verify-run 部分已驗、不重跑），主 checkout 有 `graft/` 先 `graft build --lsp --no-gitignore --no-ignore .`。失敗 → 不刪 feature 分支，`git revert <該顆>` 或掛待修回報。`~/.claude` 改到守衛檔 → 照 /guards「部署」重裝並探針，不通過不進第 6 步；`~/.claude` 每次合併後跑 `~/.claude/bin/codex-sync check`，有 DRIFT 就 `apply`（驗收紀錄沿用時不會重跑這項）。
6. 通過 → `git branch -d feature/<需求slug>` ＋ 清 feature worktree（三步同階段三第 3 步）。
7. **map delta**（`~/.claude/maps/` 有該 repo map 才做）：本需求觸及的條目逐條校正，「最後核對」戳更新為今日＋dev 新 hash。
8. **三清**：刪本工程 `wip.md`（需求檔移到 `~/.claude/needs/done/`；未結裁示先搬進 ADR 或 repo CLAUDE.md）、本案 memory 檔移至 `memory/archive/` 並刪索引行、刪 `~/.claude/e2e/specs/<repo>-<需求slug>/`（若有）。
9. 停下。push 走 /push。

**Commit 訊息**：標題一行 `<type>: <一句話>`；body 至多三行，只寫 diff 看不出的 why、風險、Mike 的裁示；不帶尾綴。

## 公司 repo（雙站）與公司 repo（單站）

全文在 `~/.claude/skills/feature-flow/company.md`。repo 判定為這兩類 → 先讀完它再做任何步驟，續作、commit 前驗收、每週合 P、標 ready／draft、上線後收尾也一樣；其他文件引用的「公司 repo（雙站）」「公司 repo（單站）」「上測試站」「盯 CI」「上正式站」都在那份。

## 共處與異常

- 大腦要動工人 in-flight worktree 的檔案 → 先 SendMessage 宣告或等工人 idle；大腦在工人 worktree staged 過東西後，工人改用 `git commit -- <pathspec>`。
- 繼承來的未完成工作，第一次驗收通過就先 commit 當基準點。
- 暫停／交接 → /wip，不做清理。工人被退件 → 沿用同一 worktree 重派；任務作廢才清（先確認內容不要）。
- git 一律 `git -C <絕對路徑>`；reset／merge／branch 前先 `git branch --show-current`。清 worktree 前先 `git status`（工人說乾淨不一定準）；清理只用 `-d`／`remove`。
- 改 `~/.claude/settings.json`：先貼 diff，大腦以 Edit／Write 寫入，被 deny 後走問卷核准（/guards）。
