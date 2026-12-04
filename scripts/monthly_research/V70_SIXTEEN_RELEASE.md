# V70 雙版 16 圖發布

## 使用者看到的版面
01–02 是 MSAFE 月線與月變化，03–04 是 MSAFE 原季線與季變化，05–14 是固定五家各兩張季圖，15–16 是兩個分開的大幅疊圖。兩版共用圖檔、固定七色和一次讀圖說明。原圖連結與既有縮放檢視器都可用。紅線為原季度觀察日三個月之後的 S&P 500 實際收盤點數；缺資料不補，未來觀察保留空白。

## 排程與部署
- 原 v70-quarterly-research-monthly 工作流維持台灣時間每月 1 日 16:00 與每天 08:18。仍只處理原五家；一家的可用資料有變就能更新，不等另外四家。
- 權利通過後，雙版發布工作流以一份私有、驗證過的輸入建置 16 張；每日完整發布也使用共用的成圖程式和版面，避免下一次刷新覆寫圖表。原每日總經 JSON 與計分流程不變。既有雙版發布備份、原頁與原每日 JSON 的 SHA 對照及發布後回讀沿用。
- 未放行時不取件、不安裝新圖、不上傳受限資料，原站與原工作仍照常。禁止把試算檔、授權輸入包或新圖 commit 到公開庫。

## 啟用條件
1. 核實並記錄 S&P DJI 歷史點位的公開展示書面授權，以及 MSAFE 模型使用之第三方資料的公開衍生圖權利、涵蓋範圍與有效期。填寫 data/sp500_public_display_license.json 與 data/v70_sixteen_release_rights.json；不得將 PENDING 人為改寫成已授權。
2. 將正式、同口徑的月度研究資料及原五家的季度來源，以及合格的 S&P 500 日收盤，交給有權限的既有來源流程自動供應私有 HTTPS 包。不得把月底公式拼到歷史回算序列，也不要把 ETF 或百分比代替實際指數點位。只准包含 monthly.csv、quarterly.csv、closes.csv（date,close）、provenance.json 四檔。provenance 使用 v70-sixteen-approved-input-v1，列 as_of、sp500_evidence、msafe_derived_evidence、series（S&P 500 price index close）、frequency（MSAFE: monthly；banks: quarterly）以及每個 CSV 的 sha256。輸入 as_of 可供月度週期重用，逾 40 天拒收。目標日依核准季度日曆，取當日或下一有效交易日；已成熟缺資料即停止。
3. 在 GitHub Actions 環境設定 V70_SIXTEEN_PRIVATE_INPUT_URL 及需要時設定 V70_SIXTEEN_PRIVATE_INPUT_TOKEN；來源 host 與書面證據記錄須相符。私有資料包提供端未接通前，不要宣稱能全自動更新。
4. 先跑 tests/test_v70_sixteen_publication.py、原圖表回歸與手機縮放驗證，再執行原雙版發布動作。兩端回讀 16 圖與說明才能認定上線。權利或輸入有問題時保留既有網站，不發布不完整內容。
