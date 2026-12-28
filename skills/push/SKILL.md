---
name: push
description: 把本地累積成果推上 remote 的收尾流程：盤點 → 授權 → push → ls-remote 驗證；公司 repo 只推功能分支與測試站分支（發版由負責人）。Mike 說「推」「推上」「上線」「push」時使用。
---

# /push — push 前批次收尾

何時推由 Mike 決定（說「推」；公司 repo 的測試站說「推上」）；例外只有公司 repo 的功能分支（驗收與審查過就自動推）與彩票低風險需求的測試站分支，條件都在 /feature-flow「上測試站」。推的時候：非正式分支證據齊由大腦直接推；正式分支（`~/.claude/hooks/prod_targets.json` 列的分支）另要 Mike 明確授權。

## 公司 repo（`~/.claude/hooks/branch_policy.json` 內為雙站；單站見 /feature-flow「公司 repo（單站）」）

對應 /feature-flow「公司 repo（雙站）」各段的 push 形狀。推 T 只在 Mike 說「推上」或符合「低風險自動上測試站」後，/feature-flow 上測試站第 7 步的回報即本 skill 的盤點；不推 P、不推 tag、不刪遠端分支（發版由負責人統一做；彩票由大腦代做，合併與 tag 一批核准一次，見 /feature-flow「上正式站」）；Mike 明確要大腦推上線 tag 或刪遠端分支時，大腦跑 `git -C <主checkout> push <remote> refs/tags/<名>:refs/tags/<名>` 或 `… push <remote> --delete <名>`，hook deny 後問卷核准或 Mike `!`（刪正式分支或判不出時只能 Mike `!`）。

- **上測試站**：
  - 功能分支：`git -C <主checkout> push origin <功能分支>:<功能分支>`（佔位符定義見 /feature-flow「公司 repo（雙站）」；`<hash>:` 推新分支 git 要完整 refname，`refs/heads/` 形狀又會被閘門判成正式路徑），推完照 /feature-flow 上測試站第 3 步開 MR 並確認。
  - T：照下方流程推，單站沒有這步。有 verify.json 的 repo，要推的那顆須有 `verify-run --record` 通過紀錄，缺了守衛 deny、不可核准。
- 盤點時另列待上線清單（取法見 /release-summary 盤點第 2 步）。

## 流程

1. **盤點**：`~/.claude/bin/push-plan snapshot --repo <主checkout> --branch <分支>` 列出即將推上去的 commit 並存快照（最後一行是建議的 push 指令，以 hash 為 src），逐條附一句改動摘要，回報 Mike；含前端需求 ≥2 個時附一句組合態加測提醒。正式分支的快照＝Mike 看過的凍結內容：步驟 4 由大腦親跑 `push-plan check` 比對，快照後分支又前進 → **把差異回報 Mike、經同意才重跑 snapshot**，不得自行重拍快照繞過。
2. **發現問題** → 走 /work 修復，修完回到步驟 1 重新盤點。
3. **push 前置 gate**：
   - **每個要推的分支，推前在本地 build＋test 過**（`go build ./...`＋全套測試綠；功能分支照 /feature-flow「上測試站」的例外：彩票後端只要基本驗收、小改只驗合併版的以 T 為準；T 一律全套）——合併/解衝突後沒 build 就推是 CI 掛掉與壞版本上遠端的直接根因。
   - **大改、或含 migration 的改動**：push 前必起 **/local-stack** 完整測過——宣告檔含 `prod_data` 的專案（如彩票）即以 prod 副本起棧，等同上線彩排；彩排不過不推。
   - **push 證據**：非正式分支由大腦直接跑（hook 驗證據齊才放行）；正式分支由大腦跑後走問卷核准（經 hook），或由 Mike 以 `!` 執行（不經 hook）；都由大腦在推之前親跑 `gate-evidence check` 驗（步驟 4）。/local-stack 通過後 `~/.claude/bin/gate-evidence record --repo <主checkout> --kind local-stack --note '<結論>'`；`nginx -t` 通過後同上 `--kind nginx-test`。migration 檔要 `db-review`（專案有 `.claude/localstack.json` 才另要 `local-stack`），nginx 檔要 `code-review`＋`nginx-test`；`stage: mvp` 專案不驗。
   - **缺證據 → 補證據，不得繞過**（改 ref、拆批推都算繞過）。`~/.claude/bin/gate-evidence waive --repo <主checkout> --reason '<理由>'` 只有 Mike 裁示才用，由 Mike `!` 執行或問卷核准（hook 一律 deny，reason 附核准題目）。`check` exit 2（無法判定）→ 把輸出回報 Mike 決定，不推。
   - **大腦只跑快照的 push 指令**：hook 只放行單段 `[cd X && ]git -C <主checkout> push <remote> <hash>:<分支>` 推到非正式分支且證據齊（證據缺 deny、不可核准）；正式分支與其他形狀（裸 push、無冒號、多 refspec、帶選項、前後有其他段）一律 deny，只有證據齊且快照一致時 reason 才附核准題目，其餘不可核准；reason 附的閘門判定只是參考（hook 有 6 秒預算，逾時標「無法判定」），以大腦親跑的 `check` 為準。
   - push 指令判定的漏抓見 `hooks/bash_guard.py` 檔頭（通用「已知漏抓」段）；證據比對的已知限制見 `bin/gate-evidence` 檔頭；push 一律單純形式、單獨一次呼叫。
4. **推**：非正式分支由大腦直接推（T 等「推上」或符合低風險自動）——只跑 `~/.claude/bin/gate-evidence check --repo <主checkout> --ref <hash> --remote <remote>`，exit 0 就跑 `git -C <主checkout> push <remote> <hash>:<分支>`，hook 證據齊直接放行。正式分支（Mike 授權後）：大腦跑 `gate-evidence check` 加 `~/.claude/bin/push-plan check --repo <主checkout> --branch <分支> --remote <remote> --src <hash>`，兩者 exit 0 才跑步驟 1 snapshot 印出的快照 hash 指令 `git -C <主checkout> push <remote> <hash>:<分支>`；被 deny，取 reason 最後附的核准題目 → 原封不動用 AskUserQuestion 問（一題、單選、header `核准`，選項「放行」「不放行」）→ Mike 選放行後 10 分鐘內原樣重跑同一個 Bash 呼叫（`description`、`timeout` 一字不差）；Mike 也可自己以 `!` 執行同一指令。任一不過不推，回報原因。推完大腦跑 `git ls-remote` 比對 hash 驗證落地。feature 分支只有公司 repo 推（形狀見上），個人 repo 與 `~/.claude` 永不推。
5. **收尾**：本批推前由本大腦起過 /local-stack、還沒停掉的 → ls-remote 驗證後先 `/local-stack status` 列出要停的服務（已全停就略過）、再 `/local-stack down`，回報列出停掉的服務（功能分支自動推不停）；順手檢查 wip.md「等 Mike 決定」與 `~/.claude/ledgers/` 相關 repo 的高風險既有雷——人都到場了，把攢的裁決題一次裁掉；`~/.claude/proposals/` 的 rules-ttl 提案只在 Mike 問「還有什麼可以優化」時才看；`~/.claude/maps/` 有該 repo map 的順帶過一眼「最後核對」戳，明顯過期（落後本批改動）就補 delta。
