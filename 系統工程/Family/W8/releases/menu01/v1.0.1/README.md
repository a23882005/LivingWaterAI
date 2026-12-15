# 01 已有持倉登記 v1.0.1

在本戶原 Work 選 01 時，沿用原登入、私人工作目錄及原寫回。先核本包 SHA256SUMS.txt，再用 python apply_menu01.py <本輪選單01的Family目錄> 套用。只處理同目錄 W7/first_allocation.py 及 W8/official_mutations.py 的 01 功能和相鄰的分類資料。若由 R5.5.1 整包開始，Family 目錄為 runtime/core/系統工程/Family。原工作目錄應先複製備份。02 仍從本戶原正式 family_menu02.py 使用 read_menu02 唯讀，不需重新登入。

商品按代碼、交易所、報價幣別辨認。臺幣掛牌只在交易所與尾碼吻合時採用基本代號：TWSE／XTAI 對應 .TW，TPEX／ROCO 對應 .TWO。首次建檔保存基本代號，原來件寫法保留在 HOLDING／reported_tickers。相同帳戶按同鍵、觀測時間查最新數量，較早紀錄留在歷史；跨帳分列。若已有多個鍵對應這筆掛牌，沿既有歧義處理保留原紀錄。商品形式存於 portfolio_instrument.instrument_type。股債類別與依據分別存於 portfolio_snapshot_item 的 HOLDING／asset_class、classification_source。01 回報與 02 讀回按同戶的 instrument_key 接回股數、分類；同鍵有多次登記，按 portfolio_snapshot_run.as_of_utc、version_no 讀最近一次。呈現「個股／股票類」、「ETF／股票類」、「ETF／債券類」或已核形式及「股債待核」。保留原數量與申報市值。

內含正式 B 表固定版本的掛牌對照。B 表變更時，用 build_menu01_products.py 與正式索引已核實的 SHA-256 重新產生。首次遇到表外商品，本戶 Work 依既有核准交易所或發行人來源核對同掛牌、幣別、商品形式與實際投資範圍。在私人 01 工作目錄，將查證的原件和股票／債券分類回件用 bind_listing_evidence.py <Family目錄> <已核掛牌JSON> <官方原件> <已核原件SHA256> 綁入，再走原本確認寫入。JSON 欄位為 ticker、exchange、currency、form、asset_class、source_url、locator，對應原件位置。類別尚待查核時填 PENDING，已核形式照存；兩者皆缺時存 UNKNOWN／PENDING。家人提交的無來源分類欄位不會覆寫受信資料。

隔離驗收命令為 python replay.py <R5.5.1原包.zip> <04.28原包.zip> <Arthur|Joseph|MOU|Lilian>。只建立暫存的合成帳本，使用正式 01 工作副本寫入、02 讀回與 04 .28 分流。verify_w7.py 另核 W7 原契約。family_menu02.py 及 family_conversation_lease.py 在本包僅供隔離驗收，正式家人對話沿本戶原檔。回退取回發布前的 Sources 原文、還原該次私人工作目錄，原交易與股數不需撤銷。

掛牌別名專項驗收：python verify_aliases.py <R5.5.1原包.zip> <Arthur|Joseph|MOU|Lilian>，每戶 W7、W8 分別寫入隔離帳本，再以 02 v1.0.1 讀回。
