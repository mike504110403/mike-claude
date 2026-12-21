---
name: feature-flow
description: 分支與 worktree 生命週期：主 checkout 恆站整合分支（公司 repo 為測試站分支，其餘為 dev），每個需求一個 feature worktree、多工人各一個 wt/ worktree，合併、重驗與清理；公司 repo 的上測試站／上正式站也在此。所有工程任務都走這個拓撲。
---

# /feature-flow — 分支 / worktree 生命週期

## 拓撲不變式

- **主 checkout 永遠站整合分支**（雙站公司 repo 為 T，其餘為 dev；`~/.claude` 為 main）：只做 /sync-dev 與合併，不切換、不改 code（`~/.claude` 的 git 白名單見 /guards）。
- **每個需求一個 feature worktree**（小改也在裡面做）；同一波 ≥2 個 implementer 才各開 wt/ worktree。任何 checkout 的 HEAD 從開到收都不變。
- 多需求並行＝多個 feature worktree 並存；**合併回整合分支（含 T）由大腦串行執行**。
- 派 Agent 不帶 `isolation: "worktree"`，worktree 由本 skill 開收。

## 分支政策（開需求前先判 repo 類型）

| 類型 | 判定 | 走法 |
| --- | --- | --- |
| 雙站公司 repo | origin URL 正規化 path 在 `~/.claude/hooks/branch_policy.json` 的 `repos` 內；T＝`test`（測試站）、P＝`prod`（正式站）、`forbidden_bases`＝禁用分支（含 T） | 下方「公司 repo（雙站）」取代階段一第 1～3 步與階段四；階段二、三照舊 |
| 單站公司 repo | 不在上表、但 `hooks/prod_targets.json` 的 `remotes` 把主線列為正式（例：RushPay、tgbot_admin、tgbot_front） | 下方「公司 repo（單站）」 |
| 其他（個人 repo、`~/.claude`） | 以上皆非 | 階段一～四原文 |

## 階段一：開需求

1. /sync-dev 把 dev 拉到最新。
2. `git worktree add ../<repo名>-feature-<需求slug> -b feature/<需求slug> dev`，接著：
   - `~/.claude/bin/trust-dir <worktree>`（否則裡面的 claude 卡在 trust dialog）。
   - **未追蹤檔補齊**（wt/ worktree 同樣各做一次）：主 checkout 有 `graft/.graph/wiring.json` → 新 worktree 內 `graft build --lsp --no-gitignore --no-ignore .`；主 checkout 有未 tracked 的 `docs/domain.md` → 確認被 ignore（沒有就在 `.git/info/exclude` 補 `/docs/domain.md`）後 `mkdir -p <worktree>/docs && ln -s <主checkout 絕對路徑>/docs/domain.md <worktree>/docs/domain.md`。
3. 在 `wip.md`「進行中」記一行（多需求並行時必記）：需求、feature 分支、**切自 hash**（`git -C <主checkout> rev-parse dev`；公司 repo 為起點 ref）。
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
3. **合併閘門證據**（repo 有 `~/.claude/checks/<key>/verify.json`）：在 feature worktree 跑 `~/.claude/bin/verify-run --repo <feature worktree> --record`，要 `RESULT PASS` 且印 `RECORDED` 或 `REUSED`（壓顆後 tree 沒變即沿用 /work 驗收的紀錄，不重跑）。
4. 主 checkout 確認在 dev → `git -C <主checkout> merge --ff-only feature/<需求slug>`（不能 ff 就停下查）。`~/.claude` 必須是 `git -C /Users/mike/.claude merge --ff-only feature/<需求slug>` 單段形狀；缺第 3 步紀錄被 deny → 先補；改到守衛或 settings 要核准（/guards）。
5. **合併後重驗**：dev 前進過 → 在主 checkout 重跑本需求改動面的整套驗收（/work「驗收」；`verify-run --check-record --repo <主checkout> --ref HEAD` exit 0 時 verify-run 部分已驗、不重跑），主 checkout 有 `graft/` 先 `graft build --lsp --no-gitignore --no-ignore .`。失敗 → 不刪 feature 分支，`git revert <該顆>` 或掛待修回報。`~/.claude` 改到守衛檔 → 照 /guards「部署」重裝並探針，不通過不進第 6 步。
6. 通過 → `git branch -d feature/<需求slug>` ＋ 清 feature worktree（三步同階段三第 3 步）。
7. **map delta**（`~/.claude/maps/` 有該 repo map 才做）：本需求觸及的條目逐條校正，「最後核對」戳更新為今日＋dev 新 hash。
8. **三清**：刪本工程 `wip.md`（未結裁示先搬進 ADR 或 repo CLAUDE.md）、本案 memory 檔移至 `memory/archive/` 並刪索引行、刪 `~/.claude/e2e/specs/<repo>-<需求slug>/`（若有）。
9. 停下。push 走 /push。

