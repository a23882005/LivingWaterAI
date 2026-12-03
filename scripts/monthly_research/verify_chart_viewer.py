"""Exercise chart zoom on the exact staged HTML at a touch-screen viewport."""
import argparse
from pathlib import Path
from urllib.parse import unquote, urlsplit
from playwright.sync_api import sync_playwright


def exercise(root):
    with sync_playwright() as p:
        browser = p.chromium.launch()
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
                        return route.fulfill(path=image, content_type="image/png")
                return route.abort()
            page.route("**/*", serve)
            page.goto(f"https://charts.invalid/{version}/index.html", wait_until="domcontentloaded")
            links = page.locator("#v703-research-charts .v70-zoom-chart")
            assert links.count() == 13
            assert page.locator("#v703-research-charts figure img").count() == 13
            box = page.locator("#v70-chart-zoom")
            assert not box.is_visible()
            for ix in range(13):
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
            print(f"{version}: 13/13 tap, original link and close; zoom controls and simulated pinch verified")
            page.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("staged_root", type=Path)
    exercise(parser.parse_args().staged_root)
