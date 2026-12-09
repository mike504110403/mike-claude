---
name: dispatch
description: 派工 lane：超出 /direct（多線意圖、需派工、跨 repo、>12 檔，或命中硬排除）的新功能或修改。brief 派工、驗收、review chain 的完整流程在此；有未決技術選型、或一波（≤5 工人）派不完時，先做「先解決策與拆波」段。
---

# /dispatch — 派工

## 入選標準

- 超出 /direct（多線意圖、需派工、跨 repo、>12 檔，或命中硬排除）
- **不適用 /mvp 專案**（未上線、無真實用戶、無真實資料）——走 /mvp。

## 先解決策與拆波（有未決技術選型，或一波 ≤5 工人派不完 → 先做這段；否則跳到「流程」）

### 探路段（決策先於實作）

- 把「要決定的事」列成 **decision 清單**：每項是一個問題，不是一個實作。
- 逐項用 討論（/office-hours、**/grilling——本段必經**，把需求與每個決策烤到共識）/ 研究（/research，發現落檔 repo）/ 原型（/prototype，一次性驗證後即棄）解掉。
- **戰爭迷霧**：講不精確的問題不硬切，掛「尚未明朗」清單，等前面的決策解開再切。判斷標準是「問題能不能講得精確」，不是「現在能不能回答」。
- 決策結果依三條件落 ADR（新專案 `docs/adr/` Matt 格式；舊專案沿用 `.claude/decisions/`）。
- **Spec 定稿（拆波前的硬閘門）**：全部決策解完後，把結論列在回覆給 Mike 看：目標／範圍／非目標／行為規格／驗收總表／已決策清單（引 ADR），Mike 點頭後當拆波依據；不落 spec 檔（規格很大時先問 Mike 要不要落檔）。**之後一切依 spec 開發**：邊界卡引用它、每波 brief 從它切片、跨 session 續作靠 wip.md 摘要。spec 改版要 Mike 點頭；波中發現 spec 錯 → 停波修 spec 再續，不得邊做邊改。

### 拆波段

- spec 定稿、實作路線清楚 → 拆成多個波次，每波獨立走下方「流程」全步驟（brief 從 spec 切片 → 派工 → 驗收 → review chain）。拆分粒度與共用檔案規則同「流程」第 2 步。
- **拆波時每波標注依賴**：「依賴波 X」或「獨立」。判準除了邏輯依賴，還有一條硬規則：**兩波會碰同一個共用檔案就不算獨立**（共用元件與其消費者拆開會讓 reviewer 報幻影問題，跨波同理）。
- 每波回報帶進度重述：「N 波完成 M，下一步：X」。

### 波次 pipeline（兩層重疊）

- **規劃層（無條件重疊）**：波 N 進入 review chain 或工人背景執行時，大腦即開跑波 N+1 的探路（背景 agent）與 brief 草稿。**閘門：brief 草稿必須等波 N review 收尾、對照打回結論修訂後才定稿派工**——review 常修正大腦自己的契約，跳過這一步等於把錯誤契約整批複製到下一波。
- **實作層（僅獨立波）**：標注「獨立」的波可在前波 review 期間直接派實作，各自依 /feature-flow 階段一開需求 worktree 並行（主 checkout 不切換）；依賴波的實作一律等前波合併回整合分支後才開；公司 repo 從前波的 `origin/feature/<A>` 開。
- **合併回整合分支（含 T）永遠由大腦按完成順序串行執行**，不並行。
- **波界節律**：每波合併回 dev 即更新 wip 看板快照＋**跑一次 `/cost` 把本波 token 數記進看板一行**（累積 2-3 波後供模型選配與力度調參用數據裁決）；**跨波續作優先開新 session**（讀 wip 起跑，wip.md 摘要帶 spec 要點）——大腦 context 跨波累積會鈍化判斷，狀態已外部化，換新 context 成本近零。
- 多波並行時維護 /wip 波次看板（規則在 /wip）。
- **反悔訊號**（出現任一 → 收窄回只重疊規劃層，並回報 Mike）：
  - 大腦犯分支狀態混淆族錯誤（寫錯現況進文件、合錯分支、驗錯對象）。
  - 獨立波實作連續兩次被前波打回連坐作廢（依賴判定不準）。
  - 工人隊列或大腦驗收開始積壓（並行度超過大腦吞吐）。

