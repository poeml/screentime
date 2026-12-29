# SPDX-License-Identifier: GPL-3.0-or-later
"""Native parent controls. Run unprivileged from Zeitfarm.app or preview with --demo."""
import ctypes
import os
from pathlib import Path
import queue
import pwd
import subprocess
import sys
import threading
import time

BASE = Path("/Library/Zeitfarm")
if __name__ == "__main__":
    if sys.platform != "darwin" or os.getuid() < 501 or os.geteuid() != os.getuid():
        raise SystemExit("Im macOS-Benutzerkonto ohne sudo starten.")
    if sys.argv[1:] not in ([], ["--demo"]):
        raise SystemExit("Expected no arguments or --demo.")
    if not sys.argv[1:] and Path(__file__).resolve() != BASE / "screentime/setup_app.py":
        raise SystemExit("Vor der Installation bitte --demo verwenden.")
    local = Path(__file__).resolve().parents[1]
    appkit = Path("screentime/appkit-13.1")
    libs = local if sys.argv[1:] == ["--demo"] and (local / appkit).is_dir() else BASE
    sys.path[:0] = [str(local), str(libs / appkit)]

from screentime import setup_bridge as bridge

TITLES = {
    "on": ("Schutz aktiv", "Protection on"),
    "test": ("Nur Abrechnung", "Metering only"),
    "off": ("Dienst aus", "Service off"),
    "unknown": ("Betrieb nicht bestätigt", "Service unconfirmed"),
    "new": ("Noch nicht gekoppelt", "Not paired"),
    "conflict": ("Zuordnung prüfen", "Check configuration")
}
EXPLANATIONS = {
    "on": ("Zeitfarm rechnet die aktive Bildschirmzeit ab. Ohne Freigabe wird der Bildschirm gesperrt.",
           "Zeitfarm charges active screen time. The screen locks when use is no longer allowed."),
    "test": ("Echte Zeit wird abgebucht. Auch bei leerem Guthaben und während einer Auszeit bleibt der Bildschirm entsperrt.",
             "Usage is charged. The screen stays unlocked even when the balance runs out."),
    "off": ("Die Kopplung bleibt erhalten. Es wird keine Zeit abgebucht und der Bildschirm wird nicht gesperrt.",
            "The account is still paired. No time is charged and the screen will not lock."),
    "unknown": ("Dieser Zustand belegt keinen Schutz. Wähle den gewünschten Modus und prüfe den Status erneut.",
                "Protection could not be verified. Select a mode and check the status again."),
    "conflict": ("Die Startdatei passt nicht zur Kopplung. Änderungen sind gesperrt. Bitte die Installation prüfen.",
                 "Service registration and pairing do not match. Changes are disabled. Check the installation."),
    "new": ("Kopple dieses Mac-Konto mit einem Kind auf zeitfarm.de. Halte dein Elternhandy bereit.",
            "Link this Mac login to a child on zeitfarm.de. Have your phone ready.")
}
LABELS = {
    "enforce": ("Schutz einschalten", "Enable protection"),
    "dry-run": ("Nur abrechnen", "Meter only"),
    "stop": ("Dienst ausschalten", "Turn service off"),
    "pair": ("Konto koppeln", "Pair account"),
}
NEXT = {"enforce": "on", "dry-run": "test", "stop": "off"}
ERRORS = {
    "parent": ("Öffne Zeitfarm in einem lokalen Administratorkonto.", "Open Zeitfarm in a local administrator account."),
    "cancelled": ("Vorgang abgebrochen. Lade die Konten erneut.", "Cancelled. Reload accounts to verify the result."),
    "authorization": ("Die macOS-Freigabe ist fehlgeschlagen. Prüfe Installation und Administratorrechte.",
                      "macOS authorization failed. Check the installation and administrator privileges."),
    "expired": ("Kopplung abgelaufen. Bitte erneut beginnen.", "Pairing expired. Start again."),
    "declined": ("Die Kopplung wurde abgelehnt.", "Pairing was declined."),
    "unavailable": ("Der Kopplungsdienst ist nicht erreichbar.", "Pairing service unavailable."),
    "busy": ("Für dieses Konto läuft bereits ein Vorgang.", "Another operation is in progress."),
    "channel": ("Verbindung zur Kopplung fehlgeschlagen.", "Pairing connection failed."),
    "accounts": ("Die lokalen Konten konnten nicht eindeutig erkannt werden.", "Unable to identify local accounts."),
    "duplicate": ("Mehrere Kopplungen für dasselbe Konto gefunden.", "Multiple pairings for the same login."),
    "changed": ("Kontozuordnung geändert. Bitte neu laden.", "Account mapping changed. Reload accounts."),
    "unconfirmed": ("Änderung nicht bestätigt. Bitte Status erneut laden.", "Change not confirmed. Reload status."),
    "operation": ("Vorgang nicht bestätigt. Lade die Konten erneut und prüfe bei Bedarf das Dienstprotokoll.",
                  "Operation unconfirmed. Reload accounts and check the service log if needed.")
}


