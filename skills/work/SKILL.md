---
name: work
description: 工程任務的唯一流程：小改／大改兩級分流、派工（brief 五欄）、驗收（機械證據＋大腦重跑）、審查（只有大改）、收尾。任何改 code、改設定、修 bug、做功能的工程任務都載入它；根因不明的壞行為也從這裡開始（先重現再分級）。
---

# /work — 工程任務

原則：品質靠機械證據（測試、build、`verify-run`、`gate-evidence`）把關，不靠清單；能交給判斷的不寫死。Mike 只在三個時點被打斷：大改計畫卡點頭、說「推上」（低風險試跑免）、不可逆動作（前端版面或互動大改另有地端手測）。點頭後自己做到「做完的樣子」逐條全過；中途只有要改計畫卡內容、本 skill 與它引用的 skill 寫明要停或要問的情況、或守衛要核准才找 Mike，其餘自己決定、最後一起回報。

## 分級

第一句宣告「小改／大改：一句原因；改動面：後端／前端／前後端」。動工前（大改在寫計畫卡前）讀這次要動的模組那一節，先 `grep -n '^## '` 找節、不整檔讀：還沒修的雷 `~/.claude/ledgers/<repo>.md`、業務口徑與已裁示的事 `<主 checkout>/docs/domain.md`；沒有檔就略過。會碰到的雷寫進計畫卡「風險」與 brief。

- **小改**：單一意圖、做法清楚、單一 repo。直接做 → commit → 證據（照「驗收」）→ 收尾。**不派 reviewer。**
- **大改**：其他全部；碰金流、認證、DB migration、守衛、全域配置、nginx 設定、不可逆操作一律大改。動工前給 Mike 計畫卡（＝驗收合約），點頭才做：
  ```
  目標：
  範圍／不做什麼：
  做完的樣子：
  1. <操作或輸入> → <看得到的結果>
  站別：M5／M6｜M8｜兩站（彩票群必填）
  風險：低／高＋原因
  ```
  「做完的樣子」≤7 條，每條都能判是或否；寫不出來就是需求還沒問清楚。風險判準見 /feature-flow「低風險自動上測試站」，判不準寫高；小改在第一句宣告裡寫。
  碰金額、報表、統計口徑時，計畫卡附 2–3 組數字例（輸入 → 預期輸出，手算過）。新功能或改動面含前端：目標欄寫一句使用者流程（從哪進 → 看到什麼 → 下一步），資訊直接呈現，不多一層。
  彩票群的大改另加三項，不確定的跟計畫卡同一則一次問完：
  - 寫計畫卡前跑 `~/.claude/bin/impact-scan scan <slug> --code <函式、常數名> --name <中文顯示名>`（同族變體、簡繁寫法、前端寫死的數字代號各給一個；從別條功能分支切出來的加 `--after <那條的 slug>`），每個命中檔用 `mark` 標「改」或「不改」附原因；計畫卡「範圍」只寫各 repo 改幾個檔與不改的主因。`verify.json` 會核對，沒標、標了改卻沒動到都過不了；小改或沒有共用概念的，需求檔寫一行「影響面：不適用（原因）」。其他專案改共用介面前，用 graft 或 grep 找齊呼叫點再定範圍。
  - 有新頁面或改版面 → 附畫面草圖：照現有頁面的樣式與真實欄位名做成 HTML，用 `html_preview`＋`html_render` 給 Mike 看，含欄位、按鈕、空資料、錯誤狀態；點頭後草圖存 `~/.claude/needs/<slug>.html`，就是畫面的驗收對照，審查時附路徑，收尾跟需求檔一起移。
  - 新增資金或權限功能 → 逐項過 `~/.claude/ledgers/lottery-impact.md`，計畫卡列「要做」與「問 Mike」的項目，加一行「不做」的項目。
- **途中變大**：宣告「轉大改」，補計畫卡等點頭；大改轉小改先問 Mike。可逆的純 UI 呈現取捨大腦先決定、回報時提一句。
- **根因不明**（壞了、錯了、變慢）：先重現、定根因、留回歸測試（先紅後綠），再依大小走小改或大改。重現不了就回報已排除什麼、下一步要什麼證據，不猜修。
- 未上線、無真實用戶、無真實資料的專案走 /mvp。

## 一個需求一個對話（架構試跑，彩票群）

