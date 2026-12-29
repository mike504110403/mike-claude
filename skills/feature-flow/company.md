# 公司 repo 流程

/feature-flow 的附檔；「階段一～四」「共處與異常」與 Commit 訊息規則在同目錄 `SKILL.md`。

## 公司 repo（雙站）

本節即現行公司開發流程（Mike 12-10 公告版；下文 `<功能分支>` 為 `feature/<slug>` 或 `hotfix/<slug>`）：P 是基準，功能分支從 P 開、MR 開進 P、測試時另外 `--no-ff` 合進 T；**發版由負責人統一做**——大腦不按 Merge、不開 release 分支、不打 tag、不把 P 合回 T、不刪功能分支（彩票的發版由大腦代做，見「上正式站」）。T／P／`forbidden_bases` 一律從 `~/.claude/hooks/branch_policy.json` 取，不憑記憶；repo 裡找不到 T 或 P → 先問 Mike，不猜。訊息格式照主管 Ray 的實際做法。違規指令會被 branch_policy_guard 擋下，reason 第二行是改法。

**首次套用**：主 checkout 不在 T（例：彩票原站 dev）→ 跑 /sync-dev，由它確認乾淨並切到 T；這是主 checkout 唯一一次切換。

**重開 feature worktree**（測試中續改、每週合 P）：`git -C <主checkout> worktree add ../<repo名>-feature-<slug> <功能分支>`（不帶 `-b`），再照階段一第 2 步全部子項（trust-dir、未追蹤檔補齊）與第 4 步裝依賴。

### 開需求

1. `git -C <主checkout> fetch origin`。主 checkout 可能有別條線正在合併，開需求不動它。
2. `git -C <主checkout> worktree add ../<repo名>-feature-<slug> -b feature/<slug> origin/<P>`；正式站緊急修改用 `hotfix/<slug>`，流程同 feature。一個功能或修正一條；照階段一第 2 步全部子項與第 4 步。
   - 跨 repo 同一功能：各 repo 分支同名。
   - 依賴未上線的功能 A：起點改 `origin/feature/<A>`，回報時註明 A 要先上或同批。
3. 看板（彩票群為需求檔）記一行，「切自」記起點 ref 與 hash（`origin/<P>` 或 `origin/feature/<A>`）。

### 上測試站（可批次；每個功能都已驗收，彩票後端為基本驗收；大改另需 review 通過）

分兩段：第 1～7 步驗收與審查過了就自己往下做，不等 Mike；第 8 步推 T 等 Mike 說「推上」，符合下一段的不等。

**低風險自動上測試站**（架構試跑，只限彩票後端、前台、後台）：四條全成立就跳過第 7 步的等待、直接做第 8 步，推完才回報；任一不成立或判不準就等「推上」。
- 計畫卡（小改為第一句宣告）寫「風險：低」：不碰錢、下注、開獎、返點、報表口徑、權限、登入、會員個資，也不屬 CLAUDE.md 一律大改的類別。
- 本批只有這一個需求（跨 repo 同名分支算同一個），起點是 `origin/<P>`、不是別條功能分支。
- 每個 repo 都合好、驗完後，`~/.claude/bin/low-risk --repo <主checkout>` 都印 `LOW`、exit 0；全部查完才推第一個。印 HIGH 或 UNKNOWN 就等「推上」，不得改寫 commit 訊息或拆批去過。
- 第 6 步全過、沒有任何 waive 或驗證債；大改另需 review 通過。
四條是對「正要推的那顆 T」判的：退掉重合、解過衝突或 T 有任何變動就全部重判。

**合併的 lane**：第 4 步開始前拿（`~/.claude/bin/lane take merge --repo <主checkout> --need <slug>`，彩票群各 repo 共用一條），第 7 步回報時或第 8 步推完放。中途離開第 4～6 步（衝突解不掉、合併版驗收失敗要回分支修、任何停下回報）→ 先把主 checkout 還原（`merge --abort` 或退掉重合的 reset）、停掉自己起的地端棧並放掉兩條 lane，再去修或回報。

**彩票後端的完整驗收只跑合併版**（大改小改都一樣）：推功能分支之前只要**基本驗收**——`checks/lottery-platform/quick.json` 綠（受影響的測試、`go build ./...`、`go vet ./...`）；大改另需 review 通過與 /local-stack（照 /push；修正輪只有動到 migration 或彩排測過的行為才重跑）。功能分支不送本機完整驗收，CI 綠就合進 T，完整驗收由第 6 步對合併版跑。

