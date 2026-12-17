"""Optional real-browser regression test; no Django or live ledger needed.

Run: python web/tests/browser_smoke.py (Playwright + Chromium required).
Set CHROMIUM_EXECUTABLE for a system Chromium installation.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

SCRIPT = Path(__file__).resolve().parents[1] / "portal/static/portal/account.js"
APP_SCRIPT = SCRIPT.with_name("app.js")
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
            + '<details data-pause-confirm><summary>Pause / Cancel</summary>'
            + form('<button data-permission name="action" value="pause">Confirm suspension</button>',
                   '<input type="hidden" name="confirmed_pause" value="1">')
            + '</details>'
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
            '<p data-active-devices><span data-device-names>' + ('<span data-active-device data-remaining-ms="4000">Laptop</span>' if leases else '') + '</span></p>'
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
            return {ok: true, json: async () => ({html: window.nextHTML, ok: true, session_marker: "test-session", csrf_token: "fresh-token"})};
        };
    }""")
    page.evaluate("document.body.dataset.sessionMarker = 'test-session'")
    page.add_script_tag(path=str(APP_SCRIPT))
    page.add_script_tag(path=str(SCRIPT))
    balance = page.locator("[data-balance]")
    status = page.locator("[data-live-status]")
    assert balance.inner_text() == "2 min 4 s"
    assert page.locator("[data-active-devices]").is_visible()
    page.evaluate("html => { window.nextHTML = html; }", live_card(120, "4000", 124, "active"))
    page.evaluate("window.timers[10000]()")
    page.wait_for_function("document.querySelector('[name=csrfmiddlewaretoken]').value === 'fresh-token'")
    page.evaluate("window.ms = 2000; window.timers[1000]()")
    assert balance.inner_text() == "2 min 2 s"
    page.evaluate("window.ms = 7000; window.timers[1000]()")
    assert balance.inner_text() == "2 min", "unreserved credit must not tick away"
    assert page.locator("[data-active-devices]").is_hidden()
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


