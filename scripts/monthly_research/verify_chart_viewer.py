"""Exercise chart zoom on the exact staged HTML at a touch-screen viewport."""
import argparse
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit
from playwright.sync_api import sync_playwright


def exercise(root):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("V70_VERIFY_CHROMIUM_PATH"))
        for version in ("education", "engineering"):
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True,
                                    has_touch=True, device_scale_factor=2)
            def serve(route):
                u = urlsplit(route.request.url)
                if u.netloc != "charts.invalid":
                    return route.abort()
                prefix = "/" + version + "/"
                if u.path == prefix + "index.html":
                    return route.fulfill(path=root / version / "index.html", content_type="text/html")
                if u.path.startswith(prefix + "v70-research-charts/"):
                    filename = Path(unquote(u.path)).name
                    image = root / "shared" / "v70-research-charts" / filename
                    if image.is_file():
                        return route.fulfill(path=image, content_type="text/csv" if image.suffix == ".csv" else "image/png")
                return route.abort()
            page.route("**/*", serve)
            page.goto(f"https://charts.invalid/{version}/index.html", wait_until="domcontentloaded")
            links = page.locator("#v703-research-charts .v70-zoom-chart")
            assert page.locator("#v70-month-end-comparison").count() == 1
            gallery=page.locator("#v70-sixteen-gallery")
            count=16 if gallery.count() else 15
            assert links.count() == count
            assert page.locator("#v703-research-charts figure img").count() == count
            if count==16:
                assert gallery.locator("figure").count()==16
                assert page.locator("#v70-sixteen-reading-guide").count()==1
                for i in (14,15):
                    fig=gallery.locator("figure").nth(i)
                    assert fig.locator("figcaption br").count()==1
                    bb=fig.bounding_box()
                    assert bb["width"]>=300
                assert gallery.locator("figure").nth(14).bounding_box()["y"] < gallery.locator("figure").nth(15).bounding_box()["y"]
            monthly_download = page.locator('#v70-month-end-comparison a[download]')
            assert monthly_download.count() == 1
            # Links route through the page transport; fetch confirms the staged monthly CSV.
            assert page.evaluate("""async () => {
                const link = document.querySelector('#v70-month-end-comparison a[download]');
                const response = await fetch(link.href);
                return response.ok && (await response.text()).includes('month_end,macro_observation_date');
            }""")
            archive=page.locator("#v70-legacy-quarterly-plots summary")
            if archive.count():
                assert not page.locator("#v70-legacy-quarterly-plots").evaluate("node => node.open")
                archive.tap()
            if page.locator("#v70-spy-education-comparison").count():
                comparison=page.locator("#v70-spy-education-comparison")
                monthly=comparison.locator("#v70-education-msafe-chart").bounding_box()
                mini=comparison.locator(".tradingview-widget-container").bounding_box()
                assert monthly["y"] < mini["y"] and monthly["width"]>=280 and mini["width"]>=280
                assert comparison.locator("script[src*=mini-symbol-overview]").count()==1
            box = page.locator("#v70-chart-zoom")
            assert not box.is_visible()
            for ix in range(count):
                link = links.nth(ix)
                link.tap()
                box.wait_for(state="visible")
                img = box.locator("#v70-zoom-img")
                img.evaluate("img => img.decode()")
                assert img.evaluate("img => img.naturalWidth") > 500
                assert box.locator("#v70-zoom-original").get_attribute("href").endswith(link.get_attribute("href"))
                # Pinch with two synthetic touch contacts on the first live chart.
                if ix == 0:
                    width = img.evaluate("img => img.clientWidth")
                    box.locator("#v70-zoom-in").tap()
                    assert img.evaluate("img => img.clientWidth") > width
                    box.locator("#v70-zoom-reset").tap()
                    assert img.evaluate("img => img.clientWidth") == width
                    box.locator("#v70-zoom-frame").evaluate("""el => {
                        const touch = (id, x) => new Touch({identifier:id, target:el, clientX:x, clientY:150});
                        const emit = (kind,x) => el.dispatchEvent(new TouchEvent(kind,{bubbles:true,cancelable:true,
                            touches:[touch(1,45),touch(2,x)]}));
                        emit('touchstart',105); emit('touchmove',165);
                    }""")
                    assert img.evaluate("img => img.clientWidth") > width
                box.locator("#v70-zoom-close").tap()
                box.wait_for(state="hidden")
            print(f"{version}: {count}/{count} tap, original link and close; zoom controls and simulated pinch verified")
            page.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("staged_root", type=Path)
    exercise(parser.parse_args().staged_root)