**Commit 訊息**：標題一行 `<type>: <一句話>`；body 至多三行，只寫 diff 看不出的 why、風險、Mike 的裁示；不帶尾綴。

## 公司 repo（雙站）

本節即現行公司開發流程（Mike 12-10 公告版；下文 `<功能分支>` 為 `feature/<slug>` 或 `hotfix/<slug>`）：P 是基準，功能分支從 P 開、MR 開進 P、測試時另外 `--no-ff` 合進 T；**發版由負責人統一做**——大腦不按 Merge、不開 release 分支、不打 tag、不把 P 合回 T、不刪功能分支（彩票：開 release 分支、總發版 MR、打 tag 並推送由大腦代做，見「上正式站」）。T／P／`forbidden_bases` 一律從 `~/.claude/hooks/branch_policy.json` 取，不憑記憶；repo 裡找不到 T 或 P → 先問 Mike，不猜。訊息格式照主管 Ray 的實際做法。違規指令會被 branch_policy_guard 擋下，reason 第二行是改法。

**首次套用**：主 checkout 不在 T（例：彩票原站 dev）→ 跑 /sync-dev，由它確認乾淨並切到 T；這是主 checkout 唯一一次切換。

**重開 feature worktree**（測試中續改、每週合 P）：`git -C <主checkout> worktree add ../<repo名>-feature-<slug> <功能分支>`（不帶 `-b`），再照階段一第 2 步全部子項（trust-dir、未追蹤檔補齊）與第 4 步裝依賴。

### 開需求

1. /sync-dev（同步 T、順帶 fetch P）。
2. `git -C <主checkout> worktree add ../<repo名>-feature-<slug> -b feature/<slug> origin/<P>`；正式站緊急修改用 `hotfix/<slug>`，流程同 feature。一個功能或修正一條；照階段一第 2 步全部子項與第 4 步。
   - 跨 repo 同一功能：各 repo 分支同名。
   - 依賴未上線的功能 A：起點改 `origin/feature/<A>`，回報時註明 A 要先上或同批。
3. 看板記一行，「切自」記起點 ref 與 hash（`origin/<P>` 或 `origin/feature/<A>`）。

### 上測試站（可批次；每個功能都已驗收，彩票後端為基本驗收；大改另需 review 通過）

**彩票後端先推再等**（大改小改都一樣；Mike 12-21 裁示）：推之前只要**基本驗收**——`checks/lottery-platform/quick.json` 綠（受影響的測試、`go build ./...`、`go vet ./...`）；大改另需 review 通過與 /local-stack（照 /push；修正輪只有動到 migration 或彩排測過的行為才重跑），兩者都不等完整驗收。壓成一顆後立刻 `verify-queue submit` 把完整驗收放背景（/work「定點與背景」），不等它就回報、等「推上」。
- 推之前完整驗收就紅 → 修、重跑基本驗收、壓回一顆、重送，大改先複審，再更新回報；已說「推上」的修好直接推，不重等；停下條件同「盯 CI」第 5 點。
- 推之後 CI 與本機完整驗收同時跑，紅了照「盯 CI」修，兩邊都綠才合進 T，第 7 步照樣對合併版跑一次完整驗收。

**小改只驗合併版**（只適用沒有 verify.json 的雙站 repo，其餘 repo 合進 T 要有功能分支的驗收紀錄、守衛會擋；批內有大改或彩票後端就整批照下列步驟）：功能分支改到的 package 測試綠、`go build ./...`（前端為 typecheck＋build）過就 commit、回報、等「推上」，不單獨跑整套驗收。「推上」後順序改為：第 5、6 步合進本機 T → 第 7 步對 T 跑一次整套驗收 → 通過才做第 4 步（推功能分支、開 MR）與第 8 步。第 7 步失敗照原規則退掉未推的 merge，修完重走。

