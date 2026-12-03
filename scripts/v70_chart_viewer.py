"""Accessible mobile chart zoom shared by the two V70 web outputs."""

VIEWER_MARKUP = r'''
<p class="text-xs text-slate-300 mb-2">點圖放大。可雙指縮放、按 ＋／−，或開啟原圖。</p>
<style id="v70-chart-zoom-style">
#v70-chart-zoom{box-sizing:border-box;width:min(96vw,1200px);max-width:none;max-height:94dvh;margin:auto;padding:0;border:1px solid #475569;border-radius:.8rem;background:#0f172a;color:#f1f5f9}
#v70-chart-zoom::backdrop{background:rgba(2,6,23,.82)}
#v70-zoom-controls{display:flex;align-items:center;gap:.4rem;flex-wrap:wrap;padding:.6rem;border-bottom:1px solid #475569;background:#172033}
#v70-zoom-controls button,#v70-zoom-original{min-height:42px;padding:.38rem .65rem;background:#26384c;color:#fff;border:1px solid #56708a;border-radius:.45rem;cursor:pointer}
#v70-zoom-title{flex:1 1 100%;margin:0;font-size:1rem;font-weight:bold}
#v70-zoom-frame{height:min(75dvh,750px);overflow:auto;overscroll-behavior:contain;padding:.45rem;touch-action:pan-x pan-y}
#v70-zoom-img{max-width:none;display:block;height:auto;margin-inline:auto;background:white;color:#111}
.v70-zoom-chart{display:block;min-height:48px;width:100%;cursor:zoom-in}
.v70-zoom-chart img{display:block;width:100%;height:auto}
.v70-zoom-chart:focus-visible,#v70-zoom-controls :focus-visible{outline:2px solid #67e8f9;outline-offset:3px}
</style>
<dialog id="v70-chart-zoom" aria-labelledby="v70-zoom-title">
  <div id="v70-zoom-controls">
    <h3 id="v70-zoom-title">研究圖放大檢視</h3>
    <button type="button" id="v70-zoom-out" aria-label="縮小">−</button>
    <button type="button" id="v70-zoom-in" aria-label="放大">＋</button>
    <button type="button" id="v70-zoom-reset">適合畫面</button>
    <output id="v70-zoom-scale" aria-label="縮放比例" aria-live="polite">100%</output>
    <a id="v70-zoom-original" target="_blank" rel="noopener noreferrer">開啟原圖</a>
    <button type="button" id="v70-zoom-close">關閉</button>
  </div>
  <div id="v70-zoom-frame" tabindex="0" aria-label="可捲動的放大圖"></div>
</dialog>
'''

VIEWER_SCRIPT = r'''<script id="v70-chart-zoom-script">
(() => {
  const id = name => document.getElementById(name);
  const dialog = id("v70-chart-zoom");
  if (!dialog || typeof dialog.showModal !== "function") return;
  const frame = id("v70-zoom-frame");
  const minus = id("v70-zoom-out"), plus = id("v70-zoom-in"), reset = id("v70-zoom-reset");
  const close = id("v70-zoom-close");
  let image = null, trigger = null, scale = 1, pinch = null;
  const fit = () => Math.max(1, frame.clientWidth - 20);
  function apply(next, x = frame.clientWidth / 2, y = frame.clientHeight / 2) {
    if (!image) return;
    const safe = Math.max(1, Math.min(5, next));
    const ratio = safe / scale;
    const wantedLeft = (frame.scrollLeft + x) * ratio - x;
    const wantedTop = (frame.scrollTop + y) * ratio - y;
    scale = safe;
    image.style.width = Math.round(fit() * scale) + "px";
    frame.scrollLeft = safe === 1 ? 0 : wantedLeft;
    frame.scrollTop = safe === 1 ? 0 : wantedTop;
    id("v70-zoom-scale").textContent = Math.round(scale * 100) + "%";
    minus.disabled = scale <= 1;
    plus.disabled = scale >= 5;
  }
  let moved = false;
  function open(anchor) {
    trigger = anchor;
    pinch = null;
    moved = false;
    scale = 1;
    const preview = anchor.querySelector("img");
    const alt = preview?.alt || "研究圖";
    id("v70-zoom-title").textContent = alt;
    id("v70-zoom-original").href = anchor.href;
    image = document.createElement("img");
    image.id = "v70-zoom-img";
    image.alt = alt;
    image.src = anchor.href;
    frame.replaceChildren(image);
    dialog.showModal();
    apply(1);
    close.focus();
  }
  for (const anchor of document.querySelectorAll('#v703-research-charts .v70-zoom-chart')) {
    anchor.addEventListener("click", event => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button > 0) return;
      event.preventDefault();
      open(anchor);
    });
  }
  plus.addEventListener("click", () => apply(scale * 1.5));
  minus.addEventListener("click", () => apply(scale / 1.5));
  reset.addEventListener("click", () => apply(1));
  close.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => {
    frame.replaceChildren();
    image = null;
    pinch = null;
    if (trigger) trigger.focus({preventScroll: true});
  });
  frame.addEventListener("dblclick", e => {
    if (moved) return;
    const r = frame.getBoundingClientRect();
    apply(scale > 1 ? 1 : 2, e.clientX - r.left, e.clientY - r.top);
  });
  const distance = touches => Math.hypot(touches[1].clientX - touches[0].clientX,
                                         touches[1].clientY - touches[0].clientY);
  frame.addEventListener("touchstart", event => {
    if (event.touches.length !== 2) { moved = false; return; }
    event.preventDefault();
    moved = true;
    pinch = {size: Math.max(1, distance(event.touches)), scale};
  }, {passive: false});
  frame.addEventListener("touchmove", event => {
    if (!pinch || event.touches.length !== 2) return;
    event.preventDefault();
    const r = frame.getBoundingClientRect();
    const [a, b] = event.touches;
    apply(pinch.scale * distance(event.touches) / pinch.size,
          (a.clientX + b.clientX) / 2 - r.left, (a.clientY + b.clientY) / 2 - r.top);
  }, {passive: false});
  for (const name of ["touchend","touchcancel"])
    frame.addEventListener(name, () => { pinch = null; });
  window.addEventListener("resize", () => { if (dialog.open) apply(scale); });
})();
</script>'''


def add_viewer_script(page):
    """Restore only this vetted script after the education publisher strips scripts."""
    if 'id="v70-chart-zoom"' not in page or 'id="v70-chart-zoom-script"' in page:
        return page
    start = page.index('<section id="v703-research-charts"')
    end = page.index("</section>", start)
    return page[:end] + VIEWER_SCRIPT + page[end:]
