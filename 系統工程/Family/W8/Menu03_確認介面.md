# 選單 03 採用並儲存

正式版 `Family.Menu03.AdoptAndSave.v1.0.8`。Arthur、Joseph、MOU、Lilian 都沿用已登入的原對話與本戶原帳本。看預覽是唯讀，選一次原生選擇題的「採用並儲存」就把該份目標交給原 Work6 與帳本寫入程式。存好直接顯示目標版本與收據，同次重送回原收據。預覽已換版時顯示最新預覽。

## 原入口使用方式

- 逐題作答和方案比較沿 R16.1。用 Python Excel 備援時，使用本包的 `W8/family03_save.py`。主頁摘要把勾選清單轉為文字，作答歷程保留原清單；重開後依同一份進度檔續選。這項偏好只記作答，不寫持倉。
- 顯示整戶預覽時，以本戶原 Work、進度、原核准來源建立 `on_demand_project.build_project_menu`。預覽傳 `family03_adoption_sources={"read_original_inputs":None,"benchmark":None}`，呼叫 `menu.select(3,payload={"action":"account_preview"})`。快捷回覆「採用並儲存」使用程式原回件的 `preview_key`。純文字介面使用同一個「採用並儲存 <preview_key>」指令。
- 03 與 12 共用本戶的正式目標設定。Arthur、Joseph、Lilian 用 `LONG_TERM`，MOU 用 `MAIN`。兩組目標並存時，預覽和採用都用本戶指定的同一組。指定目標尚無版本時，依本戶已綁定的核准來源或建立配置流程處理。
- 舊目標先讀帳本已確認的資產類別。ETF 等需確認的項目由正式 B 表核對代碼與已記載的市場、交易幣別，再依已核實分類計算。舊股票 ETF 可計入股票合計，新方案選項仍由原候選池提供。現金和既有債券照原比例保留。分類證據不足或互相矛盾時，原回件會指出需核對的標的。
- 新採用標的依正式候選池及同一份 B 基準表核對商品名稱、代碼、掛牌與幣別。同一交易所的 XNAS／NASDAQ 等代碼在幣別一致時沿用原商品。官網核實的倫敦美元 VALU 為這一股別的現行候選，行情取已核實 VALU.L／USD。VALL 留作原已核准目標和舊持倉、歷史成交的身分，歷史原件及原幣別照讀。缺可核行情時報待核。
- 整戶預覽直接顯示程式回件「每百萬單位」換算的百分比，保留到小數第四位。股票原先有尾數時，每檔先取整格，剩餘格子依尾數由大到小分配。同尾數依原方案順序。股票合計、原現金與債券比例維持原值。零格標的留在股票方案，整戶正式目標只列實際分到格子的標的。採用以這份預覽為準。
- 收到採用動作後，把原回件的 `{"action":"adopt_account","preview_key":"…"}` 直接交給選單 03。它經 `docs03_receipt_entry.run_project_docs03_adoption` 讀回同戶、同輪資料，沿原 Work6 和原帳本存檔。當輪缺的 W5／C7 或 Work2 原件由執行端按原 Sources 自行取得；`family03_live_sources.adoption_input_reader` 可接原 `request` 與 `trusted_context["c7_source"]` 的資料包。Joseph 保留原核准文件、角色及 R2 收據流程。
- 既有執行端具備封裝好的 Drive 取檔、備份、更新回呼時，把它們與本戶固定進度 ID 一起傳入 `family03_adoption_sources`。採用入口在同一個程式呼叫內取原件、完成備份、更新原 ID 並重新下載核對結果。
- ChatGPT 原工具分次執行時，`menu.select(3,...)` 回 `DB_WRITEBACK_REQUIRED` 表示正在同一次採用中。執行端用原結果、自行備份並重新下載本戶帳本及進度，呼叫 `family03_adopt.authorize(stager, result, fresh_ledger=(ID,路徑), backup_ledger=(備份ID,路徑), fresh_progress=(進度ID,路徑), progress_file_id=本戶原進度ID)`。得到 `READY_NOT_PERSISTED` 後，由執行端在同一回合呼叫既有 Drive 工具更新一次。接著按原 ID 下載，用 `family03_adopt.verify_write(stager, result, (原ID,新路徑))` 讀回。家人只做最初一次採用動作。
- 回覆以程式的 `PERSISTED_REMOTE_VERIFIED` 為存好依據，顯示 `target_version` 與 `request_id`。相同採用重送時先查同一本帳本的原收據。過期時用回傳的新版預覽；若回件只附過期提示，執行端重新讀當前預覽再顯示。工具或寫回失敗時回實際結果。
