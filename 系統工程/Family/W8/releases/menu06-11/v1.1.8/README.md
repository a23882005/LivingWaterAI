# 家人版 06／11 現金與成交接線

版別 Family.Menu06-11.CashSettlement.v1.1.8。只從 06／11 開出獨立工作目錄，用原 R5.5.1 固定包和本包 `apply_release.py` 組裝，不覆蓋其他選單工作目錄。06 用原 core，11 用原 record；03 仍走當前已發布入口。來源為原對話的本人確認、券商或銀行證據、同戶分析帳本。系統僅準備分析帳本工作副本，使用現有 Docs／Drive 序列寫入器及遠端讀回。券商操作由本人完成。

## 選單 06

先選入金或出金。入金分預定與實際。預定沿原欄位 `source_id, source_reference, account_key, currency, amount, as_of_utc`，使用 `direction=DEPOSIT, deposit_type=PLANNED`，保存後沿 `funding_handoff.start_target_after_funding` 接同輪原 03。實際入金用 `direction=DEPOSIT, deposit_type=ACTUAL`，完成出金用 `direction=WITHDRAWAL`。同一預定款轉實際時帶 `planned_source_reference`。已入帳的原預定憑證以同戶、同帳、同幣別辨認，換請求編號仍讀回已入帳紀錄及原 03；另一張憑證可照常登記新計畫。只打算出金時先保留對話，送 `transfer_status=PLANNED` 只回等待。不把預定款、待交割款或銀行全部餘額計入 04。

實際資金欄位 `account_key, currency, amount, source_reference, as_of_utc, evaluation_at_utc`。實際時間和帳戶必須能對到來源。餘額已含本筆時傳 `verified_cash_snapshot_id` 和 `snapshot_relation=AFTER`。未反映時，只有已核實同帳餘額確為本筆之前且能銜接，才傳 `BEFORE` 並更新分析帳本的原生現金快照。若收到新券商餘額原件，使用 `verified_post_balance` 明確標明它已反映該筆款，程式直接保存已核觀測。券商證明的 `verified_post_balance.as_of_utc` 是實際觀測時間，原樣保存。程式把完成核對的 `evaluation_at_utc` 另存 `reconciled_at_utc`。比較對帳單新舊時看觀測時間；回看舊輪次時，券商當時已觀測、系統也已核對的證據才進入。缺證明時仍保留待核標記；同一筆補件後以原標記關聯解除，不改歷史。舊版用補件時間存入的 06 餘額，只在能以同戶、同帳、同幣、原來源及指紋對回時辨認觀測時間；不改原列。金額狀態與現金是否可用分開回報。純出金完成即停，不開 03。實際入金沿同輪 03，先找原步數。

## 選單 11

貼文字或截圖一次，原對話執行端辨認項目並展示核到的欄位，取得本人確認後才交程式。持倉補正只使用已證實股數和原本相關欄位。未成交委託回等待，純入出金用 06 程式。成交證明可辨認券商的單筆成交編號時，填入 `broker_execution_id`。以本戶、券商帳別及該編號查原成交；即使重交憑證後換了內部編號，也沿用原成交與後續回件。券商成交編號不同時各自保存，即使時間、股數及價格相同。整張委託編號、截圖名稱或金額不足以識別單筆成交；舊資料若已明示 `BROKER_EXECUTION:<券商單筆成交編號>`，仍能對回。已成交事件保持原事件識別，先記已核實成交，再核同一券商帳別、標的及時間，使用獨立成交後持倉證明。用 `position_evidence` 傳原件識別、觀測時間與持倉明細，已提供的戶別、帳別及幣別必須吻合。缺成交後部位或有出入時，成交保留，部位待核。已核實賣出款依成交、待交割、已交割可用分列。尚未確認留用或實領時，11 記已驗成交，帳內新觀測等去向確認。已交割按各筆原成交、交割時間和淨款核對。兩筆賣出共用同戶、同券商帳戶、同幣的對帳單時，原件、餘額、觀測時點及待收、待付、保留款均相符，沿用已核的帳戶餘額，保留各筆原成交。金額或原件有出入時，該筆交割餘額列待核。各筆實際出金仍由 06 依原收據保存，留用款沿各筆原 03 進度。

有可用款而去向不明，問「這筆已領回多少？留多少再投？」全留款保存已確認去向後接原 03。再次接續原賣出時，使用原回件及原 03 銜接碼，最新餘額另核。有新餘額且足夠就續原步；不足或待核也取回原步並提示款項狀態，尚未開過 03 則等餘額核實。舊版原賣出可用原交割證明與已確認的全留決定接續。04 由本人另開，讀當時最新已核資料。全領回只走 06。部分領回由 06 記已領款及讀回，剩餘已核留作投資的才接原 03。同一張出金收據由 06 保有一筆實領總額。跨賣出明確分攤時，`disposition.withdrawn` 是本筆賣出的分攤，首次可用 `disposition.withdrawal.receipt_amount` 明示有證據的實領整筆總額。已保存收據沿用原總額，分攤加總不得超過實領。重複認領時保留成交，出金歸屬待核，本輪先停在 11。「打算領」或缺交割證據，保留已寫事件，按本輪補件，先不列已出金。買入先照證據保存成交與股數，只更新同帳同幣別的現金狀態。無現金證明時，該帳該幣別在下輪 04 列待核。補件用原買入另附 `buy_cash`，或以 `BUY_CASH` 搭配原 `trade_event_id, trade_source_reference, account_key, currency`。證明 `buy_cash` 必須帶 `account_key, currency, includes_trade_reference, source_reference, as_of_utc, evaluation_at_utc, nonoverlap_evidence`。可靠成交後餘額用 `kind=POST_BALANCE`，傳 `reported_cash, reported_cash_basis, pending_receivable, pending_payable, reserved`；已扣待付款的餘額用 `NET_OF_PENDING_PAYABLE`，04 只計一次。只有確認待付款時，用 `kind=PENDING_PAYABLE` 帶 `opening_cash_snapshot_id, payable_for_trade`，沿已核實期初與明確的新增待付款。買入本身不啟動 03。要保留目前整戶配置即可結束 03，不寫另一版。下次本人另選 04 才看最新核實資料，已核現金仍須依 04 原程序確認本輪預算。