### 跨 session 交接

- 專案根目錄維護 `.claude/wip.md`（已解決策、波次看板、下一步）；每波狀態轉換即更新，不等收工。
- 收斂與續作一律用 /wip 執行；工程完成即刪 wip.md（歷史在 decisions/ 與 git log）。
- 探路中發現整體其實不大（一波派得完、無未決選型）→ **問 Mike** 後略過本段、回到「流程」。

## 流程

### 1. 需求對齊

- **改動面與邊界在此定案**：宣告的改動面（後端／前端／前後端）具體化成「動哪些 repo、哪些層」，寫進每份 brief 的範圍欄；對應驗證義務依全域「改動面 × 驗證義務」矩陣，後面各站照表執行。
- 符合任一：`跨服務`、`涉及金流`、`不可逆操作`、`全域配置`、`範圍明顯大於直覺` → 先提 **A/B 兩方案**（各含取捨與風險）給 Mike 選，等點頭才動工。
- 新專案 / 新需求第一次動工前：與 Mike 討論需求與寫法，結論落檔專案 `CLAUDE.md`；重大決策依三條件（難回頭、不看脈絡會奇怪、真有取捨）補 ADR（新專案 `docs/adr/` Matt 格式；有 `.claude/decisions/` 的舊專案沿用原路徑與四段格式）。
- 已有共識 → 明講「共識已存在（出處），跳過討論」直接動工。
- **邊界卡（每個 /dispatch 必出）**：需求對齊的交付物是一張 ≤5 行的卡給 Mike 點頭：`目標（一句話）／改動面（repo×層）／非目標（含 ledger 既有雷處置）／影響面（每條標已驗＋證據 or 待驗）／待裁示`。**點頭＝邊界鎖定**——之後任何超出卡面的範圍變動都回來重議，不得默默吸收。影響面欄只放已驗事實（全域「影響面證據卡」不變式）；非目標欄先讀 `~/.claude/ledgers/<repo>.md` 把相關既有雷列入。A/B 方案觸發時，方案附在卡下一起給。**碰金額、報表、返點、統計口徑時，卡下加 2～3 組數字例**（輸入情境 → 預期數字，至少一組邊界或反例），Mike 點頭後寫進 brief「驗收標準」當測試案例；口徑錯在寫碼前攔最便宜。

### 2. 拆任務 ＋ 派工

- 每個子任務用 /brief 八欄模板寫自足 brief；seam 沒議定不派工。
- **拆分粒度**：盡可能拆細——一個工人一個單一意圖的小切片（一個 seam），壓低每個 agent 的 context、讓它只看得到自己的事。細拆的下限是**切工硬規則：共用元件／檔案與其全部消費者必須劃給同一個工人**（拆開會讓 reviewer 只見半成品、報幻影問題）；做不到同工人時，reviewer 的 prompt 必須明寫「另一半在別的 worktree，以下項目不要報」。
- **brief 寫完直接派工**：前提是邊界卡已給 Mike 點頭；BRAIN-CHECKLIST 自檢照做、事實斷言照舊動筆前開檔驗。**只有 brief 涉及金流、認證授權、DB migration、守衛（`hooks/`／`bin/` 的 gate 類程式與其規則）時**，才在派 implementer 的**同一則訊息**並行派 brief-reviewer（影子，in-process subagent，報告＝最終回覆）審同一份 brief——影子報 **BLOCKER** → 立即 TaskStop 該工人、修 brief 重派；MAJOR/minor → 攢到該工人 /verify 驗收時一併處理，不中斷工人。其餘 brief 不派影子。**只在該 brief 第一次派工時並行派；修正輪（brief 依 review 打回補第 N 輪）不再派影子，靠 review chain 把關**。影子屬「不必逐個親驗」類（上限 8），不佔實作工人名額。
- **派工前環境前提親驗**：brief 工作環境欄引用的環境事實（DB／容器／服務位址）派工當下驗一次——環境狀態要驗不要記；前提已失效就先修環境或改 brief，別讓工人自行起 infra。
- 分支與 worktree 一律走 /feature-flow（先 /sync-dev）。
- `run_in_background: true` 平行派工；**派工形式（預設 in-process subagent）**、命名、單波上限、模型選配依本 skill「派工紀律」節與全域「模型選配」。

