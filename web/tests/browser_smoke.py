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
        browser.close()
        print("PASS: grant, deduction, pause, reset and same-operation retry without reload")


if __name__ == "__main__":
    main()
