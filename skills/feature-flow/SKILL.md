---
name: feature-flow
description: 工程的分支與 worktree 生命週期：主 checkout 恆站整合分支（公司 repo 為測試站分支，其餘為 dev），每個需求一個 feature worktree、每個工人一個 wt/ worktree；合併回 feature 即清工人 worktree，合併回整合分支（含重驗＋三清）即清 feature worktree；公司 repo 的上測試站／上正式站也在此。所有 lane（含 /direct 直改）與同 repo 多需求並行都走這個拓撲。
---

# /feature-flow — 分支 / worktree 生命週期

## 拓撲不變式

- **主 checkout 永遠站整合分支**（依下方「分支政策」：雙站公司 repo 為 T，其餘為 dev；`~/.claude` 為 main）：只做 /sync-dev 與合併，HEAD 不切換、不直接改 code。主 checkout 為 `~/.claude` 時同樣由大腦執行，但守衛只允許白名單（status／log／diff 等唯讀類加 commit／add／branch -d／worktree／fetch）、`merge --ff-only <分支>`（改到受保護檔需核准）與 push，其他由 Mike `!`（細節見 /guards），sync 與合併的寫法見 /sync-dev 與本檔階段四第 4 步。
- **每個需求一個 feature worktree**（/direct 直改也在裡面做）；**同一波有 ≥2 個 implementer 時，每個工人一個 wt/ worktree** 從 feature 掛出；**一波只有一個 implementer → 直接在 feature worktree 工作，不開 wt/**（與 dev 的隔離不變）。任何 checkout 的 HEAD 從開到收都不變——`git -C` 打錯路徑時，HEAD 也不會是意料外的分支。
- 同 repo 多需求並行＝多個 feature worktree 並存；**合併回整合分支（含 T）一律由大腦串行執行**；每 repo 同時至多一個大腦 session（全域不變式）。
- 派 Agent 不帶 `isolation: "worktree"`——worktree 由本 skill 手動開、手動收，生命週期才可控。

## 分支政策（開需求前先判 repo 類型）

| 類型 | 判定 | 走法 |
| --- | --- | --- |
| 雙站公司 repo | origin URL 正規化 path 在 `~/.claude/hooks/branch_policy.json` 的 `repos` 內；T＝`test`（測試站）、P＝`prod`（正式站）、`forbidden_bases`＝禁用分支（含 T） | 下方「公司 repo（雙站）」取代階段一第 1～3 步與階段四；階段二、三照舊 |
| 單站公司 repo | 不在上表、但 `hooks/prod_targets.json` 的 `remotes` 把主線列為正式（例：RushPay、tgbot_admin、tgbot_front） | 下方「公司 repo（單站）」 |
| 其他（個人 repo、`~/.claude`） | 以上皆非 | 階段一～四原文 |

## 階段一：開需求

1. 先跑 /sync-dev 把 dev 拉到最新。
2. `git worktree add ../<repo名>-feature-<需求slug> -b feature/<需求slug> dev`
   - 接著 `~/.claude/bin/trust-dir ../<repo名>-feature-<需求slug>`（claude 2.1.258 起 trust 走訪到 git root 即停，每個 worktree 都要各自信任，否則在裡面開的 claude／teammate 會卡在 trust dialog）。
   - **未追蹤檔補齊**（worktree 不繼承未追蹤的檔；階段二的 wt/ worktree 同樣各做一次）：主 checkout 有 `graft/.graph/wiring.json` → 在新 worktree 內 `graft build --lsp --no-gitignore --no-ignore .`（cache 共用、秒級）；主 checkout 有 `docs/domain.md`（領域口徑）且 `git -C <主checkout> check-ignore -q docs/domain.md` 成立 → `mkdir -p <worktree>/docs && ln -s <主checkout 絕對路徑>/docs/domain.md <worktree>/docs/domain.md`；檔在但未被 ignore → 停下先在 `.git/info/exclude` 補 `/docs/domain.md`（已 tracked 則跳過不 link）。
3. 在 /wip 看板記一行（多需求並行時必開）：需求、feature 分支、**切自 hash**（起點 commit：`git -C <主checkout> rev-parse dev`；公司 repo 為起點 ref）。
4. 個人 repo 的 feature 分支不推 remote（公司 repo 見下）。前端專案順手依 lock 檔裝依賴（如 `pnpm install --frozen-lockfile`）並確認 `node_modules/.bin/` 有驗證工具（/brief 的 VERIFICATION-TRAPS #6）。

## 階段二：每個工人開一個 worktree（派工前；**單工人波次整段跳過**）

**單工人**：不開 wt/，brief「工作環境」欄直接寫 feature worktree 絕對路徑與 `feature/<需求slug>` 分支（其餘限制同下：不 merge／不 push／不切分支／不動 worktree 外目錄）；階段一已跑過 trust-dir 與裝依賴。**後來又要加派第二個工人** → 第二個起才開 wt/，第一個留在 feature worktree 不搬。

**多工人**：

```
git worktree add ../<repo名>-wt-<task-slug> -b wt/<需求slug>/<task-slug> feature/<需求slug>
```

- 開完立刻 `~/.claude/bin/trust-dir ../<repo名>-wt-<task-slug>` 並做階段一第 2 步「未追蹤檔補齊」，再派工。
- worktree 放 repo 外側 sibling 目錄，不污染 repo；前端專案同樣先裝依賴再派工。
- brief 的「工作環境」欄必寫：worktree 絕對路徑、`wt/<需求slug>/<task-slug>` 分支、commit 全留在此分支、不 merge / 不 push / 不切分支 / 不動 worktree 之外的目錄。

## 階段三：整併 commit ＋ 合併回 feature ＋ 清工人 worktree（單一工人驗收＋review 通過即做，不等整波；**單工人波次跳過，commit 整併留到階段四第 1 步**）

1. **整併 commit——一任務一顆**。在工人 worktree：
   ```
   git -C <工人worktree> reset --soft $(git -C <工人worktree> merge-base HEAD feature/<需求slug>)
   git -C <工人worktree> commit -m "<type>: <任務描述>"
   ```
   - 過程 commit 全部壓成一顆，message 一行從簡即可（階段四整需求壓縮時會重寫）；本來就一顆則跳過。
   - reset --soft 前先 `git -C <工人worktree> status` 確認沒有未 commit 改動混入。
2. **在 feature worktree（不是主 checkout）合併**：先 `git -C <feature worktree> branch --show-current` 確認站在 feature 分支 → `git -C <feature worktree> merge wt/<需求slug>/<task-slug>`。
   - 衝突依 /resolving-merge-conflicts 逐塊解；解不掉回報 Mike。
3. 合併成功後**立即清工人 worktree**，三步一組：`worktree remove` → `branch -d`（**在 feature worktree 執行** `git -C <feature worktree> branch -d wt/...`；主 checkout 的 HEAD 是整合分支，會判「未合併」而拒刪）→ `worktree prune`。被擋不 force——先查明未 commit 改動或未合併 commit 是什麼再處置。

## 階段四：壓成一顆 ＋ 合併回 dev ＋ 重驗 ＋ 三清（需求全部驗收＋review 通過後；個人 repo 與 `~/.claude`）

1. **需求壓成一顆**（**一個 /dispatch 落 dev 恆一顆 commit**）：先 `git -C <feature worktree> status` 確認無未 commit 改動 → `git -C <feature worktree> reset --soft $(git -C <feature worktree> merge-base HEAD dev)` → `git commit`，訊息依下方精簡規則。
2. dev 自本需求切出以來**前進過**（比對看板「切自 dev hash」）→ `git -C <feature worktree> rebase dev`（衝突依 /resolving-merge-conflicts；feature 未推 remote，rebase 安全）；沒前進 → 跳過。
3. **合併閘門證據**（repo 有 `~/.claude/checks/<key>/verify.json` 時）：在 feature worktree（已壓成一顆、rebase 完、工作區乾淨）跑 `~/.claude/bin/verify-run --repo <feature worktree> --record`，要 `RESULT PASS` 且印 `RECORDED`。
4. 在主 checkout：`git -C <主checkout> branch --show-current` 確認是 dev → `git merge --ff-only feature/<需求slug>`（必為 fast-forward；不能 ff 代表前兩步沒做對，停下查）。
   - 主 checkout 為 `~/.claude` 時大腦直接跑 `git -C /Users/mike/.claude merge --ff-only feature/<需求slug>`（必須是這個單段形狀，`cd` 後不帶 `-C` 或其他 merge 形狀都被擋）：第 3 步的 verify-run 紀錄在就放行，缺紀錄被 deny（不可核准）→ 先補第 3 步；會改到 `state/`、`bin/install-guards`、`settings.json`、`settings.local.json` 時被 deny 並附核准題目 → 問卷核准或 Mike `!`。合併後大腦照常做第 5 步，push 另走 /push。其他 repo 不變。
5. **合併後重驗**（merge queue 的後半）：dev 前進過的需求 → 在主 checkout 就地重跑本需求改動面的**整套**驗收證據（指令形式同 /verify 第 4 步「合併後重驗」）。
   - 失敗 → **不刪 feature 分支**，`git revert <該顆 commit>` 或掛待修回報；dev 未 push，可安全回退。主 checkout 為 `~/.claude` 時 revert 交 Mike `!`。
   - dev 沒前進過（單需求串行）→ 本步零成本跳過。
   - **守衛重新安裝**（主 checkout 為 `~/.claude`、重驗通過）：本需求改到 /guards 列的守衛清單檔案 → 照 /guards「部署」步驟重裝並探針；不通過不進第 6 步。
   - **graft 圖重建**（主 checkout 有 `graft/` 才做）：合併後主 checkout 的圖已過期，重驗前先 `graft build --lsp --no-gitignore --no-ignore .`；大腦 session 的 hook 不會碰主 checkout，這裡是唯一更新點。
6. 通過 → `git branch -d feature/<需求slug>` ＋ 清 feature worktree（三步同上）。
7. **map delta 更新**（該 repo 在 `~/.claude/maps/` 有 map 才做）：本需求觸及的 map 條目逐條校正（function 改名/搬家/消費者增減），該區塊「最後核對」戳更新為今日＋dev 新 hash；沒觸及任何 map 條目則跳過。
8. **三清**（工程死亡點）：刪本工程 wip.md（未結裁示與已接受風險先搬 ADR 或 repo CLAUDE.md，否則隨檔死亡）、本案 memory 檔移至 `memory/archive/`（更新其 INDEX）並刪 MEMORY.md 索引行（若有）、刪本需求 e2e spec 目錄（`~/.claude/e2e/specs/<repo>-<需求slug>/`，若有）。
9. 停下。push 走 **/push**。

