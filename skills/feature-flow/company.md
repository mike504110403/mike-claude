# 公司 repo 流程

/feature-flow 的附檔；「階段一～四」「共處與異常」與 Commit 訊息規則在同目錄 `SKILL.md`。

## 公司 repo（雙站）

公司專案（含彩票）只從該站正式分支 P 開 `feature/<slug>` 或 `hotfix/<slug>`，單功能 MR 一律 Draft 指向 P，測試另以 `--no-ff` 合進 T。依 `~/.claude/hooks/branch_policy.json` 核對 P、T 與禁用起點，再查遠端。守衛只涵蓋部分命令。

**分站的 repo**（對照表有 `sites`，主管 12-29 定案；frontend 只給 M5）：計畫卡與需求檔各寫一行「站別：M5／M6」「站別：M8」或「站別：兩站」，不確定先問 Mike；沒寫或起點不符，守衛擋。下文的 P、T 依站別代入：

| 站別 | P（起點與 MR 目標） | T（測試） | 上正式 |
| --- | --- | --- | --- |
| M5／M6 | 對照表的 `prod` | `online` | `release/<P>-*` |
| M8 | `m8-prod` | `m8-online` | `release/m8-prod-*` |
| 兩站 | `main` | `online`、`m8-online` 各走一次第 4～8 步 | 先 `release/main-*`，再兩站各自的 `release/*` |

沒有 `sites` 的 repo 照它唯一的 P、T。auto-bet 沒有共用主線，兩站都要就每站各開一條：`feature/<slug>-m5`、`feature/<slug>-m8`，各從該站 P 開、各上各的（M8 沒有測試線）。T 是 `m8-online` 時，第 4～8 步的主 checkout 改用固定的 worktree `<repo>-m8-online`（沒有就 `worktree add ../<repo>-m8-online m8-online`）；目前只有 m6_web 推了會部署，其他 repo 要回報「M8 測試站還看不到」。

**首次套用**：主 checkout 不在 T（例：彩票原站 dev）→ 跑 /sync-dev，由它確認乾淨並切到 T；這是主 checkout 唯一一次切換。

**重開 feature worktree**（測試中續改、每週合 P）：`git -C <主checkout> worktree add ../<repo名>-feature-<slug> <功能分支>`（不帶 `-b`），再照階段一第 2 步全部子項（trust-dir、未追蹤檔補齊）與第 4 步裝依賴。

### 開需求

1. `git -C <主checkout> fetch origin`。主 checkout 可能有別條線正在合併，開需求不動它。
2. `git -C <主checkout> worktree add ../<repo名>-feature-<slug> -b feature/<slug> origin/<P>`；正式站緊急修改用 `hotfix/<slug>`，流程同 feature。一個功能或修正一條；照階段一第 2 步全部子項與第 4 步。
   - 跨 repo 同一功能：各 repo 分支同名。
   - 相依需求記錄發版順序，仍從 P 開。
3. 看板（彩票群為需求檔）記一行，「切自」記起點 ref 與 hash（`origin/<P>`）。

### 上測試站（可批次；每個功能都已驗收，彩票後端為基本驗收；大改另需 review 通過）

分兩段：第 1～7 步驗收與審查過了就自己往下做，不等 Mike；第 8 步推 T 等 Mike 說「推上」，符合下一段的不等。

**低風險自動上測試站**（架構試跑，只限彩票後端、前台、後台）：四條全成立就跳過第 7 步的等待、直接做第 8 步，推完才回報；任一不成立或判不準就等「推上」。
- 計畫卡（小改為第一句宣告）寫「風險：低」：不碰錢、下注、開獎、返點、報表口徑、權限、登入、會員個資，也不屬 CLAUDE.md 一律大改的類別。
- 本批只有這一個需求（跨 repo 同名分支算同一個），起點是 `origin/<P>`、不是別條功能分支。
- 每個 repo 都合好、驗完後，`~/.claude/bin/low-risk --repo <主checkout>`（M8 加 `--line m8-online`）都印 `LOW`、exit 0；全部查完才推第一個。印 HIGH 或 UNKNOWN 就等「推上」，不得改寫 commit 訊息或拆批去過。
- 第 6 步全過、沒有任何 waive 或驗證債；大改另需 review 通過。
四條是對「正要推的那顆 T」判的：退掉重合、解過衝突或 T 有任何變動就全部重判。

