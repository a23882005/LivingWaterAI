# V70 季度研究例行更新

- GitHub Actions: `v70-quarterly-research-monthly.yml`，每月 1 日 16:00（台灣時間；UTC 08:00）。手動執行預設不發布。
- 這個工作不把月資料插成季度資料、不使用未核准的行情來源、不重新計算每日正式 V70。每月讀取版本管控的核准公開輸入；無新增就留下 `NO_NEW_APPROVED_INPUT`，不改圖、不重發。五大機構公開原件現在會獨立抓取成候選回件，但核准公開輸入仍由研究維護人員確認並填寫。不要把私有來源、合約、帳密放到公開庫。
- 兩份 CSV 和 13 張 PNG 通過核對後，排程或核准輸入更新會提交產物，個別追蹤並自動啟動原 `v703-site-deploy-1100.yml`。同一份季度 HTML 與素材發至原教育版首頁及受保護工程版；兩邊線上讀回比對通過後，季度 Action 才算發布成功。失敗看收據中的發布 run，依實際錯誤修復，不重算資料。
- 核准輸入 `data/v70_quarterly_approved_inputs.json` 由兩個按日期排序的陣列組成。未核到的欄位不猜；預估日期不得晚於觀察日；所有公開授權參照由維護者依原範圍核對後填入。
  - `observations[]`：`observation_date`（YYYY-MM-DD，該季首個 XNYS 交易日）、`baseline`（`sp500_close`、`source_url`、`source_date`、`approval_ref`）；`macro_safe`（`method: quarterly-neutral5-20261019`、`indicators` 原 22 欄，每欄為 null 或 `value` 與同三項證據，另附整份的同三項證據）；`banks`（`goldman`、`jpm`、`morgan_stanley`、`bofa`、`ubs`，每項為 null 或 `target`、`target_date`（觀察年 12/31）、和同三項證據）。URL 必須為公開 HTTPS 來源直連，不帶查詢字串。五家隱含報酬統一以該觀察日收盤為分母，相鄰季度才算季差；缺值留 NA。不回寫先前觀察。
  - `realized_returns[]`：`observation_date`、`closing_date`（原表三個月目標日當日或之後首個交易日）、`start_close`、`end_close`、`source_url`、`source_date`、`approval_ref`、`publication_rights_ref`（公開衍生報酬／圖示權利參照）。依兩個已收盤的價格計算三個月價格報酬，不引用尚未完成的交易日。不覆寫既有已成熟的報酬。

## 五大機構自動取件（候選，不入正式表）

同一個月初工作會先抓 `config/v70_quarterly_bank_sources.json` 指定的五家原始發布（2027 年版），產出 Actions 附件 `v70-quarterly-source-review`。每家只接受指定 HTTPS 官網、安全轉址及單一明列的年底指數點位；不把總報酬、12 個月目標、區間或新聞轉述當年底點位。附來源、日期精度及文件 SHA-256；有歧義或取不到不補值。J.P. Morgan 來源為 Private Bank，其月刊日期只精確到月，published_by 為保守月底。網站若換版，先核對原件再更新來源清單，不把上一版冒充新版本。

候選附件不會自動改核准輸入或網站。季度 Macro-SaFe 已以 2026-10-19 原底稿重現 29/29 分數與中性替代欄位；季斜率使用兩點差 ÷ 實際間隔天數 × 91.3125。銀行季變動維持原表相鄰季度百分點差。新季度使用同口徑、有截至觀察日證據的 22 欄；缺項保留 NA，只在計分中用原中性規則，未核准時不拿每日/每月分數替代。行情授權仍按現有規則另核。

每次月初工作也會在原有正式 V70 歸檔中核對當季、前季首個交易日的已封存原始指標。僅把有來源、日期及正式品質狀態的欄位列入 `macro-indicator-vintage.json`，不複製行情或自行核准。VIX 市場日必須與季度首個交易日相同；跨日抓取、資料發布口徑未核或市場未收盤時只報缺。這只是季度研究來源審閱，不拿每日總分替代季度分數，也不自動上線。

月初碰到休市或資料未到時保持原版。待資料具日期、核准與授權證據，提交核准輸入 JSON 至 main 時會立即再跑，不必等次月。只改程式的推送仍為乾跑。交易日以 XNYS 實際收盤加 30 分鐘判斷當日是否可納入；資料仍須通過所有日期、來源及證據檢查，不能把這個時間當作行情已正式取得。
