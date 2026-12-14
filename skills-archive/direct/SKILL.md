---
name: direct
description: 直改 lane：單一意圖、技術路線清楚、單 repo、約 ≤12 檔。大腦在需求 worktree 直接改＋親驗＋review，不寫 brief、不派工。改欄位、調參數、改文案、已知修法的 bug、中型單線修改屬之（硬排除清單見全域不變式）。
---

# /direct — 直改

## 入選標準（全部成立才進）

- 單一意圖：一句話講得完要做什麼，不含第二件事
- 技術路線清楚，不需要探索或選型
- 單 repo；預估改動 ≤12 檔

## 硬排除

依全域 CLAUDE.md 不變式的硬排除清單，命中一律至少 /dispatch。

## 流程

1. **宣告**：第一句「走 /direct，因為…；改動面：後端／前端／前後端」。驗證義務照全域「改動面 × 驗證義務」矩陣，不在此重抄。
2. 依 /feature-flow 階段一開需求 worktree（主 checkout 不直改），大腦在需求 worktree 裡**直接改**（不寫 brief、不派工）。
3. **自驗**（review 與 commit 之前）：走 /verify 的直改裁剪（自我 diff 過範圍＋照改動面矩陣親跑證據，附實際輸出；repo 有 `verify.json` 時 `verify-run` 見 /verify 第 4 步），再跑 `~/.claude/bin/diff-surface --repo <worktree realpath> --base <切自的 commit> --include-worktree --record`（含未 commit 改動；每個需求開審前跑一次；修復輪重派 reviewer 前一律再跑一次，確認 reviewer 組合與 `lane 下限` 沒變（修復輪新命中 migration、認證、金流等類別要加派對應 reviewer、必要時升級 lane））。`lane 下限` 高於 /direct → 當下依下方跳線宣告升級（邊界卡在升級後出）。
4. **Review**：符合 /review-chain「/direct ≤3 檔例外」的條件 → 照該例外；其餘走 /review-chain，reviewer 以第 3 步清單為準（對照物 = 宣告文擴寫的任務描述；打回修完重跑全鏈）。
5. 改動涉及 API 且專案有 `bruno/` → 照跑 /bruno-sync。
6. Commit 後停下。

## 領域插件

驗收證據不在此重抄——唯一依據全域「改動面 × 驗證義務」矩陣（棧別具體指令住在 /tdd、/vue-dev）。

## 跳線

- 改到第 13 個檔案、冒出第二條意圖、或冒出未決技術選型 → **停手**、宣告「升級 /dispatch，因為…」、帶著已知情報走（選型先走其「先解決策與拆波」段）。
- 改的過程發現行為壞掉但根因不明 → 宣告轉 /diagnose。
- 升級跳線自主宣告即跳；本 lane 無降級問題。

## 回報格式（一段式）

一段話講完：改了什麼＋為什麼＋證據（測試/typecheck/實測輸出摘要）；走 review chain 時另附一行結論（誰審過、結果）。順路發現的範圍外問題列一行「要不要處理？」。