- 需求檔 `~/.claude/needs/<slug>.md`（slug 同功能分支）取代 `wip.md` 的看板行，開工就建、每過一關就更新，寫到新對話讀完能直接接手：狀態、計畫卡原文（「做完的樣子」逐條打勾並附證據）、每個 repo 的分支／切自／worktree／commit、部署前提與順序、驗證債、上測試站後才補的項目（同時補回影響清單）、等 Mike 決定、下一步。其他 skill 說記進或讀 `wip.md` 的，彩票群都指這個檔。
- 檔頭寫 `站別：`（同計畫卡；Mike 問上了沒、缺哪站就跑 `~/.claude/bin/site-lines need <slug>`，不憑記憶答）與三個數字：`點頭：<時間>`（小改記宣告時間）、`上測試站：<時間>`、`打斷：<次數>`（點頭後到上測試站前每次停下等 Mike 記一次並附原因；背景等待不算）。
- 本對話已有需求、Mike 又給另一個獨立需求 → 先建新需求檔記下 Mike 原話，再用 `t3_thread_launch` 開新對話去做，prompt 附需求檔路徑，回覆附連結；不在本對話混做。那則 prompt 是大腦寫的，不算 Mike 點頭或「推上」。同一需求的修正、測試站回饋留在原對話。
- 共用資源先拿 lane 再用（用法見 `~/.claude/bin/lane` 檔頭；合併的見 /feature-flow「上測試站」）。BUSY → 背景跑同一指令加 `--wait 3600`（工具 timeout 給 2 小時）；到期仍 BUSY → 看持有者的需求檔與對話，還在跑就續等，已中斷就回報 Mike，不自己放別人的。
- 地端棧用完就 `/local-stack down` 再 `lane release local-stack`；去等合併的 lane 之前必須已放掉。

## worktree

分支與 worktree 生命週期照 /feature-flow（主 checkout 不切分支、改動都在 worktree、公司 repo 另讀 `~/.claude/skills/feature-flow/company.md`）。

## 派工（大改時由大腦判斷要不要派、派幾個）

- 預設 in-process subagent：Agent 呼叫不帶 `name`、不帶 `isolation`，`description` 寫「任務-角色」；T3 下 `run_in_background: false`，多個工人在同一則訊息並行派。
- 同時最多 5 個實作工人；派前先看該 repo 有沒有未收工的工人（同檔會互踩）。共用元件與它的全部消費者劃給同一個工人；同機多工人錯開 Go 全套件重跑（並行會被 OOM 殺）。派工前親驗 brief 引用的環境前提（DB、容器、服務位址）。
- implementer 用 opus（agent 檔已設）；探路自己讀得到就自己讀，跨模組、要判讀或枚舉多處消費者才派 `scout`，其報告是線索，引用前驗它給的 `檔案:行號`。
- brief 存 `~/.claude/briefs/<slug>.md`，五欄：
  1. **目標**：要達成什麼、為什麼。
  2. **範圍與禁止**：可動的檔、不可動的檔與行為；相關既有雷內聯寫進來（工人看不到 ledger），業務口徑附主 checkout `docs/domain.md` 的絕對路徑與節名。
  3. **工作環境**：worktree 絕對路徑、分支；commit 留在該分支，不 merge、不 push、不切分支、不動 worktree 外目錄。
  4. **驗收標準與要跑的指令**：可執行指令＋預期結果；會起行程、排隊、清理或定時執行的程式，另列「中途被殺」「清理失敗」「重跑」各一條測試；期望值大腦先實跑或手算，並授權工人實測推翻。
  5. **回報格式**：改了什麼（commit hash、`git diff --stat`）、可原樣重跑的指令＋實際輸出、最不確定處。
- 契約寫在派工當下；開工後的補充追加到 brief 檔尾「## 補充」節（工人 commit 前會重讀），中途 SendMessage 工人常讀不到。

## 驗收

