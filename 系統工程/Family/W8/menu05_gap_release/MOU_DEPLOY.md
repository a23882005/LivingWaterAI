# 05｜MOU 單次掛載與回退

**尚未上線。** 只限系統管理員在已登入的 MOU 原 Work 執行。不要把原串、登入回執、絕對路徑、私有檔 ID、答案或服務憑證放進公開庫、Site 設定、瀏覽器參數或 PR 記錄。

## 1. 現有入口和執行邊界

| 位置 | 已核對的事實 | 操作界線 |
| --- | --- | --- |
| Arthur 選單與操作小幫手 | Sites 擁有者可查到 v14 已發布，來源 `a2f0341c3d687ce204bee9680f9dc0d1c2bd56fc`，自訂受眾。正式入口為 `POST https://arthur-menu-controls.greatwolf4.chatgpt.site/mcp`。 | 未帶權杖的 tools/list 回 HTTP 401。登入連接器可見 open_family_menu05，沒有 menu05_open、menu05_work。 |
| Site 原始碼 | `.openai/hosting.json` 只有 mcp，D1、R2 都是 null。scripts/build.sh 把 worker/menu05-tool.js、worker/menu05.html 及 worker/index.js 組為 dist/server/index.js。 | worker/index.js 的 handleRpc 在 tools/list、resources/list、resources/read、tools/call 註冊舊卡。ui://arthur/menu05-backed-v2.html 只用 sendFollowUpMessage 或 ui/message。沒有 Python 程序或私人 Work。 |
| Site 權限 | 現行 Site 連線有 resource.invoke、email、offline_access。部署環境變數為空。 | Site 身分不證明原串或家庭登入。此處沒有 Sites 外掛資格列舉工具可核准另一個 Python 連接器，不能假設可轉呼叫。Sites 的受支援發布產物為 Worker ESM；無法用環境變數把本機 stdio 變成遠端工具。 |
| 家庭 Work | `entries/mou_menu_entry.py` 的 MOUWork 由 check_menu_login 核對原登入回執。其 run() 在 05 讀取 W8/on_demand_public.py。 | 只有持有該已核 Work 及原串的執行宿主能做下列綁定。此 PR 沒有更改登入流程，也沒有假定現行 Sites 已有 ASGI。 |

**唯一需要交接的權限**是能管理 MOU 原 Work 的 Python 執行環境和該串工具路由，並可核定本戶正式儲存的管理員。單有 Arthur Site 擁有者、GitHub 合併權或 Library 搜尋權不能完成。此處只查到同名 Library 檔中繼資料 v1，未驗證為正式進度或可寫目錄。

## 2. 啟用前先核實

1. 限已授權、可在原 Work 內註冊 MCP Apps 的 Python 宿主。它必須提供目前已核實的 MOUWork(5)、伺服端原串識別、可信的既有私有路由和儲存映射。每一請求重新核登入有效性、戶別與該原串。不得拿瀏覽器提供的 conversation_id、網址、email 或 member 代替。MOUWork.require_login() 只重用當次 Work，不能獨自判定新請求來自哪一串。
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
python -B -c 'from menu05_work_bridge import MOUTrial, RESOURCE, OPEN_TOOL, TOOL; print(RESOURCE, OPEN_TOOL["name"], TOOL["name"])'
```

在該串專屬的既有 Python ASGI 應用內執行一次下列掛載。把剛才的安裝目錄置於該程序模組搜尋路徑首位，確認沒有載入舊版同名模組。必須由已驗證 Work 的路由管理者提供下面變數。不要開啟新的網路監聽埠。

```python
from starlette.routing import Route
from menu05_work_bridge import MOUTrial

# work 是本串已驗登入的現行 MOUWork 物件，thread 是該串穩定識別。
# directory 是已核定的進度目錄。host 為內部 Host 值（含必要連接埠）。
# origins 是既有閘道允許的完整 Origin 清單，不能用萬用字元。
pilot = MOUTrial(work, directory, thread, host=host, origins=origins)
path = "/family/menu05/mou/mcp"
assert not any(getattr(r, "path", None) == path for r in app.router.routes)
route = Route(path, pilot, methods=["POST"])
app.router.routes.insert(0, route)
```

管理員在原 Work 已有的認證中介層把**每次驗證取得**的物件與原串識別傳入 ASGI scope。掛載與請求須沿同一 Work 物件、同一程序。不可在全站寫死預設值，不可從 HTTP 輸入複製欄位。

```python
scope.setdefault("state", {}).update(menu05_work=current_work, menu05_thread=current_thread)
```

在本串既有工具路由中，將該私有 POST 路徑作為 Streamable HTTP 目的地。只對此 MOU Work 啟用。未經核准的外部 MCP URL 不得替代。若現行 Work 不具備此路由管理能力，停止於此，不要發布 Site 或讓家人改設定。這是新增的私有路由，並非 v14 已存在的網址。

- `MOUTrial` 呼叫 `bind_work(..., selection_only=True, attach=False)`，不改原 Work 選單。SDK 回覆 tools/list 與 resources/list。核對 menu05_open、menu05_work 及 ui://family/menu05-work.html。menu05_work 限 App。若只有 open_family_menu05，立刻停用。
- 將該串原 05 的試行呼叫交給 menu05_open，參數為空物件。現有 HTML 會自行呼叫 menu05_work。僅此路徑接收選答，不能把預覽狀態或工具參數人工代填成手機事件。

## 4. 一次驗收與退出

開啟不建檔。管理員只在原串實際畫面點第一題「全球不含美國」一次。核對該次 tools/call 成功回件、下一題 regional_index 和同一程序中的以下讀回。沒有原串真按就不執行代按，不要求家人重登或錄影。

```python
receipt = pilot.receipt()
assert receipt["choice_id"] == "world_ex_us"
assert receipt["next_topic"] == "regional_index" and not receipt["research_started"]
```

receipt() 從權威目錄重新讀取，核對本次 trial_id、戶別、原串、檔案版本及實際答案。原本沒有檔案則首答建檔版本 0，已核空白檔則相同邏輯 ID 且版本 +1。可在私有驗收記錄內核對 event_digest（該次 action_id 的 SHA-256 前 16 碼）、版本及時間。無匹配即失敗。不將程式讀回單獨當作手機證據。第二次不同操作、START、GET_RESULT 均拒絕。

成功或失敗後都先移除本串臨時的 05 工具路由，再執行以下回退。保留正式 JSON 與任何已接受的選擇，不改來源。沒有發布過新 Site 版本，無須重發 v14。

```python
pilot.close()
app.router.routes.remove(route)
```

只有首答驗通、已復核授權之後才另接研究。以同一 Work 的受核 public_search（research_facts）、menu05_sources、未完成條件 normalizer 和原串回查 delivery 呼叫 bind_work。沒有這些能力時不得啟用完整模式，TOOL_FETCH_REQUIRED 不是研究成果。核實全部證據及實際交付後才保留 completed，查看不寫入，新輪首筆有效選答成功才原子換輪。四戶仍須各自驗收。
