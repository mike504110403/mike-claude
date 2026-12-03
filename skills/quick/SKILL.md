---
name: quick
description: 低風險小改 lane：預估 ≤3 檔案、行為變更小、有測試網接住、範圍一眼見底。改欄位、調參數、改文案、已知修法的小 bug 屬之（硬排除清單見全域不變式）。
---

# /quick — 低風險小改

## 入選標準（全部成立才進）

- 預估改動 ≤3 個檔案
- 行為變更小（改欄位、改文案、調參數、小 bug 已知修法）
- 有既有測試 / typecheck 網接得住
- 範圍一眼見底，不需要探索

## 硬排除

依全域 CLAUDE.md 不變式的硬排除清單，命中一律踢去 /feature。

## 流程

1. **宣告**：第一句「走 /quick，因為…；改動面：後端／前端／前後端」。驗證義務照全域「改動面 × 驗證義務」矩陣，不在此重抄。
2. 依 /feature-flow 階段一開需求 worktree（quick 也開——主 checkout 恆 dev 不直改），大腦在需求 worktree 裡**直接改**（不寫 brief、不派工）。
3. **自驗**（review 與 commit 之前）：走 /verify 的直改裁剪（自我 diff 過範圍＋照改動面矩陣親跑證據，附實際輸出；repo 有 `verify.json` 時 `verify-run` 見 /verify 第 4 步），再跑 `~/.claude/bin/diff-surface --repo <worktree realpath> --base <切自的 commit> --include-worktree --record`（含未 commit 改動；每個需求開審前跑一次；修復輪重派 reviewer 前一律再跑一次，確認 reviewer 組合與 `lane 下限` 沒變（修復輪新命中 migration、認證、金流等類別要加派對應 reviewer、必要時升級 lane））。`lane 下限` 高於 /quick → 當下依下方跳線宣告升級（邊界卡在升級後出）。
4. **Review**：照 /review-chain 的「/quick 例外」。
5. 改動涉及 API 且專案有 `bruno/` → 照跑 /bruno-sync。
6. Commit 後停下。

## 領域插件

驗收證據不在此重抄——唯一依據全域「改動面 × 驗證義務」矩陣（棧別具體指令住在 /tdd、/vue-dev）。

## 跳線

- 改到第 4 個檔案、或出現未預期耦合 → **停手**、宣告「升級 /solo（仍單一意圖）或 /feature（需派工／多線），因為…」、帶著已知情報走。
- 改的過程發現行為壞掉但根因不明 → 宣告轉 /bug。
- 升級跳線自主宣告即跳；本 lane 無降級問題。

## 回報格式（一段式）

一段話講完：改了什麼＋為什麼＋證據（測試/typecheck 實際輸出摘要）。不用五點回報。順路發現的範圍外問題列一行「要不要處理？」。