### Commit 訊息精簡規則（壓成的那顆）

- 標題一行 `<type>: <一句話>`，講清楚做了什麼就停——不寫條列清單，改了哪些檔 diff 自己會說。
- body 至多三行，只寫 diff 看不出來的事（why、風險、Mike 的裁示）；沒有就不寫 body。
- **不帶任何尾綴**。

## 公司 repo（雙站）

公司分支鐵則（12-09 起）：P 是基準，正式站只收從 P 開、經 MR 合入的功能分支，T 只拿來合併測試、內容永不回流。功能分支一推就開 MR 到 P，開著的 MR 就是待上線清單；上線時把選中的功能合進一條 release 分支、開一張總發版 MR，Mike 只按一次 Merge。T／P／`forbidden_bases` 一律從 `~/.claude/hooks/branch_policy.json` 取，不憑記憶。鐵則沒寫清楚的照主管 Ray 的實際做法（本節訊息格式即是），與鐵則衝突時照鐵則。違規指令會被 branch_policy_guard 擋下，reason 第二行是改法。

**首次套用**：主 checkout 不在 T（例：彩票原站 dev）→ 跑 /sync-dev，由它確認乾淨並切到 T；這是主 checkout 唯一一次切換。

**重開 feature worktree**（測試中續改、每週合 P）：`git -C <主checkout> worktree add ../<repo名>-feature-<slug> feature/<slug>`（不帶 `-b`），再照階段一第 2 步全部子項（trust-dir、未追蹤檔補齊）與第 4 步裝依賴。