**小改只驗合併版**（只適用沒有 verify.json 的雙站 repo，其餘 repo 合進 T 要有功能分支的驗收紀錄、守衛會擋；批內有大改或彩票後端就整批照下列步驟）：功能分支改到的 package 測試綠、`go build ./...`（前端為 typecheck＋build）過就 commit，不單獨跑整套驗收；順序改為第 4～6 步先做、通過才做第 3 步，再回報。

1. **壓成一顆**（每個功能分支各自）：`git -C <feature worktree> status` 乾淨 → `reset --soft $(git -C <feature worktree> merge-base HEAD <起點ref>)` → commit（標題就是 MR 標題，寫清楚改了什麼）。只在第一次推之前壓；推過之後只追加、不 rebase、不改寫。
2. **檢查**（彩票後端的測試、lint、build 以基本驗收代替，不等合併閘門；commit 核對照做）：每個功能分支的測試、lint、build 三項各要有證據——有 verify.json 先跑合併閘門（同階段四第 3 步），缺哪項就補進 verify.json 再跑（建法見 /work「驗收」）；並確認分支只有本次的 commit：`git -C <主checkout> fetch origin` → `git -C <主checkout> log --oneline <起點ref>..<功能分支>` 只列本功能的 commit（起點 ref 取看板）。
3. **推功能分支並開 Draft MR**：/push「上測試站」推功能分支 → `cd <主checkout> && glab mr create --push=false --draft --reviewer Ray --source-branch <功能分支> --target-branch <P> --title="<commit 標題>" --yes`（`--push=false` 必帶、不可加 `-R`；帶值旗標一律寫 `--旗標=值`，值以 `-` 開頭的空格寫法守衛擋）→ `cd <主checkout> && glab mr view <功能分支>` 確認 `reviewers:` 有 Ray、`cd <主checkout> && glab mr view <功能分支> -F json --jq .draft` 為 `true`，才算開完；跨 repo 每張都要。MR 已存在（再推）不重開，推送會自動更新。本批含彩票後端 → 走「盯 CI」，本批全部彩票後端 MR 的 CI 都通過，整批（含跨 repo 同名分支）才一起做第 4 步。
4. **逐一合進本機 T**：`git -C <主checkout> branch --show-current` 確認是 T → 拿到合併的 lane → 本機 T 還留著等「推上」的 merge 就先「退掉重合」（那條線點頭後會自己重合），沒有就 /sync-dev → 本批每個功能 `git -C <主checkout> merge --no-ff -m "Merge branch '<功能分支>' into <T>：<摘要>" -m "<逐條 - <commit 標題>>" <功能分支>`（條目取 `git log --no-merges --reverse --format='- %s' <T>..<功能分支>`；來源分支有驗收紀錄守衛就放行；彩票後端合進 T 不查紀錄，推 T 才查）。衝突就在這裡逐塊解，保留兩邊意圖，解不掉回報 Mike；從 P tip 切的分支在 main.go／`bruno/MANIFEST.md` 衝突（兩邊 release 解法不同）以 T 側為底，再補回本功能自己新增的行（migration 註冊照 T 上的相對順序），commit 前 `git diff --cached --stat origin/<T>` 確認只多本機 T 上各功能的檔。
5. **合併結果核對**（本批全部合完後整批比一次）：`migrations.go` 沒有重複的註冊行（兩邊註冊位置不同時，合併會留下兩行）；`git -C <主checkout> diff --diff-filter=D --name-only origin/<T> HEAD` 列出的刪除逐一對本批功能自己的改動，T 專屬的設定檔被刪（P 已刪而 T 仍要用的，如 `config/config-prod.yml`）→ `git -C <主checkout> checkout origin/<T> -- <檔>` 還原後另開一顆 commit，不 amend；`.gitlab-ci.yml` 衝突取 T 版。
6. **驗合併版**：對本機 T 重跑整套驗收。有 verify.json 的要留下紀錄，否則推 T 會被守衛擋；紀錄只在乾淨 checkout 寫得進去（有未追蹤檔也不行），所以能接 verify-queue 的跑 `verify-queue submit --repo <主checkout> --ref <T>`，其餘開 `git -C <主checkout> worktree add --detach ../<repo名>-verify <T>`、裝依賴、`verify-run --repo <該 worktree> --record`，看到 `RECORDED` 或 `REUSED` 才算。本批含彩票前台（frontend）或後台（backend）→ 接著（先拿 `local-stack` 的 lane）在該 worktree 起 dev server（API 指向 /local-stack 以 T 起的棧，前台帶 `VITE_API_URL=http://127.0.0.1:8080/api`、後台帶 `VITE_APP_BASE_API=http://localhost:8080/api`），前後台不同時跑（地端資料庫撐不住），跑 `E2E_WORKERS=2 ~/.claude/bin/e2e-run --repo <該 worktree> --spec <frontend|backend>-regression --base-url <地端位址>`，印 `RECORDED` 才算過（缺了守衛擋推 T）。都跑完才關 dev server、`/local-stack down` 並放掉 `local-stack` 的 lane、移除該 worktree。graft 圖重建同階段四第 5 步。失敗 → 照下方「退掉重合」→ 本批某功能造成的：該功能回分支修（新增一顆 commit）、從第 2 步重走，其餘功能照常重合；T 上別人的 commit 造成的：停下回報 Mike。
7. **回報、放掉 lane、等 Mike 說「推上」**（低風險自動的跳過等待，直接第 8 步）：每張 MR 連結、合併版驗收結果、各分支 commit 清單（即 /push 盤點）、測試站要驗什麼（逐功能列操作路徑與預期結果）。
8. **推 T 一次**：Mike 說「推上」→ 重新拿 lane、`git -C <主checkout> fetch origin`；`merge-base --is-ancestor origin/<T> <T>` 與本批每條功能分支的 `merge-base --is-ancestor <功能分支> <T>` 都 exit 0，且 `log --first-parent origin/<T>..<T>` 只有本批的 merge 與第 5 步的還原，且 `~/.claude/bin/impact-scan check --repo <主checkout>` exit 0（彩票群；清單在驗收後改過，紀錄看不出來。沒標的補標後重跑這條就好，標了改卻沒動到才回分支修）→ 照 /push「上測試站」推。任一不符（等待時別條線或別人推過）→ 退掉重合、重跑第 4～6 步，通過就推，不必再等「推上」（只限 Mike 已說過的；低風險自動的要重判四條）；Mike 只點名其中幾個功能 → 退掉重合，只合點名的，其餘等下一次。推完放掉 lane、回報測試站可驗。
9. 清本批 feature worktree（`worktree remove` → `worktree prune`），本地與遠端功能分支都保留；map delta 照階段四第 7 步。

