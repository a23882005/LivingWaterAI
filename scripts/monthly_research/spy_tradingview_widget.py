"""Display SPY using TradingView's own single-symbol widget. No price data is read."""
import json
import re

START = "<!-- v70-spy-widget-begin -->"
END = "<!-- v70-spy-widget-end -->"
SYMBOL = "AMEX:SPY"
SYMBOL_URL = "https://www.tradingview.com/symbols/AMEX-SPY/"
SCRIPT_URL = "https://s3.tradingview.com/external-embedding/embed-widget-symbol-overview.js"
CONFIG = {
    "symbols": [["SPY", SYMBOL+"|1D"]],
    "chartType": "area", "lineWidth": 2, "lineType": 0, "autosize": True,
    "locale": "zh_TW", "colorTheme": "dark", "chartOnly": False,
    "isTransparent": False, "scalePosition": "right", "scaleMode": "Normal",
    "showVolume": False, "hideDateRanges": False, "hideMarketStatus": False,
    "hideSymbolLogo": False,
    "dateRanges": ["1m|30", "3m|60", "12m|1D", "60m|1W", "all|1M"],
}


def widget_markup():
    config = json.dumps(CONFIG, separators=(",", ":"))
    return f"""{START}
<div id="v70-spy-tradingview" role="region" aria-labelledby="v70-spy-tradingview-title" style="margin:28px 0">
  <h3 id="v70-spy-tradingview-title" style="font-size:1.15rem;font-weight:700;margin-bottom:8px">SPY｜SPDR S&amp;P 500 ETF 走勢</h3>
  <p style="margin:0 0 10px">這是 TradingView 提供的 SPY 價格走勢，並非往後三個月的預測，也不參與 MSAFE 計算。</p>
  <div class="tradingview-widget-container" style="width:100%;height:clamp(320px,56vw,470px)">
    <div class="tradingview-widget-container__widget" style="width:100%;height:calc(100% - 32px)"></div>
    <div class="tradingview-widget-copyright"><a href="{SYMBOL_URL}" rel="noopener nofollow" target="_blank"><span class="blue-text">SPY 走勢圖</span></a><span class="trademark">&nbsp;by TradingView</span></div>
    <script type="text/javascript" src="{SCRIPT_URL}" async>{config}</script>
  </div>
</div>
{END}"""


def restore_widget_after_education_projection(page):
    """Replace serialized widget DOM with the official starter markup."""
    pattern = re.escape(START) + ".*?" + re.escape(END)
    updated, count = re.subn(pattern, lambda _m: widget_markup(), page, flags=re.S)
    marker = 'id="v70-spy-tradingview"'
    if count > 1 or (marker in page and count != 1):
        raise ValueError("SPY widget lost its unique publication boundary")
    return updated

MINI_SCRIPT_URL = "https://s3.tradingview.com/external-embedding/embed-widget-mini-symbol-overview.js"
MINI_RANGE = "12M"
EDUCATION = 'id="v70-spy-education-comparison"'


def education_layout(page):
    """Add comparison to education only. Single full-width chart on each row."""
    if EDUCATION in page:
        return page
    # Extract exactly one already published, first-party MSAFE monthly image.
    existing = [m for m in re.finditer(r"<figure\b[^>]*>(?:(?!</figure>).)*</figure>",page,re.S)
                if 'src="v70-research-charts/macro_monthly.png"' in m[0]]
    if len(existing)!=1:
        raise ValueError("Education comparison requires one existing MSAFE monthly chart")
    fig=existing[0]
    markup=fig[0].replace("<figure",'<figure id="v70-education-msafe-chart"',1)
    markup=re.sub(r"<figcaption>.*?</figcaption>","<figcaption>① MSAFE 月線｜本站正式月度觀察</figcaption>",markup,flags=re.S)
    page=page[:fig.start()]+page[fig.end():]
    cfg=json.dumps({"symbol":SYMBOL, "width":"100%","height":310,"locale":"zh_TW",
                    "dateRange":MINI_RANGE,"colorTheme":"dark","isTransparent":False,
                    "autosize":True,"largeChartUrl":""},separators=(",",":"))
    block=f'''{START}
<div {EDUCATION} role="region" aria-labelledby="v70-spy-education-title" style="display:block;width:100%;margin:28px 0">
<h3 id="v70-spy-education-title" style="font-size:1.2rem;font-weight:700">MSAFE 與 SPY｜上下對照</h3>
<p>兩張圖各有各的觀察期間和刻度。SPY 顯示過去一年走勢，不代表三個月之後的預測。</p>
<div style="display:block;width:100%;margin:16px 0 36px">{markup}</div>
<div style="display:block;width:100%">
<h4 style="font-weight:700">② SPY 走勢｜過去 12 個月</h4>
<div class="tradingview-widget-container" style="width:100%;height:342px">
  <div class="tradingview-widget-container__widget" style="width:100%;height:310px"></div>
  <div class="tradingview-widget-copyright"><a href="{SYMBOL_URL}" rel="noopener nofollow" target="_blank"><span class="blue-text">SPY 走勢圖</span></a><span class="trademark">&nbsp;by TradingView</span></div>
  <script type="text/javascript" src="{MINI_SCRIPT_URL}" async>{cfg}</script>
</div>
</div></div>
{END}'''
    page,count=re.subn(re.escape(START)+".*?"+re.escape(END),lambda _m:block,page,flags=re.S)
    if count!=1:
        raise ValueError("Missing or duplicated original SPY widget")
    # The earlier quarterly visual analysis remains as an optional archive, not the default comparison.
    old_grid=re.compile(r'<div class="grid grid-cols-1 2xl:grid-cols-2 gap-5">(?:(?!</div>).)*</div>',re.S)
    page,count=old_grid.subn(lambda m:'<details id="v70-legacy-quarterly-plots" class="my-5"><summary style="cursor:pointer">歷史季度研究圖（展開查看）</summary>'+m[0]+'</details>' if 'v70-research-charts/overview.png' in m[0] else m[0],page)
    return page
