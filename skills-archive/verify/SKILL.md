---
name: verify
description: done≠done 驗收積木：工人回報後大腦親驗的固定步驟＋依改動面的可執行證據要求。所有 lane 的驗收（/direct 的自驗、/dispatch 與 /diagnose 的工人驗收）一律走這裡。
---

# /verify — done ≠ done 驗收

> /mvp 專案不適用本積木：驗收與畢業總審以 /mvp 為準。

工人的回報只是宣稱，驗收看的是**檔案實況與 commit 內容**。

## 派工 lane（/dispatch、/diagnose 大修）四步

0. **（多需求／多波並行時）先查看板**：wip.md 有看板就先查——本次驗的是哪個需求、哪條分支、對照哪份 brief，不憑腦中狀態。單需求無看板則略過。
1. **確認 commit 存在**：`git -C <worktree> log --oneline -5`。要驗的是「即將被合併的那個 commit 裡有什麼」——用 `git show <branch>:<path>` 或 `git diff <base>..<branch>`，**不要 grep worktree 現況**（工作目錄可能有未 commit 的內容，合併進去的分支不含它）。
2. **範圍對帳**：`~/.claude/bin/diff-surface --repo <worktree> --base <切自的 commit> --scope-from <brief.md>` 的「範圍對照」——越界檔（scope creep）與未動的範圍項都要追；brief 沒存成檔或印「未做對照」時，退回 `git diff --stat` 對 brief 範圍欄人工對。
3. **抽讀關鍵檔**：不信回報宣稱的規格版本，以 commit 內容為準。
4. **可執行證據**：跑什麼**唯一依據全域 CLAUDE.md「改動面 × 驗證義務」矩陣**（本檔不重抄，防漂移）。
   - **派工 lane、repo 有 `~/.claude/checks/<key>/verify.json` → 不重跑整套**：工人回報須附整套驗收的實際輸出（每支 exit code 與總結行），未附視同未完成。大腦只抽查兩件事：(a) 用 `verify-run --repo <worktree> --base <切自的 commit> --only <相關 name>` 重跑與本次改動直接相關的項目（env 注入與 MISSING_ENV 掃描才會生效；不要直接跑 `go test` 抽查，DSN 類會靜默 SKIP）；(b) `git -C <worktree> rev-parse HEAD` 等於工人附的 commit hash。整套由合併閘門（/feature-flow 階段四第 3 步 `verify-run --record`）負責。
   - **派工 lane 但 repo 沒有 verify.json**：合併閘門不會跑，大腦照下方形式親跑整套（並補一份 verify.json，之後就適用上一條）。
   - **合併後重驗**（/feature-flow 階段四第 5 步）一律跑整套。
   - 直改 lane（沒有工人）、沒有 verify.json 的派工 lane、合併後重驗，指令形式如下：
     - repo 有 `~/.claude/checks/<key>/verify.json` → 一律 `~/.claude/bin/verify-run --repo <worktree> --base <切自的 commit>`（MISSING_ENV 只在帶 `--base` 時掃描），貼結果表與 `RESULT` 行；`NEW_FAIL`、`UNPARSED_FAIL`、`NO_VERBOSE`、`MISSING_ENV` 逐行讀（旗標語意見 `verify-run --help`）。結果表 `SKIP` 欄非零 → 判讀該保證是否真的被驗到（依 VERIFICATION-TRAPS「SKIP 也是綠」），在回報明寫；kind go 的 SKIP 預設阻擋（`SKIP_FAIL`，已裁定的合法 SKIP 登記於 `skip_allow`），generic 不適用。基線本來就紅時加 `--baseline-ref <base ref>` 只讓「base 沒有的新增失敗」算 NEW（不可吸收項照擋；不可搭 `--record`，合併閘門紀錄仍須全吸收）；用 `--baseline-ref` 時，結果表前的 `BASELINE <commit> <ref>` 行要連同結果表一起貼，才分辨得出這是基線版 PASS。
     - 沒有 → 沿用 ~/.claude/PROJECTS.md「驗證指令與已知基線」表，並在首次驗證時補一份 verify.json（格式看 `verify-run --help`）。
     - PROJECTS.md 該 repo 條目中**依改動路徑條件執行**的指令（如「碰到 X 才加跑 Y」）verify.json 表達不了，有 verify.json 時仍照條目另跑。
   - **基線只決定歸屬、不決定豁免**：`known_fail` 吸收的基線紅照列順路發現，新增紅才擋驗收。
   - **截圖類證據不 Read 進大腦 context**：工人／reviewer 附的截圖存檔即可，判讀交 subagent 回報結論（唯一依據全域「Context 預算紀律」截圖列）。
   - 帶變異證明的：抽查時**選工人沒做過的變異**、用「最自然的犯錯寫法」（不含配合測試的附加行；工人的變異體若自帶配合測試的改動，重做），一律用 `~/.claude/bin/mutate --file <檔> --sed '<替換式>' --test '<測試指令>' [--cwd <目錄>]` 一鍵跑完「備份→套變異→印 diff→跑測試→還原」（單條模式 exit 0＝紅（防護有效）、4＝變異存活、3＝沒套上或編譯失敗（印 `COMPILE_RED`，不算紅）；批次模式見 `bin/mutate` 檔頭）。腳本不可用時手工循環仍守：diff 非空、非全註解、用 cp 備份還原而非 `git checkout --`。批次：`bash ~/.claude/bin/mutate --batch <brief>.mutations [--cwd <目錄>]`，結果表與逐條 log 落 `--out`（預設 `<清單檔所在目錄>/mutate-out/`）；大腦抽查仍用單條模式。
   - **抽查變異前先獨佔 worktree**：工人還在跑時，先 SendMessage 叫停它的任何變異／編輯並等回覆確認，或用 `git -C <worktree> worktree add --detach <scratchpad>/vfy-<slug> <commit>` 開一份副本在副本上跑——兩個 mutate 的備份／還原交錯會產生假綠，並把變異殘留在檔案裡。reviewer 讀檔期間同樣不在原 worktree 跑變異。
   - **多工人同時待驗**：編譯級證據可 `run_in_background` 同時發起（同時最多 3 條，RAM 考量）——背景平行只重疊等待，**merge／進下一站前必須逐一讀回每個背景任務的完整輸出**，不看 exit code（下方 gate 紀律的 FAILED-but-exit-0 實例同樣適用）。