def composed_booking(browser):
    """The real JS stages +/- locally, preserves drafts and sends one POST."""
    page = browser.new_page()
    def batch_card(operation, balance, open_lease=False, live=False, pending=False):
        html = card(operation)
        start = html.index('<form')
        end = html.index('</form>') + len('</form>')
        form = ('<form data-adjust data-batch method="post" action="/children/1/adjust/">'
                f'<input type="hidden" name="operation" value="{operation}">'
                '<input type="hidden" name="csrfmiddlewaretoken" value="test-token">'
                '<div data-batch-steps hidden>' +
                ''.join(f'<button type="button" data-step="{n}">{n}</button>'
                        for n in (5, 15, 30, -5, -15, -30)) +
                '</div><label data-batch-input><input type="number" name="minutes" value="0"></label>'
                '<div data-batch-preview hidden><strong data-new-balance></strong></div>'
                '<div data-batch-actions><button type="button" data-discard hidden>Discard</button>'
                '<button name="action" value="book">Book</button></div></form>')
        return (html[:start] + form + html[end:]).replace(
            'data-account>', f'data-account data-open-reservations="{int(open_lease)}" '
            f'data-live-controls="{int(live)}" data-adjustment-pending="{int(pending)}" '
            f'data-refresh-url="/children/1/state/" data-live-key="{operation}">'
            f'<strong data-balance data-left="{balance}" data-available="{balance}" data-leases=""></strong>'
            '<small data-live-status data-running="Running" data-idle="Idle" data-stale="Stale" data-wait="Waiting" hidden></small>')
    page.set_content(f'<base href="{ORIGIN}/">' + batch_card("draft-0", 1500))
    page.evaluate("""() => {
        window.posts = [];
        window.timers = {};
        window.setInterval = (fn, ms) => { window.timers[ms] = fn; };
        window.nextHTML = null;
        window.failNext = false;
        window.fetch = async (url, opts) => {
            if (opts.method === "POST") {
                window.posts.push(Object.fromEntries(opts.body));
                if (window.failNext) { window.failNext = false; throw new Error("offline"); }
            }
            return {ok: true, json: async () => ({html: window.nextHTML, ok: true, session_marker: "test-session", csrf_token: "fresh-token"})};
        };
    }""")
    page.evaluate("document.body.dataset.sessionMarker = 'test-session'")
    page.add_script_tag(path=str(APP_SCRIPT))
    page.add_script_tag(path=str(SCRIPT))
    assert page.locator("[data-batch-preview]").is_hidden()
    for n in (30, 30, 30, -5):
        page.locator(f'[data-step="{n}"]').click()
    assert page.locator("[data-new-balance]").inner_text() == "1 h 50 min"
    assert page.evaluate("window.posts.length") == 0
    page.evaluate("html => { window.nextHTML = html; }", batch_card("draft-1", 1800, True))
    page.evaluate("window.timers[10000]()")
    page.wait_for_function("document.querySelector('[name=operation]').value === 'draft-1'")
    assert page.locator("[data-new-balance]").inner_text() == "1 h 55 min"
    page.locator("[data-discard]").click()
    assert page.locator("[data-batch-preview]").is_hidden()
    assert page.locator('[data-step="-5"]').is_disabled()
    page.locator('[data-step="30"]').click()
    page.locator('[data-step="-5"]').click()
    assert page.locator("[data-new-balance]").inner_text() == "55 min"
    page.evaluate("html => { window.nextHTML = html; window.failNext = true; }", batch_card("draft-2", 3300, True))
    page.locator('button[value="book"]').click()
    page.locator("[data-retry]").wait_for(state="visible")
    assert page.locator('[data-step="30"]').is_disabled()
    page.locator("[data-retry]").click()
    page.wait_for_function("document.querySelector('[name=operation]').value === 'draft-2'")
    posts = page.evaluate("window.posts")
    assert len(posts) == 2 and posts[0] == posts[1]
    assert posts[0]["action"] == "book" and posts[0]["minutes"] == "25"
    assert page.locator("[data-batch-preview]").is_hidden()
    page.evaluate("html => { window.nextHTML = html; }", batch_card("draft-3", 3300, True, live=True))
    page.evaluate("window.timers[10000]()")
    page.wait_for_function("document.querySelector('[name=operation]').value === 'draft-3'")
    assert not page.locator('[data-step="-5"]').is_disabled()
    page.locator('[data-step="-5"]').click()
    assert page.locator("[data-new-balance]").inner_text() == "50 min"
    page.evaluate("html => { window.nextHTML = html; }", batch_card("draft-4", 3300, True, live=True, pending=True))
    page.evaluate("window.timers[10000]()")
    page.wait_for_function("document.querySelector('[name=operation]').value === 'draft-4'")
    assert page.locator('button[value="book"]').is_disabled()
    assert page.locator('[data-step="-5"]').is_disabled()
    page.close()
    print("PASS: composed booking, live refresh, discard, exact retry and live controls")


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
        page.evaluate("document.body.dataset.sessionMarker = 'test-session'")
        page.add_script_tag(path=str(APP_SCRIPT))
        page.add_script_tag(path=str(SCRIPT))
        for index, action in enumerate(("+5", "-5", "pause", "reset")):
            if action == "pause":
                summary = page.locator("[data-pause-confirm] summary")
                assert page.locator('button[value="pause"]').is_hidden()
                summary.click()
                assert page.locator('button[value="pause"]').is_visible()
                summary.click()
                assert page.locator('button[value="pause"]').is_hidden()
                assert page.evaluate("window.posts.length") == index
                summary.click()
            page.locator(f'button[value="{action}"]').click()
            page.wait_for_function("n => document.querySelector('[name=operation]').value === n", arg=f"op-{index + 1}", timeout=3000)
            post = page.evaluate("window.posts.at(-1)")
            assert post["url"] == ENDPOINT and post["method"] == "POST", post
            assert post["body"]["action"] == action
            if action == "pause":
                assert post["body"]["confirmed_pause"] == "1"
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
        composed_booking(browser)
        browser.close()
        print("PASS: grant, deduction, pause, reset and same-operation retry without reload")


if __name__ == "__main__":
    main()
