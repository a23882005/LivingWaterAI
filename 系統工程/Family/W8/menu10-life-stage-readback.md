# 選單 10 交給 03 的人生階段讀取契約 v1.0.0

03 在本人下次開啟整戶配置預覽時，以該戶已驗證登入身分取得原本綁定的 Drive 主庫。從同一個唯讀 SQLite 連線呼叫 `official_mutations.read_life_stage(db, client)`，其中 `client` 取自已驗證身分。函式查核主庫唯一的 `family_member_identity.client_id` 必須相同。錯戶時拒讀；03 照常顯示已生效配置，不取用別戶資料。

四戶目錄 `personal_profile_field_catalog` 均以 `life_stage` 定義人生階段。讀取 `personal_profile_attribute` 的同戶、同欄位、已知值。正式代碼存於 `value_text`，更新時間取 `updated_at_utc`（UTC）。未填時 code、label、updated_at_utc 皆為 null。讀庫失敗時 03 仍可單獨開啟配置，不能拿快取推算人生階段。

|代碼|顯示|
|---|---|
|PRECAREER|就業前|
|EARLY_CAREER|職涯初期|
|MID_CAREER|職涯中期|
|LATE_CAREER|職涯後期|
|PRE_RETIREMENT|退休前|
|RETIRED|已退休|
|OTHER|其他|

## 隔離帳本實際讀回

以下為以去識別身分、指定的合成時間和資料，直接呼叫上述讀取函式的輸出。

### 已登記

```json
{
  "client_id": "DEMO_MEMBER",
  "field_key": "life_stage",
  "code": "RETIRED",
  "label": "已退休",
  "updated_at_utc": "2026-12-14T16:00:00Z"
}
```

### 未登記

```json
{
  "client_id": "DEMO_MEMBER",
  "field_key": "life_stage",
  "code": null,
  "label": null,
  "updated_at_utc": null
}
```

03 對已登記者顯示「目前人生階段：已退休」。上述資料只提供現值。唯有同戶原資料另有可信前值時才顯示前後變化。10 完成即結束；沿用配置及預覽都不寫配置。只有本人正式採用並儲存時才走原有配置寫回流程。
