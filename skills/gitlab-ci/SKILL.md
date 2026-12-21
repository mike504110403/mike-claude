---
name: gitlab-ci
description: 團隊 GitLab CI/CD 規範與唯讀檢查腳本：環境隔離、金鑰安全、部署觸發條件、部署結果判定。新增或修改 .gitlab-ci.yml、.gitlab-ci/**、共用 CI 模板、Dockerfile、compose 檔、deploy/** 或 build／deploy／release／rollback 腳本之前載入；查 pipeline 或部署是否成功時也用。
---

# /gitlab-ci — 團隊 CI/CD 規範

適用檔案：`.gitlab-ci.yml`、`.gitlab-ci/**`、include 與共用模板、Dockerfile、compose 檔、`deploy/**`、build／deploy／release／rollback 腳本。動手前先讀完本檔；既有違規只在本次需求範圍內修，其餘列進回報。

## 規則

**環境隔離**
- 正式部署必須宣告 `environment`，沿用專案既有名稱；多站點、多主機、多服務依實際部署目標分開。`prod`、`production`、`prod/*` 是不同範圍，不互相代替。
- build、lint、test、type-check、MR 驗證不得宣告正式環境，也不得依賴正式金鑰；不為了拿變數把一般工作標成正式環境。
- 測試站與正式站分開，不共用部署權限。
- 要正式權限的查詢、驗證用 `environment.action: prepare`／`verify`／`access`；真的會改變正式站的部署與回滾才用預設的 `start`。

**變數與金鑰**
- 同名變數可能在多層都有。用部署金鑰之前核對 Project／Group／Instance 哪一層生效、Environment Scope、分支或 Tag 是否受保護。公司變數放在哪一層見 `~/.claude/ledgers/company-gitlab.md`。
- CI 失敗不得靠取消 Protected、擴大 Scope 或改分支保護解決；範圍調整交運維。
- 金鑰、密碼、Token 不進程式碼、Git、Image、Artifact、Cache、日誌；驗證變數只查有沒有值，不印內容。
- 不在全域 `before_script`、`default` 或共用模板無條件載入部署金鑰；建置要用的非機密設定獨立管理。

**流程與效率**
- 維持正式部署的人工按下與審核；不得為了變綠取消測試、降低限制或繞過審批。分支與發版授權照專案既有規則。
- 同一環境的部署用 `resource_group` 排隊。過時的 build、test 可設 `interruptible: true`，正式部署不可中斷。
- 用 `rules:changes` 時，共用程式、lockfile、Dockerfile、建置腳本、CI 設定都要算進影響範圍。有依賴用 `needs`，獨立工作平行跑，沿用快取與既有產物。
- 不得用本機測試通過當理由省略正式必要檢查；金流、權限、資料安全、不可逆操作的驗證不因求快而省。

## 必跑檢查

腳本與本檔同目錄，唯讀、不連網、不執行專案程式：

```sh
python3 <本 skill 目錄>/scripts/ci_check.py check --repo <worktree 絕對路徑> --base <切自 commit>
```

正式與測試分支取自 `~/.claude/hooks/branch_policy.json`；查不到就用 `--prod`、`--test` 明確指定，不猜；真的沒有測試分支才加 `--no-test`。Windows 用 `python`。多站點專案可用 `--targets <JSON>` 登記「工作名稱 → 環境名稱」。

| 結果 | 意思 |
|---|---|
| `PASS`（0） | 腳本認得的寫法沒有違規，不代表合規；`MANUAL` 各項和下方「已知漏判」仍要人核對 |
| `FAIL`（1） | 有違規，先修 |
| `CANNOT_CHECK`（2） | 沒檢查成或讀不懂輸入，不算通過 |
| `INCOMPLETE`（3） | 有外部或條件式 include、子 pipeline、看不到值的條件，或沒給測試分支；展開後逐項核對，不算通過 |

- 腳本已模擬推送（功能、測試、正式、hotfix／release 等常見名稱、設定檔寫到的分支）、MR、Tag、手動、排程與 trigger／api 觸發，並核對 `needs`、`stage`、`extends`、`!reference`、本地 include、`parallel:matrix`。`(既有)` 是這次之前就有的問題。
- 不能確定無害的盡量列 `MANUAL`，但有漏；`unclassified-job` 是認不出是不是部署的工作，要讀它的腳本。
- **已知漏判**（會 `PASS` 且沒有提示，每次自己讀設定檔核對）：
  - 只在 Tag 或 release／hotfix 分支跑的部署，宣告成測試站或不存在的環境。
  - build 工作直接寫正式儲存空間（例：`aws s3 sync dist s3://prod-site`）。
  - build、test 用到名稱含正式字樣但不像金鑰的變數（`$KUBE_CONFIG_PROD`、`$PROD_DATABASE_URL`），或不寫 `$` 就傳入（`docker run -e NAME`、`--build-arg NAME`、`--secret env=NAME`、`secrets:`）。
  - 分支樣式除了正式分支還對得上別的分支（`/prod/`、`/^prod$|^staging$/`、`/^(prod|uat-.*)$/`）。
  - 名稱寫著 prod、卻只在測試分支跑的工作，或名稱含 build 的發版工作。
  - `script` 整行來自 `$[[ inputs.* ]]`。
- **已知誤報**（報 `ERROR` 但可能是對的，核對後在回報說明，不為了消掉它改設定）：在正式分支上部署測試站，或環境用站點名、`live` 時的 `wrong-environment`；build 裡的 `ssh -T`、從快取主機 `rsync`、`make -C deploy lint` 的 `deploy-without-environment`。
- 腳本看不到：GitLab 上的變數範圍與分支保護、外部模板與 `spec:inputs` 的值、部署腳本檔裡用的變數、Dockerfile 與 compose 內容、執行期覆寫的變數。這些自己讀檔核對，或列為待運維確認。
- 能用 GitLab CI Lint 就再跑一次；工具或權限不允許時標「未驗證」，不改用別的方法硬跑。沒有正式部署授權時，不為了驗證去碰正式主機。

## 推送後與回報

- 核對的是這次提交 SHA 的 pipeline。紅燈先讀失敗工作的日誌、找原因再修，不靠重跑掩蓋；修正後能不能自動重推，照專案既有授權。
- 判斷部署是否成功：把 `glab ci status` 的輸出餵給 `ci_check.py result --job <工作名稱>`。只有 `success` 算執行成功；`manual`、`skipped`、`pending`、`running`、沒建立 pipeline 都不是部署成功。
- 建置成功不等於部署成功，部署成功後仍要核對服務健康狀態。
- 回報分三段：已驗證、未驗證、需要運維配合。
