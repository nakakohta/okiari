"""Desktop Chromium and mobile viewport smoke test against the isolated test stack."""

import argparse
from pathlib import Path
import re
from time import perf_counter
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


ROUTES = ("/dashboard", "/meal-report-drink", "/meal-report-food", "/drink-supply-drink",
          "/drink-supply-pop", "/inventory", "/user-management", "/permissions")


def login(page, url, email, password):
    response = page.goto(f"{url}/login", wait_until="domcontentloaded")
    assert response is not None
    page.locator("input[type=email]").fill(email)
    page.locator("input[autocomplete=current-password]").fill(password)
    page.get_by_role("button", name="ログイン", exact=True).click()
    expect(page).to_have_url(f"{url}/dashboard")
    return response


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="https://localhost:18443")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--password-file", type=Path, help="Password of the synthetic administrator")
    args = parser.parse_args()
    if not re.fullmatch(r"https://localhost:[1-9][0-9]{0,4}", args.url):
        parser.error("This test requires the isolated localhost TLS stack")
    password = (args.password_file.read_text(encoding="utf-8").rstrip("\r\n")
                if args.password_file else "OnlyForSyntheticTest2026!")
    ws_origin = args.url.replace("https://", "wss://", 1)

    args.output.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel=args.channel)
        context_settings = {"ignore_https_errors": True, "service_workers": "block"}
        desktop = browser.new_context(viewport={"width": 1440, "height": 900}, **context_settings)
        mobile = browser.new_context(**driver.devices["Pixel 7"], **context_settings)
        blocked = []

        def block_http(route):
            blocked.append("HTTP")
            route.abort()

        def block_ws(route):
            blocked.append("WebSocket")
            route.close()

        for context in (desktop, mobile):
            context.route(lambda url: not url.startswith((args.url + "/", "data:", "blob:")), block_http)
            context.route_web_socket(lambda url: not url.startswith(ws_origin + "/"), block_ws)
        left = desktop.new_page()
        right = mobile.new_page()
        for page in (left, right):
            page.add_init_script("""
                const Wire = window.WebSocket;
                window.okiariTestSockets = new Set();
                window.WebSocket = class extends Wire {
                    constructor(...args) {
                        super(...args);
                        window.okiariTestSockets.add(this);
                        this.addEventListener('close', () => window.okiariTestSockets.delete(this));
                    }
                };
            """)
        request_urls = []
        errors = []
        for page in (left, right):
            page.on("request", lambda request: request_urls.append(request.url))
            page.on("pageerror", lambda error: errors.append(str(error)))
            response = login(page, args.url, "admin@example.org", password)
            csp = response.headers.get("content-security-policy", "")
            directives = [directive.strip() for directive in csp.split(";")]
            assert "frame-ancestors 'none'" in directives
            assert "style-src 'self'" in directives
            assert "camera=()" in response.headers.get("permissions-policy", "")
            for route in ROUTES:
                page.goto(args.url + route, wait_until="networkidle")
                expect(page.locator("main h1").first).to_be_visible()
        for page in (left, right):
            page.goto(args.url + "/drink-supply-drink")
            expect(page.get_by_text("● リアルタイム接続中")).to_be_visible()

        row_field = 'input[data-live-field^="d-rows:"][data-live-field$=":note"]'
        field_a = left.locator(row_field).first
        field_b = right.locator(row_field).first
        expect(left.locator(".d-table").first).to_be_visible()
        if not field_a.count():
            left.get_by_role("button", name="＋行追加", exact=True).first.click()
            expect(field_a).to_be_visible()
        committed = field_b.input_value()
        abandoned = f"未確定 {uuid4().hex[:8]}"
        marker = f"共同編集中 {uuid4().hex[:8]}"
        commits = []

        def record_commit(response):
            if response.url.endswith("/live/commit"):
                commits.append(response.status)
        left.on("response", record_commit)
        field_a.focus()
        field_a.evaluate("""(input, value) => {
            input.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
            input.value = value;
            input.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
        }""", abandoned)
        expect(field_b).to_have_value(abandoned, timeout=2500)
        expect(field_b).to_have_value(committed, timeout=4000)
        assert not commits, "An expired IME preview was committed"
        field_a.evaluate("""(input, value) => {
            input.value = value;
            input.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
        }""", marker)
        expect(field_b).to_have_value(marker, timeout=2500)
        assert not commits, "IME preview was prematurely committed"
        with left.expect_response(lambda response: response.url.endswith("/live/commit") and response.status == 200):
            field_a.evaluate("""input => input.dispatchEvent(
                new CompositionEvent('compositionend', {bubbles: true, data: input.value})
            )""")
            field_a.blur()
        right.reload()
        expect(field_b).to_have_value(marker)
        assert right.locator(".table-wrap").first.evaluate("table => table.scrollWidth > table.clientWidth")
        right.evaluate("window.okiariTestSockets.forEach(socket => socket.close())")
        right.context.set_offline(True)
        expect(right.get_by_text("● 再接続中")).to_be_visible()
        recovered = f"再接続 {uuid4().hex[:8]}"
        with left.expect_response(lambda response: response.url.endswith("/live/commit") and response.status == 200):
            field_a.fill(recovered)
            field_a.blur()
        start = perf_counter()
        right.context.set_offline(False)
        expect(field_b).to_have_value(recovered, timeout=5000)
        recovery_ms = (perf_counter() - start) * 1000
        left.reload()
        expect(field_a).to_have_value(recovered)
        expect(left.get_by_text("● リアルタイム接続中")).to_be_visible()
        left.context.set_offline(True)
        left.evaluate("window.okiariTestSockets.forEach(socket => socket.close())")
        expect(left.get_by_text("● 再接続中")).to_be_visible()
        held = f"切断中入力 {uuid4().hex[:8]}"
        field_a.fill(held)
        field_a.blur()
        left.wait_for_timeout(400)  # Cross the 300 ms autosave delay while still offline.
        expect(field_a).to_have_value(held)
        expect(field_b).to_have_value(recovered)
        with left.expect_response(lambda response: response.url.endswith("/live/commit") and response.status == 200):
            left.context.set_offline(False)
        expect(field_b).to_have_value(held)
        left.reload()
        expect(field_a).to_have_value(held)
        expect(left.get_by_text("● リアルタイム接続中")).to_be_visible()
        left.context.set_offline(True)
        left.evaluate("window.okiariTestSockets.forEach(socket => socket.close())")
        expect(left.get_by_text("● 再接続中")).to_be_visible()
        stale = f"切断中の変換 {uuid4().hex[:8]}"
        field_a.focus()
        field_a.evaluate("""(input, value) => {
            input.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
            input.value = value;
            input.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
        }""", stale)
        latest = f"別端末で保存 {uuid4().hex[:8]}"
        with right.expect_response(lambda response: response.url.endswith("/live/commit") and response.status == 200):
            field_b.fill(latest)
            field_b.blur()
        left.context.set_offline(False)
        expect(left.get_by_text("● リアルタイム接続中")).to_be_visible()
        completed = f"変換確定 {uuid4().hex[:8]}"
        def rejected_draft(response):
            return (response.url.endswith("/live/preview") and response.status == 409
                    and response.request.post_data_json.get("value") == completed)
        with left.expect_response(rejected_draft):
            field_a.evaluate("""(input, value) => {
                input.value = value;
                input.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true, data: value}));
            }""", completed)
            field_a.blur()
        expect(field_a).to_have_value(latest)
        left.screenshot(path=str(args.output / "desktop.png"), full_page=True)
        right.screenshot(path=str(args.output / "mobile-emulation.png"), full_page=True)
        outside = [url for url in request_urls if not url.startswith(args.url + "/")
                   and not url.startswith(("data:", "blob:"))]
        assert not outside and not blocked, "Browser attempted unexpected cross-origin requests"
        assert not errors, f"Unexpected browser errors: {errors}"
        browser.close()
    print(f"Passed desktop {args.channel} and mobile emulation; navigation, IME preview, expiry, offline draft and IME conflict")
    print(f"One browser reconnect and refetch sample: {recovery_ms:.0f} ms")


if __name__ == "__main__":
    main()
