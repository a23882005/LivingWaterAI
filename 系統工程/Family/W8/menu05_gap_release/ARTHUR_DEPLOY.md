# 05｜Arthur 單次掛載與回退

**尚未上線。** 只限系統管理員在已登入的 Arthur 原 Work 執行。不要把原串、登入回執、絕對路徑、私有檔 ID、答案或服務憑證放進公開庫、Site 設定、瀏覽器參數或 PR 記錄。

## 優先路徑｜沿用原 Work.run，無新服務

只限最新 01 登入的 Arthur 原串。已查到 Arthur 曾切換對話，不能沿用舊網址。管理員須能在原 Work 讀取本人現行登入、辨識來源串和實際自動送達事件、掛入原畫面元件，並核定下文第 2 節的權威私有目錄。**不需要 ASGI 或 MCP 伺服器。** 不可將普通 HTML、Sources、單次工具 RPC 成功或輸入框預填當成收件。

v14 的 worker/menu05.html 有 sendFollowUpMessage 和 ui/message，但 worker/menu05-tool.js 的 validMenu05Page 只准舊卡固定格式，無法傳這次的標記。此次 Worker 日誌只有資源讀取證據。新分流不改 v14。宿主若無法證明一次點擊直接在原串完成送達，停在候選包。

在 Git 工作樹的本目錄打包至新位置，僅供私有候選載入，不能覆蓋正式包。

```sh
sh stage-menu05.sh "$PRIVATE_STAGE/menu05-pilot" --in-work
(cd "$PRIVATE_STAGE/menu05-pilot" && sha256sum -c SHA256SUMS)
```

包根的 arthur_menu_entry.py 和 family_conversation_lease.py 配合 RuntimeKit(包根) 載入 runtime/core/系統工程/Family/W8。包含現有研究引擎，但首答掛載不開放研究。sources/ 下的 Arthur_Menu05.py、MOU_Menu05.py、Joseph_Menu05.py、Lilian_Menu05.py 是各戶獨立的來源入口，後三份拒絕掛載。只由宿主核對來源檔版本後載入本戶檔案。既有 Work 必須已載入候選入口並有 enable_menu05_messages 方法，不得用新程序重建登入或借用舊串。

```python
from Arthur_Menu05 import mount

# 由宿主提供同一個已核 ArthurWork(5)、RuntimeKit、權威專用目錄與當次登入。
html = mount(work, load_runtime=kit, private_directory=verified_directory,
             thread=current_thread, latest_receipt=current_receipt, read_login=read_login)

def receive(text, *, thread, latest_receipt, evidence=None):
    return work.run(work_dir=original_work_dir, load_runtime=kit, fetch_drive=None,
                    payload=text, menu05_thread=thread, menu05_receipt=latest_receipt,
                    menu05_received=evidence, read_login=read_login)

opening = receive("05", thread=current_thread, latest_receipt=current_receipt)
```

把 html 和 opening 作為同一元件的資源與 structuredContent。只在本次 05 內使用。原 Work 保留 WorkMessageTrial 的隨機標記表，每個標記固定對應一個首題選項、輪次、分類版及 revision。元件僅送 `05｜W1｜<32 位小寫十六進位>`。回件走原元件的 toolOutput 或 ui/notifications/tool-result。若宿主僅提供文字提示，無法套用此契約。

`evidence` 是**本候選要求的宿主映射**，ChatGPT 並未保證提供這個物件。宿主須從實際送達紀錄取得 transport（ui/message 或 sendFollowUpMessage）、thread、message_id、text、automatic（確實一點直接送達才為 True）。不可從提示文字、HTML 或 RPC 成功自行補欄。每次重新核對當前 01 回執與事件所屬原串。只有原畫面實點「全球不含美國」後才接收以下回呼，不能人工代填。

```python
view = receive(delivered_text, thread=verified_event_thread,
               latest_receipt=fresh_receipt, evidence=verified_event)
proof = view["receipt"]
assert proof["choice_id"] == "world_ex_us" and proof["next_topic"] == "regional_index"
assert not proof["research_started"] and view["current_question"]["number"] == 2
```

核對同串 message_digest、event_digest、version、revision 與第二題實際顯示。以讀回為準。舊輪、既有答案或 completed 都不試寫。第二題停止，沒有 START 權限。回退時解除這次元件和事件分流，呼叫 `work.disable_menu05_messages()`，繼續原版本並保留 JSON。以下 MCP 路徑僅為備選，不得同時掛載。