**退掉重合**（只在拿著合併的 lane 時做）：`git -C <主checkout> log --first-parent --oneline origin/<T>..<T>` 只有大腦自己合的 merge 與第 5 步的還原，記下其中的功能分支 → 單獨一次呼叫 `git -C <主checkout> reset --hard origin/<T>`，再從第 4 步合要上的功能。

**盯 CI**（只有彩票後端；每次推完功能分支都做）：
1. `watch_pull_request`（`url` 給 MR 完整網址，`until: checks`），接著立刻查一次 `cd <主checkout> && glab ci status --branch=refs/merge-requests/<MR 編號>/head`（watch 之前就跑完的結果不會叫醒）。`SHA` 是剛推的 hash 且已全部結束 → 直接照 2 判讀；查無流水線 → 該分支的 `.gitlab-ci/full-verify.yml` 不存在或沒有 MR job 就照 2 以本機為準，有就是還沒建立、續等；其餘結束回合等通知，不用 sleep 或迴圈輪詢。沒有 watch 工具就回報 Mike 沒有自動監看。
2. 每次被叫醒重查同一指令。`SHA` 不符或還有 job 沒結束（先紅一個也會叫醒）→ 結束回合續等，全部結束才一次修完。`Pipeline state: success` 且列出 `affected_verify_mr`（功能 MR 只跑受影響的測試）或 `full_verify_mr`（全套測試；`release/*`、`hotfix/*`、改到 go.mod／CI 設定／測試共用環境時跑；12-25 前切的分支是舊版 `full_verify_*_mr` 四個 job，要四個全綠）才算綠；success 但兩種都沒有、或根本沒有流水線（分支切自接上 CI 之前）＝ CI 沒驗到，改對功能分支 `verify-queue submit` 一次本機完整驗收、以它為準續走，並在回報註明。
3. CI 紅（或照 2 改用的本機完整驗收紅，讀它的 log、不查流水線）→ 用 `cd <主checkout> && glab ci trace <job> --pipeline-id=<編號>` 單獨一條讀日誌，找出根因（先重現，照 /work），重開或沿用 feature worktree 修正、補測試 → 新增一顆 commit → 重跑基本驗收 → 重推同一條功能分支，回到本節 1。大改的修正照樣要 review。
4. runner、下載、服務起不來這類與程式無關的失敗 → 不改程式、不計入連紅，請 Mike 在 GitLab 流水線頁按 Retry（守衛不讓大腦觸發 CI）；watch 留著不 unwatch，結束回合等重跑結果。
5. 停下找 Mike：同一需求連紅 3 次；要改計畫外的行為或動到 migration；只能靠刪測試、放寬斷言、加 `allowed-skips.txt` 才會綠；`branch_rules_prod_mr` 紅（分支夾帶 T 的 commit，要另開分支）；MR 與 P 衝突。
6. CI 綠了（或照 2 以本機驗收為準）→ `unwatch_pull_request`。達到上測試站第 3 步的整批條件才續走第 4 步，還沒達到就結束回合等；每週合 P 的推送同樣 CI 綠才算結束，不合 T。回報附 commit、流水線連結、修了幾輪與各輪根因。