### 開需求

1. /sync-dev（同步 T、順帶 fetch P）。
2. `git -C <主checkout> worktree add ../<repo名>-feature-<slug> -b feature/<slug> origin/<P>`；正式站緊急修改用 `hotfix/<slug>`，流程同 feature。照階段一第 2 步全部子項與第 4 步。
   - 跨 repo 同一功能：各 repo 分支同名，上正式站同批。
   - 依賴未上線的功能 A：起點改 `origin/feature/<A>`；上正式站時 A 先上或同批。
3. 看板記一行，「切自」記起點 ref 與 hash（`origin/<P>` 或 `origin/feature/<A>`）。

### 上測試站（可批次；每個功能都已驗收＋review 通過）

1. **壓成一顆**（每個功能分支各自）：`git -C <feature worktree> status` 乾淨 → `reset --soft $(git -C <feature worktree> merge-base HEAD <起點ref>)` → commit（標題就是 MR 預設標題，寫清楚改了什麼）。只在第一次推之前壓；推過之後只追加、不 rebase、不改寫。
2. **合併閘門證據**：每個功能分支各跑一次，同階段四第 3 步。
3. **推功能分支並開 MR**：/push「上測試站」，每個功能分支自動開一張到 P 的 MR（不合併）。
4. **逐一合進 T**：`git -C <主checkout> branch --show-current` 確認是 T → /sync-dev → 本批每個功能 `git -C <主checkout> merge --no-ff -m "Merge branch 'feature/<slug>' into <T>：<摘要>" -m "<逐條 - <commit 標題>>" feature/<slug>`（條目取 `git log --no-merges --reverse --format='- %s' <T>..feature/<slug>`）。衝突就在這裡依 /resolving-merge-conflicts 解。
5. **合併結果核對**（本批全部合完後整批比一次）：`migrations.go` 沒有重複的註冊行（兩邊註冊位置不同時，合併會留下兩行）；`git -C <主checkout> diff --diff-filter=D --name-only origin/<T> HEAD` 列出的刪除逐一對本批功能自己的改動，T 專屬的設定檔被刪（P 已刪而 T 仍要用的，如 `config/config-prod.yml`）→ `git -C <主checkout> checkout origin/<T> -- <檔>` 還原後另開一顆 commit，不 amend；`.gitlab-ci.yml` 衝突取 T 版。release 套用本步時改在 release worktree、基準用 P0（`git -C <release worktree> diff --diff-filter=D --name-only P0 HEAD`、`checkout P0 -- <檔>`），P 合回 T 同 T。
6. **重驗一次**：全部合完後在主 checkout 重跑整套驗收，graft 圖重建同階段四第 5 步。失敗 → 確認 `git -C <主checkout> log origin/<T>..<T>` 只有本批的 merge → 單獨一次呼叫 `git -C <主checkout> reset --hard origin/<T>` 丟掉未推的 merge → 本批某功能造成的：該功能回分支修（新增一顆 commit）、從第 2 步重走，其餘功能照常重合；T 上別人的 commit 造成的：停下回報 Mike。
7. **推 T 一次**：/push「上測試站」。
8. 清本批 feature worktree（`worktree remove` → `worktree prune`），**功能分支與 MR 留到上線後收尾**；map delta 照階段四第 7 步。