## 抽查深化

- **宣稱 vs 斷言對帳**：帶具名測試清單的交付，抽一條問「名稱宣稱的失效模式發生時，這個測試會紅嗎」；參數化測試檢查參數真的進入被測呼叫（迴圈變數沒人消費＝N 次跑同一份碼）。
- **「照搬／沿用」宣稱逐行對照參照物**：殘留的舊碼行為最容易躲在「沿用」裡。
- **修正輪多項指派**：驗收拿**派工訊息**當 checklist 對 diff 勾稽，不拿工人自己的對照表當底（工人只對照自己記得的清單）；要求工人回報開頭原樣複列全部指派項、逐條標狀態。
- **接手他人未完成工作**：把「既有註解宣稱的保證」列為待驗項逐條驗，不只跑 build/test。
- **跨交付物時序**：多工人交付疊起來的部署劇本，照 runbook 桌面推演走一遍——單件驗收擋不住「各自正確、疊起來必炸」。
- **oracle 正確性不能靠變異**：變異只證明「測試釘住了公式」，不證明「公式是對的」——用真實輸入形狀的實例手算對一次。

## 直改 lane（/direct）裁剪

沒有工人回報，1-3 免；自我 `git diff` 過一眼範圍 ＋ 執行第 4 步親跑證據。未 commit 時 `--base` 只掃已 commit 範圍，MISSING_ENV 不會掃到未 commit 的改動——直改 lane 人工核對相關測試的 env。

## 操作紀律

- **gate 指令不鏈複合指令**：「跑測試 → merge」分開下、看完結果再走——測試印 FAILED 但 exit 0 時 `&&` 擋不住。
- git 一律 `git -C <絕對路徑>` 顯式指路徑。
- 不符 → 重寫 brief 重派，並記退件（全域退件迴饋迴路：memory/rejection-log 一行）。

## 通過之後

派工 lane → 呼叫 /review-chain；直改 /direct → 呼叫 /review-chain（符合其「/direct ≤3 檔例外」者照該例外），之後收尾。
