---
name: push
description: 把本地累積成果推上 remote 的收尾流程：盤點 → 授權 → push → ls-remote 驗證；雙站公司 repo 分「上測試站」「上正式站」兩段。Mike 說「推」「上線」「push」時使用。
---

# /push — push 前批次收尾

推到正式分支（`~/.claude/hooks/prod_targets.json` 列的分支）是全域規則裡唯一必經 Mike 明確授權的動作；其他分支證據齊由大腦直接推。

## 公司 repo（`~/.claude/hooks/branch_policy.json` 內為雙站；單站見 /feature-flow「公司 repo（單站）」）

對應 /feature-flow「公司 repo（雙站）」各段的 push 形狀；`-o` 只收 `merge_request.create`、`merge_request.target=<P>`（不用 `merge_request.remove_source_branch`）。

- **上測試站**：
  - 功能分支：`git -C <主checkout> push origin feature/<slug>:feature/<slug> -o merge_request.create -o merge_request.target=<P>`（`<hash>:` 推新分支 git 要完整 refname，`refs/heads/` 形狀又會被閘門判成正式路徑）。輸出沒有 GitLab 回的 merge request 連結（例：分支早已推過）→ 回報 Mike 到 GitLab 開。
  - T：照下方流程推，單站沒有這步。
- **上正式站**：`git -C <主checkout> push origin release/prod-YYYY-MM-DD.N:release/prod-YYYY-MM-DD.N -o merge_request.create -o merge_request.target=<P>` 開總發版 MR；沒有 MR 連結同上回報。
- **上線後收尾**：
  - tag：一律 `git -C <主checkout> push origin refs/tags/prod-YYYY-MM-DD.N:refs/tags/prod-YYYY-MM-DD.N`（閘門只收這個形狀）。合格 tag（annotated、已在 remote 的 P 上）自動放行。
  - 遠端分支刪除：`git -C <主checkout> push origin --delete feature/<a>`，一條指令一個分支，release 分支同樣處理；閘門放行已合進 P、且遠端仍停在本地追蹤那顆的 `feature/*`、`release/*`、`hotfix/*`。
  - 兩者被擋 → 回報 Mike，由 Mike `!` 執行（刪除的拒絕原因是「遠端已沒有」→ GitLab 已代刪，跳過）；單站公司 repo 不在 `branch_policy.json`，閘門不認得它的 P，兩者一律由 Mike `!`。
- 盤點時另列待上線清單（取法見 /release-summary 盤點第 2 步）。

## 流程

1. **盤點**：`~/.claude/bin/push-plan snapshot --repo <主checkout> --branch <分支>` 列出即將推上去的 commit 並存快照（最後一行是建議的 push 指令，以 hash 為 src），逐條附一句改動摘要，回報 Mike；含前端需求 ≥2 個時附一句組合態加測提醒。快照＝Mike 看過的凍結內容：步驟 4 由大腦親跑 `push-plan check` 比對，快照後分支又前進 → **把差異回報 Mike、經同意才重跑 snapshot**，不得自行重拍快照繞過。
2. **發現問題** → 依分流開 /diagnose 或 /direct 修復，修完回到步驟 1 重新盤點。
3. **push 前置 gate**：
   - **每個要推的分支，推前在本地 build＋test 過**（`go build ./...`＋全套測試綠）——合併/解衝突後沒 build 就推是 CI 掛掉與壞版本上遠端的直接根因。
   - **/dispatch（含 /diagnose 轉派工）、或含 migration 的改動**：push 前必起 **/local-stack** 完整測過——宣告檔含 `prod_data` 的專案（如彩票）即以 prod 副本起棧，等同上線彩排；彩排不過不推。
   - **push 證據**：非正式分支由大腦直接跑（hook 驗證據齊才放行）；正式分支由大腦跑後走問卷核准（經 hook），或由 Mike 以 `!` 執行（不經 hook）；都由大腦在推之前親跑 `gate-evidence check` 驗（步驟 4）。/local-stack 通過後 `~/.claude/bin/gate-evidence record --repo <主checkout> --kind local-stack --note '<結論>'`；`nginx -t` 通過後同上 `--kind nginx-test`。migration 檔要 `db-review`（專案有 `.claude/localstack.json` 才另要 `local-stack`），nginx 檔要 `code-review`＋`nginx-test`；`stage: mvp` 專案不驗。
   - **缺證據 → 補證據，不得繞過**（改 ref、拆批推都算繞過）。`~/.claude/bin/gate-evidence waive --repo <主checkout> --reason '<理由>'` 只有 Mike 裁示才用，由 Mike `!` 執行或問卷核准（hook 一律 deny，reason 附核准題目）。`check` exit 2（無法判定）→ 把輸出回報 Mike 決定，不推。
   - **大腦只跑快照的 push 指令**：hook 只放行單段 `[cd X && ]git -C <主checkout> push <remote> <hash>:<分支>` 推到非正式分支且證據齊（證據缺 deny、不可核准）；正式分支與其他形狀（裸 push、無冒號、多 refspec、帶選項、前後有其他段）一律 deny，只有證據齊且快照一致時 reason 才附核准題目，其餘不可核准；reason 附的閘門判定只是參考（hook 有 6 秒預算，逾時標「無法判定」），以大腦親跑的 `check` 為準。
   - push 指令判定的漏抓見 `hooks/bash_guard.py` 檔頭（通用「已知漏抓」段）；證據比對的已知限制見 `bin/gate-evidence` 檔頭；push 一律單純形式、單獨一次呼叫。
4. **Mike 說「推」**→ 非正式分支：大腦只跑 `~/.claude/bin/gate-evidence check --repo <主checkout> --ref <hash> --remote <remote>`，exit 0 就跑 `git -C <主checkout> push <remote> <hash>:<分支>`，hook 證據齊直接放行。正式分支：大腦跑 `gate-evidence check` 加 `~/.claude/bin/push-plan check --repo <主checkout> --branch <分支> --remote <remote> --src <hash>`，兩者 exit 0 才跑步驟 1 snapshot 印出的快照 hash 指令 `git -C <主checkout> push <remote> <hash>:<分支>`；被 deny，取 reason 最後附的核准題目 → 原封不動用 AskUserQuestion 問（一題、單選、header `核准`，選項「放行」「不放行」）→ Mike 選放行後 10 分鐘內原樣重跑同一個 Bash 呼叫（`description`、`timeout` 一字不差）；Mike 也可自己以 `!` 執行同一指令。任一不過不推，回報原因。推完大腦跑 `git ls-remote` 比對 hash 驗證落地。feature 分支只有公司 repo 推（形狀見上），個人 repo 與 `~/.claude` 永不推。
5. **收尾**：改動涉及 API 且有 `bruno/` → /bruno-sync；順手檢查 wip.md「待 Mike 裁示」區與 `~/.claude/ledgers/` 相關 repo 的標紅既有雷、`~/.claude/proposals/` 未裁的 rules-ttl 提案——人都到場了，把攢的裁決題一次裁掉；順帶核一次**模型重測門檻**（判定與門檻唯一依據全域「模型選配」大腦列，不在此重抄）；`~/.claude/maps/` 有該 repo map 的順帶過一眼「最後核對」戳，明顯過期（落後本批改動）就補 delta。