**測試中要改**：重開 feature worktree → 照 lane 改、驗收、review → 在功能分支新增一顆 commit → 從上測試站第 2 步再走一次（推送會更新同一張 MR）。

**超過一週未上線**：每週在重開的 feature worktree `git merge origin/<P>`、驗收、推功能分支（只合 P）。

### 上正式站（release 總發版；只在 Mike 說要上線時）

1. **Mike 指定本批功能**（例：A＋C）；沒點到的 MR 留著等下次。選了依賴別人的功能，被依賴的功能要同批或已上線。
2. **開 release**：`git -C <主checkout> fetch origin` → `git -C <主checkout> worktree add ../<repo名>-release-prod-YYYY-MM-DD.N -b release/prod-YYYY-MM-DD.N origin/<P>`，照階段一第 2 步全部子項與第 4 步；N 取當日 `prod-YYYY-MM-DD.*` tag 與 `release/prod-YYYY-MM-DD.*` 分支（本地＋遠端）兩者的最大號＋1（`git -C <主checkout> for-each-ref --format='%(refname)' 'refs/tags/prod-YYYY-MM-DD.*' 'refs/heads/release/prod-YYYY-MM-DD.*' 'refs/remotes/origin/release/prod-YYYY-MM-DD.*'`，沒有就是 1），同日再發版不撞名；本次要打的 tag 用同一個 N；記下起點 hash（下稱 P0）。
3. **逐一合進 release**：每個選中的功能 `git -C <release worktree> merge --no-ff -m "Merge branch 'feature/<slug>' into release/prod-YYYY-MM-DD.N（YYYY-MM-DD 上線批次）：<首條 commit 標題> 等 N 項" -m "<逐條 - <commit 標題>>" feature/<slug>`（條目取 `git log --no-merges --reverse --format='- %s' P0..feature/<slug>`）。衝突在 release worktree 解；合完照上測試站第 5 步查重。
4. **驗收**：release worktree 跑整套驗收，通過後 `~/.claude/bin/verify-run --repo <release worktree> --record`。
5. **推 release 開總發版 MR**：/push「上正式站」。CI 綠後 Mike 在 GitLab 按 Merge。**glab 只用唯讀指令（如 `glab mr view`、`glab ci status`）；合 MR、觸發部署都由 Mike 在 GitLab 操作，大腦不跑 `glab mr merge`／`glab api` 寫入。**
6. 選中功能各自的 MR 會被 GitLab 自動標成已合併；沒標到的先 `git -C <主checkout> fetch origin` → `git -C <主checkout> log origin/<P>..origin/feature/<slug>`：有輸出＝還有沒上線的 commit，MR 保留、列進待上線清單；沒輸出才回報 Mike 手動關。

