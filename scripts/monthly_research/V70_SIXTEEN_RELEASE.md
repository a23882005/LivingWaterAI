# V70 雙版 16 圖發布

## 使用者看到的版面
01–02 是 MSAFE 月線與月變化，03–04 是 MSAFE 原季線與季變化，05–14 是固定五家各兩張季圖，15–16 是兩個分開的大幅疊圖。16 圖只供符合授權的工程版，固定七色及一次頁尾讀圖說明；教育版沿用公開 MSAFE 月線＋TradingView SPY Mini Chart 上下對照。原圖連結與既有縮放檢視器都可用。紅線為原季度觀察日三個月之後的 SPDR S&P 500 ETF（SPY）實際收盤價（美元，未作股息還原）；缺資料不補，未來觀察保留空白。

## 排程與部署
- 原 v70-quarterly-research-monthly 工作流維持台灣時間每月 1 日 16:00 與每天 08:18。仍只處理原五家；一家的可用資料有變就能更新，不等另外四家。
- 權利通過後，發布工作流自動取私有來源清單，核對月資料及 SPY 檔案的來源和雜湊，再把同一次發布的 GitHub 季度表加入記憶體資料包，建置工程版 16 張；教育版保持官網上、下對照。每日完整發布亦沿用同樣方法，不覆寫教育版的選擇。原每日總經 JSON 與計分流程不變。既有雙版發布備份、原頁與原每日 JSON 的 SHA 對照及發布後回讀沿用。
- 未放行時不取件、不安裝新圖、不上傳受限資料，原站與原工作仍照常。禁止把試算檔、授權輸入包或新圖 commit 到公開庫。

## 啟用條件
1. 核實並記錄 合格資料商的 SPY 歷史收盤價公開展示授權，以及 MSAFE 模型使用之第三方資料的公開衍生圖權利、涵蓋範圍與有效期。填寫 data/v70_sixteen_release_rights.json；不得將 PENDING 人為改寫成已授權。
2. 將正式、同口徑的月度研究資料及原五家的季度來源，以及合格的 SPY 日收盤價，交給有權限的既有來源流程自動供應私有 HTTPS 清單。不得把月底公式拼到歷史回算序列，也不要把指數點位或百分比代替 SPY 實際收盤價。清單只允許 monthly.csv 和 closes.csv 兩個帶 HTTPS URL、SHA-256 的檔案項。使用 v70-sixteen-licensed-source-v1，列 as_of、spy_evidence、msafe_derived_evidence、series（SPY USD unadjusted close）、msafe_frequency（monthly）和 msafe_method（須與權利配置完全相同）。Action 以同一提交的正式季度表補成第三份資料。輸入 as_of 可供月度週期重用，逾 40 天拒收。目標日依核准季度日曆，取當日或下一有效交易日；已成熟缺資料即停止。
3. 在 GitHub Actions 環境設定 V70_SIXTEEN_PRIVATE_MANIFEST_URL 及需要時設定 V70_SIXTEEN_PRIVATE_INPUT_TOKEN；來源 host 與書面證據記錄須相符。私有資料包提供端未接通前，不要宣稱能全自動更新。
4. 先跑 tests/test_v70_sixteen_publication.py、原圖表回歸與手機縮放驗證，再執行原雙版發布動作。工程版讀回 16 圖與說明，教育版讀回原有上下對照後，才能認定上線。權利或輸入有問題時保留既有網站，不發布不完整內容。