- **工人回報的可重跑指令，大腦重跑一次，輸出對得上才算完成。** 另核 `git -C <worktree> rev-parse HEAD` 等於回報的 commit，`git -C <worktree> diff --stat <切自 commit>..HEAD` 沒有越出範圍。驗的是 commit 內容，不是工作區現況。
- 證據依改動面：
  - **後端**：測試＋build。repo 有 `~/.claude/checks/<key>/verify.json` → `~/.claude/bin/verify-run --repo <worktree> --base <切自 commit> --record`（commit 後工作區乾淨時跑，一律背景執行；同 tree 同設定已 PASS 會秒回 `REUSED`：大腦重跑得 `REUSED` 即算對得上、判讀用印 `RECORDED` 那次的表，要自己的表加 `--fresh`），貼結果表與 `RESULT` 行，紅了先看 `FAIL_SUMMARY`（`RESULT ENV`＝環境壞，修環境不改程式），`NEW_FAIL`／`MISSING_ENV`／SKIP 非零逐項判讀；沒有 → 先建（見下方「驗證指令」）。PROJECTS.md 裡「碰到 X 才加跑」的條件指令（如帶 DSN 的整合測試）不在 verify-run 內，命中就另跑。
  - **定點與背景**（repo 有 `~/.claude/checks/<key>/quick.json`）：開發、修正中先跑 `~/.claude/bin/verify-run --repo <worktree> --base <切自 commit> --config ~/.claude/checks/<key>/quick.json`，只測改到的部分、可帶未 commit 改動；定點已綠過一次後再修，前面加 `QUICK_BASE=<上次定點綠的 commit>` 只測之後的改動；它不是證據；`KNOWN_FAIL uncovered <檔>` 是它沒驗到的檔，自己補一個直接相關的測試或留給完整驗收，不必停。定點綠才 commit、把完整驗收放背景，等待時可接不相依的需求：`~/.claude/bin/verify-queue submit --repo <worktree> --base <切自 commit>`，再背景跑 `~/.claude/bin/verify-queue wait <id>`（timeout 給 2 小時；wait 中斷不影響驗收，同一個 id 再 wait）。它驗的是那顆 commit，原 worktree 可繼續改，同分支送出新內容會取代舊的；exit 0 即 `RESULT PASS` 且已記錄、1 是紅、2 是環境或設定壞（先修環境，不算紅）、3 是被取代（等新的那份）或被取消（要驗就重新 submit）；不要 `cd` 進 `~/.claude/verify-queue/trees/`，清理時會結束那裡的行程。submit 說沒列在 `homes.json` → 照上一條直接跑，同 repo 同時只跑一個、跑的期間不動該 worktree；說主場是別台 → 到主場驗。完整驗收紅了自行讀 log 回原 worktree 修 → 定點綠 → 新 commit → 重跑；同一需求的完整驗收連 3 次紅 → 停下回報 Mike（定點紅不計次）。`RESULT PASS` 前不說完成、不派 reviewer、不合併、不推（例外：彩票後端的功能分支不送完整驗收，定點綠就能派 reviewer、推功能分支，符合 /feature-flow「盯 CI」才合進 T；說完成與推 T 要合併版 `RESULT PASS`，見 /feature-flow「上測試站」）。
  - **前端**：`verify-run --record`（typecheck＋lint＋build 都在 verify.json）＋**/auto-e2e 全過並以 `e2e-run` 留紀錄**（/local-stack 起棧；API 指向地端的判準見 /vue-dev；改到畫面而沒有紀錄，合併閘門會擋），過了直接進審查，Mike 在測試站驗收。下列情況 e2e 過了仍先請 **Mike 地端手測**（計畫卡寫低風險的改在測試站手測；最後判成高風險而要等「推上」時，回報註明這幾項還沒手測）：新頁面、版面或操作流程大改；有 e2e 測不到的驗收點（觀感、真機、要真實三方）；沒有測試站的 repo。通知時附測試入口、重點路徑清單與 e2e 沒測到的項目，畫面問題請他給截圖檔案路徑。
  - **前後端**：兩者都要。
- 環境起不來 → 降一階（地端全棧 → 只起後端 → 靜讀＋跨端對照），`e2e-run --waive '<原因>'` 留紀錄，並在 `wip.md` 記驗證債：為何降、替代證據、未驗項目；回報列出每筆 waive。
- **驗證指令只寫在 `verify.json`**，其他文件不抄。repo 還沒有 → 先建：Go 為 `go build ./...`、`go test -v ./...`（SKIP 逐條查缺的環境變數）、`go vet ./...`，有 `.golangci.*` 加 `golangci-lint run`；Vue 為 typecheck、lint、build，加 `e2e_paths`。修 bug 一律留回歸測試（Vue 見 /vue-dev）。
- **CI 與部署檔**（`.gitlab-ci*`、Dockerfile、compose、`deploy/**`、部署腳本）：動手前載入 /gitlab-ci，證據含它的 `ci_check.py check` 結果。
- 驗收指令與 merge 分開下：測試印 FAILED 但 exit 0 時 `&&` 擋不住。