1. **壓成一顆**（每個功能分支各自）：`git -C <feature worktree> status` 乾淨 → `reset --soft $(git -C <feature worktree> merge-base HEAD <起點ref>)` → commit（標題就是 MR 標題，寫清楚改了什麼）。只在第一次推之前壓；推過之後只追加、不 rebase、不改寫。
2. **檢查**（彩票後端的測試、lint、build 以基本驗收代替，不等合併閘門；commit 核對照做）：每個功能分支的測試、lint、build 三項各要有證據——有 verify.json 先跑合併閘門（同階段四第 3 步），缺哪項就親跑補上（Go：`go build ./...`、`go test -v ./...`（回報附 SKIP 數，非 0 先查缺的環境變數）、`go vet ./...`，repo 有 `.golangci.*` 再加 `golangci-lint run`；前端照 /vue-dev 的 typecheck、lint、build），回報逐項列；並確認分支只有本次的 commit：`git -C <主checkout> fetch origin` → `git -C <主checkout> log --oneline <起點ref>..<功能分支>` 只列本功能的 commit（起點 ref 取看板）。
3. **回報、等 Mike 說「推上」**：附檢查結果（彩票後端註明完整驗收跑到哪）與各分支 commit 清單（這份回報即 /push 盤點）；沒說「推上」不推任何東西。「推上」涵蓋本批功能分支與第 8 步推 T；彩票後端另含「盯 CI」的回修重推；第 7 步重驗失敗回頭重走，要重新等「推上」。
4. **推功能分支並開 MR**：/push「上測試站」推功能分支 → `cd <主checkout> && glab mr create --push=false --draft --reviewer Ray --source-branch <功能分支> --target-branch <P> --title="<commit 標題>" --yes`（`--push=false` 必帶、不可加 `-R`；帶值旗標一律寫 `--旗標=值`，值以 `-` 開頭的空格寫法守衛擋）→ `cd <主checkout> && glab mr view <功能分支>` 確認 `reviewers:` 有 Ray、`cd <主checkout> && glab mr view <功能分支> -F json --jq .draft` 為 `true`，才算開完；跨 repo 每張都要。MR 已存在（再推）不重開，推送會自動更新。本批含彩票後端 → 走「盯 CI」，本批全部彩票後端 MR 的 CI 與同內容（git tree）的本機完整驗收都通過，整批（含跨 repo 同名分支）才一起做第 5 步。
5. **逐一合進 T**：`git -C <主checkout> branch --show-current` 確認是 T → /sync-dev → 本批每個功能 `git -C <主checkout> merge --no-ff -m "Merge branch '<功能分支>' into <T>：<摘要>" -m "<逐條 - <commit 標題>>" <功能分支>`（條目取 `git log --no-merges --reverse --format='- %s' <T>..<功能分支>`）。衝突就在這裡逐塊解，保留兩邊意圖，解不掉回報 Mike；從 P tip 切的分支在 main.go／`bruno/MANIFEST.md` 衝突（兩邊 release 解法不同）以 T 側為底，再補回本功能自己新增的行（migration 註冊照 T 上的相對順序），commit 前 `git diff --cached --stat origin/<T>` 確認只多本功能的檔。
6. **合併結果核對**（本批全部合完後整批比一次）：`migrations.go` 沒有重複的註冊行（兩邊註冊位置不同時，合併會留下兩行）；`git -C <主checkout> diff --diff-filter=D --name-only origin/<T> HEAD` 列出的刪除逐一對本批功能自己的改動，T 專屬的設定檔被刪（P 已刪而 T 仍要用的，如 `config/config-prod.yml`）→ `git -C <主checkout> checkout origin/<T> -- <檔>` 還原後另開一顆 commit，不 amend；`.gitlab-ci.yml` 衝突取 T 版。
7. **重驗一次**：全部合完後在主 checkout 重跑整套驗收，graft 圖重建同階段四第 5 步。失敗 → 確認 `git -C <主checkout> log origin/<T>..<T>` 只有本批的 merge → 單獨一次呼叫 `git -C <主checkout> reset --hard origin/<T>` 丟掉未推的 merge → 本批某功能造成的：該功能回分支修（新增一顆 commit）、從第 2 步重走，其餘功能照常重合；T 上別人的 commit 造成的：停下回報 Mike。
8. **推 T 一次**：/push「上測試站」。
9. **回報**：每張 MR 連結＋測試站要驗什麼（逐功能列操作路徑與預期結果）。
10. 清本批 feature worktree（`worktree remove` → `worktree prune`），本地與遠端功能分支都保留；map delta 照階段四第 7 步。