**測試有問題**：重開 feature worktree → 照 /work 改、驗收（大改另需 review） → 在同一條功能分支新增一顆 commit → 從上測試站第 2 步再走（推 T 的條件一樣）。

**超過一週未上線**：每週在重開的 feature worktree `git merge origin/<P>`、驗收、推功能分支（只合 P）。

### 上正式站（負責人統一發版）

- MR 開著就好；**未完成維持 Draft**。Mike 說「標 ready」或「取消 draft」→ 大腦跑 `cd <主checkout> && glab mr update <功能分支> --ready`；說「標回 draft」→ 跑 `cd <主checkout> && glab mr update <功能分支> --draft`（Mike 也可在 GitLab 按）。跑完以 `cd <主checkout> && glab mr view <功能分支> -F json --jq .draft` 確認（`--ready` 後為 `false`、`--draft` 後為 `true`）。
- 上線後要再改：從最新 `origin/<P>` 開一條新的功能分支，不沿用已上線的分支。
- **彩票（負責人＝Mike，做法照 Ray）**：Mike 指示發版時大腦代做。P 是 `m5-prod` 的 repo 分站發 M5、M8（`<S>`＝`m5-prod`、`m8-prod`；還沒有 `origin/m8-prod` 的只發 M5）；P 是 `main` 的（開獎中心等獨立服務）只發一次，`<S>`＝`main`，tag 用 `prod-YYYY-MM-DD.N`。同一條功能分支分別合進兩站，何時發、合進 `<S>` 與推 tag 都要 Mike 授權，**一批只核准一次**（第 3 步合併、第 4 步 tag 都走下方「一次核准」）。每站各走一次：
  1. **盤點**：`~/.claude/bin/release-flow lottery status` 列 M5 的 MR（標 Ready＝已測試），要上的功能分支都已合過 T（`merge-base --is-ancestor origin/<功能分支> origin/<T>` exit 0）。M8 另看 `git -C <主checkout> log --oneline --no-merges origin/m8-prod..origin/<功能分支>`：分支切自 m5-prod，會把當時 m5-prod 上的其他功能一起帶進去，列出本批以外的功能（`ci:` 除外，下一步會擋掉）就先問 Mike。CI 改動兩站各做一份；M8 專用的（logo、網域、CI）從 `origin/m8-prod` 開分支、MR 開進 m8-prod，不合 T；m8 系分支不得合回 m5-prod。
  2. **release 分支**：`git -C <主checkout> worktree add -b release/<S>-YYYY-MM-DD <路徑> origin/<S>`（同日第二批起加 `-2`），在該 worktree 依序 `merge --no-ff -m "Merge branch '<功能分支>' into <S>（YYYY-MM-DD 上線批次）：<commit 標題>"`，main.go 的 migration 註冊行衝突照 T 上的相對順序排。發 M8 時站點專屬檔（`.gitlab-ci.yml`、`.gitlab-ci/`、`deploy/`、`.env.m8-prod`）先留 M8 版：merge 前列 `git log --oneline --no-merges origin/m8-prod..<功能分支> -- <這些路徑>`，非 `ci:` 的逐顆判斷 M8 要不要（例：功能要用的 `extra_hosts`、port），判不出問 Mike；merge 加 `--no-commit`，把 `git diff --name-only origin/m8-prod -- <這些路徑>` 列出的檔 `git checkout origin/m8-prod -- <檔>`（M8 沒有的 `git rm`），再 commit；M8 也要的設定在 release 分支另開一顆 M8 版 commit 補上，最後這個 diff 只能剩這些與本批 M8 專用改動 → 推 release 分支。
  3. **總發版 MR** 進 `<S>`：彩票後端等 `full_verify_mr` 綠（功能 MR 多半只驗過受影響的測試，全套在這裡才跑；M8 的 release 分支與同日同批號的 `release/m5-prod-*` 只差站別設定時，它只驗設定、全套以 M5 那顆 commit 為準，所以 M5 的 MR 要先綠，M5 之後再推就請 Mike 在 GitLab 重跑 M8 這個 job），其他 repo 沒有這些 job，在 release worktree 跑整套驗收；紅了停下回報 Mike，由該功能的分支修 → 照「一次核准」合併，或 Mike 在 GitLab 按。MR 描述避開「migration」字樣（守衛會誤擋）。
  4. **tag**：annotated tag `<S>-YYYY-MM-DD.N`（`<S>`＝`main` 的為 `prod-…`；編號與訊息由工具核對、產生）照「一次核准」打，可和第 3 步同一批、也可之後另一批 → `worktree remove`；release 分支 `branch -d` 失敗交 Mike。
  5. 兩站都發完 → 核對本批功能分支（M8 專用的除外）在兩站都 `merge-base --is-ancestor` exit 0，漏的回報 Mike。
  - **一次核准**：全部 MR 的 CI 綠、都標 Ready 後，組一條 `~/.claude/bin/release-flow lottery batch <項目>… --yes`（項目格式見該檔檔頭，每項寫死站點與 MR 的 commit；一批一條指令、列齊所有 repo 與站，發布順序就是執行順序）。先把 `--yes` 換成 `--dry-run` 跑（免核准），全部「相符」才把輸出的清單用 `send_to_user` 給 Mike 看，再跑正式的（Bash `timeout` 從第一次就帶 600000，它也算進核准碼），照守衛附的題目問一次。印「不符」就修掉重組、不硬跑；彩票後端以外的 repo 要在 release worktree 有 `verify-run --record` 紀錄（含 e2e）才會相符。合併後 GitLab 會自動刪該 release 分支，算在這次核准內；中途停下 → 照輸出查 GitLab 實況，剩下的重組一批、重新核准。migration、其他刪分支、直接推 `<S>` 不在內，照舊逐條核准；第一次打 tag 的站與沒有驗收設定的 repo（line-entry、m6-member-scraper 的 tag）工具會擋，也走逐條。
  - `release-flow` 其餘子命令只認 M5 與舊 tag 名，彩票只用它的 `status`、`ready`、`draft`、`batch`。M5 上線後 `m5-prod` 由 Ray 合回 T，大腦只拉最新，不自己合、不當異常。
