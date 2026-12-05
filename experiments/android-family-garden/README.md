# 活水 AI Android 家人花園 0.8.1

本版是四戶原 ChatGPT 專案的 Android 快捷入口，不是 APK 內重寫選單引擎。它不用持有者的 OpenAI API 金鑰或額度；ChatGPT 專案、使用額度及 Google Drive 帳本權限照原系統。既有 GitHub Actions、專案及正式帳本未改。

- 首頁保留花朵介面並直接顯示原六步操作小幫手，不另列 Menu 對照。
- 本機以四位數入口碼防誤點，保留開頭的零。這不是 ChatGPT 帳號或帳本身分驗證。
- 進專案後回上次登入之對話；開新對話時若被詢問是否切換，回覆「切換至此」。
- Android application ID `tw.livingwater.preview`，versionCode 8，minSdk 24。發行包 `LivingWaterAI-0.8.1.apk`。
- 本目錄包含原始碼、介面及打包腳本。公開 Git 版本刻意不含私有專案網址、入口碼、私人圖示或簽章密碼。請從專案管理檔取得私人 Drive 完整原始碼及 APK；私人來源包也不含簽章金鑰，重打包更新要用原簽章。
- 如要從此公開備份打包，以授權本機配置同時替換 HTML 與 Java 的 `__PROJECT_*__` 和 `__PIN_*__` 佔位字串；請勿提交填好的檔案。需要 Android SDK、Java 編譯器及簽章設定。未填的版本會停止建置。