**盯 CI**（只有彩票後端；每次推完功能分支都做，不等 Mike 開口）：
1. `watch_pull_request`（`url` 給 MR 完整網址，`until: checks`），接著立刻查一次 `cd <主checkout> && glab ci status --branch=refs/merge-requests/<MR 編號>/head`（watch 之前就跑完的結果不會叫醒）。`SHA` 是剛推的 hash 且已全部結束 → 直接照 2 判讀；查無流水線 → 該分支的 `.gitlab-ci/full-verify.yml` 不存在或沒有 MR job 就照 2 以本機為準，有就是還沒建立、續等；其餘結束回合等通知，不用 sleep 或迴圈輪詢。沒有 watch 工具就回報 Mike 沒有自動監看。
2. 每次被叫醒重查同一指令。`SHA` 不符或還有 job 沒結束（先紅一個也會叫醒）→ 結束回合續等，全部結束才一次修完。`Pipeline state: success` 且列出 `affected_verify_mr`（功能 MR 只跑受影響的測試）或 `full_verify_*_mr` 四個 job（`release/*`、`hotfix/*`、改到 go.mod／CI 設定／測試共用環境）才算綠；success 但兩種都沒有、或根本沒有流水線（分支切自接上 CI 之前）＝ CI 沒驗到，以本機完整驗收為準續走，並在回報註明。
3. CI 或本機完整驗收任一紅 → 另一邊還在跑就等它跑完，兩邊的問題一次修完；CI 用 `cd <主checkout> && glab ci trace <job> --pipeline-id=<編號>` 單獨一條讀日誌，本機讀 `verify-queue wait` 印的 log，找出根因（先重現，照 /work），重開或沿用 feature worktree 修正、補測試 → 新增一顆 commit → 重跑基本驗收、重送背景完整驗收 → 直接重推同一條功能分支，回到本節 1，不必再等「推上」。大改的修正照樣要 review。
4. runner、下載、服務起不來這類與程式無關的失敗 → 不改程式、不計入連紅，請 Mike 在 GitLab 流水線頁按 Retry（守衛不讓大腦觸發 CI）；watch 留著不 unwatch，結束回合等重跑結果。
5. 停下找 Mike：同一需求連紅 3 次（CI 與本機同一顆 commit 都紅算一次）；要改計畫外的行為或動到 migration；只能靠刪測試、放寬斷言、加 `allowed-skips.txt` 才會綠；`branch_rules_prod_mr` 紅（分支夾帶 T 的 commit，要另開分支）；MR 與 P 衝突。
6. CI 綠了（或照 2 以本機驗收為準）→ `unwatch_pull_request`。達到上測試站第 4 步的整批條件才續走第 5 步，還沒達到就結束回合等；每週合 P 的推送同樣兩邊都綠才算結束，不合 T。回報附 commit、流水線連結、修了幾輪與各輪根因。

**測試有問題**：重開 feature worktree → 照 /work 改、驗收（大改另需 review） → 在同一條功能分支新增一顆 commit → 從上測試站第 2 步再走（等「推上」後再推＋重合 T）。

**超過一週未上線**：每週在重開的 feature worktree `git merge origin/<P>`、驗收、等「推上」後推功能分支（只合 P）。

### 上正式站（負責人統一發版）