**合併的 lane**：第 4 步開始前拿（`~/.claude/bin/lane take merge --repo <主checkout> --need <slug>`，彩票群各 repo 共用一條），第 7 步回報時或第 8 步推完放。中途離開第 4～6 步（衝突解不掉、合併版驗收失敗要回分支修、任何停下回報）→ 先把主 checkout 還原（`merge --abort` 或退掉重合的 reset）、停掉自己起的地端棧並放掉兩條 lane，再去修或回報。

**彩票後端的完整驗收只跑合併版**（大改小改都一樣）：推功能分支之前只要**基本驗收**——`checks/lottery-platform/quick.json` 綠（受影響的測試、`go build ./...`、`go vet ./...`）；大改另需 review 通過與 /local-stack（照 /push；修正輪只有動到 migration 或彩排測過的行為才重跑）。功能分支不送本機完整驗收，通過下方「盯 CI」判讀才合進 T，完整驗收由第 6 步對合併版跑。

**小改只驗合併版**（只適用沒有 verify.json 的雙站 repo，其餘 repo 合進 T 要有功能分支的驗收紀錄、守衛會擋；批內有大改或彩票後端就整批照下列步驟）：功能分支改到的 package 測試綠、`go build ./...`（前端為 typecheck＋build）過就 commit，不單獨跑整套驗收；順序改為第 4～6 步先做、通過才做第 3 步，再回報。

