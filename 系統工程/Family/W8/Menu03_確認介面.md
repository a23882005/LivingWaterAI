# 選單 03 整戶目標確認

共用程式版號 `Family.Menu03.ConfirmWork6.v1.0.0`。ChatGPT 原專案與 APK 都從已登入的家人專案呼叫相同的 Python 入口。畫面先呼叫選單 03 的 `account_preview`，本人按下確認後，送出原畫面帶回的版本和帳本指紋。

```python
menu.select(3, payload={"action": "account_preview"})
menu.select(3, payload={
    "action": "confirm_account",
    "owner_confirmed": True,
    "revision": preview["revision"],
    "source_sha256": preview["帳本摘要"],
})
```

正式寫回使用既有 `docs03_receipt_entry.run_project_docs03_native_turn()`。傳原登入、對話、當輪訊息與帳戶的既定 Drive 綁定。第一次取得確認紀錄後，保留原訊息與原預覽版本。復送同一確認時帶相同確認內容。寫回中斷後透過原待辦續接，或用原請求鍵查回同一帳本的收據。

## 同輪原件

登入後的執行端將 `family03_confirmation_source_provider(binding)` 註冊在 `build_project_menu()`。使用共用原生入口時也好在外層傳入，讓 `build_original_menu()` 將此關鍵字往下傳。只有在該戶正式資料綁定校驗後，由執行端取用原件和本人訊息事件。畫面只帶上面的四個欄位。

`binding` 含 `client_id`、帳本 `file_id`、`revision`、`source_sha256` 和原預覽 `preview_sha256`。執行端以此取同戶同輪原件。已有原 W5 的可信任 canonical input 時，使用 `family03_confirmation.from_verified_round(binding, round_sources)` 對接。

| `round_sources` 欄位 | 來源 |
| --- | --- |
| `binding` | 原入口核對過的同一預覽 |
| `canonical_input` | 原 W5 同戶同輪的整戶現況、資本幣別及匯率、V70 大類配置、原來源紀錄 |
| `benchmark` | 正式 B 表本機路徑 `path`、原 `drive_file_id`、Work2 核准綁定 `binding_path` 與 `binding_sha256` |
| `confirmation` | 由原登入後的確認訊息取得的 `event_id`、`client_id`、`preview_sha256`、`accepted`、`confirmed_at`、`confirmed_by`、`reference` |
| `preference_decisions` | 本戶已核准的同輪偏好與鎖定決定。原件確定為空時傳入空清單 |
| `target_instruments` | 目標新增標的與角色的原商品資料，以預覽列的代碼或角色為索引。未提供的列從已核對現況找相同識別 |
| `evaluated_at` | 同輪評估時間，包含時區 |

目前正式 B 表使用 Drive 原 ID `1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-` 與 41 筆版本 SHA-256 `9786adce11c32ab4092cbfee654f0ed393e5e2084b554769b8ed7c3a7737941b`。Work2 核准綁定含相同原 ID、SHA-256、原修改時間、實際取件時間與已核准欄位順序。Joseph 繼續讀本人核准目標和角色原件，沿用 R2 原寫回及同筆收據。

## 回傳

| 回傳狀態 | 執行端動作 |
| --- | --- |
| `FAMILY03_CONFIRMATION_PENDING` | 顯示具體缺件，保留當次確認 |
| 預覽版本或帳本指紋已變 | 重新顯示整戶預覽，由本人確認 |
| `DOCS03_BACKUP_REQUIRED` | 按原流程備份同一帳本並下載驗證 |
| `DOCS03_DRIVE_UPDATE_REQUIRED` | 使用原入口授權的 Drive 更新參數一次 |
| `PERSISTED_REMOTE_VERIFIED` | 顯示同一帳本的原請求收據和已寫入版本 |
