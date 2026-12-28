---
name: release-summary
description: 整理「待上線／待更新清單」的固定輸出格式（更新前操作／需要更新的服務／Tag／更新內容），含發版前在 tag 上的 build／test 與 migration 彩排。Mike 問「哪些還沒上 m5-prod」「今天要更新什麼」「整理待更新功能」「發版彩排」「彩排正式站」或要交給負責人發版清單時使用。
---

# /release-summary — 待更新清單格式

清單是給更新／運維的人看的：只講要做什麼、上什麼、使用者看得到什麼，技術細節等追問再給。

## 盤點（先取事實，不憑記憶）

1. 依 `~/.claude/PROJECTS.md` 解析該專案群全部 repo 路徑。
2. **定基準 tag**：待上線＝「最後一個已部署的 tag」之後的全部內容，**已合進正式分支、已打 tag 但還沒部署的批次也算**。正式分支的 CI 不論部不部署都顯示 `manual`，判不出來；已部署到哪個 tag 問 Mike（本 session 已問過就沿用）。
3. 每個 repo `git fetch --tags` 後取待上線內容：
   - 已打未部署的 tag：`git log --oneline --no-merges <已部署tag>..<最新tag>`。
   - 還沒進正式分支的：公司 repo（`~/.claude/hooks/branch_policy.json` 內或單站）以功能分支為單位：GitLab 開著、目標是 P 的 MR（`glab mr list --target-branch <P>`，唯讀）就是待上線清單；MR 對應的分支逐支取內容 `git log --oneline --no-merges origin/<P>..origin/<分支>`（`feature/*`、`hotfix/*`、`release/*`），清單外但 `origin/<P>..` 有內容的功能分支（例：MR 沒開成）一併列出。非 Draft 與 Draft 分開取（`cd <主checkout> && glab mr list --target-branch <P> --not-draft`／`--draft`，以 GitLab 的 draft 欄位為準）：非 Draft＝可發版，進下方三段；Draft＝還在測，不進三段。來源是 online、目標不是正式分支的 MR（例 online→dev）不是發版內容，看到就提醒 Mike 關掉。
   - 其他 repo：`git log --oneline --no-merges origin/<正式分支>..origin/<來源分支>`。
4. 檢查正式分支上刻意擋下的 revert（`--grep='^Revert'`，扣掉已有 `Reapply` 的）；這些功能不會跟著合併上去，要在回覆末尾補一句。
5. 取 tag：每個要更新的 repo 查正式分支 tip 有沒有上線 tag（`git -C <repo> tag --points-at origin/<P> '*prod-*'`）。已打寫 tag 名；還沒打就寫預定名稱（當天日期，`.N` 接在當天已有的流水號後面）並標「未打」。整理已上線的歷史時，以 tag 切分各段，每段標它的 tag 和打 tag 的人。
6. 部署前提、順序從各功能的 memory 和 repo 的 `.claude/wip.md`（彩票群為 `~/.claude/needs/` 含 `done/` 的需求檔）取。wip 裡的唯讀前置檢查（撞號、row version、白名單、is_open 之類）由大腦在地端 prod 副本自己跑掉，不進運維清單；跑不了的列成「待 Mike 補驗」。伺服器版本或設定類前提，先找正式分支已在線上跑的同類用法當旁證（例：已用 `ROW_NUMBER()` ⇒ MySQL ≥ 8.0.2），旁證不了才交 Mike，並寫明為何副本驗不到。
7. Mike 說要排除的項目（例如開獎中心）不列。

## 發版前驗證（要部署的 tag 一律做，結果附在回覆末尾一行）

在要部署的 tag 上驗，不在 online 或功能分支上驗：

1. **build／test**：每個要更新的 repo 開 detached worktree（`git -C <主checkout> worktree add --detach ../<repo>-rel-<日期> <tag>`），照 /work「驗收」的改動面證據跑：Go 走 `~/.claude/bin/verify-run --repo <worktree> --key <repo>`，只看 NEW；Vue 跑 typecheck 與 build，對照既有錯誤數。不帶 DSN 會 SKIP 的真 MySQL 測試另外帶 DSN 跑一次。做完移除 worktree。
2. **migration 彩排**（有新 migration 或手動 DDL 才做）：
   - 資料來源用地端未動過的 prod 副本 3312（`lottery_mysql_dev_base`，見 /lottery-proddata），不連 RDS、不用已被地端測試改過的 3310。
   - 用 `~/.claude/bin/release-rehearse`（用法見檔頭）：新開 `/Users/mike/Documents/kabo/lottery/.rehearsal-<日期>/`，從上次的彩排目錄複製 `platform-rehearsal.yml`；`dump` 後 `run --src <tag worktree> --ddl <base 之後 prod 已手動跑過的 DDL> --ddl <這批的手動 DDL> --checks <這批 migration 的核對 SQL>`，`--image` 對齊 prod 的 MySQL 版本（目前 8.4.8，即預設值）。`run` 會跑 migration，交 Mike `!` 執行；大腦判讀 `result.txt`、`migrate-log.txt`，再 `clean`。副本內含真實會員資料，只留地端。
