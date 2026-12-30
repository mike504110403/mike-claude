---
name: ship
description: 在 Mike 明確授權後推送已驗收本地成果，核實遠端 hash 與跨裝置狀態。
---

# ship


公司專案先依 /feature-flow 核實 P、T。單功能（含 hotfix）推送後開或核對指向 P 的 Draft MR，僅供看 diff 與討論，不解除草稿、不按 Merge 或手動鎖。核實本次 SHA 安檢及必要自動作業成功，只有防誤合鎖造成的 Blocked／驚嘆號才可續走測試；缺檢、失敗或未知阻塞停查。正式 MR 禁用 skip ci、ci skip 或 ci.skip。驗收後由發版負責人挑單組 `release/*` 總發版 MR，完整測試與流水線成功才合進 P，不直接推 P。依公告由 GitLab 自動打 Tag、同步回 T（若有）、刪除已上線遠端功能與修補分支並收掉 Draft；核實結果，異常回報，不手動代做。
先盤點 repo 主幹/remote/branch、本地待推 commits、驗收/review、ledger與wip待裁示、未保存工作及原dirty檔。主幹按repo記錄，不硬設dev/main；裁示攢批一次處理，附建議與各選項後果。

未經Mike明確說推不可push；主幹推送前明確問。「推了嗎」只查狀態，已有同一範圍推送授權則不重問。技術sandbox核准不等於人類同意。授權後普通push精確remote/branch，禁止force，再git ls-remote比本地commit hash；一致才宣稱已推。失敗保留logs，不換remote/branch沿用授權。

以全域五點/四狀態（各lane回報例外保留）說明commit、本地合併、push、套用設定。Git pull只更新來源；其他裝置依README安裝器預覽/匯入後才有相同Codex資產，hooks仍需trust。沒有實際部署證據不說已套用。