def allowed(state):
    if state == "new":
        return ["pair"]
    if state not in ("on", "off", "test", "unknown"):
        return []
    return [k for k, v in NEXT.items() if v != state]


def example():
    return [dict(user=user, uid=i + 502, state=state, loaded=state == "on", startup=state == "on",
                 configured=True if state == "on" else None, active=True if state == "on" else None,
                 pid=1234 if state == "on" else None, service_version=bridge.VERSION)
            for i, (user, state) in enumerate((("mila", "on"), ("leo", "new")))]


def qr_image(A, F, objc, url):
    """Render a local, integer-scaled QR code with a white quiet zone."""
    ctypes.CDLL("/System/Library/Frameworks/CoreImage.framework/CoreImage")
    filt = objc.lookUpClass("CIFilter").filterWithName_("CIQRCodeGenerator")
    raw = url.encode("ascii")
    filt.setValue_forKey_(F.NSData.dataWithBytes_length_(raw, len(raw)), "inputMessage")
    filt.setValue_forKey_("M", "inputCorrectionLevel")
    rep = A.NSBitmapImageRep.alloc().initWithCIImage_(filt.valueForKey_("outputImage"))
    width = rep.pixelsWide()
    if not 15 <= width <= 99 or rep.pixelsHigh() != width:
        raise ValueError("QR size")
    image = A.NSImage.alloc().initWithSize_((width, width))
    image.addRepresentation_(rep)
    scale = 200 // (width + 8)
    size = scale * width
    margin = (200 - size) // 2
    canvas = A.NSImage.alloc().initWithSize_((200, 200))
    canvas.lockFocus()
    try:
        A.NSColor.whiteColor().setFill()
        A.NSRectFill(((0, 0), (200, 200)))
        A.NSGraphicsContext.currentContext().setImageInterpolation_(A.NSImageInterpolationNone)
        image.drawInRect_fromRect_operation_fraction_(((margin, margin), (size, size)),
            ((0, 0), (width, width)), A.NSCompositingOperationSourceOver, 1.0)
    finally:
        canvas.unlockFocus()
    return canvas