- Mike 通知已上線：`git -C <主checkout> fetch origin` → `git -C <主checkout> merge-base --is-ancestor <功能分支> origin/<P>` exit 0 才算落地 → 三清照階段四第 8 步（本地分支留著，負責人處理遠端）；不是 exit 0（例：負責人用 squash 合）→ 回報 Mike 確認，不卡流程。

### 禁止（公司 repo）

- 不直接 push 到 P（工具類、CI 類分支也一樣，一律走 MR）；不 force push P 或 T。
- 不從 `forbidden_bases`（含 T）任一分支開分支；起點只有 `origin/<P>`、依賴的功能分支，M8 專用改動為 `origin/m8-prod`。
- 不把 T 合進功能分支或 P（merge／pull／rebase 都算）；GitLab MR 頁的「Resolve conflicts」一律不按（等於把目標分支合進功能分支）。
- 合進 T 一律在主 checkout、站在具名分支 T 上 `--no-ff`；detached 的 T worktree 合併（彩票舊做法 `*-odds-online`）廢止。
- 不用 `merge_request.remove_source_branch`。
- 誤從 `forbidden_bases` 開或合了其中分支 → 從 `origin/<P>` 開 `feature/<slug>-v2`，cherry-pick 自己的 commit。
- DB migration 命名與註冊規則見 db-reviewer 第 7 點，建立時就照做。

## 公司 repo（單站）

以主線代入上節的 P，沒有 T：開需求照做；上測試站只做第 1～3 步（壓一顆、檢查、推功能分支開 Draft MR 指定 Ray），再回報 MR 連結＋驗收重點；上正式站照上節；超過一週未上線同樣每週 `git merge origin/<主線>`。