## 審查（只有大改）

- 預設 1 個 `code-reviewer`；碰金流、認證、守衛、secrets 加 `security-reviewer`；碰 schema 或 migration 加 `db-reviewer`；改到 nginx 設定，code-reviewer 的 prompt 加 server_name／upstream／TLS／proxy header／重導迴圈檢查。拿不準命中哪類可跑 `~/.claude/bin/diff-surface --repo <worktree> --base <切自 commit>` 參考。
- 對照物是計畫卡（或 brief）＋實際 diff：prompt 附 worktree 絕對路徑、切自 commit、計畫卡或 brief 原文（彩票群另附 `needs/<slug>.impact.json`，要它抽查「不改」的原因），並寫明「只跑要驗證的具體測試，不跑 router／DB 整合測試，不對測試庫下 SQL」。工作拆在多個 worktree 時寫明另一半在哪、哪些不要報。
- PLAUSIBLE 處置：屬金流、認證、DB、資料遺失類 → 派工人寫失敗測試，紅了打回、綠了結案；其餘降為建議。放行不得用「不影響流程」當理由。
- 改動面含前端：e2e 全過（要地端手測的，Mike 手測過）才派 reviewer。
- 對照「做完的樣子」逐條判過或不過。打回 → 修一輪後 SendMessage 原 reviewer 複審。**修正輪最多 1 輪**；第二次仍有 BLOCKER → 停下回報 Mike，不再重跑；只剩 major → 大腦修掉並自驗，回報列出，不再送審。
- 通過且已 commit 後記 push 閘門證據：db-reviewer 通過 → `~/.claude/bin/gate-evidence record --repo <worktree> --kind db-review --note '<結論>'`；含 nginx 檢查項的 code-reviewer 通過 → 同上 `--kind code-review`。

## 精華陷阱

- 先查證再斷言：鍵名、enum、路徑、行號、型別寫進 brief 或結論前先開檔讀；拿不到證據就標「假設」。
- 指定具體值或語義（0＝未設定、null 語義、欄位形狀）前，沿資料流讀到每個消費端。
- 驗收用的 grep、計數、`-run` 名稱、基線紅清單，先在目標基準實跑一次再寫進判準。
- 每條斷言問一次「bug 存在時它會紅嗎」；改動前就成立、拿常數對常數、輸出重合的都是恆真。
- 本機 `grep` 是 ugrep：多檔搜尋行號會錯，行號以 `sed -n` 為準。
- 前端工具一律專案自身執行檔（`pnpm exec`、`./node_modules/.bin/`），不用裸 `npx`；`vue-tsc` 只出 `TS5xxx`／`TS6504` 時是沒開始檢查。
- 修正輪是新錯高發區：修完對照原始指派逐項勾，不只看被打回那條。
- 範圍、驗收、禁止三欄互相矛盾時，派工前先消掉。

## 收尾

- commit 後停下，push 走 /push；公司 repo 續走 /feature-flow「上測試站」，到等「推上」或低風險自動推完為止。中途暫停或交接 → /wip。
- 動到 API：repo 有 `bruno/` → /bruno-sync；改到前台（用戶端，非管理後台）API 契約，且同群組另有本次未改動的前端 repo 呼叫它 → 產簡潔對接文件 `<群組根>/<slug>-handoff.md`（群組根＝該群組各 repo 的共同上層目錄、不在任何 repo 內；推不出唯一一個就問 Mike），回報附路徑；只動後台 API 不產。
- 知識寫回檔案、不寫進記憶：新確認的業務口徑與 Mike 的裁示 → `<主 checkout>/docs/domain.md` 對應節（附日期）；這次修掉的雷從 `~/.claude/ledgers/<repo>.md` 刪掉（別的 repo 帳本也記了同一顆就一併刪）；途中發現的既有問題不擴大範圍，只有高風險（金流、認證、資料外洩、守衛可繞過）記進該檔對應節並告訴 Mike，其餘在回報提一句。
- 驗收不符或 reviewer 打回 → `~/.claude/projects/-Users-mike/memory/rejection-log.md` 記一行（任務、原因、家族）；同家族重複出現，優先補機械層（hook、lint、測試）而不是加文字。