### 3. 驗收（done ≠ done）

一律走 **/verify**（四步親驗＋改動面證據）；不符 → 重寫 brief 重派並記退件。

**Per-worker pipeline（不空等）**：工人 A 進驗收／review 時，大腦立刻接工人 B 的回報、或寫下一份 brief、或處理下一個需求——驗收攤平到工人執行期間，不等整波齊。並行超過 2 工人（或多需求並行）時 /wip 看板必開，寫任何裁示前先查表。

### 4. Review chain（驗收通過後）

一律走 **/review-chain**（diff-surface 觸發、對照物 = brief、按嚴重度分層重跑、通過 TaskStop 收工）。**改動面含前端** → /verify 通過後先 /local-stack 進 Mike 手測站確認需求，需求定案才派 reviewer（順序在 /review-chain「Mike 手測站」）。

### 5. 收尾

- 合併依 /feature-flow 階段三、四（階段四含合併後重驗與三清）。
- **改動面含前端**：合併回 dev 的前提是 Mike 手測站已過（先於 reviewer，見 /review-chain；依全域矩陣；/auto-e2e 僅 on-demand，用於 Mike 點名代測或 /diagnose runtime 重現）。API 合約以 bruno collection 為對照（有 bruno/ 的專案先 /bruno-sync 增量同步再驗）。
- commit 後停下；push 走 /push。

## 派工紀律（全域唯一 source；/review-chain、/diagnose 只引用）

- **派工形式**：**所有角色預設 in-process subagent**（implementer 含在內）——implementer／scout-read／scout-trace／janitor／brief-reviewer／四個 reviewer／bruno-sync 工人／臨時 prompt 診斷，Agent 呼叫**不帶 `name`**、`description` 寫「任務-角色」、`run_in_background: true`。具名 teammate 只在非 cmux 環境或 Mike 點名時才派（帶 `name`「任務-角色」，開 split pane）；cmux 下被點名時先告知 Mike 具名 teammate 在 cmux 多次開不起來，再照點名派，開不起來就改派 subagent。subagent 的**最終回覆就是報告**；續聊用 SendMessage 帶 agent id；急停 TaskStop 帶 id；盤點用 TaskList；**不用 TaskOutput**（會把整段 transcript 倒進大腦 context），進度等完成通知或 SendMessage 問。
- **同時上限**按「大腦要不要逐個親驗」分（真瓶頸是大腦串行驗收）：要逐個親驗（實作工人）**5**，隊列積壓就降；不必逐個親驗（探路／掃描／文件）**8**；動用 chrome-devtools MCP 的 agent **同時 1**（共用選頁指標）。
- **探路要不要派**：改動面 ≤3 檔、本 session 已讀過相關碼、或單一 grep 可得答案 → **大腦直讀**（片段形式，證據卡格式同 agent 檔）；跨模組呼叫鏈、不熟的 repo、要枚舉多處消費者 → 派 **scout-read**（取值）／**scout-trace**（判讀）。派了的報告仍是線索不是事實，brief 引用前只驗它引用的 `檔案:行號`。**有 graft 圖的 repo 探路一律先查圖**（`graft callers`／`graft grep`／`graft skeleton`，見 /graft）——「枚舉多處消費者」不再是派 scout-read 的理由；派 scout-trace 時把 graft 輸出附進 prompt。
- **未動工即死**：背景具名工人零 commit、inbox 未讀，同工程累計 ≥2 次 → 視同派工基礎設施異常，停止再派背景工人，改同步派工或大腦親實作，不第三次重試。
- **cmux pane 紀律（pane 操作唯一 source）**：pane 至多一個（Mike 點名的具名 teammate），**不跑任何 `resize-pane`**。指令全用 `"$CMUX_BUNDLED_CLI_PATH"`，非 cmux 環境跳過；幾何事實一律取 `list-panes --json` 的 `pixel_frame`（`tree` 順序≠畫面順序）。瀏覽器一律是既有 pane 裡的 tab，**永不為瀏覽器搬動任何 pane**（開法見 /browser-tools）。只做兩件事：
  1. **焦點拉回主 pane**：每次開／關 teammate pane、開瀏覽器 tab 之後 `focus-pane --pane <主pane>`（`identify | jq -r .caller.pane_ref` 取 ref）；開瀏覽器 tab 一律帶 `--focus false`。
  2. **清殘殼**：**TaskStop 不保證自動關 pane**——收工後 `list-panes --json` 盤點，殘留用 `close-surface --surface <ref>` 清；大腦自己開的瀏覽器 tab 同樣要清。清完焦點拉回主 pane。
