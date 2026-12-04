# V70 季度研究例行更新

- GitHub Actions: `v70-quarterly-research-monthly.yml`，每月 1 日 16:00（台灣時間；UTC 08:00）。手動執行預設不發布。
- 這個工作不把月資料插成季度資料、不使用未核准的行情來源、不重新計算每日正式 V70。每月讀取版本管控的核准公開輸入；無新增就留下 `NO_NEW_APPROVED_INPUT`，不改圖、不重發。五大機構公開原件現在會獨立抓取成候選回件，但核准公開輸入仍由研究維護人員確認並填寫。不要把私有來源、合約、帳密放到公開庫。
- 兩份 CSV 和 13 張 PNG 通過核對後，排程或核准輸入更新會提交產物，個別追蹤並自動啟動原 `v703-site-deploy-1100.yml`。同一份季度 HTML 與素材發至原教育版首頁及受保護工程版；兩邊線上讀回比對通過後，季度 Action 才算發布成功。失敗看收據中的發布 run，依實際錯誤修復，不重算資料。
- 核准輸入 `data/v70_quarterly_approved_inputs.json` 包含 `observations`、`realized_returns`，以及可先登錄五家年底目標的 `bank_forecasts`。未核到的欄位不猜；預估日期不得晚於觀察日；所有公開授權參照由維護者依原範圍核對後填入。
  - `bank_forecasts[]`：只接同一觀察季度（例如 `2027-Q1`）的正式五家目標；每家保留目標、發布日期、原來源／證據類型與核准參照。新觀察列中的明列正式值優先，其空欄才使用同季正式快照。未來發布的來源不得用於較早的觀察。單有五家目標不建立季度列、不重畫、不覆寫過去，也不自動沿用到下一季。
  - `observations[]`：`observation_date`（YYYY-MM-DD，該季首個 XNYS 交易日）、`baseline`（`sp500_close`、`source_url`、`source_date`、`approval_ref`）；`macro_safe`（`method: quarterly-neutral5-20261019`、`indicators` 原 22 欄，每欄為 null 或 `value` 與同三項證據，另附整份的同三項證據）；`banks`（`goldman`、`jpm`、`morgan_stanley`、`bofa`、`ubs`，每項為 null 或 `target`、`target_date`（觀察年 12/31）、和同三項證據）。URL 必須為公開 HTTPS 來源直連，不帶查詢字串。五家隱含報酬統一以該觀察日收盤為分母，相鄰季度才算季差；缺值留 NA。不回寫先前觀察。
  - `realized_returns[]`：`observation_date`、`closing_date`（原表三個月目標日當日或之後首個交易日）、`start_close`、`end_close`、`source_url`、`source_date`、`approval_ref`、`publication_rights_ref`（公開衍生報酬／圖示權利參照）。依兩個已收盤的價格計算三個月價格報酬，不引用尚未完成的交易日。不覆寫既有已成熟的報酬。

## 五大機構自動取件（候選，不入正式表）

機構範圍固定為高盛、摩根大通、摩根士丹利、美國銀行、瑞銀，不加第六家，不拿其他部門替代。各筆只核對同一標的「標普 500 年底指數點位」，不拿總報酬、12 個月目標或區間代替。`config/v70_quarterly_bank_sources.json` 控制當期原件，Actions 附件 `v70-quarterly-source-review` 記錄來源類型、日期及 SHA-256。有歧義、日期不符或取不到就標示，不補值。

摩根大通沿用原登錄的股票策略口徑；原登錄用路透彙整，找不到該團隊公開原件時，路透資料另標 `SECONDARY_REVIEW_REQUIRED`，不是正式核准，不以私人銀行 8,600 點替代。瑞銀沿用財管口徑。美銀備援僅用同一份由美銀發出的通稿。網站若換版，先核對原件再更新指定來源，不把舊版冒充新版。

