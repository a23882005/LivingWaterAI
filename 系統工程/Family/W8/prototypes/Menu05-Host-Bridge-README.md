# 選單 05 內嵌接線候選

這是隔離驗收版本，不是四戶正式版。既有 05 程式包與 Sources 不變。

- `Menu05-Hosted-HTML-CSS.html`：一題三列。只接受已授權的宿主注入 `window.menu05Request`，未接通時不冒充可點或可研究。收到的回件以純文字顯示，不執行內嵌內容。
- `menu05-host-bridge.js`：接收 `{type:"resume"}` 或 `{type:"action",message,round,revision}`，核對原回件並轉交 Work。正式宿主須傳入已授權的本戶 Work、持久化鎖、研究資料與實際對話交付核對。缺交付證據不得清檔。
- `menu05-space-work.js`：固定四個顯示檔名；由授權主程式提供本戶目錄、同輪鎖和交付驗證。建檔核第 0 版，以檔案 ID 和預期版本更新，完成後才清同一輪。不能在 HTML 中放權限、檔案 ID 或交付證明。

本輪已用固定 v1.1.19 和合成資料驗四戶三種選項、前進與重送阻擋；另以私人隔離儲存驗建檔第 0 版、更新至第 1 版、拒絕舊版本覆蓋。未確認四戶原始 Work 已注入回傳函式，未驗 Android。沒有修改 GitHub main、正式 Sources 或任何帳本。
