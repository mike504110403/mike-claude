---
name: browser-tools
description: 瀏覽器與桌面自動化工具選擇的唯一 source（playwright-cli／Playwright MCP／chrome-devtools MCP／T3 內嵌瀏覽器（preview）／Computer Use 原生 app 代操）。/auto-e2e、/work、/local-stack 涉及瀏覽器時引用；大腦要開瀏覽器給 Mike 看、或選自動化工具時載入。
---

# /browser-tools — 瀏覽器工具鏈

三件自動化工具：**playwright-cli**（shell 指令、低 token、具名 session 可並行）、**Playwright MCP**（accessibility snapshot，探索用）、**chrome-devtools MCP**（僅剩效能診斷：performance trace／lighthouse／heap snapshot，同時 1 個 agent）；另一件**展示窗口**：**T3 內嵌瀏覽器**（給 Mike 看與手測，不是 agent 驅動工具）。

## 選擇規則

- **預設 playwright-cli**：流程已知、要寫成可重跑的 test、CI 會執行、單純跑一次表單／頁面驗證。
- **改用 Playwright MCP**：不確定頁面結構、要來回試探元素、需要完整 accessibility tree 做 self-healing 或跨步驟 diff。探索完把步驟收斂回 playwright-cli script 或 Playwright Test，探索 session 不長期跑。專案停用了 Playwright MCP 就退回 `playwright-cli snapshot`。
- 判斷不出 → 先 `playwright-cli snapshot` 看一次結構，真的需要即時推理再切 MCP。
- **截圖一律存檔、不進大腦 context**（全域 CLAUDE.md「判斷原則」）：存檔後交 subagent 判讀。
- **大腦不呼叫 `playwright-cli show --annotate`**——標註截圖會直接回傳呼叫者，繞過上一條。要 UI 回饋：**請 Mike 給截圖檔案路徑**。不改派 subagent 跑它（互動式，要 Mike 在瀏覽器上畫框，subagent 背景跑 Mike 不會知道）。
- 測試帳號／登入 session：一律用獨立測試帳號的 storage state（`state-save`／`state-load`），不用 persistent profile 殘留登入態。
- 多 agent 並行各用具名 session（`playwright-cli -s=<agent名>`），不共用預設 session。
- **非瀏覽器原生 app、或 Playwright 流程被原生對話框（檔案選擇器、macOS 權限提示）擋住 → Computer Use**（cmux 退役後 `cmux-cua` 已未掛載：要用先問 Mike），細則見下節；瀏覽器內的事永遠不用它。

## T3 內嵌瀏覽器

定位＝Mike 手測入口；/local-stack 起棧就緒後、/auto-e2e 開跑前，自動把地端前端 URL 開進 T3 內嵌瀏覽器，不叫 Mike 自己開瀏覽器：

- 開法：T3 的 MCP 工具 `preview_open`（先用 ToolSearch 載入 `mcp__t3-code__preview_open` 等）；驗證用 `preview_snapshot`。
- 收尾：大腦自己開的 tab，回覆前用 `t3_preview_close` 關掉；Mike 要留著看的除外。
- 非 T3 環境（沒有這些工具）跳過、退回回報 URL。

## Computer Use

定位＝桌面原生 app 的一次性代操，不是測試工具。流程：`start_session` → `launch_app` → `get_window_state`（`include_screenshot:false`）→ element index 操作 → 再 `get_window_state` 驗證 → `end_session`。

- **只用於**：Xcode／TestFlight／系統設定／Finder／DBeaver 等原生 app，或接手 Playwright 跑到一半的原生對話框。前端驗收、e2e、需測試帳號隔離的流程一律不用（跑在 Mike 的真實登入態上，按送出＝真的改資料）。
- **禁用它的 `page` 工具**（CDP 驅動瀏覽器 tab，與 playwright-cli 重疊且無腳本沉澱）；瀏覽器回 /browser-tools 上方規則。
- 驗證優先 AX tree（`get_window_state` 帶 `query` 與 `max_elements` 縮量）；鍵盤輸入回 `unverifiable` 時才截圖，截圖走 `screenshot_out_file` 落磁碟交 subagent 判讀（約 30K token／張），大腦不 Read。
- 已知雷：目標視窗不在目前 Space 時 AX tree 只回選單列、抓不到視窗內容，改鍵盤輸入＋截圖，或 `delivery_mode:"foreground"` 短暫拉前景。
- 多 agent 並行各用自己的 `session` id，`launch_app` 帶 `creates_new_application_instance:true`；仍共用同一桌面，foreground fallback 會互搶焦點，並行上限視為 1。