1. **壓成一顆**（每個功能分支各自）：`git -C <feature worktree> status` 乾淨 → `reset --soft $(git -C <feature worktree> merge-base HEAD <起點ref>)` → commit（標題就是 MR 標題，寫清楚改了什麼）。只在第一次推之前壓；推過之後只追加、不 rebase、不改寫。
2. **檢查**（彩票後端的測試、lint、build 以基本驗收代替，不等合併閘門；commit 核對照做）：每個功能分支的測試、lint、build 三項各要有證據——有 verify.json 先跑合併閘門（同階段四第 3 步），缺哪項就補進 verify.json 再跑（建法見 /work「驗收」）；並確認分支只有本次的 commit：`git -C <主checkout> fetch origin` → `git -C <主checkout> log --oneline <起點ref>..<功能分支>` 只列本功能的 commit（起點 ref 取看板）。
3. **推功能分支並開 Draft MR**：/push「上測試站」推功能分支 → `cd <主checkout> && glab mr create --push=false --draft --reviewer Ray --source-branch <功能分支> --target-branch <P> --title="<commit 標題>" --yes`（`--push=false` 必帶、不可加 `-R`；帶值旗標一律寫 `--旗標=值`，值以 `-` 開頭的空格寫法守衛擋）→ `cd <主checkout> && glab mr view <功能分支>` 確認 `reviewers:` 有 Ray、`cd <主checkout> && glab mr view <功能分支> -F json --jq .draft` 為 `true`，才算開完；跨 repo 每張都要。既有 MR 重推也核對來源、目標與 Draft。只供看 diff 與討論，驗收後仍不解除 Draft、不按 Merge 或手動解鎖。非 release 正式 MR 未標 Draft 視為違規。每張核實本次 SHA 的分支安檢及必要自動作業成功；僅剩已確認的防誤合鎖時，驚嘆號／Blocked 正常。其他阻塞、缺檢、失敗或跳過均停查。彩票後端照「盯 CI」，整批符合才進第 4 步；小改先合本機者須符合才推 T。
4. **逐一合進本機 T**：`git -C <主checkout> branch --show-current` 確認是 T → 拿到合併的 lane → 本機 T 還留著等「推上」的 merge 就先「退掉重合」（那條線點頭後會自己重合），沒有就 /sync-dev → 本批每個功能 `git -C <主checkout> merge --no-ff -m "Merge branch '<功能分支>' into <T>：<摘要>" -m "<逐條 - <commit 標題>>" <功能分支>`（條目取 `git log --no-merges --reverse --format='- %s' <T>..<功能分支>`；來源分支有驗收紀錄守衛就放行；彩票後端合進 T 不查紀錄，推 T 才查）。衝突就在這裡逐塊解，保留兩邊意圖，解不掉回報 Mike；從 P tip 切的分支在 main.go／`bruno/MANIFEST.md` 衝突（兩邊 release 解法不同）以 T 側為底，再補回本功能自己新增的行（migration 註冊照 T 上的相對順序），commit 前 `git diff --cached --stat origin/<T>` 確認只多本機 T 上各功能的檔。
5. **合併結果核對**（本批全部合完後整批比一次）：`migrations.go` 沒有重複的註冊行（兩邊註冊位置不同時，合併會留下兩行）；`git -C <主checkout> diff --diff-filter=D --name-only origin/<T> HEAD` 列出的刪除逐一對本批功能自己的改動，T 專屬的設定檔被刪（P 已刪而 T 仍要用的，如 `config/config-prod.yml`）→ `git -C <主checkout> checkout origin/<T> -- <檔>` 還原後另開一顆 commit，不 amend；`.gitlab-ci.yml` 衝突取 T 版。
6. **驗合併版**：對本機 T 重跑整套驗收。有 verify.json 的要留下紀錄，否則推 T 會被守衛擋；紀錄只在乾淨 checkout 寫得進去（有未追蹤檔也不行），所以能接 verify-queue 的跑 `verify-queue submit --repo <主checkout> --ref <T>`，其餘開 `git -C <主checkout> worktree add --detach ../<repo名>-verify <T>`、裝依賴、`verify-run --repo <該 worktree> --record`，看到 `RECORDED` 或 `REUSED` 才算。本批含彩票前台（frontend）或後台（backend）→ 接著（先拿 `local-stack` 的 lane）在該 worktree 起 dev server（API 指向 /local-stack 以 T 起的棧，前台帶 `VITE_API_URL=http://127.0.0.1:8080/api`、後台帶 `VITE_APP_BASE_API=http://localhost:8080/api`），前後台不同時跑（地端資料庫撐不住），跑 `E2E_WORKERS=2 ~/.claude/bin/e2e-run --repo <該 worktree> --spec <frontend|backend>-regression --base-url <地端位址>`，印 `RECORDED` 才算過（缺了守衛擋推 T）。都跑完才關 dev server、`/local-stack down` 並放掉 `local-stack` 的 lane、移除該 worktree。graft 圖重建同階段四第 5 步。失敗 → 照下方「退掉重合」→ 本批某功能造成的：該功能回分支修（新增一顆 commit）、從第 2 步重走，其餘功能照常重合；T 上別人的 commit 造成的：停下回報 Mike。
7. **回報、放掉 lane、等 Mike 說「推上」**（低風險自動的跳過等待，直接第 8 步）：每張 MR 連結、合併版驗收結果、各分支 commit 清單（即 /push 盤點）、測試站要驗什麼（逐功能列操作路徑與預期結果）。
8. **推 T 一次**：Mike 說「推上」→ 重新拿 lane、`git -C <主checkout> fetch origin`；`merge-base --is-ancestor origin/<T> <T>` 與本批每條功能分支的 `merge-base --is-ancestor <功能分支> <T>` 都 exit 0，且 `log --first-parent origin/<T>..<T>` 只有本批的 merge 與第 5 步的還原，且 `~/.claude/bin/impact-scan check --repo <主checkout>` exit 0（彩票群；清單在驗收後改過，紀錄看不出來。沒標的補標後重跑這條就好，標了改卻沒動到才回分支修）→ 照 /push「上測試站」推。任一不符（等待時別條線或別人推過）→ 退掉重合、重跑第 4～6 步，通過就推，不必再等「推上」（只限 Mike 已說過的；低風險自動的要重判四條）；Mike 只點名其中幾個功能 → 退掉重合，只合點名的，其餘等下一次。推完放掉 lane，彩票群跑 `~/.claude/bin/site-lines need <slug> --want test`，exit 0 才回報測試站可驗，有缺就照它列的站補。
9. 清本批 feature worktree（`worktree remove` → `worktree prune`），本地與遠端功能分支都保留；map delta 照階段四第 7 步。

**退掉重合**（只在拿著合併的 lane 時做）：`git -C <主checkout> log --first-parent --oneline origin/<T>..<T>` 只有大腦自己合的 merge 與第 5 步的還原，記下其中的功能分支 → 單獨一次呼叫 `git -C <主checkout> reset --hard origin/<T>`，再從第 4 步合要上的功能。

