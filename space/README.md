# 活水 AI 共用 Space 備份
快照：2026-12-06 台灣。來源：活水 AI 共用程式。
- pages/ 為三頁原文。restore-pages/ 是可用本機相對連結開啟的閱讀版。
- indexes-and-linked-files/ 為 11 個頁面直接連結的原檔，保留原內容；遇到兩個同名逐檔清單時各存一份。
- R5.5 與 R16.1 索引合計 225 個不同程式內容，其中 217 份是 R5.5 共用原檔。objects/ 有 224 份可直接還原；含戶別識別的一個原件以 AES-256-GCM 完整保存在 protected/，還原需私人金鑰，解密後校驗同一 SHA-256。查 indexes-and-linked-files/ 的 JSON 知道路徑與指紋，或用 reference-map.json 對照原引用。
- 原頁仍保留外部 GitHub／Google Drive 連結；它們不屬於本次 Space 內容，不會把四戶帳本、報表或受保護外部原件納入公開備份。
- 只做備份，不改四戶專案、Space、權限或日常入口。

備份檔：`LivingWaterAI_Space_backup_20261206.zip`

SHA-256：`96bf76ca60735663f2338f9b70cc040b4204a9608f5adb65c8e9065685a8316d`

## 專案入口補充備份（ZIP 之外）

- [instruction/](instruction/)：Arthur R5.5.4 指示閱讀版與完整加密原件。
- [source/](source/)：MOU 專案 Sources 八檔清冊及兩張原始畫面。