- **收工**：subagent 做完自行結束。有派具名 teammate 時驗收後用 **TaskStop**（吃工人名字）收掉，盤點讀 `~/.claude/teams/session-<id>/config.json`、進度用 SendMessage 問（TaskList 看不到具名工人）。
- **done ≠ done**：工人回報後大腦必親自抽查＋親跑證據（/verify）。
- **退件回饋迴路**：驗收不符或 reviewer 打回 → memory `rejection-log` 記一行（任務、原因、家族）；同家族累積成 pattern → 修規則源頭，修完刪記錄。**修法往下推**：依序考慮結構（讓錯寫不出來）→ 型別 → lint／hook → 測試 → 文字規則，前四層都不可行才寫文字；機械層要附「舊寫法會紅」的證據。

## 領域插件

- Go：brief 紀律欄引 /tdd；碰 schema 觸發 db-reviewer。
- Vue：brief 紀律欄引 /vue-dev、/vue-ui-patterns（不寫測試檔，詳見 /vue-dev）。
- 驗收證據不在此重抄——唯一依據全域「改動面 × 驗證義務」矩陣（棧別具體指令住在 /tdd、/vue-dev）。

## 跳線

- 途中冒出未決技術選型 → 宣告進入「先解決策與拆波」段，解完再回來拆工。
- 發現根因不明的壞行為 → 宣告轉 /diagnose。
- 發現其實極簡單 → **先問 Mike** 才降 /direct（降級不得自主）。
- 要中途暫停 / 交接 → /wip 收斂。

## 回報格式（五點）

1. 改了什麼 2. 為什麼 3. 影響面 4. 驗證證據（測試輸出、diff stat）5. 還可以做什麼（不擅自執行）。
   答案先行、次要問題只在第 5 點列一行、多波任務帶進度重述（N 波完成 M）；解決策段另回報 decision 清單現況（已解 / 尚未明朗）。

**影響面（第 3 點）的紀律**：寫「改 A 會導致 B」之前把 B 那段程式碼讀到底（守衛條件、early return、迴圈取的是哪一層）——grep 到欄位被讀只證明被讀，不證明在哪個分支對誰生效；先搜同專案有沒有人論證過同一件事；「完全相同／不變」要帶值域條件；影響面宣稱在 brief 裡標成待驗假設交 reviewer 查證。錯的影響面會寫進 commit message 變成下一個人的錯誤前提。
