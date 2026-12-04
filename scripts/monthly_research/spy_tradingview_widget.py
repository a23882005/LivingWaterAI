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