**盯 CI**（只有彩票後端；每次推完功能分支都做）：
1. 每次推送用 `glab ci status --branch=refs/merge-requests/<MR 編號>/head` 查最新 SHA 與 jobs。自動作業仍在跑才用 `watch_pull_request` 監看並重查，無監看工具就回報。手動鎖不列入等待。
2. 依上測試站第 3 步判讀。當次 SHA 的 `affected_verify_mr` 或 `full_verify_mr` 必須成功（舊版分拆的全套 job 需全綠）。確認只有防誤合鎖時可續走測試流程，不能視為正式流水線成功。MR 目標是 `main` 時 CI 只做分支安檢、沒有這兩個 job（12-30 核過），改以功能分支的本機完整驗收 `verify-run --record` 為準。其餘無流水線、驗證缺漏或狀態不明均停查，本機驗收不能替代。
3. CI 紅→ 用 `cd <主checkout> && glab ci trace <job> --pipeline-id=<編號>` 單獨一條讀日誌，找出根因（先重現，照 /work），重開或沿用 feature worktree 修正、補測試 → 新增一顆 commit → 重跑基本驗收 → 重推同一條功能分支，回到本節 1。大改的修正照樣要 review。
4. runner、下載、服務起不來這類與程式無關的失敗 → 不改程式、不計入連紅，請 Mike 在 GitLab 流水線頁按 Retry（守衛不讓大腦觸發 CI）；watch 留著不 unwatch，結束回合等重跑結果。
5. 停下找 Mike：同一需求連紅 3 次；要改計畫外的行為或動到 migration；只能靠刪測試、放寬斷言、加 `allowed-skips.txt` 才會綠；`branch_rules_prod_mr` 紅（先查 Draft 與分支來源，夾帶 T 才重開分支）；MR 與 P 衝突。
6. 符合第 2 步→ `unwatch_pull_request`。達到上測試站第 3 步的整批條件才續走第 4 步，還沒達到就結束回合等；每週合 P 的推送同樣符合第 2 步才算結束，不合 T。回報附 commit、流水線連結、修了幾輪與各輪根因。

**測試有問題**：重開 feature worktree → 照 /work 改、驗收（大改另需 review） → 在同一條功能分支新增一顆 commit → 從上測試站第 2 步再走（推 T 的條件一樣）。

**超過一週未上線**：每週在重開的 feature worktree `git merge origin/<P>`、驗收、推功能分支（只合 P）。

### 上正式站（負責人統一發版）

- 測試站驗收通過後，交發版負責人依站別挑單（彩票 M5、M8 分開核對，獨立服務依其 P），即使單功能或緊急修補也只由負責人組 `release/*` 總發版 MR，完整測試與必要流水線成功後合進 P。不得用 `[skip ci]`、`[ci skip]` 或 `ci.skip`。取消需求通知負責人，待定期重置 T，不自行退版。
- 依公告，合併後由 GitLab CI 打 Tag、同步 P 回對應 T（若有）、刪已上線的遠端 feature/hotfix 分支並收掉 Draft MR。彩票群用 `~/.claude/bin/site-lines need <slug>` 查需求缺哪站、`site-lines lines` 查 tag 與合回，其他逐項查證；異常回報負責人，不手動補做（`release-flow` 只剩 `status` 與 `draft`）。後續修改從最新 P 另開。
- Mike 通知已上線：`git -C <主checkout> fetch origin` → `git -C <主checkout> merge-base --is-ancestor <功能分支> origin/<P>` exit 0 才算落地（彩票群改看 `~/.claude/bin/site-lines need <slug>` exit 0：進了 `main` 不等於上線） → 三清照階段四第 8 步（本地分支留著，負責人處理遠端）；不是 exit 0（例：負責人用 squash 合）→ 回報 Mike 確認，不卡流程。

### 禁止（公司 repo）

- 不直接 push 到 P（工具類、CI 類分支也一樣，一律走 MR）；不 force push P 或 T。
- 只用該站 `origin/<P>`，禁用其他功能分支、`forbidden_bases` 及任何測試分支（dev、online、m8-online）。
- 不把 T 合進功能分支或 P（merge／pull／rebase 都算）；GitLab MR 頁的「Resolve conflicts」一律不按（等於把目標分支合進功能分支）。
- 合進 T 一律在主 checkout、站在具名分支 T 上 `--no-ff`；detached 的 T worktree 合併（彩票舊做法 `*-odds-online`）廢止。
- 不用 `merge_request.remove_source_branch`。
- 誤從 `forbidden_bases` 開或合了其中分支 → 從 `origin/<P>` 開 `feature/<slug>-v2`，cherry-pick 自己的 commit。
- DB 先加不刪，新欄位設預設值或允許 NULL，一般功能分支不刪改舊欄位；命名與註冊照 db-reviewer 第 7 點。

## 公司 repo（單站）

以主線代入上節的 P，沒有 T：開需求照做；上測試站只做第 1～3 步（壓一顆、檢查、推功能分支開 Draft MR 指定 Ray），再回報 MR 連結＋驗收重點；上正式站照上節；超過一週未上線同樣每週 `git merge origin/<主線>`。