3. 驗完才補打的 tag，跟已驗的 commit 比 tree（`git diff <已驗commit> <tag>` 為空）且沒有新 migration，可沿用前次結果，回報時寫明依據。

## 輸出格式（固定）

最後整份清單放進**一個** code block，讓 Mike 一鍵複製：

````
```
更新前操作：
1. …
2. …

需要更新的服務：repo-a → repo-b → repo-c、repo-d

Tag：repo-a <tag>、repo-b <tag>（已打／未打）

優化：
1. …

功能調整：
1. …

上線後確認：
1. …
```
````

規則：

- **更新前操作**：給運維看，**只列運維要動手的事**：手動 DDL、部署順序、單台先跑 migration 再放其餘、設定變更。寫成照著做的流程：照執行順序編號，一步一個動作，用動詞開頭（「執行…」「先部署 X 一台，等 log 出現『资料库迁移完成』再放其餘」），不寫原因和背景說明。更新時間窗等限制也寫在這裡。唯讀檢查不寫。沒有就整段省略。
  - **手動 DDL 貼原文**，運維可直接貼上執行；附上鎖等待（`SET SESSION lock_wait_timeout = 5;`）與重跑判讀（例：報 Duplicate column 就跳過、鎖逾時就重跑）。
  - **要調整環境變數一律寫明確**：哪台機器、哪個檔案或容器、變數名稱＝值，不寫「補上設定」這種模糊說法。彩票 m5-prod 四服務讀伺服器掛載的 `/opt/m5-backend-prod/configs/<svc>/config-prod.yml`，git 版不生效：新增設定鍵一律列進更新前操作。
- **需要更新的服務**：一行內寫完，用 repo 名稱和 `→` 表示順序，順序不拘的用 `、` 並列。不加括號或任何說明。
- **Tag**：一定要寫，緊接在需要更新的服務後面。格式：P 是 m5-prod 的彩票 repo 為 `m5-prod-YYYY-MM-DD.N`、`m8-prod-YYYY-MM-DD.N`，其他為 `prod-YYYY-MM-DD.N`；兩站都上時一站一份清單，M8 的 MR 狀態照樣取目標 m5-prod 的（另加目標 m8-prod 的），內容差異改取 `origin/m8-prod..origin/<分支>`。各 repo 的 tag 相同時寫一個就好；不同時逐 repo 列。是別人打的 tag，要註明打 tag 的人；新 tag 涵蓋前一個未部署 tag 時註明（例：含 jack kuo 的 prod-…）。
- **優化／功能調整**：**就算 tag 都已打好也一定要條列**，不能只給 tag。給產品與營運看，分兩段、各自編號，沒有就省略該段。**優化**＝使用者看不到新東西、但更穩更快更安全（修 bug、防重複、權限收緊、效能、自動重連、元件升級）；**功能調整**＝使用者／營運看得到的新功能或行為改變（新設定頁、新欄位、報表口徑改變、操作流程改變）。一點一句，約 20 字內，只寫改了什麼，不寫原因或效果，不寫 commit hash、檔名、API、表名、程式名詞，也不寫 test／docs／bruno／純部署設定這類不影響功能的 commit。
- **上線後確認**：部署後要人去看的事（例：三方回調 IP 白名單、要通知營運的限額），沒有就省略。
- code block 之外最多再加幾行：發版前驗證結果（一行）、被刻意擋下的功能、待 Mike 補驗／裁示的事項，然後結尾說明下一步。公司 repo：Draft MR 另列一行「還在測」；只有 Mike 點名這次要上的 Draft MR，才列連結請 Mike 取消 Draft。彩票群的 release 分支、MR、tag 操作見 /feature-flow「上正式站」。其他 repo：說「上線」我就走 /push。
