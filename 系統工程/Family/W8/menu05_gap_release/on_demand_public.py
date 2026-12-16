"""W8 ChatGPT-on-demand Family menu 05/08/09 with verified public evidence.

The ChatGPT executor uses its web search to supply a trusted fetch callback.
No Python network, background server, or hardcoded headlines are required.
These research/news handlers do not alter official DBs or authorize trades.
"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import importlib.util
import re
from secrets import token_hex
from threading import RLock

_STOCK=Path(__file__).with_name("official_news.py")
_SYMBOL=re.compile(r"(?:[A-Z][A-Z0-9.^_-]{0,14}|[0-9]{4,6}[A-Z]?(?:\.TWO?)?)\Z")
_ALLOWED=frozenset(("theme","tickers"))

def _load_holding_identity():
    spec=importlib.util.spec_from_file_location("w8_family_news_identity",_STOCK)
    if spec is None or spec.loader is None:
        raise RuntimeError("FAMILY_HOLDINGS_NEWS_HELPER_MISSING")
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

def _load_menu05():
    spec = importlib.util.spec_from_file_location(
        "family_menu05_gap_research", Path(__file__).with_name("menu05_gap_research.py"))
    if spec is None or spec.loader is None:
        raise RuntimeError("FAMILY_MENU05_HELPER_MISSING")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def _validate_articles(articles, max_items):
    if not isinstance(articles,list) or len(articles)>max_items:
        raise ValueError("TRUSTED_PUBLIC_ARTICLES_REQUIRED")
    now=datetime.now(timezone.utc)
    seen=set()
    clean=[]
    for article in articles:
        if not isinstance(article,dict):
            raise ValueError("UNVERIFIED_NEWS_ITEM")
        title,url,date,source=(article.get("title"),article.get("url"),
                               article.get("published_at_utc"),article.get("source"))
        if (not isinstance(title,str) or not title.strip() or len(title)>260
            or not isinstance(url,str) or not url.startswith("https://")
            or len(url)>2048 or not isinstance(date,str)
            or not isinstance(source,str) or not source.strip()):
            raise ValueError("UNVERIFIED_NEWS_ITEM")
        try:
            published=datetime.fromisoformat(date.replace("Z","+00:00"))
        except ValueError:
            raise ValueError("INVALID_NEWS_TIMESTAMP") from None
        if (published.tzinfo is None or
            not now-timedelta(days=3)<=published.astimezone(timezone.utc)<=now+timedelta(hours=1)):
            raise ValueError("STALE_OR_FUTURE_NEWS_ITEM")
        if url not in seen:
            clean.append({"title":title.strip(),"url":url,
                          "published_at_utc":published.astimezone(timezone.utc).isoformat(),
                          "source":source.strip()[:100]})
            seen.add(url)
    return clean

def _fetch_or_handoff(fetcher,operation,query,max_items):
    if fetcher is None:
        return {"status":"TOOL_FETCH_REQUIRED","operation":operation,
                "source_query":query,"max_items":max_items,
                "required_evidence":["title","url","published_at_utc","source"],
                "trade_authorization":"NONE"}
    if not callable(fetcher):
        raise TypeError("TRUSTED_PUBLIC_FETCHER_REQUIRED")
    items=_validate_articles(fetcher(operation,query,max_items),max_items)
    return {"status":"OK" if items else "DATA_UNAVAILABLE",
            "as_of_utc":datetime.now(timezone.utc).isoformat(),
            "source":"TRUSTED_CHATGPT_ON_DEMAND_PUBLIC_SEARCH",
            "headlines":items,"trade_authorization":"NONE"}

GROUPS = ('標的搜尋與配置缺口', '現有組合優化', '市況、估值與產業機會', '標的分析與產品比較')
OPTION_ICONS = (
    "🌍", "🗺️", "🔭", "🧩", "🔁",
    "🌱", "🛡️", "⚖️", "🔗", "✂️",
    "💎", "🌦️", "🧭", "🏭", "🔬",
    "🔎", "🆚", "🧺", "📜", "💬",
)
OPTIONS = (
    ('跨地區分散', '找能分散到多個國家或地區的 ETF', 'fill_gap', '跨地區 ETF：已說全球、非美或其他範圍就直接查。列實際覆蓋市場、指數、集中風險和成本，不拿掛牌地當投資地區。'),
    ('地區大盤', '找特定國家或地區的大盤 ETF', 'fill_gap', '特定地區大盤：只在地區未提供時問地區。先驗真是大盤，再列可比候選；同區域單一產業、窄主題另列，不當成命中。'),
    ('產業主題', '找指定產業或投資主題的股票、ETF', 'fill_gap', '產業／主題：用本人指定題目查相關股票與 ETF。先說是直接曝險還是只有部分成分，再列集中風險。沒指定主題只問哪一個。'),
    ('配置缺口', '找能補足指定資產類別或地區的標的', 'fill_gap', '補資產或地區缺口：若家人已說缺哪塊，以該缺口找候選，不需讀帳。若是要系統找出「我缺什麼」，先釐清是對照本人持倉、核准目標，還是公開基準。三種基準清楚標示，不能互相頂替。'),
    ('同用途替代', '找與現有標的用途相近的替代選擇', 'fill_gap', '同用途替代：先保留原用途、範圍與限制；家人說同指數才要求同指數。比較實際曝險、費用、流動性與追蹤。只有不同用途產品時明說，不湊候選。'),
    ('成長補強', '從現有持倉找提高長期報酬潛力的方向', 'fill_gap', '提高長期報酬潛力：用本人提供的組合或按原規則以本戶正式持倉比較，找能補長期成長來源的方向。同時列額外波動、集中、匯率等代價；不拿過往報酬當預期或保證。'),
    ('分散風險', '找降低整體波動或集中風險的做法', 'fill_gap', '降波動或集中：先分清要降低全組合的價值波動，還是降低個別公司、產業或地區權重。已有指定就不問。只有成分資料時可以算集中，不可以聲稱已算出整戶波動。'),
    ('成長與降風險', '比較偏成長和偏降低風險的兩種方案', 'fill_gap', '成長方案對照降風險方案：同一組合、同截止、同幣別、同投入方式、同分母。逐欄列用途、已知曝險變化、代價與還缺什麼；新增資金與從原部位挪用分開算。只允許已說清楚的金額或比例作研究假設，不自行填定。'),
    ('重疊曝險', '看新增標的是否和現有持倉重疊、讓部位更集中', 'fill_gap', '新標的重複曝險：同口徑拆直接持股、ETF 間接持有及重複來源。涵蓋不全時列已知部分與未知項；缺權重，不報精確前後差。'),
    ('簡化持倉', '找功能重複的持倉及成本較低的替代選擇', 'fill_gap', '簡化／找較低成本替代：先對照現有標的用途及曝險，再比費用、交易成本與追蹤。費用較低但用途不同，分開說，不直接叫家人賣掉。現況與正式目標各用自己的原資料。'),
    ('可能低估', '找目前可能被低估、值得進一步研究的標的', 'understand', '可能低估：家人已指定市場或類型就照做；若範圍太大，問一次範圍。每個候選列估值口徑、日期、比較對象、折價可能有何原因、什麼證據會推翻。個股依產業挑適合的獲利或現金流指標；股票 ETF 看成分整體估值及覆蓋，不能以 ETF 單位價格當便宜；債券 ETF 看同信用與存續期間的殖利率、利差，不能套股票本益比。缺少足以比較的資料就不貼「低估」標籤。'),
    ('市場環境', '了解目前的市場環境和主要影響因素', 'understand', '現在的市場環境：以 07／V70 已核、標日期的總經結果作背景；如有適用且已核的公開證據，可補公司獲利及市場廣度。分開寫讀到的事實、據此作的判斷，以及相反線索。看不到新資料就說最後可核日期，不把舊快照說成現在，也不在 05 重算 V70。'),
    ('進攻防禦', '比較目前較偏進攻或防禦的產品及風險', 'compare', '進攻或防禦：05 直接說本輪較適合優先研究或增加哪一類曝險、哪一類先放慢，以及理由、失效條件和主要風險。比較兩類產品相對於同一個配置目的；市場線索衝突時，給可執行的條件式優先順序，不只陳列兩邊。若家人要這輪投入比例、金額或分批且正式 04 輸出可按原規則取得，留在本輪 05 引用並顯示正式結果，附適用條件與來源日期。不另造算法或金額。若正式金額未出，仍在 05 給研究與投入方向，明說哪些金額資料缺失，不只丟連結。'),
    ('產業優先順序', '找值得優先研究、以及需要留意的產業', 'understand', '哪些產業先研究：先核市場範圍。把需求與獲利方向、估值、總經敏感度及風險放在同一比較口徑；有證據才排研究順序，反面證據一併列出。資料不齊可以並列，但不硬做市場全排行、不把短期漲幅當成推薦。'),
    ('指定產業', '分析指定產業的估值、成長動力與下行風險', 'understand', '分析指定產業：已給產業就直接做，沒給才問。答「目前估值、成長驅動、下行風險、什麼條件下改看法」，同日或標清楚不同資料日期。不套其他產業的評價標準。'),
    ('單檔研究', '看懂指定股票或 ETF 的投資內容與風險', 'understand', '單檔：先認本人指定的正式商品，列投資範圍、角色、主要風險與來源日期；名稱已可識別不再問代號。'),
    ('多檔比較', '比較指定的兩檔以上股票或 ETF', 'compare', '多檔：以本人指定標的按同期間、幣別、成分口徑比較。哪一項不能同口徑就分開顯示，不硬比。'),
    ('股票ETF類型', '比較不同類型的股票 ETF', 'compare', '股票 ETF 類型：比較實際指數規則、底層公司／產業／地區、成本與類型風險；不把配息率當總報酬。'),
    ('債券ETF類型', '比較不同類型的債券 ETF', 'compare', '債券 ETF 類型：以已核信用、存續期間、幣別及避險口徑比較，列利率風險、信用風險，不以配息率判高低。'),
    ('還沒方向', '還沒想好，先問我一個問題', 'understand', '還沒方向：只問「想先找新標的、改善手上組合，還是看市場？」選完留在 05，已說清楚的方向不重問、不讀本戶。'),
)

DIRECTION = "想先找新標的、改善手上組合，還是看市場？"
DELIVERY = ("留在 05，先給有證據支持的研究方向，再列基準、日期、來源、風險、翻轉條件與下一步。"
            "可回答的部分先回答，只問一個會改變結論的缺項。本人未明確要求使用本戶時只用公開資料或本人假設。"
            "可合併的地區、曝險與風險條件全部保留。不同問題分開交付。")
def _question_choices(state):
    cursor = state.get("cursor", 0)
    prefix = f"05｜{state['round']}｜{state['revision']}｜"
    return [
        {"label": "要", "message": prefix + f"答題:{cursor}:要"},
        {"label": "不要", "message": prefix + f"答題:{cursor}:不要"},
        {"label": "不用再找，開始研究", "message": prefix + "開始研究"},
    ]


def _pending_page(state, supplement=None):
    chosen = [{"topic": OPTIONS[i][0], "intent": OPTIONS[i][2], "instructions": OPTIONS[i][3]}
              for i in state["selected"] if i != 19]
    return {
        "status": "MENU05_RESEARCH_PENDING",
        "round": state["round"], "revision": state["revision"],
        "selected": [OPTIONS[i][0] for i in state["selected"]], "questions": chosen,
        "text": "已停止出題，保留本輪已選方向。" + ("" if chosen else DIRECTION),
        "resume_message": _question_choices(state)[2]["message"],
        **({"supplement": supplement} if supplement else {}),
        "instructions": (
            "留在本輪研究，不顯示下一題。沿 resume_message 和同一 work_dir 補齊真實 context 再執行；"
            "只補問一個會改變結論的缺項；不自動重試失敗來源。不顯示選單直到本輪完成。"
        ),
    }


def _opening_page(state, note=None):
    if state.get("research_pending"):
        return _pending_page(state)
    selected = [OPTIONS[i][0] for i in state["selected"]]
    cursor = state.get("cursor", 0)
    page = {"status": "MENU05_OPENING", "presentation": "one_question",
            "round": state["round"], "revision": state["revision"], "selected": selected}
    choices = _question_choices(state)
    if cursor < len(OPTIONS):
        question = f"要研究這個方向嗎？{OPTIONS[cursor][1]}。"
        if cursor in state["selected"]:
            question += "（已選入本輪）"
        page["question_id"] = cursor
        page["choices"] = choices
        page["reply_tokens"] = {choice["label"]: choice["message"] for choice in choices}
    elif selected:
        question = "這輪選了：" + "、".join(selected) + "。"
        page["choices"] = choices[-1:]
    else:
        question = "這輪沒有選任何研究方向，未開始研究。"
    page["text"] = "\n".join(x for x in (note, question) if x)
    if note:
        page["notice"] = note
    return page


def _attach_opening_controls(page, member):
    if page.get("status") == "MENU05_OPENING":
        page["instructions"] = (
            "顯示 text；沿同一對話主選單的一點即送原生列，choices 每個 label 獨立一列，"
            "點選後映射原 message，送回同一 work_dir。只顯示本回件選項，不開外掛卡片、"
            "不用還要再按傳送的問卷，不顯示數字、控制訊息或 Markdown 假按鍵，也不叫家人手打。此步不查資料。"
            "若無原生選項能力，說明按鍵未顯示並保留本題，不用文字冒充按鍵。"
        )
    return page


def _quote04(work, state, context, source):
    """Use the locally bound, already-issued select04 response for the requested basis."""
    if not isinstance(source, dict):
        return None
    binding = {"household": work.household, "round": state["round"],
               "listing": context.get("listing"), "basis": context.get("basis")}
    if not all(binding.values()) or source.get("binding") != binding:
        return None
    raw = source.get("response", {})
    report = raw.get("result", {})
    run_id = source.get("run_id")
    owner = report.get("owner", {})
    if (not run_id or report.get("run_id") != run_id or owner.get("client_id") != work.client_id
            or report.get("trade_action") != "NO_TRADE" or not raw.get("menu04_release_version")):
        return None
    items = [i for i in report.get("work9_result", {}).get("items", [])
             if i.get("asset_id") == binding["listing"]]
    if len(items) != 1:
        return None
    item = items[0]
    key = {"新增資金":"new_external_funding_buy_amount","既有資產":"recommended_buy_amount"}.get(binding["basis"])
    if not key:
        return None
    amount = item.get(key) or {}
    display = "本輪投入金額未定"
    if isinstance(amount, dict) and amount.get("status") == "KNOWN" and amount.get("amount") is not None and amount.get("currency"):
        display = f"{amount['currency']} {amount['amount']}"
    date = report.get("approved_account_planning", {}).get("evaluation_at")
    if not date or not source.get("source"):
        return None
    return {"version":raw["menu04_release_version"], "as_of":date, "display":display,
            "conditions":f"{binding['listing']}，{binding['basis']}；不以可用現金或持股缺口代替投入額",
            "source":source["source"]}


def _research_answer(chosen, checked, quote, asks_amount):
    """Present host-verified evidence. The host retains its original source and permissions."""
    sections = []
    if 10 in chosen:
        records = checked.get("valuations", [])
        for row in records:
            instrument = row["instrument"]
            source = row.get("source")
            comparable = (row.get("basis") and row.get("as_of") and source
                          and row.get("metric") and row.get("comparison") and row.get("observation"))
            if not comparable or not row.get("priority_reason") or not row.get("counterevidence"):
                sections.append(f"{instrument} 先觀察。缺少同口徑比較，先補估值與比較依據。")
            else:
                sections.append(f"{instrument}：{row['priority_reason']}。{row['as_of']} 的{row['metric']}："
                                f"{row['observation']}；比較基準為{row['basis']}（{row['comparison']}）。"
                                f"風險與改看法的條件：{row['counterevidence']}。來源：{source}")
        if not records:
            sections.append("先確定比較範圍，再核對同類產品估值與獲利變化；目前沒有可支持折價判斷的比較資料。")
    if any(i in chosen for i in (11, 12, 13, 14)):
        market = checked.get("market", {})
        if all(market.get(key) for key in ("direction","as_of","basis","source","contrary","reversal")):
            sections.append(f"{market['direction']}。依據 {market['as_of']} 的{market['basis']}。"
                            f"反面線索：{market['contrary']}。改變順序的條件：{market['reversal']}。來源：{market['source']}")
        else:
            sections.append("先維持現有配置，補齊同日市況、估值與反面線索後再排研究順序。")
    if asks_amount:
        if quote:
            sections.append(f"本輪正式 04 {quote['version']}（{quote['as_of']}）給出的結果為"
                            f"{quote['display']}。適用條件：{quote['conditions']}。來源：{quote['source']}")
        else:
            sections.append("本輪缺可引用的同戶、同標的與同口徑 04 正式結果，目前只提供上述研究方向。")
    return "\n\n".join(sections)


def _video_notes(rows, topics):
    """Use only individual original videos checked by the local research reader."""
    from urllib.parse import urlsplit

    notes = []
    seen = set()
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("topic") not in topics:
            continue
        if row.get("verified_original") is not True or row.get("promotional") is not False:
            continue
        fields = ("title", "publisher", "url", "reason")
        if not all(isinstance(row.get(k), str) and row[k].strip() for k in fields):
            continue
        url = row["url"]
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.path.rstrip("/") in ("", "/search", "/results") or url in seen):
            continue
        seen.add(url)
        notes.append(f"{row['title']}（{row['publisher']}）\n{url}\n為什麼給你這支：{row['reason']}")
        if len(notes) == 3:
            break
    return notes


def _submit(state, context, execute, source_reader, work):
    chosen = state["selected"]
    if not chosen or chosen == [19]:
        if chosen:
            return {"status":"NEEDS_INPUT","round":state["round"],"text":DIRECTION}
        return _opening_page(state,"還沒選任何方向，這次沒有開始研究。可以繼續這一題。")
    questions = [{"topic":OPTIONS[i][0],"intent":OPTIONS[i][2],"instructions":OPTIONS[i][3]}
                 for i in chosen if i != 19]
    # The host provides the same normalized research payload it uses for direct input.
    # Each request retains all its market, exposure, benchmark and funding conditions.
    requests = context.get("requests", [])
    if not isinstance(requests, list) or not all(
        isinstance(request, dict)
        and request.get("intent") in {"understand", "compare", "fill_gap"}
        and "menu05_action" not in request
        for request in requests
    ):
        raise ValueError("INVALID_MENU05_SUBMITTED_REQUEST")
    results = []
    for request in requests:
        try:
            results.append(execute(request))
        except (ValueError, OSError, RuntimeError) as exc:
            results.append({"status": "SOURCE_UNAVAILABLE", "reason": type(exc).__name__})
    checked, quote = {}, None
    asks_amount = context.get("include_menu04") is True
    research_topics = [OPTIONS[i][0] for i in chosen if i != 19]
    if source_reader and (research_topics or asks_amount):
        # A local adapter on this Work reads already verified results; never accept a
        # receipt or analyst opinion embedded in the family's submission as verified.
        checked = source_reader(work, state["round"], tuple(research_topics)) or {}
        if asks_amount:
            quote = _quote04(work, state, context, checked.get("menu04"))
    all_sources_failed = bool(results) and all(
        row.get("status") == "SOURCE_UNAVAILABLE" for row in results
    )
    has_evidence = not all_sources_failed and bool(
        any(row.get("status") in {"RESEARCH_EVIDENCE", "RESEARCH_SCOPE"} for row in results)
        or quote or checked.get("valuations") or checked.get("market")
    )
    answer = _research_answer(chosen, checked, quote, asks_amount)
    videos = _video_notes(checked.get("videos"), research_topics)
    if videos and answer:
        answer += "\n\n延伸觀看\n" + "\n\n".join(videos)
    return {"status":"MENU05_RESEARCH_REQUEST","results":results,"supplemental_videos":videos if results and not answer else [],"answer":answer,"round":state["round"],"questions":questions,
            "context":context,"requires_research_context":not has_evidence,
            **({"notice": "研究來源暫時無法讀取，已保留本輪勾選。請稍後回「開始研究」重試。",
                "retry_action": {"label": "開始研究", "message": f"05｜{state['round']}｜{state['revision']}｜開始研究"}}
               if all_sources_failed else {}),
            "instructions":DELIVERY + (
                " 本次查詢未完成，不要自動重試或回主選單；保留勾選。請用文字說明可回「開始研究」，不要開卡片。"
                if all_sources_failed else ""
            ) + (
                " 已選方向保持同輪。依 questions 先查公開資料或只補問必需條件，取得正式結果後才算完成；"
                "同一個開始研究動作可帶齊 context 再送進本輪，不另開新輪、不顯示回 Menu。"
                if not has_evidence else " 本輪全部研究答完後，可提示回「Menu」返回選單；補問或研究中不附。"
            ),"trade_authorization":"NONE"}

def _opening(work, payload, execute, source_reader):
    # Work is already bound to one conversation. No household ledger state is used.
    lock = work.__dict__.setdefault("_menu05_lock", RLock())
    with lock:
        action = payload.get("menu05_action","open")
        raw = payload.get("text","")
        if not isinstance(raw,str):
            raise ValueError("INVALID_MENU05_TEXT")
        raw = raw.strip()
        if raw == "不用再找，開始研究":
            raw = "開始研究"
        state = getattr(work,"_menu05_round",None)
        if action in ("open", "new_round") or (action=="text" and raw=="05"):
            # During an unsubmitted 05 round, re-opening a broken display is
            # a read/redo of the presentation, not permission to clear selections.
            if action != "new_round" and state and state["submitted"] is None:
                return _opening_page(state)
            state = {"round":token_hex(8),"revision":0,"selected":[],"submitted":None,"cursor":0}
            work._menu05_round = state
            return _opening_page(state)
        if action=="exit" or (action=="text" and raw.lower()=="menu"):
            work._menu05_round=None
            return {"status":"MENU05_EXIT"}
        question_match = None
        if raw.startswith("05｜"):
            parts=raw.split("｜",3)
            if len(parts)!=4 or not parts[2].isdecimal():
                raise ValueError("INVALID_MENU05_ACTION")
            _, token, revision, raw=parts
            if not state or token!=state["round"]:
                return {"status":"MENU05_EXPIRED","text":"這輪已結束，請沿目前畫面操作。"}
            if state["submitted"] is not None and raw=="開始研究":
                return {"status":"MENU05_ALREADY_SUBMITTED","round":token,"progress":state["submitted"]}
            if int(revision)!=state["revision"]:
                return _opening_page(state,"請沿目前畫面操作。") if state["submitted"] is None else {"status":"MENU05_ALREADY_SUBMITTED","round":token}
            known = {name for name, *_ in OPTIONS} | {"清除選擇", "開始研究"}
            # Previously issued cards can still submit a list using the legacy format below.
            question_match = re.fullmatch(r"答題:(\d+):(要|不要)", raw)
            if raw not in known and not raw.startswith("開始研究：") and not question_match:
                return _opening_page(state, "這個按鍵沒有對應到本輪動作，請沿目前畫面操作。")
        elif action not in ("text","open"):
            raise ValueError("INVALID_MENU05_ACTION")
        if raw=="不知道" and not (state and set(state["selected"]) - {19}):
            return {"status":"NEEDS_INPUT","text":DIRECTION}
        if not state:
            return {"status":"MENU05_EXPIRED","text":"請輸入 05 開始新一輪。"}
        if state["submitted"] is not None:
            if raw in ("開始研究","清除選擇") or payload.get("text","").startswith("05｜"):
                return {"status":"MENU05_ALREADY_SUBMITTED","round":state["round"]}
            context = payload.get("context") or {}
            if context.get("include_menu04") is True:
                key = (context.get("listing"), context.get("basis"))
                cache = state.setdefault("followup04", {})
                if key not in cache:
                    checked = source_reader(work, state["round"], ()) if source_reader else {}
                    quote = _quote04(work, state, context, (checked or {}).get("menu04"))
                    cache[key] = _research_answer([], {}, quote, True)
                return {"status":"MENU05_CONTINUE","request":state["submitted"],"answer":cache[key]}
            return {"status":"MENU05_CONTINUE","request":state["submitted"],"answer":raw}
        if state.get("research_pending") and raw != "開始研究":
            return _pending_page(state, None if question_match or raw in ("要", "不要") else raw)
        if question_match or raw in ("要", "不要"):
            cursor = state.get("cursor", 0)
            if cursor >= len(OPTIONS) or question_match and int(question_match[1]) != cursor:
                return _opening_page(state, "這個回答不屬於目前的題目。")
            reply = question_match[2] if question_match else raw
            if reply == "要" and cursor not in state["selected"]:
                state["selected"].append(cursor)
            if reply == "不要" and cursor in state["selected"]:
                state["selected"].remove(cursor)
            state["cursor"] = cursor + 1
            state["revision"] += 1
            return _opening_page(state)
        if payload.get("text", "").startswith("05｜") and raw.startswith("開始研究："):
            names = raw.removeprefix("開始研究：").split("、")
            indices = {option[0]: i for i, option in enumerate(OPTIONS)}
            if not all(name in indices for name in names) or len(names) != len(set(names)):
                return _opening_page(state, "請重新勾選研究方向。")
            state["selected"] = [indices[name] for name in names]
            raw = "開始研究"
        if raw=="開始研究":
            result=_submit(state,payload.get("context",{}),execute,source_reader,work)
            if state["selected"]:
                if result.get("requires_research_context") or result["status"] == "NEEDS_INPUT":
                    state["research_pending"] = True
                    result["resume_message"] = _question_choices(state)[2]["message"]
                else:
                    state["submitted"] = result
                    state["research_pending"] = False
            return result
        if raw=="清除選擇":
            state["selected"].clear()
            state["cursor"] = 0
        else:
            matches = {key: i for i, (name, label, _, _) in enumerate(OPTIONS)
                       for key in (name, label.rstrip("。"))}
            # Match complete labels first because some contain Chinese commas.
            pattern = "|".join(re.escape(key) for key in sorted(matches, key=len, reverse=True))
            tokens = re.findall(pattern, raw)
            remainder = re.sub(pattern, "", raw)
            is_selection = re.fullmatch(r"[☑☐、，,；;。\s]*", remainder)
            selected = list(dict.fromkeys(matches[token] for token in tokens)) if is_selection else []
            if not selected:
                if re.fullmatch(r"(?:選擇?|勾選)?[\d、，,和與及\s]+", raw):
                    return _opening_page(state,"請用選項名稱複選，或直接說明需求。")
                return {"status":"MENU05_DIRECT_REQUEST","text":raw,"instructions":DELIVERY,
                        "selected":[OPTIONS[i][3] for i in state["selected"]]}
            for i in selected:
                if i in state["selected"]:
                    state["selected"].remove(i)
                else:
                    state["selected"].append(i)
        state["revision"]+=1
        return _opening_page(state)


def _resume_opening(work, payload, execute, source_reader, folder):
    """Keep only the current choices in this conversation's private work directory."""
    import fcntl
    import json
    import os
    from tempfile import NamedTemporaryFile

    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / (work.menu05_session_key + ".json")
    with path.with_suffix(".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)

        def save(state, consumed):
            if state is None:
                path.unlink(missing_ok=True)
                return
            fields = {key: state[key] for key in ("round", "revision", "selected")}
            fields["cursor"] = state.get("cursor", 0)
            fields["research_pending"] = state.get("research_pending", False)
            fields["consumed"] = consumed
            with NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
                json.dump(fields, tmp)
            os.replace(tmp.name, path)

        if path.exists():
            saved = json.loads(path.read_text())
            previous = getattr(work, "_menu05_round", None) or {}
            saved.setdefault("cursor", 0)
            saved.setdefault("research_pending", False)
            keys = ("round", "revision", "selected", "cursor", "research_pending")
            if any(previous.get(k) != saved[k] for k in keys) or (
                saved["consumed"] != (previous.get("submitted") is not None)
            ):
                state = {k: saved[k] for k in keys}
                state["submitted"] = ({"status":"MENU05_ALREADY_SUBMITTED","round":state["round"],
                                       "selected":[OPTIONS[i][0] for i in state["selected"]]}
                                      if saved["consumed"] else None)
                work._menu05_round = state
        else:
            work._menu05_round = None
        if payload.get("menu05_action") == "resume":
            state = work._menu05_round
            if state and state["submitted"] is None:
                return _opening_page(state)
            return {"status":"MENU05_ALREADY_SUBMITTED" if state else "MENU05_EXPIRED"}
        result = _opening(work, payload, execute, source_reader)
        state = work._menu05_round
        save(state, state is not None and state["submitted"] is not None)
        return result


def public_handlers(official_entry,auth,*,trusted_public_fetcher=None,
                    trusted_account_change=None,compare_holdings=False,
                    research_target_reader=None, menu05_sources=None, menu05_folder=None,
                    menu05_host=None, menu05_message=None):
    if not hasattr(official_entry,"current_snapshot") or not hasattr(auth,"require_login"):
        raise ValueError("FAMILY_VERIFIED_ENTRY_REQUIRED")

    def market_news(payload):
        if not isinstance(payload,dict) or payload:
            raise ValueError("INVALID_MARKET_NEWS_PAYLOAD")
        return _fetch_or_handoff(trusted_public_fetcher,"market_news",
                                 "台灣 美國 股市 聯準會 經濟 半導體 財經",10)

    def holding_news(payload):
        if not isinstance(payload,dict) or set(payload)-{"ticker"}:
            raise ValueError("INVALID_HOLDING_NEWS_PAYLOAD")
        auth.require_login()
        snapshot=official_entry.current_snapshot()
        identity=_load_holding_identity()
        ticker=payload.get("ticker")
        if ticker is not None:
            try:
                selected=[identity.selected_holding_ticker(snapshot, ticker)]
            except ValueError as error:
                if str(error)!="TICKER_IDENTITY_UNVERIFIED":
                    raise
                return {"status":"IDENTITY_UNVERIFIED","code":str(error),
                        "message":"無法確認是否為同一檔","headlines":[],
                        "trade_authorization":"NONE"}
        else:
            selected=identity.holdings_tickers(snapshot, limit=None)
        if not selected:
            return {"status":"DATA_UNAVAILABLE",
                    "code":"CONFIRMED_CURRENT_HOLDINGS_UNAVAILABLE",
                    "headlines":[],"trade_authorization":"NONE"}
        results=[]
        for ticker in selected:
            data=_fetch_or_handoff(trusted_public_fetcher,"holding_news",
                                   ticker+" stock 股票",3)
            if data["status"]=="TOOL_FETCH_REQUIRED":
                results.append({"ticker":ticker,"query":data["source_query"]})
            else:
                results.extend(dict(article,ticker=ticker)
                               for article in data["headlines"])
        if trusted_public_fetcher is None:
            return {"status":"TOOL_FETCH_REQUIRED","operation":"holding_news",
                    "ticker_queries":results,
                    "trade_authorization":"NONE"}
        return {"status":"OK" if results else "DATA_UNAVAILABLE",
                "tickers_checked":selected,"headlines":results,
                "source":"TRUSTED_CHATGPT_ON_DEMAND_PUBLIC_SEARCH",
                "trade_authorization":"NONE"}

    def research_candidates(payload, *, _bridge_public_only=False):
        if menu05_message is not None:
            auth.require_login()
            trial, received = menu05_message
            if (not isinstance(payload, dict) or set(payload) != {"menu05_action", "text"}
                    or payload["menu05_action"] != "text" or official_entry is not auth):
                raise PermissionError("MENU05_MESSAGE_ONLY")
            return trial.dispatch(official_entry, payload["text"], received, OPTIONS)
        if (isinstance(payload, dict) and isinstance(payload.get("text"), str)
                and payload["text"].strip().startswith("05｜W1｜")):
            raise PermissionError("MENU05_INACTIVE_MARKER")
        # A verified Work can opt in without changing any household entry.
        host = menu05_host if menu05_host is not None else getattr(official_entry, "menu05_host", None)
        opening = payload in ({}, {"menu05_action": "open"}, {"menu05_action": "text", "text": "05"})
        if host is not None and (opening or
                isinstance(payload, dict) and "menu05_event" in payload):
            auth.require_login()
            if not opening and set(payload) != {"menu05_event"}:
                raise ValueError("MENU05_EVENT_ONLY")
            slot = host.verified_slot(official_entry, auth)
            if slot.household != official_entry.household:
                raise ValueError("MENU05_WRONG_HOUSEHOLD")
            spec = importlib.util.spec_from_file_location(
                "menu05_work_bridge", Path(__file__).with_name("menu05_work_bridge.py"))
            bridge = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(bridge)

            def submit(state, context):
                def execute(request):
                    if "menu05_event" in request:
                        raise ValueError("MENU05_NESTED_EVENT")
                    private = compare_holdings and getattr(slot, "holdings_authorized", False) is True
                    return research_candidates(request, _bridge_public_only=not private)
                return _submit(state, context, execute, menu05_sources, official_entry)

            event = payload.get("menu05_event", {"action": "OPEN_OR_RESUME",
                                                 "action_id": token_hex(16)})
            return bridge.handle_action(slot, event, OPTIONS, submit, DIRECTION)

        if payload == {} or isinstance(payload, dict) and "menu05_action" in payload:
            if menu05_folder is not None:
                page = _resume_opening(official_entry, payload, research_candidates, menu05_sources, menu05_folder)
            else:
                page = _opening(official_entry, payload, research_candidates, menu05_sources)
            return _attach_opening_controls(page, official_entry.household)

        if isinstance(payload, dict) and "intent" in payload:
            auth.require_login()
            return _load_menu05().run(
                payload, fetcher=trusted_public_fetcher,
                read_snapshot=official_entry.current_snapshot if compare_holdings and not _bridge_public_only else None,
                identity=_load_holding_identity(),
                target_reader=None if _bridge_public_only else research_target_reader,
            )
        if not isinstance(payload,dict) or set(payload)-_ALLOWED:
            raise ValueError("INVALID_RESEARCH_PAYLOAD")
        theme=payload.get("theme") or ""
        tickers=payload.get("tickers") or []
        if not isinstance(theme,str) or len(theme)>160 or not isinstance(tickers,list) or len(tickers)>8:
            raise ValueError("INVALID_RESEARCH_CRITERIA")
        if any(not isinstance(x,str) or not _SYMBOL.fullmatch(x) for x in tickers) or len(set(tickers))!=len(tickers):
            raise ValueError("INVALID_CANDIDATE_TICKERS")
        if not theme.strip() and not tickers:
            return {"status":"NEEDS_CRITERIA",
                    "message":"請提供想研究的產業或ETF／股票代碼。",
                    "trade_authorization":"NONE"}
        auth.require_login()
        module = _load_menu05()
        policy = module.listing_policy()
        tickers, retired = module.research_tickers(tickers, policy)
        _, retired_theme = module.research_tickers(re.findall(r"[A-Z][A-Z0-9_.-]*", theme.upper()), policy)
        retired = list(dict.fromkeys(retired + retired_theme))
        notice = module.listing_notice(policy, retired) if retired else {}
        if retired_theme:
            theme = ""
        if retired and not (tickers or theme.strip()):
            return {"status":"RESEARCH_SCOPE","candidate_instruments":[],"allocation_change":False,
                    "trade_authorization":"NONE",**notice}
        comparison={}
        if compare_holdings and tickers:
            current=official_entry.current_snapshot()
            identity=_load_holding_identity()
            comparison={ticker:identity.holding_match(current, ticker) for ticker in tickers}
        searches=[]
        if theme.strip():
            searches.append(("theme",theme.strip()+" ETF 股票 投資",5))
        listing = policy["listing"]
        searches.extend(
            (x, f"{x} {listing['exchange']} {listing['currency']} {policy['isin']} ETF"
             if x == listing["ticker"] else x+" stock ETF 股票", 3) for x in tickers
        )
        evidence={}
        for item,query,n in searches:
            evidence[item]=_fetch_or_handoff(trusted_public_fetcher,"research_candidates",query,n)
        if trusted_public_fetcher is None:
            return {"status":"TOOL_FETCH_REQUIRED","operation":"research_candidates",
                    "source_queries":[{"name":item,"query":query,"max_items":n}
                                      for item,query,n in searches],
                    "trade_authorization":"NONE",**notice}
        return {"status":"RESEARCH_EVIDENCE",
                "theme":theme.strip(),
                "candidate_instruments":[
                    {"ticker":ticker,
                     **({"held_in_current_portfolio":comparison[ticker],
                         **({"holding_comparison_message":"無法確認是否為同一檔"}
                            if comparison[ticker] is None else {})} if ticker in comparison else {}),
                     "recent_news":evidence[ticker]["headlines"],
                     "instrument_identity":"USER_REQUESTED_NOT_VERIFIED",
                     "market_price":"DATA_UNAVAILABLE","v82_decision":"NOT_EVALUATED"}
                    for ticker in tickers],
                "theme_news":evidence.get("theme",{}).get("headlines",[]),
                "allocation_change":False,"buy_recommendation":"NOT_EVALUATED",
                "source":"TRUSTED_CHATGPT_ON_DEMAND_PUBLIC_SEARCH",
                "trade_authorization":"NONE",**notice}

    def account(payload):
        if not isinstance(payload,dict) or set(payload)-{"action","current_password","new_password"}:
            raise ValueError("INVALID_ACCOUNT_PAYLOAD")
        auth.require_login()
        action=payload.get("action")
        if action is None:
            return {"status":"ACCOUNT_OPTIONS",
                    "actions":["logout","change_password"],
                    "trade_authorization":"NONE"}
        if action!="change_password":
            raise ValueError("UNKNOWN_ACCOUNT_ACTION")
        old,new=payload.get("current_password"),payload.get("new_password")
        if not isinstance(old,str) or not isinstance(new,str) or not 1<=len(old)<=256 or not 1<=len(new)<=256:
            raise ValueError("ACCOUNT_PASSWORD_INPUT_REQUIRED")
        if trusted_account_change is None:
            return {"status":"ACCOUNT_CHANGE_WRITEBACK_REQUIRED",
                    "code":"TRUSTED_ACCOUNT_DB_WRITER_NOT_CONNECTED",
                    "trade_authorization":"NONE"}
        if not callable(trusted_account_change):
            raise TypeError("TRUSTED_ACCOUNT_CHANGE_REQUIRED")
        result=trusted_account_change(old,new)
        if not isinstance(result,dict) or result.get("trade_authorization")!="NONE":
            raise ValueError("ACCOUNT_CHANGE_RESULT_INVALID")
        return result

    return {"research_candidates":research_candidates,
            "market_news":market_news,"holding_news":holding_news,
            "account":account}