本次來源核對（2026-12-04 台灣時間）：高盛 8,700、摩根士丹利 8,700、美銀 7,800、瑞銀（財管）8,200，公開原發布已讀到。摩根大通 8,200 點已從 [12/2 路透同稿](https://finance.yahoo.com/markets/world-indices/articles/factbox-major-brokerages-expect-p-093505993.html)自動讀到，仍標 `SECONDARY_REVIEW_REQUIRED`，不視為取得原件。程式已實抓五家候選並核對結果。以上為 2027 年底目標，已依本人要求登記為 2027-Q1 正式五家輸入。路透資料仍清楚標為二手證據，不冒稱摩根大通原件。這項核准不代表新季收盤、Macro-SaFe 或報酬已核實，不回填 2026/10/1 季度列。

候選附件不會自動改核准輸入或網站。季度 Macro-SaFe 已以 2026-10-19 原底稿重現 29/29 分數與中性替代欄位；季斜率使用兩點差 ÷ 實際間隔天數 × 91.3125。銀行季變動維持原表相鄰季度百分點差。新季度使用同口徑、有截至觀察日證據的 22 欄；缺項保留 NA，只在計分中用原中性規則，未核准時不拿每日/每月分數替代。行情授權仍按現有規則另核。

每次月初工作也會在原有正式 V70 歸檔中核對當季、前季首個交易日的已封存原始指標。僅把有來源、日期及正式品質狀態的欄位列入 `macro-indicator-vintage.json`，不複製行情或自行核准。VIX 市場日必須與季度首個交易日相同；跨日抓取、資料發布口徑未核或市場未收盤時只報缺。這只是季度研究來源審閱，不拿每日總分替代季度分數，也不自動上線。

月初碰到休市或資料未到時保持原版。待資料具日期、核准與授權證據，提交核准輸入 JSON 至 main 時會立即再跑，不必等次月。只改程式的推送仍為乾跑。交易日以 XNYS 實際收盤加 30 分鐘判斷當日是否可納入；資料仍須通過所有日期、來源及證據檢查，不能把這個時間當作行情已正式取得。

### 月更與單家更新
既有每月 1 日台灣 16:00 排程不變。新目標各家分開核，有一家確認就維護該家的日期、點位和來源，不用等湊齊五家。核准檔的 `monthly_revisions[]` 各列有 `as_of`；內附 `banks` 可只列改變的機構，或另附同日期與同口徑的 `macro_safe` 原 22 欄。核准檔提交即跑雙站發布，不等下月。最近有效據點依個別日期選用，不回寫季度曲線原始歷史。Macro-SaFe 改月更新時，與前季正式點依實際日距換算成每 91.3125 天斜率；同口徑未核即沿用上筆並標示日期，不拿日版總分替代。年底點位和同期三月實際價格報酬是不同指標。

- GitHub Action 另於每日台灣 08:18 檢查已登記、同研究團隊的五家來源。每家各自通過日期、年底目標、來源及版本核對就更新該家；來源不可讀或同日相互矛盾時保留已核實值，不影響其他家。新原件須入對應的同口徑來源。收據只在教育版及工程版都讀回通過後記錄；已有產物但缺成功收據，下一輪會自動補發。
- 銀行原始值圖增列獨立的年底指數**點位**圖，總覽將五個點位同軸列出；季度百分點微分仍使用正式季度觀察，不能把指數點位當百分比。Macro-SaFe 仍於每月 1 日 16:00 以原規則查核並在有合規同口徑原始輸入時計算、重繪；缺證時保留原資料日期，不以日版總分替代。

- 每月 1 日 16:00 台灣為固定查核截點；延後執行或重跑仍按原截點，不吸收事後發布資料。月更審閱以已完成的紐約交易日、VIX 市場日期和封存時間辨識快照。V70 日檔常用台灣日期標籤（例如台灣 12/1 的快照，市場截點是紐約 11/30），不可只比字面日期。來源審閱另標不同的估值代理及其他待核口徑，不能直接晉升為原研究正式值。

歷史估值採用 NDX／S&P 500 指數代理與 MSCI ACWI 財報口徑，不能拿 QQQ／SPY／VT 基金 Forward P/E 同名替代。歷史資料商 [History of Market 權利說明](https://historyofmarket.com/license/) 對第三方授權的 forward P/E 另有限制，不把整站 API 的一般授權當作該序列公開再用核准。

### Macro-SaFe rolling five-year window

The displayed window is the most recent 60 **completed New York calendar
months**, with one row per month. Adjacent comparable differences are
current score minus previous score (score points/month), with one additional
preceding month read when it exists. NaN breaks lines at missing months.
Render the actual monthly score/difference coverage in both editions; two
archived observations are points, not a historical trend. Quarterly research
remains separate and must not be interpolated as monthly observations.

For 2026-11 the display window is 2021-12 to 2026-11. The official archived
daily total begins in 2026-10. The older handoff contains quarterly
research observations and explicitly does not contain corresponding monthly
official totals. To backfill, archive the source observations available by
each month-end, including release/vintage evidence, original input definitions
and appropriate display permissions. Recompute using a pinned, comparable
method. A reconstruction must be labeled as such; don't merge research values
into the formal archive, silently change indicator definitions, use later
revisions as then-known values, or report 60 dates as 60 verified scores.
