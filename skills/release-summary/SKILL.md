---
name: release-summary
description: 整理「待上線／待更新清單」的固定輸出格式（更新前操作／需要更新的服務／Tag／更新內容）。Mike 問「哪些還沒上 m5-prod」「今天要更新什麼」「整理待更新功能」或要交給負責人發版清單時使用。
---

# /release-summary — 待更新清單格式

清單是給更新／運維的人看的：只講要做什麼、上什麼、使用者看得到什麼，技術細節等追問再給。

## 盤點（先取事實，不憑記憶）

1. 依 `~/.claude/PROJECTS.md` 解析該專案群全部 repo 路徑。
2. 每個 repo `git fetch` 後取待上線內容：
   - 公司 repo（`~/.claude/hooks/branch_policy.json` 內或單站）以功能分支為單位：GitLab 開著、目標是 P 的 MR（`glab mr list --target-branch <P>`，唯讀）就是待上線清單；MR 對應的分支逐支取內容 `git log --oneline --no-merges origin/<P>..origin/<分支>`（`feature/*`、`hotfix/*`），清單外但 `origin/<P>..` 有內容的功能分支（例：MR 沒開成）一併列出。非 Draft 與 Draft 分開取（`cd <主checkout> && glab mr list --target-branch <P> --not-draft`／`--draft`，以 GitLab 的 draft 欄位為準）：非 Draft＝可發版，進下方三段；Draft＝還在測，不進三段。
   - 其他 repo：`git log --oneline --no-merges origin/<正式分支>..origin/<來源分支>`。
3. 檢查正式分支上刻意擋下的 revert（`--grep='^Revert'`，扣掉已有 `Reapply` 的）；這些功能不會跟著合併上去，要在回覆末尾補一句。
4. 取 tag：每個要更新的 repo 查正式分支 tip 有沒有上線 tag（`git -C <repo> fetch --tags` 後 `git -C <repo> tag --points-at origin/<P> 'prod-*'`）。已打寫 tag 名；還沒打就寫預定名稱（當天日期，`.N` 接在當天已有的流水號後面）並標「未打」。整理已上線的歷史時，以 tag 切分各段，每段標它的 tag 和打 tag 的人。
5. 部署前提、順序從各功能的 memory 和 repo 的 `.claude/wip.md` 取。
6. Mike 說要排除的項目（例如開獎中心）不列。

## 輸出格式（固定）

```
**更新前操作：**
1. …
2. …

**需要更新的服務：** repo-a → repo-b → repo-c、repo-d

**Tag：** prod-YYYY-MM-DD.N（已打／未打）

**優化：**
1. …

**功能調整：**
1. …
```

規則：

- **更新前操作**：給運維看，寫成照著做的流程：照執行順序編號，一步一個動作，用動詞開頭（「執行…」「確認…」「先部署 X 一台，跑完再放其餘」），不寫原因和背景說明。運維要先手動做的事、要先查的資料庫條件、更新時間窗等限制都寫在這裡。沒有就整段省略。可以用技術專有名詞（服務名、檔案路徑、CI job 名、env 名）。**要調整環境變數一律寫明確**：哪台機器、哪個檔案或容器、變數名稱＝值（放 code block，可直接貼），不寫「補上設定」這種模糊說法。SQL 內文不要貼。
- **需要更新的服務**：一行內寫完，用 repo 名稱和 `→` 表示順序，順序不拘的用 `、` 並列。不條列，也不加括號或任何說明。
- **Tag**：一定要寫，緊接在需要更新的服務後面。各 repo 的 tag 相同時寫一個就好；不同時逐 repo 列（`repo-a prod-…、repo-b 未打`）。是別人打的 tag，要註明打 tag 的人。
- **優化／功能調整**：給產品與營運看，分兩段、各自編號，沒有就省略該段。**優化**＝使用者看不到新東西、但更穩更快更安全（修 bug、防重複、權限收緊、效能、自動重連、nginx／基底映像等元件升級）；**功能調整**＝使用者／營運看得到的新功能或行為改變（新設定頁、新欄位、報表口徑改變、操作流程改變）。一點一句，越短越好（約 20 字內，只寫改了什麼，不寫原因或效果的說明），不講技術細節：不寫 commit hash、檔名、API、表名、程式名詞，也不寫 test／docs／bruno／純部署設定（如容器重啟策略、只影響測試站的連線設定）這類不影響功能的 commit。
- 三段之外最多再加一兩行，用來寫被刻意擋下的功能和待裁示的事項，然後結尾說明下一步。公司 repo：Draft MR 另列一行「還在測」；發版由負責人統一做，大腦不推正式分支；只有 Mike 點名這次要上的 Draft MR，才列連結請 Mike 取消 Draft。其他 repo：說「上線」我就走 /push。
