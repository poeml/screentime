# SPDX-License-Identifier: GPL-3.0-or-later
"""AppKit status item. Run only on the main thread of the user's GUI process."""
import os
from pathlib import Path
import sys
import subprocess
import time

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE), str(BASE / "screentime" / "appkit-13.1")]
from screentime.menubar import Reader, display


def run(demo):
    import objc
    from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory,
                        NSStatusBar, NSVariableStatusItemLength, NSImage, NSMenu,
                        NSMenuItem, NSFont, NSImageLeft)
    from Foundation import NSObject, NSLocale, NSRunLoop, NSRunLoopCommonModes, NSTimer

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    german = str(NSLocale.preferredLanguages()[0]).lower().startswith("de")
    reader = None if demo else Reader(0)
    started = time.monotonic()
    status = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
    button = status.button()
    button.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(13.0, 0.0))
    button.setImagePosition_(NSImageLeft)
    menu = NSMenu.alloc().initWithTitle_("Zeitfarm")
    menu.setAutoenablesItems_(False)
    rows = []
    for _ in range(5):
        row = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("", None, "")
        row.setEnabled_(False)
        menu.addItem_(row)
        rows.append(row)
    menu.addItem_(NSMenuItem.separatorItem())
    if not demo:
        test = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Testmitteilung" if german else "Test notification", b"testNotice:", "")
        menu.addItem_(test)
        native = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "macOS-Mitteilung testen" if german else "Test macOS notification", b"nativeTest:", "")
        menu.addItem_(native)
    action = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        ("Demo beenden" if german else "Close demo") if demo else
        ("Bildschirm sperren" if german else "Lock screen"), b"action:", "")
    menu.addItem_(action)
    status.setMenu_(menu)

    def quit_app():
        NSStatusBar.systemStatusBar().removeStatusItem_(status)
        app.terminate_(None)

    def next_state():
        if not demo:
            return reader.read()
        elapsed = int(time.monotonic() - started)
        if elapsed >= 30:
            raise EOFError
        phase = elapsed // 6
        return dict(state=("credit","curfew","offline","unlimited","credit")[phase],
                    left=(1625,245,80,None,31)[phase] - elapsed % 6 if phase != 3 else None,
                    credit=1625-elapsed, online=phase != 2, test=False)

    from screentime.banner import Banner
    banner = Banner()
    previous = None

    class ZeitfarmMenuController(NSObject):
        @objc.typedSelector(b"v@:@")
        def tick_(self, timer):
            nonlocal previous
            try:
                state = next_state()
                try:
                    banner.tick(state, german)
                except Exception:
                    pass  # A panel failure must not stop the status item.
                view = display(state, german)
                if view == previous:
                    return
                title, symbol, lines = view
                if previous is None or previous[1] != symbol:
                    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, "Zeitfarm")
                    if image is not None:
                        image.setTemplate_(True)
                    button.setImage_(image)
                button.setTitle_(" " + title)
                button.setToolTip_("\n".join(lines))
                for i, row in enumerate(rows):
                    if i < len(lines):
                        row.setTitle_(lines[i] if i or not demo else "Zeitfarm · Demo")
                    row.setHidden_(i >= len(lines))
                previous = view
            except EOFError:
                quit_app()
            except Exception:
                import traceback
                traceback.print_exc()
                # Never leave a stale allowance visible after a rendering error.
                os._exit(70)

        @objc.typedSelector(b"v@:@")
        def testNotice_(self, sender):
            try:
                banner.show("update", "Dein Zeitfarm-Banner funktioniert." if german else
                            "Your Zeitfarm banner is working.")
            except Exception as exc:
                from AppKit import NSAlert
                alert = NSAlert.alloc().init()
                alert.setMessageText_("Zeitfarm")
                alert.setInformativeText_(str(exc))
                alert.runModal()

        @objc.typedSelector(b"v@:@")
        def nativeTest_(self, sender):
            if not demo:
                from screentime.notices import APP
                try:
                    subprocess.Popen(["/usr/bin/open", "-n", "-g", str(APP), "--args", "--test"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, close_fds=True)
                except OSError:
                    from AppKit import NSBeep
                    NSBeep()

        @objc.typedSelector(b"v@:@")
        def action_(self, sender):
            if demo:
                quit_app()
                return
            try:
                from screentime import mac
                uid = os.getuid()
                sid = mac.console(uid, strict=True)
                if sid is not None:
                    mac.lock_screen(uid, sid, strict=True)
            except Exception:
                from AppKit import NSBeep
                NSBeep()

    controller = ZeitfarmMenuController.alloc().init()
    if not demo:
        native.setTarget_(controller)
        native.setEnabled_(True)
        test.setTarget_(controller)
        test.setEnabled_(True)
    action.setTarget_(controller)
    action.setEnabled_(True)
    button.setTitle_(" …")
    timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
        0.5, controller, b"tick:", None, True)
    NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
    app.run()


if __name__ == "__main__":
    uid = os.getuid()
    if sys.platform != "darwin" or uid < 501 or uid != os.geteuid():
        raise SystemExit("Run in a regular macOS GUI account without sudo.")
    if sys.argv[1:] not in ([str(uid)], ["--demo"]):
        raise SystemExit("Expected the current UID or --demo.")
    run(sys.argv[1] == "--demo")