### 上線後收尾（Mike 通知已按 Merge 後）

1. **確認落地**：`git -C <主checkout> fetch origin --tags` → `git -C <主checkout> merge-base --is-ancestor release/prod-YYYY-MM-DD.N origin/<P>`（exit 0 才往下）。
2. **打 tag**：N 同 release 分支名 → `git -C <主checkout> tag -a prod-YYYY-MM-DD.N origin/<P> -m "prod 上線 YYYY-MM-DD.N" -m "<逐條 - <commit 標題>>"`（條目取 `git log --no-merges --reverse --format='- %s' P0..origin/<P>`；不論 P 叫什麼，tag 一律 `prod-` 開頭）→ /push「上線後收尾」推 tag。
3. **P 合回 T 前核對**：`git -C <主checkout> log --no-merges --oneline <T>..origin/<P>` 逐條對本批功能自己的 commit（`git log --no-merges --oneline P0..feature/<slug>`）；有對不上的（例：正式站 CD 腳本、刪 `config-prod.yml`）→ 停下回報 Mike，不合，第 5 步的本地刪除也延後（分支留著，不用 `-D`）。
4. **P 合回 T**：主 checkout 確認站 T → /sync-dev → `git -C <主checkout> merge -m "Merge branch '<P>' into <T>（YYYY-MM-DD 上線後合回 prod-YYYY-MM-DD.N）：已上線 feature/<a>、feature/<b>" -m "<按功能分組：feature/<a>：換行逐條 - <commit 標題>>" origin/<P>` → 照上測試站第 5 步查重 → /push「上測試站」推 T。
5. **刪分支**：遠端的本批功能分支與 release 分支走 /push「上線後收尾」；本地先清 release worktree（`worktree remove` → `worktree prune`），再 `git -C <主checkout> branch -d` 逐一刪（第 4 步合回 T 之後才刪得掉）。
6. 三清照階段四第 8 步。

