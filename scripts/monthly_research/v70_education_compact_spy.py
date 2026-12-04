"""Pair each unchanged Education figure with a compact, lazy TradingView SPY Mini."""
import argparse
import html
import json
from pathlib import Path
import re
from scripts.monthly_research.publish_v70_family_snapshot import PROTECTED, digest, pull
from scripts.monthly_research.spy_tradingview_widget import MINI_SCRIPT_URL, MINI_RANGE, SYMBOL, SYMBOL_URL

PREVIOUS_STYLE = '''<style id="v70-compact-spy-style">
.v70-spy-pair{width:min(76%,500px);min-width:min(100%,225px);margin:-12px auto clamp(36px,7vw,72px) 0;display:block}
.v70-spy-pair .tradingview-widget-container{width:100%;height:218px}
.v70-spy-pair .tradingview-widget-container__widget{width:100%;height:188px}
.v70-spy-pair h3{font-weight:600;font-size:.95rem;margin:0 0 5px}
</style>'''
# Measured all 16 Engineering PNGs: the left plot spine is 10% of image width.
# A nominal quarter is 91.3125 of 2466 calendar days in that plot, so its
# visual offset is 2.87% for 01–14 and 2.50% for the two narrower overlays.
STYLE = PREVIOUS_STYLE.replace(
    'margin:-12px auto clamp(36px,7vw,72px) 0;',
    'margin:-12px auto clamp(36px,7vw,72px) 7.13%;',
).replace('</style>', '#v70-edu-spy-15,#v70-edu-spy-16{margin-left:7.50%}\n</style>')
SCRIPT = '''<script id="v70-compact-spy-loader">
(() => {
  const hosts = [...document.querySelectorAll('[data-v70-spy-mini]')];
  function mount(host) {
    if (host.dataset.loaded) return;
    host.dataset.loaded = '1';
    const script = document.createElement('script');
    script.type = 'text/javascript';
    script.src = host.dataset.src;
    script.async = true;
    script.textContent = host.dataset.config;
    host.appendChild(script);
  }
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) {
        observer.unobserve(entry.target);
        mount(entry.target);
      }
    }, {rootMargin:'150px 0px'});
    hosts.forEach(host => observer.observe(host));
  } else hosts.forEach(mount);
})();
</script>'''
CONFIG = html.escape(json.dumps({"symbol":SYMBOL,"width":"100%","height":188,
                                 "locale":"zh_TW","dateRange":MINI_RANGE,
                                 "colorTheme":"dark","isTransparent":False,
                                 "autosize":True,"largeChartUrl":""},separators=(",",":")),quote=True)
FIG = re.compile(r'<figure id="v70-edu-chart-(\d\d)"[^>]*>.*?</figure>', re.S)
OLD = re.compile(r'<div id="v70-spy-education-comparison"[^>]*>.*?(?=<div id="v70-edu-reading-guide")',re.S)


def widget(n):
    return f'''<div class="v70-spy-pair" id="v70-edu-spy-{n}" aria-label="圖 {n} 下方的 SPY 走勢">
<h3>SPY｜過去 12 個月</h3>
<div class="tradingview-widget-container" data-v70-spy-mini data-src="{MINI_SCRIPT_URL}" data-config="{CONFIG}">
<div class="tradingview-widget-container__widget" aria-label="SPY 價格迷你圖"></div>
<div class="tradingview-widget-copyright"><a href="{SYMBOL_URL}" target="_blank" rel="noopener nofollow">SPY 走勢圖</a><span>&nbsp;by TradingView</span></div>
</div></div>'''


def transform(page):
    figs=FIG.findall(page)
    if PREVIOUS_STYLE in page:
        pairs=re.findall(r'\bid="v70-edu-spy-(\d\d)"',page)
        if figs!=[f"{n:02d}" for n in range(1,17)] or pairs!=figs:
            raise ValueError("Cannot align unexpected pairing")
        return page.replace(PREVIOUS_STYLE,STYLE,1)

    if figs!=[f"{n:02d}" for n in range(1,17)] or page.count(MINI_SCRIPT_URL)!=1 or 'id="v70-family-spy-approved"' in page:
        raise ValueError("Unexpected Education source layout")
    replaced,count=OLD.subn(STYLE+SCRIPT+"\n", page)
    if count!=1:
        raise ValueError("Missing single old Education widget")
    replaced=FIG.sub(lambda m:m[0]+widget(m[1]),replaced)
    replaced=replaced.replace('SPY 由 TradingView 獨立顯示，沿用實際交易日期，不平移、不疊到這 16 組圖上。','每組下方的 SPY 迷你圖由 TradingView 獨立顯示，保留原始交易日期，不改成三個月後的日期。')
    if len(re.findall(r'\bid="v70-edu-spy-\d\d"',replaced))!=16 or [m[0] for m in FIG.finditer(replaced)]!=[m[0] for m in FIG.finditer(page)]:
        raise ValueError("Education figure changes escaped requested scope")
    return replaced


def stage(out):
    edu=pull("","index.html")
    engine=pull(PROTECTED,"index.html",protected=True)
    daily=pull("","V70_macro_latest.json")
    out.mkdir(parents=True)
    (out/"index.html").write_text(transform(edu.decode()),encoding="utf-8")
    for name,payload in (("original",edu),("engineering",engine),("daily",daily)):
        (out/(name+".sha")).write_text(digest(payload)+"\n")


def verify(out):
    public=pull("","index.html")
    if public!=(out/"index.html").read_bytes() or pull("","")!=public:
        raise ValueError("Compact Education readback mismatch")
    if digest(pull(PROTECTED,"index.html",protected=True))!=(out/"engineering.sha").read_text().strip():
        raise ValueError("Engineering was changed")
    if digest(pull("","V70_macro_latest.json"))!=(out/"daily.sha").read_text().strip():
        raise ValueError("Education daily data was changed")
    print("16 unchanged figures each have one compact SPY mini; Engineering and feed unchanged.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("stage","verify"))
    p.add_argument("out",type=Path)
    a=p.parse_args()
    {"stage":stage,"verify":verify}[a.mode](a.out)