## 1. 現有入口和執行邊界

| 位置 | 已核對的事實 | 操作界線 |
| --- | --- | --- |
| Arthur 選單與操作小幫手 | Sites 擁有者可查到 v14 已發布，來源 `a2f0341c3d687ce204bee9680f9dc0d1c2bd56fc`，自訂受眾。正式入口為 `POST https://arthur-menu-controls.greatwolf4.chatgpt.site/mcp`。 | 未帶權杖的 tools/list 回 HTTP 401。登入連接器可見 open_family_menu05，沒有 menu05_open、menu05_work。 |
| Site 原始碼 | `.openai/hosting.json` 只有 mcp，D1、R2 都是 null。scripts/build.sh 把 worker/menu05-tool.js、worker/menu05.html 及 worker/index.js 組為 dist/server/index.js。 | worker/index.js 的 handleRpc 在 tools/list、resources/list、resources/read、tools/call 註冊舊卡。ui://arthur/menu05-backed-v2.html 只用 sendFollowUpMessage 或 ui/message。沒有 Python 程序或私人 Work。 |
| Site 權限 | 現行 Site 連線有 resource.invoke、email、offline_access。部署環境變數為空。 | Site 身分不證明原串或家庭登入。此處沒有 Sites 外掛資格列舉工具可核准另一個 Python 連接器，不能假設可轉呼叫。Sites 的受支援發布產物為 Worker ESM；無法用環境變數把本機 stdio 變成遠端工具。 |
| 家庭 Work | `entries/arthur_menu_entry.py` 的 ArthurWork 由 check_menu_login 核對原登入回執。其 run() 在 05 讀取 W8/on_demand_public.py。 | 只有持有該已核 Work 及原串的執行宿主能做下列綁定。此 PR 沒有更改登入流程，也沒有假定現行 Sites 已有 ASGI。 |

**唯一需要交接的權限**是能管理 Arthur 原 Work 的 Python 執行環境和該串工具路由，並可核定本戶正式儲存的管理員。單有 Arthur Site 擁有者、GitHub 合併權或 Library 搜尋權不能完成。此處無法從 Library 確認 Arthur 正式檔案映射，未驗證為正式進度或可寫目錄。

## 2. 備選 MCP 路徑啟用前先核實

1. 限已授權、可在原 Work 內註冊 MCP Apps 的 Python 宿主。它必須提供目前已核實的 ArthurWork(5)、伺服端原串識別、可信的既有私有路由和儲存映射。每一請求重新核登入有效性、戶別與該原串。不得拿瀏覽器提供的 conversation_id、網址、email 或 member 代替。ArthurWork.require_login() 只重用當次 Work，不能獨自判定新請求來自哪一串。
2. 只接受已核准的權威 POSIX 專用目錄（工作程序所有、0700、支援 flock、同目錄硬連結與原子替換）。必須事先核對既有檔案映射。**若正式檔只在 Library 而無此映射，停止。** 不得另建空目錄、下載副本、將 Library ID 當 POSIX ID 或試寫 Sources。原生 Library 僅能由獲授權宿主依已綁目錄、原 ID 與 expected_current_version 原子更新，這個 POSIX 實作沒有 Library 授權。
3. 此試行不需要帳本、市場資料、發送訊息、刪除檔案或其他戶別權限。未結輪、完成輪、舊格式、錯版本或非空答案都不可用來做試行。試行不改正式四戶指標。

## 3. 安裝和註冊

在 PR 的 menu05_gap_release 目錄執行。程式安裝位置與家人的進度目錄分開。使用 Python 3.12，僅在宿主既有的私有部署環境安裝。

```sh
set -eu
: "${MENU05_RELEASE:?指定新的絕對程式安裝路徑}"
sh stage-menu05.sh "$MENU05_RELEASE"
python -m pip install -r "$MENU05_RELEASE/requirements.txt"
cd "$MENU05_RELEASE"
python -B -c 'from menu05_work_bridge import ArthurTrial, RESOURCE, OPEN_TOOL, TOOL; print(RESOURCE, OPEN_TOOL["name"], TOOL["name"])'
```

在該串專屬的既有 Python ASGI 應用內執行一次下列掛載。把剛才的安裝目錄置於該程序模組搜尋路徑首位，確認沒有載入舊版同名模組。必須由已驗證 Work 的路由管理者提供下面變數。不要開啟新的網路監聽埠。

