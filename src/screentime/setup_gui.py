# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged GTK4 setup assistant; only allowlisted events reach the log."""
import json
import os
import pwd
import subprocess
import threading
import gettext

from .pair_client import DEFAULT_URL

_ = gettext.translation("screentime", fallback=True).gettext
STEPS = {
    "admin": ("Administrator rights", "Administrator authentication"),
    "key": ("Device key generated", "Generating private device key"),
    "paired": ("Pairing confirmed", "Submitting certificate request and verifying certificate"),
    "saved": ("Configuration saved", "Writing client.toml"),
    "service": ("ScreenTime service configured", "Enabling and starting systemd service"),
    "broker": ("Broker connection verified", "Connecting to MQTT broker"),
}
STATUSES = {"ok": "OK", "failed": "FAILED", "skipped": "SKIPPED"}

def local_users():
    return sorted({p.pw_name for p in pwd.getpwall()
                   if 1000 <= p.pw_uid < 60000 and p.pw_shell not in
                   ("/usr/sbin/nologin", "/bin/false", "/sbin/nologin")})

def parse_event(line):
    try:
        event = json.loads(line)
        if set(event) == {"step", "status"} and event["step"] in STEPS and event["status"] in STATUSES:
            return event["step"], event["status"]
    except (ValueError, TypeError, KeyError):
        pass
    return None

def main():
    if os.geteuid() == 0:
        raise SystemExit("Run the setup assistant as a regular desktop user.")
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk, Adw, GLib, Gdk

    class Wizard(Adw.Application):
        def __init__(self):
            super().__init__(application_id="de.zeitfarm.Setup")
            self.running = False

        def do_activate(self):
            if self.get_active_window():
                self.get_active_window().present()
                return
            self.window = Adw.ApplicationWindow(application=self, title=_("Set up Zeitfarm"))
            self.window.set_default_size(620, 680)
            self.window.connect("close-request", lambda *_args: self.running)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            outer.append(Adw.HeaderBar())
            scroll = Gtk.ScrolledWindow(vexpand=True)
            outer.append(scroll)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
            scroll.set_child(box)
            self.window.set_content(outer)
            icon = Gtk.Image.new_from_icon_name("de.zeitfarm.Setup")
            icon.set_pixel_size(64)
            box.append(icon)
            title = Gtk.Label(label=_("Set up Zeitfarm"))
            title.add_css_class("title-1")
            box.append(title)
            self.url = Adw.EntryRow(title=_("Portal URL"), text=DEFAULT_URL)
            self.code = Adw.PasswordEntryRow(title=_("Pairing code"))
            self.users = local_users()
            self.user = Adw.ComboRow(title=_("Child's Linux account"),
                                     model=Gtk.StringList.new(self.users))
            fields = Adw.PreferencesGroup()
            for widget in (self.url, self.code, self.user):
                fields.add(widget)
            box.append(fields)
            self.start = Gtk.CheckButton(label=_("Start metering immediately"))
            self.start.set_active(False)
            box.append(self.start)
            notice = Gtk.Label(label=_("Screen locking remains disabled. Starting the service charges real screen time."), wrap=True, xalign=0)
            box.append(notice)
            self.go = Gtk.Button(label=_("Connect computer"))
            self.go.add_css_class("suggested-action")
            self.go.connect("clicked", self.begin)
            self.go.set_sensitive(bool(self.users))
            box.append(self.go)
            self.rows = {}
            for key, (label, technical) in STEPS.items():
                row = Gtk.Label(label="○  " + _(label), xalign=0, wrap=True)
                self.rows[key] = row
                box.append(row)
            self.result = Gtk.Label(wrap=True, xalign=0)
            self.result.add_css_class("title-3")
            box.append(self.result)
            expander = Gtk.Expander(label=_("Technical details"))
            detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.log = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
            detail_box.append(self.log)
            copy = Gtk.Button(label=_("Copy diagnostic report"))
            copy.connect("clicked", self.copy)
            detail_box.append(copy)
            expander.set_child(detail_box)
            box.append(expander)
            self.window.present()

        def copy(self, *_):
            buf = self.log.get_buffer()
            Gdk.Display.get_default().get_clipboard().set(buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True))

        def begin(self, *_):
            index = self.user.get_selected()
            if index >= len(self.users) or not self.code.get_text().strip():
                self.result.set_text(_("Select an account and enter a pairing code."))
                return
            data = {"url": self.url.get_text().strip(), "user": self.users[index],
                    "code": self.code.get_text().strip(), "start": self.start.get_active()}
            self.code.set_text("")
            self.running = True
            for widget in (self.go, self.url, self.code, self.user, self.start):
                widget.set_sensitive(False)
            self.log.get_buffer().set_text("")
            self.result.set_text(_("Setting up…"))
            for key, row in self.rows.items():
                row.set_text("○  " + _(STEPS[key][0]))
            threading.Thread(target=self.worker, args=(data,), daemon=True).start()

        def worker(self, data):
            rc = 1
            try:
                with subprocess.Popen(["/usr/bin/pkexec", "/usr/libexec/zeitfarm-setup-helper"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True) as proc:
                    proc.stdin.write(json.dumps(data))
                    proc.stdin.close()
                    data.clear()
                    for line in proc.stdout:
                        event = parse_event(line)
                        if event:
                            GLib.idle_add(self.event, *event)
                    rc = proc.wait()
            except (OSError, ValueError):
                pass
            finally:
                data.clear()
                GLib.idle_add(self.done, rc)

        def event(self, step, status):
            mark = {"ok": "✓", "failed": "✗", "skipped": "–"}[status]
            self.rows[step].set_text(mark + "  " + _(STEPS[step][0]))
            buf = self.log.get_buffer()
            buf.insert(buf.get_end_iter(), STEPS[step][1] + " … " + STATUSES[status] + "\n")
            return False

        def done(self, rc):
            self.running = False
            for widget in (self.go, self.url, self.code, self.user, self.start):
                widget.set_sensitive(True)
            self.result.set_text(_("Computer successfully configured") if rc == 0 else
                                 _("Setup not completed. Check the technical details. If configuration was saved, ask an administrator to check the existing installation before retrying."))
            return False

    return Wizard().run([])
