# V70 季度研究例行更新

- GitHub Actions: `v70-quarterly-research-monthly.yml`，每月 1 日 16:00（台灣時間；UTC 08:00）。手動執行預設不發布。
- 這個工作不把月資料插成季度資料、不使用未核准的行情來源、不重新計算每日正式 V70。每月讀取版本管控的核准公開輸入；無新增就留下 `NO_NEW_APPROVED_INPUT`，不改圖、不重發。輸入目前由研究維護人員填寫，這個工作不會自行從五大機構或訂閱網站爬出授權資料。不要把私有來源、合約、帳密放到公開庫。
- 只有 CSV 和 13 張圖通過現有網站產出檢查才提交並啟動原 `v703-site-deploy-1100.yml`，遵守發布閘門。部署失敗查網站工作重跑，不重寫季度檔案。
- 核准輸入 `data/v70_quarterly_approved_inputs.json` 由兩個按日期排序的陣列組成。未核到的欄位不猜；預估日期不得晚於觀察日；所有公開授權參照由維護者依原範圍核對後填入。
  - `observations[]`：`observation_date`（YYYY-MM-DD，該季首個 XNYS 交易日）、`baseline`（`sp500_close`、`source_url`、`source_date`、`approval_ref`）；`macro_safe`（`score` 和同三項證據）；`banks`（`goldman`、`jpm`、`morgan_stanley`、`bofa`、`ubs`，每項為 null 或 `target`、`target_date`（觀察年 12/31）、和同三項證據）。URL 必須為公開 HTTPS 來源直連，不帶查詢字串。五家隱含報酬統一以該觀察日收盤為分母，相鄰季度才算季差；缺值留 NA。不回寫先前觀察。
  - `realized_returns[]`：`observation_date`、`closing_date`（原表三個月目標日當日或之後首個交易日）、`start_close`、`end_close`、`source_url`、`source_date`、`approval_ref`、`publication_rights_ref`（公開衍生報酬／圖示權利參照）。依兩個已收盤的價格計算三個月價格報酬，不引用尚未完成的交易日。不覆寫既有已成熟的報酬。
