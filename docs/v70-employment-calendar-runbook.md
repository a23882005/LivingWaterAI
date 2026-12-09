# V70 就業發布日曆：故障處理與驗收

適用 m18（Sahm）、m19（失業率）、m20（非農）；教育版、工程版共用。不改三項就業數值，不把工作流程成功當作資料新鮮，也不延長已過期的日期。

1. 日版 GitHub Actions 的 `refresh_v703_predeploy.py` 會先分別檢查觀測月份、官方發布日和下一個截止時間，取件失敗在 `MONTHLY_CALENDAR_RESULTS` 留下原因；距 46 天檢查門檻十天內出現失敗，在該次 Actions 額外標警告。保留上次有證據的資料及其原時間，不用新時間覆蓋舊證據。
2. BLS Employment Situation 主表無法取得時只重試一次。仍不行或缺對應列，改讀 BLS 的兩張官方月曆。只採月曆表內明確標示的參考月份、發布日和東部時間，不用「每月第一個週五」推日期。不採第三方轉載或登入錯誤頁。
3. FRED 用 release 456 日曆分年度查，不能只讀今年。若明年沒有已公布的相應日期，不把 BLS 日期寫成 FRED 承諾。如果 FRED 自己確認當期發布，且當次重新讀到 SAHMREALTIME 最新月份和數值均與已驗證資料相符，可用最多 26 小時的 FRED 證據續用這筆觀測，但不晚於下一次已確認的 BLS 發布時間。FRED 缺讀、數值不同、出現新月份或證據過期均不得續用；BLS 和 FRED 的證據分開。日曆對不上時不要改觀測值。
4. 用 `python scripts/refresh_v703_predeploy.py --calendar-only` 在隔離工作目錄驗證；這個命令只更新日曆和來源證據，不修改觀測值或寄送、部署。再跑 `python -m unittest discover -s tests -p 'test_v703_monthly_release.py' -v`。確認 46 日邊界、上游發布前與準點、FRED 證據逾時、取件失敗和跨年。
5. 正式驗收要讀回 main 的 `data/v703_official_monthly_release_calendar.json` 及最新 [V70 日版 Actions](https://github.com/a23882005/LivingWaterAI/actions/workflows/v703-site-deploy-1100.yml) 的三項結果與雙版部署回件。沒有官方證據就維持原發布保護、保留上次網站，不用手填日期硬闖。本案 11 月資料：2026/12/04 發布；BLS 下一次 2027/01/08 13:30 UTC（台灣 21:30）。以官方日曆後續更新為準。