```python
from starlette.routing import Route
from menu05_work_bridge import ArthurTrial

# work 是本串已驗登入的現行 ArthurWork 物件，thread 是該串穩定識別。
# directory 是已核定的進度目錄。host 為內部 Host 值（含必要連接埠）。
# origins 是既有閘道允許的完整 Origin 清單，不能用萬用字元。
pilot = ArthurTrial(work, directory, thread, host=host, origins=origins)
path = "/family/menu05/arthur/mcp"
assert not any(getattr(r, "path", None) == path for r in app.router.routes)
route = Route(path, pilot, methods=["POST"])
app.router.routes.insert(0, route)
```

管理員在原 Work 已有的認證中介層把**每次驗證取得**的物件與原串識別傳入 ASGI scope。掛載與請求須沿同一 Work 物件、同一程序。不可在全站寫死預設值，不可從 HTTP 輸入複製欄位。

```python
scope.setdefault("state", {}).update(menu05_work=current_work, menu05_thread=current_thread)
```

在本串既有工具路由中，將該私有 POST 路徑作為 Streamable HTTP 目的地。只對此 Arthur Work 啟用。未經核准的外部 MCP URL 不得替代。若現行 Work 不具備此路由管理能力，停止於此，不要發布 Site 或讓家人改設定。這是新增的私有路由，並非 v14 已存在的網址。

- `ArthurTrial` 呼叫 `bind_work(..., selection_only=True, attach=False)`，不改原 Work 選單。SDK 回覆 tools/list 與 resources/list。核對 menu05_open、menu05_work 及 ui://family/menu05-work.html。menu05_work 限 App。若只有 open_family_menu05，立刻停用。
- 將該串原 05 的試行呼叫交給 menu05_open，參數為空物件。現有 HTML 會自行呼叫 menu05_work。僅此路徑接收選答，不能把預覽狀態或工具參數人工代填成手機事件。

## 4. 一次驗收與退出

開啟不建檔。管理員只在原串實際畫面點第一題「全球不含美國」一次。核對該次 tools/call 成功回件、下一題 regional_index 和同一程序中的以下讀回。沒有原串真按就不執行代按，不要求家人重登或錄影。

```python
receipt = pilot.receipt()
assert receipt["choice_id"] == "world_ex_us"
assert receipt["next_topic"] == "regional_index" and not receipt["research_started"]
```

receipt() 從權威目錄重新讀取，核對本次 trial_id、戶別、原串、檔案版本及實際答案。首答只有新建版本 0 的權限。遇到任何既有 Arthur_Menu05.json，包含空白檔，停止掛載。可在私有驗收記錄內核對 event_digest（該次 action_id 的 SHA-256 前 16 碼）、版本及時間。無匹配即失敗。不將程式讀回單獨當作手機證據。第二次不同操作、START、GET_RESULT 均拒絕。

成功或失敗後都先移除本串臨時的 05 工具路由，再執行以下回退。保留正式 JSON 與任何已接受的選擇，不改來源。沒有發布過新 Site 版本，無須重發 v14。

```python
pilot.close()
app.router.routes.remove(route)
```

只有首答驗通、已復核授權之後才另接研究。以同一 Work 的受核 public_search（research_facts）、menu05_sources、未完成條件 normalizer 和原串回查 delivery 呼叫 bind_work。沒有這些能力時不得啟用完整模式，TOOL_FETCH_REQUIRED 不是研究成果。核實全部證據及實際交付後才保留 completed，查看不寫入，新輪首筆有效選答成功才原子換輪。四戶仍須各自驗收。


## 版本核對及回退

在原始碼目錄執行 `sha256sum -c menu05-release.sha256`，核對四份來源入口與同版橋接、題庫和研究程式。只將 Arthur_Menu05.py 納入本次私有包。正式 Sources 若無法讀回核對，停止切換。包內 rollback/ 是從 v1.1.19 的 76df590 抽出的 Arthur 入口和 05 程式，僅作為原完整包的還原檔。先撤掉本串試行，還原原包的 05 指標，不把 rollback/ 當作獨立服務。保留私有 JSON 與工作紀錄。

正式研究須另經核准。只有全部請求都在呼叫提供器前回 TOOL_FETCH_REQUIRED 才標 RETRY，下一次查看進度沿用 job_id、另記嘗試序號。來源逾時或部分已執行時只查既有工作，不能再次按開始。未完成的條件保留在私有工作 context 供核准的處理器補齊，未取得完整驗證結果不能交付。