- MR 開著就好；**未完成維持 Draft**。Mike 說「標 ready」或「取消 draft」→ 大腦跑 `cd <主checkout> && glab mr update <功能分支> --ready`；說「標回 draft」→ 跑 `cd <主checkout> && glab mr update <功能分支> --draft`（Mike 也可在 GitLab 按）。跑完以 `cd <主checkout> && glab mr view <功能分支> -F json --jq .draft` 確認（`--ready` 後為 `false`、`--draft` 後為 `true`）。
- 上線後要再改：從最新 `origin/<P>` 開一條新的功能分支，不沿用已上線的分支。
- **彩票（負責人＝Mike）**：Mike 指示時大腦代做發版。`~/.claude/bin/release-flow lottery status` 盤點 → `git -C <主checkout> worktree add -b release/YYYY-MM-DD <路徑> origin/<P>`（同日第二批起 `release/YYYY-MM-DD.N`），在該 worktree 依序 `merge --no-ff` 已 ready 且已合過 T（`merge-base --is-ancestor origin/<功能分支> origin/<T>` exit 0）的功能分支（main.go 的 migration 註冊行衝突照 T 上的相對順序排）→ `git -C <主checkout> push origin <release 分支>:<release 分支>` → 開總發版 MR 進 P，等四個 `full_verify_*_mr` 全綠（功能 MR 只驗過受影響的測試，全套在這裡才跑；紅了停下回報 Mike，由該功能的分支修），Merge 由大腦 `cd <主checkout> && glab mr merge <MR 編號> --auto-merge=false --yes`（問卷核准）或 Mike 在 GitLab 按（GitLab 合併時自動刪遠端 release 分支），合完 `glab mr view <MR 編號> -F json --jq .state` 必為 `merged` 並 fetch → 打 annotated tag `prod-YYYY-MM-DD.N`（打在 origin/<P>；訊息首行 `M5 正式上線：<本批功能摘要，、分隔>`，同 `release-flow` 的 m5 格式），照 /push 推 tag（問卷核准）；本機已打 tag 就不再跑 `release-flow … tag` → `worktree remove`。P 與 release 不合回 T；發版後 `git log --no-merges origin/<T>..origin/<P>` 有輸出，只把該來源分支（已刪就用該 commit）照上測試站 `--no-ff` 補合 T。`release-flow` 執行要問卷核准；release 分支 `branch -d` 失敗交 Mike；MR 描述避開「migration」字樣（守衛會誤擋）。
- Mike 通知已上線：`git -C <主checkout> fetch origin` → `git -C <主checkout> merge-base --is-ancestor <功能分支> origin/<P>` exit 0 才算落地 → 三清照階段四第 8 步（本地分支留著，負責人處理遠端）；不是 exit 0（例：負責人用 squash 合）→ 回報 Mike 確認，不卡流程。

### 禁止（公司 repo）

- 不直接 push 到 P（工具類、CI 類分支也一樣，一律走 MR）；不 force push P 或 T。
- 不從 `forbidden_bases`（含 T）任一分支開分支；起點只有 `origin/<P>` 或依賴的功能分支。
- 不把 T 合進功能分支或 P（merge／pull／rebase 都算）；GitLab MR 頁的「Resolve conflicts」一律不按（等於把目標分支合進功能分支）。
- 合進 T 一律在主 checkout、站在具名分支 T 上 `--no-ff`；detached 的 T worktree 合併（彩票舊做法 `*-odds-online`）廢止。
- 不用 `merge_request.remove_source_branch`。
- 誤從 `forbidden_bases` 開或合了其中分支 → 從 `origin/<P>` 開 `feature/<slug>-v2`，cherry-pick 自己的 commit。
- DB migration 命名與註冊規則見 db-reviewer 第 7 點，建立時就照做。

## 公司 repo（單站）

以主線代入上節的 P，沒有 T：開需求照做；上測試站只做第 1～4 步（壓一顆、檢查、等「推上」、推功能分支開 Draft MR 指定 Ray），再回報 MR 連結＋驗收重點；上正式站照上節；超過一週未上線同樣每週 `git merge origin/<主線>`。


## 共處與異常

- 大腦要動工人 in-flight worktree 的檔案 → 先 SendMessage 宣告或等工人 idle；大腦在工人 worktree staged 過東西後，工人改用 `git commit -- <pathspec>`。
- 繼承來的未完成工作，第一次驗收通過就先 commit 當基準點。
- 暫停／交接 → /wip，不做清理。工人被退件 → 沿用同一 worktree 重派；任務作廢才清（先確認內容不要）。
- git 一律 `git -C <絕對路徑>`；reset／merge／branch 前先 `git branch --show-current`。清 worktree 前先 `git status`（工人說乾淨不一定準）；清理只用 `-d`／`remove`。
- 改 `~/.claude/settings.json`：新版寫到 scratchpad、貼 diff，由 Mike `! cp <scratchpad 檔> ~/.claude/settings.json`。