### 禁止（公司 repo）

- 不從 `forbidden_bases`（含 T）任一分支開分支；起點只有 `origin/<P>` 或依賴的功能分支。
- 不把 `forbidden_bases` 任一分支合進別的分支（merge／pull／rebase 都算）；GitLab MR 頁的「Resolve conflicts」一律不按（等於把目標分支合進功能分支）。
- 合進 T 一律在主 checkout、站在具名分支 T 上 `--no-ff`；detached 的 T worktree 合併（彩票舊做法 `*-odds-online`）廢止。
- 正式分支一律走 MR、不直推——工具類、CI 類分支也一樣。
- 上線後收尾前不刪功能分支，不用 `merge_request.remove_source_branch`；每次上正式站都打 tag。
- 誤從 `forbidden_bases` 開或合了其中分支 → 從 `origin/<P>` 開 `feature/<slug>-v2`，cherry-pick 自己的 commit。
- DB migration 命名與註冊規則見 db-reviewer 第 7 點，建立時就照做。

## 公司 repo（單站）

以主線代入上節的 P，沒有 T：開需求照做；上測試站只做第 1～3 步（壓一顆、閘門證據、推功能分支開 MR 到主線）；上正式站照做，總發版 MR 要 CI 綠＋另一人看過才合，未完成不合；上線後收尾跳過 P 合回 T 與其核對，其餘照做；超過一週未上線同樣每週 `git merge origin/<主線>`。

## 與工人共處（多方同 repo 紀律）

- **派工前先看該 repo 有沒有未收工的工人**，不是數「這一波派幾個」——前一個沒收工就派下一個同樣是並行，同檔改動會互踩。
- **大腦要動工人 in-flight worktree 的檔案**：先 SendMessage 宣告「我將動 X」再動手，或等工人 idle——工人視角「檔案憑空消失」會弄壞 build 並動搖它對工作區狀態的信任前提。
- **多方共用 index 時，裸 `git commit` 是夾帶機**：大腦在工人 worktree staged 過東西後，工人一律 `git commit -- <pathspec>` 部分提交；大腦驗收用 `git show --name-status` 對 commit 訊息聲稱的範圍勾稽。
- **SendMessage 只進 inbox，長回合工人整場讀不到**（實測：工人自開工到 TaskStop 全程未讀任何一則，同時還在主動發訊息——送與收是兩條路）：中途裁示後工人行為不符，第一假設是沒收到不是抗命；急停不等回應，直接 TaskStop＋大腦親自收斂。契約類內容一律派工當下寫進 brief。
- **繼承來的未完成工作，第一次驗收通過就先 commit 當基準點**，不等整批做完——否則跨輪複審隔離不出當輪改動，工人只能自報 Edit 內容當證據。

## 異常路徑

- 暫停／交接 → /wip 收斂：**不做任何清理**，worktree 與分支原樣保留給續作。
- 工人被退件 → 重派沿用同一 worktree；任務作廢才走階段三清理（先確認分支內容確定不要）。

## 禁止事項

- 大腦所有 git 操作一律 `git -C <絕對路徑>` 顯式指路徑；破壞性指令（reset/merge/branch）前先 `git branch --show-current` 確認該 checkout 的 HEAD 是預期分支。
- 主 checkout 不切分支、不直接改 code；一切改動發生在 worktree。
- 改 `~/.claude/settings.json`：大腦把新版寫到 scratchpad、貼 diff，由 Mike `! cp <scratchpad 檔> ~/.claude/settings.json`（hook 對 `~/.claude` 的 `state/`、`bin/install-guards`、`settings.json`、`settings.local.json` 寫入一律 deny，Edit／Write 可問卷核准）。
- **清 worktree 前先 `git status`**：工人回報「乾淨」不一定準（實測遇過工人改完更好的版本沒 commit 就回報）。
- 不 push 任何分支（push 只發生在 /push）。清理只用 `-d` / `remove`，絕不 `-D` / `--force`（hook 硬擋）。
