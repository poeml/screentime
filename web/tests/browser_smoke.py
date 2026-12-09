"""Optional real-browser regression test; no Django or live ledger needed.

Run: python web/tests/browser_smoke.py (Playwright + Chromium required).
Set CHROMIUM_EXECUTABLE for a system Chromium installation.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

SCRIPT = Path(__file__).resolve().parents[1] / "portal/static/portal/account.js"
ORIGIN = "http://127.0.0.1:8765"
ENDPOINT = ORIGIN + "/children/1/adjust/"


def card(operation, feedback=""):
    def form(buttons, extra=""):
        return (f'<form data-adjust method="post" action="/children/1/adjust/">'
                f'<input type="hidden" name="operation" value="{operation}">'
                '<input type="hidden" name="csrfmiddlewaretoken" value="test-token">'
                f'{extra}{buttons}</form>')
    return ('<section id="account-1" data-account>'
            + form('<button name="action" value="+5">+5</button>'
                   '<button name="action" value="-5">-5</button>')
            + form('<button data-permission name="action" value="pause">Pause</button>')
            + form('<button name="action" value="reset">Reset</button>',
                   '<input type="hidden" name="expected" value="300">')
            + f'<div data-feedback data-saving="Saving">{feedback}</div>'
            '<div data-retry-area hidden><button type="button" data-retry>Retry</button></div>'
            '</section>')



def live_countdown(browser):
    page = browser.new_page()
    def live_card(available, leases, left, key):
        return card("live-op").replace(
            'data-account>', f'data-account data-refresh-url="/children/1/state/" data-live-key="{key}">'
            f'<strong data-balance data-left="{left}" data-available="{available}" data-leases="{leases}"></strong>'
            '<small data-live-status data-running="Running" data-idle="Idle" data-stale="Stale" data-wait="Waiting" hidden></small>')
    page.set_content(f'<base href="{ORIGIN}/">' + live_card(120, "4000", 124, "active"))
    page.evaluate("""() => {
        window.ms = 0;
        Object.defineProperty(performance, "now", {value: () => window.ms});
        window.timers = {};
        window.setInterval = (fn, ms) => { window.timers[ms] = fn; };
        window.nextHTML = null;
        window.fetch = async () => {
            if (window.nextHTML === null) throw new Error("offline");
            return {ok: true, json: async () => ({html: window.nextHTML, ok: true})};
        };
    }""")
    page.add_script_tag(path=str(SCRIPT))
    balance = page.locator("[data-balance]")
    status = page.locator("[data-live-status]")
    assert balance.inner_text() == "2 min 4 s"
    page.evaluate("window.ms = 2000; window.timers[1000]()")
    assert balance.inner_text() == "2 min 2 s"
    page.evaluate("window.ms = 7000; window.timers[1000]()")
    assert balance.inner_text() == "2 min", "unreserved credit must not tick away"
    page.evaluate("html => { window.nextHTML = html; }", live_card(180, "", 180, "idle"))
    page.evaluate("window.timers[10000]()")
    page.wait_for_function("document.querySelector('[data-balance]').textContent === '3 min'")
    assert status.inner_text() == "Idle"
    page.evaluate("window.ms = 17000; window.timers[1000]()")
    assert balance.inner_text() == "3 min"
    page.evaluate("window.nextHTML = null; window.timers[10000]()")
    page.wait_for_function("document.querySelector('[data-live-status]').textContent === 'Stale'")
    page.close()
    print("PASS: live countdown, reservation limit, refresh and stale state")


def main():
    with sync_playwright() as p:
        executable = os.environ.get("CHROMIUM_EXECUTABLE")
        options = {"executable_path": executable} if executable else {}
        browser = p.chromium.launch(**options)
        page = browser.new_page()
        page.set_content(f'<base href="{ORIGIN}/">' + card("op-0"))
        page.evaluate("""cards => {
            window.posts = [];
            window.testMarker = 42;
            window.failNext = false;
            window.fetch = async (url, opts) => {
                window.posts.push({url: String(url), body: Object.fromEntries(opts.body), method: opts.method});
                if (window.failNext) { window.failNext = false; throw new Error("offline"); }
                return {ok: String(url) === cards.endpoint, json: async () => ({html: cards.html[window.posts.length - 1], ok: true})};
            };
        }""", {"endpoint": ENDPOINT, "html": [card(f"op-{i}", "Saved") for i in range(1, 7)]})
        page.add_script_tag(path=str(SCRIPT))
        for index, action in enumerate(("+5", "-5", "pause", "reset")):
            page.locator(f'button[value="{action}"]').click()
            page.wait_for_function("n => document.querySelector('[name=operation]').value === n", arg=f"op-{index + 1}", timeout=3000)
            post = page.evaluate("window.posts.at(-1)")
            assert post["url"] == ENDPOINT and post["method"] == "POST", post
            assert post["body"]["action"] == action
            assert post["body"]["csrfmiddlewaretoken"] == "test-token"
            assert page.evaluate("window.testMarker") == 42
        assert post["body"]["expected"] == "300"
        page.evaluate("window.failNext = true")
        page.locator('button[value="+5"]').click()
        page.locator('[data-retry]').wait_for(state="visible")
        assert page.locator('button[value="+5"]').is_disabled()
        page.locator('[data-retry]').click()
        page.wait_for_function("document.querySelector('[name=operation]').value === 'op-6'")
        posts = page.evaluate("window.posts")
        assert posts[-1] == posts[-2]
        assert posts[-1]["body"]["operation"] == "op-4"
        assert page.evaluate("window.testMarker") == 42
        live_countdown(browser)
        browser.close()
        print("PASS: grant, deduction, pause, reset and same-operation retry without reload")


if __name__ == "__main__":
    main()
