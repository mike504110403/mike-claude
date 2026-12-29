---
name: lottery-proddata
description: 彩票群的地端 prod 資料副本——查生產環境資料、local-stack 起棧、對 prod 形狀做任何驗證時一律用它，不連 RDS。Mike 說「查 prod 資料」「用生產資料測」或彩票工程需要真實資料形狀時使用。
---

# /lottery-proddata — 彩票地端 prod 資料副本

## 鐵律

**查生產資料、驗證 migration、實測資料形狀 → 一律先用地端副本,不連 RDS。** 只有「必須是此刻最新值」的查詢（對帳、事故當下狀態）才連生產,且唯讀:DB 客戶端連非本機守衛不可核准,指令交 Mike `!`。

## 連線參數

| 欄位        | 值                                                                                                                                                                                                         |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Host / Port | `127.0.0.1` : `3310`                                                                                                                                                                                       |
| DB          | `lottery`(內容=m5_prod 副本)                                                                                                                                                                               |
| 帳密        | `root` / `0000`                                                                                                                                                                                            |
| 容器        | `lottery_mysql_dev`(docker exec 路徑:`docker exec lottery_mysql_dev mysql -uroot -p0000 --default-character-set=utf8mb4 lottery -e "..."`;中文欄位/註解必帶 `--default-character-set=utf8mb4`,否則顯示 ??) |
| 其他副本    | 3312 `lottery_mysql_dev_base`=沒動過的 base 副本,唯讀,供彩排與比對;3311 `agentbig_test`=合成大團隊效能庫 |

## 副本血統(判斷時效用)

- 來源:`slave-wx-prod-rds...ap-east-1.rds.amazonaws.com` 的 `m5_prod`,**2026-12-24 09:51 起、10:38 完成** mysqldump `--single-transaction`(InnoDB 同一時間點一致;dump 檔 17.7GB,匯入 51 分鐘)。
- 全量匯出:1,668 張表、23.4GB,含分區/備份表;無 view／routine／definer。users 85,463 列、user_rebate 1,710,175 列;migration ledger 隨副本帶入=prod 真實帳。
- **superAdmin 密碼是 prod 真密碼**(seed migration 只在帳號不存在時建立,不覆蓋)——地端要用 `168wxadmin888` 登入需手動重設:用 repo 的 `utils.BcryptHash("168wxadmin888")` 產 hash 後 `UPDATE admin SET password=... WHERE username='superAdmin';`(2026-08-20 已做)。GA 未綁(ga_secret 空)不擋登入。

## 環境等價性(與 prod 的已知差異)

- **GLOBAL sql_mode 已設 `NO_ENGINE_SUBSTITUTION`**(=prod,非嚴格)。⚠️ **lottery_mysql_dev 容器重啟會失效**,重啟後補:
  `docker exec lottery_mysql_dev mysql -uroot -p0000 -e "SET GLOBAL sql_mode='NO_ENGINE_SUBSTITUTION';"`
- 本地 MySQL 版本 **26.7**(mysql:latest)vs prod **8.4.8**——schema/資料層驗證可信;**版本敏感的 DDL/ALTER 行為驗證要另起 `mysql:8.4` 拋棄容器**(慣例做法,勿在此副本上下 ALTER 測行為)。
- 已量測等價項:collation 全庫僅 utf8mb4_unicode_ci/utf8mb4_0900_ai_ci 兩種、user_rebate 七欄 COMMENT/型別/DEFAULT 與 model tag 逐字相符。

## 重新整備(副本過期要刷新時)

1. dump 由 Mike 在終端機跑(守衛擋大腦連 RDS)。帳號 `mike` 只有 `SELECT ON m5_prod.*`、slave `read_only=1`;密碼 Mike 不記得,從 DBeaver `credentials-config.json` 解密(AES-128-CBC、key `babb4a9f774ab853c96c2d653dfe544a`、丟前 16 bytes)寫進 `mktemp` 的 `--defaults-extra-file`,跑完 trap 刪除,密碼不進對話。用 Homebrew `mysql-client/9.7.1` 的 mysqldump:`--ssl-mode=VERIFY_IDENTITY --ssl-ca=~/.config/cmux/certs/rds-global-bundle.pem --single-transaction --quick --no-tablespaces --set-gtid-purged=OFF --skip-masking-policies --hex-blob --default-character-set=utf8mb4 --compression-algorithms=zstd,uncompressed --max-allowed-packet=1G --result-file=~/Documents/kabo/lottery/dump-m5_prod-<時間>.sql m5_prod`(9.x 不加 `--skip-masking-policies` 會因讀不到 `column_masking_policy` 失敗;約 47 分鐘)。檔尾 `-- Dump completed` 才算完整。
2. 停四服務:`docker stop lottery-platform lottery-forever lottery-game-hub-v2 lottery-game-core`(`fo138-platform` 用 `lottery_fo138`,不必停)。
3. `DROP DATABASE lottery; CREATE DATABASE lottery DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;` → nohup 脫離式 `docker exec -i lottery_mysql_dev mysql ... lottery < dump`(17.7GB 約 51 分鐘;**不可**用會被 10 分鐘上限砍掉的前景/背景殼)。
4. **必做善後**:①`SET GLOBAL sql_mode='NO_ENGINE_SUBSTITUTION'`;②**de-fang**:`UPDATE providers SET status=0 WHERE status=1;` 並照 `localstack/up.sh` 的 `DEFANG_PROVIDER_URL` 段把 api_endpoint／additional_data 網址改成 `http://127.0.0.1:1`,查殘留網址 0 筆(prod 資料帶真第三方商,不關會對外拉單)。
5. `localstack/up.sh` 起棧(它會再跑一次 de-fang,冪等)。
6. **密鑰清洗（2026-09-09 起，system-ga 案 db-review）**：`TRUNCATE TABLE system_ga;`——prod 的系統級 TOTP secret 是明文，副本帶回地端等於把 prod 的第二因子交給任何拿到副本的人；地端用不到，清掉後走「尚未設定」路徑即可（表不存在時跳過，表由 migration `20260909_add_system_ga` 建）。

## 其他注意

- 副本裡是真實會員資料(帳號、銀行卡、餘額)——**只留在地端,任何輸出/截圖注意遮罩**,不進 git、不上傳。
- 起 forever 前 de-fang 必須已生效(providers status=1 =0 筆),否則會對 AG/OKAI/CR 真端點發請求。
- **三方外溢**:`status=0` 擋不住一鍵回收(停用廠商照樣轉出)。刷副本或起棧後、觸發三方轉帳或查餘額前,確認 `providers` 的 api_endpoint 與 additional_data 內 URL 已改成 `http://127.0.0.1:1`,不含真站 host。
- 效能結論不可從 3312 外推 prod(缺第二批索引),要在 3311 驗;查詢慢先懷疑 prepared statement 計畫翻轉,用 PREPARE/EXECUTE 重現。
- 起棧後:前台 `.env` 預設指正式站,不可裸跑 vite,要帶 `VITE_API_URL=http://localhost:8080/api`;登入圖形驗證碼的答案在 Redis `captcha:front:<id>`;期號不對就重啟 game-hub-v2(MySQL 斷線後它的遊戲迴圈會退出而程序不死)。
- 3310 與 dc-m5 雙棧同跑會撐爆 Docker 記憶體。
- dump 檔用完可刪(12-24 版佔 17.7GB);刷新程序以本 skill 為準。