## 回件與續答

維持原包 `request_id, owner_confirmed, record` 結構。以本包 `menu06_11_entry.run(work, …)` 呼叫原戶的 Work，`DB_WRITEBACK_REQUIRED` 時沿正式 Docs 寫入及同原 ID 副本讀回。完成後，使用本包 `menu06_11_flow.continue_target`，以新下載的分析帳本、同一 Drive ID、原 03 建立函式及原對話的同輪進度查詢函式銜接。查進度函式收到 `handoff_key` 及本戶輪次證據，有原步傳回 `handoff_key,target_menu`，確認無原步才傳 `None`。讀取失敗保留缺項，禁止當作沒有進度。重送沿同一原成交、原資金識別以及同一 03 交接碼。所有新錢或已領款金額只由 06 寫，11 保留自己的成交與持倉紀錄。

## 選單 04 的現金來源接線

使用現行 93433e9-menu04.16 正式原引擎及原 ZIP。執行 `python apply_menu04_cash.py <已核指紋的 04 .16 原 ZIP> <本輪新工作目錄>`，套入五支餘額時序與來源讀取程式及兩份相依指紋清單。從該目錄呼叫原 `select04`。投入速度沿用 .16 原規則。

## 隔離驗證與回退

`verification/verify06_11.py --entries <原四戶 Work 目錄> --lease <原登入驗證模組目錄> --archive <組裝出的目錄> --menu04 <套入本版現金來源接線後的 04 .16 Family 目錄>`。原四戶 Work 沿已發布入口，原登入模組固定提交 eb4bee0f735fd2e5bcaab47b85c41d9e2296f264。測試會建立四份獨立的合成分析帳本，03 由合成進度替身驗接線，04 用 .16 的原現金讀取函式。另跑 `verification/verify06_resume.py`、`verification/verify06_cutoff.py` 保存既有測試。隔離測試只讀寫臨時檔，不設外部連線。

回退時先保留已核對的帳本與收據。06／11 恢復固定 [Family.Menu06-11.CashSettlement.v1.1.7](https://drive.google.com/file/d/1caaMTpKPCblvXPfhFluKdFmntbH9DRme/view)、提交 f62d9b206e76080305040e8d084288b3b6f547f0。四戶原設定依發布前備份恢復 06／11 欄位。已保存本版補件資料時，04 繼續使用本版現金讀取，使兩個時間與原收據仍正確。回退過程保留分析帳本。

## 兩筆出金與部分領回續答

每筆已登記而缺證明的出金都有獨立待核記號。同帳、同幣仍有待核時，04 的可用款維持待核。除原 `includes_movement_reference` 外，若同一支付證明明確包含其他已登記出金，可用 `includes_movement_references` 列其原來源識別。每筆均須早於或等於券商觀測時間，且已在本輪登記。同一張證明分批關聯時，沿用同一觀測及金額。補件的核對時間留作本輪截止依據，舊輪仍按當時所得證明。舊版缺個別待核記號的收據在下一次該帳、該幣的 06 資金寫入或有效補件時，依原登記時間補建記號。

11 部分領回重送會先確認原成交和出金收據，再找原 03。找到原步時原樣續答，已核可用款不足時給出差額，缺證明時列待核。未開過的 03 只在餘額已核且充足時開啟。查進度失敗時保留原狀。04 仍以該輪已核可用款為準。

## 已存對帳單與買入同秒補件

06 從原出金收據續辦。券商原件明確證明該筆已包含在已核餘額，才送原 `source_reference`、指定 `verified_cash_snapshot_id` 和 `snapshot_relation=AFTER`。程式在同戶、同帳、同幣內核對該張證明，包含券商觀測、該證明原核對及這次補件完成時間。補件完成後只解除原收據的待核記號。04 若仍有另一張待核出金，照原規則維持待核。原對帳單、原收據及原金額保留，同筆重送沿用原結果。

11 同筆買入的待核記號和券商觀測可在同一秒。新增證明原樣保存券商觀測時間，另存核對時間。真正不同金額的同秒券商證明仍回衝突。既有把觀測誤存為補件時間的舊列，重新提交原買入及原證明後，按同帳、同幣、原待核記號和原證明指紋逐筆核對。已核的時間對應保存於獨立紀錄，原餘額、原核對時間及原收據照留，04 依核對後的觀測時間排序。