def run(demo):
    import AppKit as A
    import Foundation as F
    import objc

    de = str(F.NSLocale.preferredLanguages()[0]).lower().startswith("de")
    def tr(german, english):
        return german if de else english

    F.NSProcessInfo.processInfo().setProcessName_("Zeitfarm")
    app = A.NSApplication.sharedApplication()
    resource = BASE / "Zeitfarm.app/Contents/Resources/Zeitfarm.icns"
    if resource.is_file():
        icon_file = A.NSImage.alloc().initWithContentsOfFile_(str(resource))
        if icon_file:
            app.setApplicationIconImage_(icon_file)
    app.setActivationPolicy_(A.NSApplicationActivationPolicyRegular)
    width, height = 608, 464
    window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (width, height)), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable |
        A.NSWindowStyleMaskMiniaturizable, A.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.setTitle_("Zeitfarm · " + ("Demo" if demo else tr("Verwaltung", "Settings")))
    view = window.contentView()
    events = queue.Queue()
    accounts = []
    selected = None
    task = None
    cancel = None
    url = None
    stamp = ""
    next_read = 0.0
    needs_check = False
    was_active = False
    buttons = []

    def frame(x, y, w, h):
        return ((x, height-y-h), (w, h))

    def add(widget, bounds):
        widget.setFrame_(frame(*bounds))
        view.addSubview_(widget)
        return widget

    def label(text, bounds, size=14, weight=0.0, secondary=False):
        item = A.NSTextField.wrappingLabelWithString_(text)
        item.setFont_(A.NSFont.systemFontOfSize_weight_(size, weight))
        if secondary:
            item.setTextColor_(A.NSColor.secondaryLabelColor())
        return add(item, bounds)

    def button(kind, text, bounds):
        item = A.NSButton.buttonWithTitle_target_action_(text, controller, b"pressed:")
        item.setTag_(len(buttons))
        buttons.append((kind, item))
        return add(item, bounds)

    def alert(title, description, accept, cancel_title=None):
        box = A.NSAlert.alloc().init()
        box.setMessageText_(title)
        box.setInformativeText_(description)
        # No default confirmation for changes to protection.
        box.addButtonWithTitle_(cancel_title or tr("Abbrechen", "Cancel"))
        box.addButtonWithTitle_(accept)
        return box.runModal() == A.NSAlertSecondButtonReturn

    def show(items, visible):
        for item in items:
            item.setHidden_(not visible)

    def render(note=""):
        pairing = task == "pair"
        show(normal, not pairing)
        account_label.setHidden_(pairing or not accounts)
        show(pair_panel, pairing)
        refresh.setHidden_(not needs_check or pairing)
        refresh.setEnabled_(not task)
        load.setHidden_(pairing or bool(accounts) or bool(task))
        load.setEnabled_(not task)
        picker.setHidden_(pairing or not accounts)
        picker.setEnabled_(not task)
        details.setHidden_(pairing or selected is None)
        details.setEnabled_(not task)
        footer.setStringValue_(note or stamp)
        for key, btn in buttons:
            if key in LABELS:
                btn.setHidden_(True)
        if pairing:
            return
        if not selected:
            heading.setFrame_(frame(32, 132, 544, 32))
            body.setFrame_(frame(32, 182, 544, 100))
            heading.setStringValue_(tr("Konten auf diesem Mac", "Accounts on this Mac"))
            body.setStringValue_(tr("Die Übersicht lädt automatisch. Für Änderungen an den Konten fragt macOS nach der Administratorfreigabe.",
                                    "The overview loads automatically. macOS requests administrator approval for account changes."))
            return
        heading.setFrame_(frame(32, 198, 544, 32))
        body.setFrame_(frame(32, 239, 544, 65))
        state = selected["state"]
        heading.setStringValue_(tr(*TITLES[state]))
        body.setStringValue_(tr(*EXPLANATIONS[state]))
        running = selected.get("running_version")
        stale = state == "unknown" and running and running != selected["service_version"]
        if stale:
            heading.setStringValue_(tr("Update installiert", "Update installed"))
            body.setStringValue_(tr("Noch aktiv ist Version ", "Still running version ") + running +
                                 tr(". Starte den Dienst neu, um den bisherigen Modus zu übernehmen.",
                                    ". Restart the service to keep the configured mode."))
        for i, key in enumerate(allowed(state)):
            btn = action_buttons[key]
            restart = stale and key == ("enforce" if selected["configured"] else "dry-run")
            btn.setTitle_(tr("Dienst neu starten", "Restart service") if restart else tr(*LABELS[key]))
            btn.setFrame_(frame(27 + 184*i, 310, 184, 38))
            btn.setHidden_(False)
            btn.setEnabled_(not task)

    def update(rows, note=""):
        nonlocal accounts, selected, stamp
        old = selected["user"] if selected else None
        accounts = rows
        picker.removeAllItems()
        for row in rows:
            picker.addItemWithTitle_(row["user"] + "     ·     " + tr(*TITLES[row["state"]]))
        selected = next((r for r in rows if r["user"] == old), rows[0] if rows else None)
        if selected:
            picker.selectItemAtIndex_(rows.index(selected))
        stamp = tr("Stand ", "As of ") + time.strftime("%H:%M:%S")
        if not rows and not note:
            note = tr("Kein lokales Standardkonto gefunden. Lege es in den Systemeinstellungen an.",
                      "No local standard account found. Add one in System Settings.")
        render(note)

    def show_details():
        def yn(value):
            if value is None:
                return "—"
            return tr("Ja", "Yes") if value else tr("Nein", "No")
        r = selected
        lines = [r["user"] + " · UID " + str(r["uid"]), stamp,
                 tr("Assistent ", "Assistant ") + bridge.VERSION,
                 tr("Installierter Dienst ", "Installed service ") + r["service_version"],
                 tr("Laufende Version ", "Running version ") + (r.get("running_version") or "—"),
                 "PID " + str(r["pid"] or "—"),
                 tr("Startdatei vorhanden", "Startup file present") + "   " + yn(r["startup"]),
                 tr("Bei launchd geladen", "Loaded by launchd") + "   " + yn(r["loaded"]),
                 tr("Sperren konfiguriert", "Locking configured") + "   " + yn(r["configured"]),
                 tr("Sperren laut Prozess", "Locking reported by process") + "   " + yn(r["active"])]
        text = "\n".join(lines)
        if alert(tr("Technische Details", "Technical details"), text, tr("Kopieren", "Copy"), "OK"):
            board = A.NSPasteboard.generalPasteboard()
            board.clearContents()
            board.setString_forType_(text, A.NSPasteboardTypeString)

    def preview(action):
        nonlocal task, cancel
        if action in ("list", "verify"):
            update(example())
        elif action == "pair":
            task = action
            cancel = threading.Event()
            abort.setEnabled_(True)
            pair_title.setStringValue_(selected["user"] + " · Demo")
            render(tr("Demo · Kein gültiger Kopplungslink", "Demo · No live pairing link"))
            show_qr("https://zeitfarm.de/app/pair/00000000-0000-0000-0000-000000000000/", "012345")
        else:
            state = NEXT[action]
            selected.update(state=state, startup=state != "off", loaded=state != "off",
                            active=None if state == "off" else state == "on",
                            pid=None if state == "off" else 1234)
            if state != "off":
                selected["configured"] = state == "on"
            update(accounts, tr("Demo · Keine reale Änderung", "Demo · No real changes"))

    def start(action):
        nonlocal task, cancel, next_read
        if not demo and 80 not in os.getgroups():
            try:
                groups = subprocess.check_output(["/usr/bin/id", "-G", pwd.getpwuid(os.getuid()).pw_name],
                                                 text=True, timeout=3).split()
            except (OSError, KeyError, subprocess.SubprocessError):
                groups = []
            if "80" not in groups:
                next_read = float("inf")
                update([], tr(*ERRORS["parent"]))
                return
        if action not in ("list", "verify"):
            if not selected or action not in allowed(selected["state"]):
                return
            explanation = (tr("Vergleiche gleich die sechs Ziffern auf beiden Geräten. Nach dem Koppeln bleibt der Dienst aus.",
                              "Compare the six digits on both devices. The service stays off after pairing.")
                           if action == "pair" else tr(*EXPLANATIONS[NEXT[action]]))
            title = selected["user"] + " · " + tr(*LABELS[action]) + "?"
            if not alert(title, explanation, tr(*LABELS[action])):
                return
        if demo:
            preview(action)
            return
        task = action
        cancel = threading.Event()
        target = None if action in ("list", "verify") else dict(selected)
        if action == "pair":
            qr.setImage_(None)
            code.setStringValue_("—")
            link.setEnabled_(False)
            abort.setEnabled_(True)
            pair_title.setStringValue_(target["user"] + " · " + tr("Kopplung", "Pairing"))
        if action == "list":
            if not accounts:
                render(tr("Lese Konten und Dienststatus …", "Reading accounts and service status …"))
        else:
            render(tr("Warte auf macOS und Zeitfarm …", "Waiting for macOS and Zeitfarm …"))

        def worker():
            try:
                if action == "list":
                    from screentime.setup_helper import local_snapshot
                    rows = local_snapshot()
                else:
                    rows = bridge.request("list" if action == "verify" else action, target,
                        lambda u, c: events.put(("qr", (u, c))), cancel)
                events.put(("ok", rows))
            except bridge.SetupError as exc:
                events.put(("error", "cancelled" if cancel.is_set() else str(exc)))
            except Exception:
                events.put(("error", "operation"))
        threading.Thread(target=worker, daemon=True).start()

    def show_qr(target, digits):
        nonlocal url
        bridge.validate_qr(target, digits)
        url = target
        code.setStringValue_(digits[:3] + " " + digits[3:])
        link.setEnabled_(not demo)
        try:
            qr.setImage_(qr_image(A, F, objc, target))
            if not demo:
                footer.setStringValue_(tr("Warte auf Bestätigung am Elternhandy …", "Waiting for approval on your phone …"))
        except Exception:
            footer.setStringValue_(tr("QR-Code fehlt. Öffne den Link auf diesem Mac.", "QR code unavailable. Open the link on this Mac."))

    def poll():
        nonlocal task, url, next_read, needs_check, was_active
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "qr":
                if not cancel.is_set():
                    show_qr(*value)
                continue
            finished = task
            task = url = None
            qr.setImage_(None)
            code.setStringValue_("")
            next_read = time.monotonic() + 30
            needs_check = finished == "list" and (
                (kind == "error" and value != "parent") or
                (kind == "ok" and any(r["state"] in ("unknown", "conflict") for r in value)))
            if kind == "error":
                # Never leave a stale green/active state after a failed change.
                message = (tr("Lokaler Status fehlt. „Mit Adminrechten prüfen“ lädt die geschützte Konfiguration.",
                              "Local status unavailable. Verify as admin to check configuration.")
                           if needs_check else tr(*ERRORS.get(value, ERRORS["operation"])))
                update([], message)
                next_read = float("inf")
            else:
                note = tr("Gekoppelt. Wähle jetzt den Betriebsmodus.", "Paired. Choose a mode now.") if finished == "pair" else ""
                update(value, note)
        active = app.isActive()
        now = time.monotonic()
        if (not demo and not task and active and not app.modalWindow()
                and (now >= next_read or (not was_active and now + 27 >= next_read))):
            next_read = now + 30
            start("list")
        was_active = active

    def press(key):
        nonlocal selected, task, url
        if key == "cancel" and task == "pair":
            cancel.set()
            abort.setEnabled_(False)
            link.setEnabled_(False)
            qr.setImage_(None)
            code.setStringValue_("")
            footer.setStringValue_(tr("Abbruch läuft. Schließe ggf. auch die macOS-Abfrage.", "Cancelling. Dismiss any macOS prompt."))
            if demo:
                task = url = None
                render()
        elif key == "open" and url and not demo and task == "pair" and not cancel.is_set():
            A.NSWorkspace.sharedWorkspace().openURL_(F.NSURL.URLWithString_(url))
        elif not task:
            if key == "details":
                show_details()
            elif key == "select":
                index = picker.indexOfSelectedItem()
                if 0 <= index < len(accounts):
                    selected = accounts[index]
                    render()
            else:
                start(key)

    class ZeitfarmParentController(F.NSObject):
        @objc.typedSelector(b"v@:@")
        def pressed_(self, sender):
            press(buttons[sender.tag()][0])

        @objc.typedSelector(b"v@:@")
        def tick_(self, timer):
            poll()

        def windowShouldClose_(self, sender):
            return task in (None, "list")

        def applicationShouldTerminateAfterLastWindowClosed_(self, sender):
            return True

        def applicationShouldTerminate_(self, sender):
            return A.NSTerminateCancel if task not in (None, "list") else A.NSTerminateNow

    controller = ZeitfarmParentController.alloc().init()
    app.setDelegate_(controller)
    window.setDelegate_(controller)
    main_menu = A.NSMenu.alloc().initWithTitle_("Zeitfarm")
    app_entry = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Zeitfarm", None, "")
    main_menu.addItem_(app_entry)
    submenu = A.NSMenu.alloc().initWithTitle_("Zeitfarm")
    reload_item = submenu.addItemWithTitle_action_keyEquivalent_(
        tr("Status neu lesen", "Reload status"), b"pressed:", "r")
    reload_item.setTarget_(controller)
    reload_item.setTag_(len(buttons))
    buttons.append(("list", reload_item))
    submenu.addItemWithTitle_action_keyEquivalent_(tr("Zeitfarm beenden", "Quit Zeitfarm"), b"terminate:", "q")
    app_entry.setSubmenu_(submenu)
    app.setMainMenu_(main_menu)
    icon = add(A.NSImageView.alloc().init(), (30, 25, 45, 45))
    icon.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("leaf.fill", "Zeitfarm"))
    icon.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
    icon.setContentTintColor_(A.NSColor.systemGreenColor())
    label("Zeitfarm", (86, 20, 330, 32), 25, .6)
    label(("Demo · " if demo else "") + tr("Verwaltung auf diesem Mac", "Settings on this Mac"),
          (87, 53, 360, 24), 13, 0, True)
    for y in (90, 384):
        rule = A.NSBox.alloc().init()
        rule.setBoxType_(A.NSBoxSeparator)
        add(rule, (32, y, 544, 4))
    refresh = button("verify", tr("Mit Adminrechten prüfen", "Verify as admin"), (355, 30, 230, 37))
    account_label = label(tr("Lokales Standardkonto", "Local standard account"), (32, 113, 530, 22), 13, .3, True)
    picker = add(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(frame(0, 0, 100, 30), False), (27, 138, 554, 36))
    picker.setTarget_(controller)
    picker.setAction_(b"pressed:")
    picker.setTag_(len(buttons))
    buttons.append(("select", picker))
    heading = label("", (32, 198, 544, 32), 22, .45)
    body = label("", (32, 239, 544, 65), 15)
    load = button("list", tr("Erneut lesen", "Read again"), (27, 310, 190, 38))
    action_buttons = {key: button(key, tr(*titles), (27, 310, 184, 38)) for key, titles in LABELS.items()}
    normal = [account_label, heading, body]
    details = button("details", tr("Technische Details", "Technical details"), (407, 404, 177, 36))
    footer = label("", (32, 400, 373, 60), 13, 0, True)
    qr = add(A.NSImageView.alloc().init(), (32, 130, 200, 200))
    pair_title = label(tr("Kopplung", "Pairing"), (255, 116, 330, 31), 19, .45)
    instructions = label(tr("Scanne den QR-Code mit dem Elternhandy. Wähle das Kind und vergleiche vor der Bestätigung die sechs Ziffern.",
                            "Scan the QR code on your phone. Select the child and check all six digits before confirming."),
                         (255, 154, 320, 95), 14)
    code = label("—", (255, 250, 316, 52), 35, .55)
    code.setFont_(A.NSFont.monospacedDigitSystemFontOfSize_weight_(35, .55))
    link = button("open", tr("Link öffnen", "Open link"), (248, 315, 148, 36))
    abort = button("cancel", tr("Abbrechen", "Cancel"), (406, 315, 174, 36))
    pair_panel = [qr, pair_title, instructions, code, link, abort]
    timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
        .25, controller, b"tick:", None, True)
    F.NSRunLoop.currentRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
    if demo:
        update(example())
    else:
        start("list")
    window.center()
    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    app.run()


if __name__ == "__main__":
    run(sys.argv[1:] == ["--demo"])
