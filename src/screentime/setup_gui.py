# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged GTK4 setup assistant; only allowlisted events reach the log."""
import json
import os
import pwd
import subprocess
import threading
import gettext
import socket

from .pair_client import DEFAULT_URL
from .setup_inventory import parse_inventory

_ = gettext.translation("screentime", fallback=True).gettext
STEPS = {
    "admin": ("Administrator rights", "Administrator authentication"),
    "key": ("Device key generated", "Generating private device key"),
    "paired": ("Pairing confirmed", "Submitting certificate request and verifying certificate"),
    "saved": ("Configuration saved", "Writing client.toml"),
    "service": ("ScreenTime service configured", "Enabling and starting systemd service"),
    "broker": ("Broker connection verified", "Connecting to MQTT broker"),
    "gnome": ("GNOME lock screen display", "Configuring GNOME lock screen display"),
}
STATUSES = {"ok": "OK", "failed": "FAILED", "skipped": "SKIPPED"}

# (start service, enforce locking). Keep the non-starting option first.
PAIR_MODES = ((False, True), (True, True), (True, False))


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

def parse_pair(line):
    import re
    from urllib.parse import urlsplit
    try:
        obj = json.loads(line)
        if set(obj) != {"pair_url", "control_code"}:
            return None
        url, code = obj["pair_url"], obj["control_code"]
        parsed = urlsplit(url)
        if (len(url) <= 1200 and parsed.scheme == "https" and parsed.hostname
                and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
                and re.fullmatch(r"/(?:[A-Za-z0-9_-]+/)*pair/[0-9a-f-]{36}/", parsed.path)
                and re.fullmatch(r"[0-9]{6}", code)):
            return url, code
    except (ValueError, TypeError, KeyError, AttributeError):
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
            self.inventory = None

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
            self.scroll = scroll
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
            self.heading_widgets = (icon, title)
            self.overview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.append(self.overview)
            self.summary = Gtk.Label(wrap=True, xalign=0)
            self.summary.add_css_class("title-3")
            self.overview.append(self.summary)
            self.device_label = Gtk.Label(label=socket.gethostname(), xalign=0)
            self.overview.append(self.device_label)
            self.inventory_group = Adw.PreferencesGroup(title=_("Existing pairings"))
            self.overview.append(self.inventory_group)
            self.inventory_rows = []
            self.refresh = Gtk.Button(label=_("Refresh pairing status"))
            self.refresh.connect("clicked", self.refresh_inventory)
            self.overview.append(self.refresh)
            self.add = Gtk.Button(label=_("Add another pairing"))
            self.add.add_css_class("suggested-action")
            self.add.connect("clicked", self.open_form)
            self.add.set_sensitive(False)
            self.overview.append(self.add)
            uninstall = Gtk.Button(label=_("Uninstall Zeitfarm…"))
            uninstall.connect("clicked", self.uninstall_help)
            self.overview.append(uninstall)
            self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.append(self.form)
            self.form.set_visible(False)
            self.back = Gtk.Button(label=_("Back to overview"))
            self.back.connect("clicked", self.back_to_overview)
            self.form.append(self.back)
            self.url = Adw.EntryRow(title=_("Portal URL"), text=DEFAULT_URL)
            self.code = Adw.PasswordEntryRow(title=_("Optional old pairing code"))
            self.users = local_users()
            self.user = Adw.ComboRow(title=_("Child's Linux account"),
                                     model=Gtk.StringList.new(self.users))
            fields = Adw.PreferencesGroup()
            for widget in (self.url, self.user):
                fields.add(widget)
            self.form.append(fields)
            legacy = Gtk.Expander(label=_("Use an existing pairing code instead"))
            legacy_fields = Adw.PreferencesGroup()
            legacy_fields.add(self.code)
            legacy.set_child(legacy_fields)
            self.form.append(legacy)
            self.mode = Adw.ComboRow(title=_("Activation mode"), model=Gtk.StringList.new([
                _("Connect only (service stopped)"),
                _("Activate screen time limits now"),
                _("Test mode (no screen locking)"),
            ]))
            modes = Adw.PreferencesGroup()
            modes.add(self.mode)
            self.form.append(modes)
            self.gnome = Gtk.CheckButton(label=_("Enable Zeitfarm GNOME lock screen display"))
            self.gnome.set_active(True)
            self.form.append(self.gnome)
            self.mode_notice = Gtk.Label(wrap=True, xalign=0)
            self.form.append(self.mode_notice)
            self.mode.connect("notify::selected", self.mode_changed)
            self.mode.set_selected(0)
            self.mode_changed()
            self.go = Gtk.Button(label=_("Connect computer"))
            self.go.add_css_class("suggested-action")
            self.go.connect("clicked", self.begin)
            self.go.set_sensitive(bool(self.users))
            self.form.append(self.go)
            self.waiting = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.append(self.waiting)
            self.waiting.set_visible(False)
            self.qr_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER)
            self.qr_box.set_visible(False)
            instruction = Gtk.Label(label=_("Compare the code with the parent phone."), wrap=True, justify=Gtk.Justification.CENTER)
            self.qr_box.append(instruction)
            code_title = Gtk.Label(label=_("Verification code"))
            code_title.add_css_class("dim-label")
            self.qr_box.append(code_title)
            self.qr_code = Gtk.Label(selectable=True)
            self.qr_code.add_css_class("title-1")
            self.qr_code.add_css_class("monospace")
            self.qr_box.append(self.qr_code)
            self.qr_image = Gtk.Picture(can_shrink=True, halign=Gtk.Align.CENTER)
            self.qr_image.set_size_request(192, 192)
            self.qr_box.append(self.qr_image)
            self.qr_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, selectable=True)
            self.qr_box.append(self.qr_label)
            self.qr_device = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
            self.qr_device.add_css_class("dim-label")
            self.qr_box.append(self.qr_device)
            self.cancel_button = Gtk.Button(label=_("Stop waiting"))
            self.cancel_button.connect("clicked", self.stop_waiting)
            self.waiting.append(self.qr_box)
            self.waiting.append(self.cancel_button)
            self.cancel_button.set_visible(False)
            self.progress = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.waiting.append(self.progress)
            self.rows = {}
            for key, (label, technical) in STEPS.items():
                row = Gtk.Label(label="○  " + _(label), xalign=0, wrap=True)
                self.rows[key] = row
                self.progress.append(row)
            self.result = Gtk.Label(wrap=True, xalign=0)
            self.result.add_css_class("title-3")
            box.append(self.result)
            self.expander = expander = Gtk.Expander(label=_("Technical details"))
            expander.set_visible(False)
            detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.log = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
            detail_box.append(self.log)
            copy = Gtk.Button(label=_("Copy diagnostic report"))
            copy.connect("clicked", self.copy)
            detail_box.append(copy)
            expander.set_child(detail_box)
            box.append(expander)
            self.log.get_buffer().connect("changed", self.log_changed)
            self.window.present()
            self.refresh_inventory()

        def mode_changed(self, *_args):
            descriptions = (
                _("The service remains stopped. Screen locking is configured for later activation."),
                _("Screen locking starts immediately. Without time credit the child's session will be locked."),
                _("Test mode charges real screen time but does not lock the screen."),
            )
            index = self.mode.get_selected()
            self.mode_notice.set_text(descriptions[index] if index < len(descriptions) else "")

        def log_changed(self, buffer):
            has_content = buffer.get_char_count() > 0
            self.expander.set_visible(has_content)
            if not has_content:
                self.expander.set_expanded(False)

        def scroll_top(self):
            self.scroll.get_vadjustment().set_value(0)
            return False

        def refresh_inventory(self, *_args):
            if self.running:
                return
            self.running = True
            self.refresh.set_sensitive(False)
            self.add.set_sensitive(False)
            self.summary.set_text(_("Reading existing pairings…"))
            threading.Thread(target=self.inventory_worker, daemon=True).start()

        def inventory_worker(self, request=None):
            rows = None
            rc = 1
            try:
                result = subprocess.run(["/usr/bin/pkexec", "--disable-internal-agent",
                                         "/usr/libexec/zeitfarm-setup-helper"],
                    input=json.dumps(request or {"operation": "inventory"}) + "\n",
                    capture_output=True, text=True)
                rc = result.returncode
                rows = parse_inventory(result.stdout)
            except (OSError, ValueError):
                pass
            GLib.idle_add(self.inventory_done, rows, request, rc)

        def inventory_done(self, rows, request=None, rc=0):
            self.running = False
            self.refresh.set_sensitive(True)
            self.set_inventory(rows)
            if request is not None:
                if request["operation"] == "gnome":
                    message = _("GNOME setting saved.") if rc == 0 else _("GNOME setting could not be confirmed. Check the status below the account.")
                elif request["operation"] == "archive_legacy":
                    message = _("Legacy configuration saved in a private backup. You can now pair the computer.") if rc == 0 else _("Could not confirm the legacy service stop and backup. No new pairing was started.")
                elif rc == 6 and request["operation"] == "remove":
                    message = _("Local pairing removed, but GNOME cleanup was not confirmed. Revoke its access in the parent portal.")
                elif rc == 0:
                    message = _("Local pairing removed. Revoke its access in the parent portal.") if request["operation"] == "remove" else _("Pairing settings saved.")
                else:
                    message = _("Operation not confirmed. Check the current service and configuration status.")
                self.result.set_text(message)
            return False

        def uninstall_help(self, *_args):
            if self.running:
                return
            dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                heading=_("Uninstall Zeitfarm"),
                body=_("First remove each local pairing using the trash button and revoke its access in the parent portal. Then remove the client packages in a terminal as an administrator. This does not delete Linux accounts or server history."))
            command = Gtk.Label(label="sudo apt remove screentime-setup screentime-client screentime-gnome",
                                selectable=True, wrap=True)
            command.add_css_class("monospace")
            dialog.set_extra_child(command)
            dialog.add_response("close", _("Close"))
            dialog.set_close_response("close")
            dialog.present()

        def change_gnome(self, button, identity, enabled):
            self.manage_request({"operation": "gnome", "id": identity, "enabled": enabled},
                                _("Updating GNOME setting…"))

        def manage_request(self, request, message):
            if self.running:
                return
            self.running = True
            self.refresh.set_sensitive(False)
            self.add.set_sensitive(False)
            self.inventory_group.set_sensitive(False)
            self.result.set_text(message)
            threading.Thread(target=self.inventory_worker, args=(request,), daemon=True).start()

        def edit_pairing(self, button, item):
            if self.running:
                return
            occupied = {r["user"] for r in self.inventory if r["id"] != item["id"]}
            users = [u for u in local_users() if u not in occupied]
            dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                heading=_("Edit pairing"), body=item["user"])
            group = Adw.PreferencesGroup()
            account = Adw.ComboRow(title=_("Child's Linux account"), model=Gtk.StringList.new(users))
            account.set_selected(users.index(item["user"]) if item["user"] in users else Gtk.INVALID_LIST_POSITION)
            group.add(account)
            enforce = Adw.SwitchRow(title=_("Enforce screen locking"), active=item["enforce"])
            group.add(enforce)
            start = Adw.SwitchRow(title=_("Start service and enable at boot"), active=item["service"] == "active")
            group.add(start)
            dialog.set_extra_child(group)
            dialog.set_body(_("Saving restarts or stops this account's service. Time is charged while metering runs, even in test mode. Changing the Linux login does not change the child in the parent portal."))
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("save", _("Save"))
            dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_close_response("cancel")
            def update_selection(*_args):
                dialog.set_response_enabled("save", account.get_selected() < len(users))
            account.connect("notify::selected", update_selection)
            update_selection()
            def response(widget, choice):
                if choice == "save" and account.get_selected() < len(users):
                    self.manage_request({"operation": "edit", "id": item["id"],
                                         "user": users[account.get_selected()],
                                         "enforce": enforce.get_active(), "start": start.get_active()},
                                        _("Saving pairing settings…"))
            dialog.connect("response", response)
            dialog.present()

        def remove_pairing(self, button, item):
            if self.running:
                return
            dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                heading=_("Remove local pairing?"),
                body=_("This stops time metering and screen locking for this account and deletes its local credentials. The Linux account and server history remain. Revoke access separately in the parent portal. Outstanding usage may be settled conservatively by the server."))
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("remove", _("Remove"))
            dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            def response(widget, choice):
                if choice == "remove":
                    self.manage_request({"operation": "remove", "id": item["id"]},
                                        _("Removing local pairing…"))
            dialog.connect("response", response)
            dialog.present()


        def archive_legacy(self, *_args):
            if self.running:
                return
            dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                heading=_("Archive legacy configuration?"),
                body=_("This stops and disables the old client service and moves client.toml into a private backup under /etc/screentime. No certificates, Linux accounts or server history are deleted. Screen time enforcement will be off until a new pairing is activated."))
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("archive", _("Save backup"))
            dialog.set_response_appearance("archive", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            def response(widget, choice):
                if choice == "archive":
                    self.manage_request({"operation": "archive_legacy"}, _("Saving legacy configuration…"))
            dialog.connect("response", response)
            dialog.present()

        def set_inventory(self, rows):
            self.inventory = rows
            self.inventory_group.set_sensitive(True)
            for row in self.inventory_rows:
                self.inventory_group.remove(row)
            self.inventory_rows.clear()
            if rows is None:
                self.summary.set_text(_("Pairing status unavailable. Authenticate to refresh."))
                self.add.set_sensitive(False)
                return
            self.summary.set_text(_("This computer is already configured") if rows else
                                  _("This computer is not yet connected"))
            for item in rows:
                if item["id"] == "legacy":
                    status = _("Legacy configuration · TLS files missing") if item["problem"] == "legacy_missing_tls" else _("Legacy client configuration")
                elif item["problem"] == "missing_tls":
                    status = _("Incomplete pairing · TLS files missing")
                elif not item["configured"]:
                    status = _("Configuration needs attention")
                elif item["service"] == "active":
                    status = _("Service active · locking configured") if item["enforce"] else _("Service active · test mode")
                elif item["service"] == "inactive":
                    status = _("Configured · time metering not running")
                elif item["service"] == "failed":
                    status = _("Service failed")
                else:
                    status = _("Service status not confirmed")
                row = Adw.ActionRow(title=item["user"] or _("Unknown local account"),
                    subtitle=" · ".join(filter(None, (item["host"], status))))
                if item["id"] == "legacy":
                    archive = Gtk.Button(label=_("Save backup"), valign=Gtk.Align.CENTER)
                    archive.connect("clicked", self.archive_legacy)
                    row.add_suffix(archive)
                else:
                    actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
                    if item["configured"]:
                        edit = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text=_("Edit pairing"))
                        edit.connect("clicked", self.edit_pairing, item)
                        actions.append(edit)
                    remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=_("Remove local pairing"))
                    remove.connect("clicked", self.remove_pairing, item)
                    actions.append(remove)
                    row.add_suffix(actions)
                self.inventory_group.add(row)
                self.inventory_rows.append(row)
                state = item["gnome"]
                description = {
                    "missing": _("Extension not installed (screentime-gnome)"),
                    "enabled": _("Enabled for this account"),
                    "disabled": _("Disabled for this account"),
                    "global-disabled": _("Configured, but GNOME extensions are globally disabled"),
                    "unavailable": _("GNOME setting unavailable"),
                }[state]
                extension = Adw.ActionRow(title=_("GNOME lock screen display"), subtitle=description)
                if item["configured"] and state in ("enabled", "disabled", "global-disabled"):
                    enabled = state == "disabled"
                    button = Gtk.Button(label=_("Enable") if enabled else _("Disable"),
                                        valign=Gtk.Align.CENTER)
                    button.connect("clicked", self.change_gnome, item["id"], enabled)
                    extension.add_suffix(button)
                self.inventory_group.add(extension)
                self.inventory_rows.append(extension)
            occupied = {item["user"] for item in rows}
            self.users = [user for user in local_users() if user not in occupied]
            self.user.set_model(Gtk.StringList.new(self.users))
            self.user.set_selected(0 if self.users else Gtk.INVALID_LIST_POSITION)
            blocked = any(not item["configured"] or item["id"] == "legacy" for item in rows)
            self.add.set_label(_("Add another pairing") if rows else _("Connect computer"))
            self.add.set_sensitive(bool(self.users) and not blocked)
            if any(item["id"] == "legacy" for item in rows):
                self.summary.set_text(_("Legacy client configuration found. Save a backup before starting a new pairing."))
            elif blocked:
                self.summary.set_text(_("Incomplete pairing found. Check the account status before adding a pairing."))

        def open_form(self, *_args):
            if self.running or not self.add.get_sensitive():
                return
            self.overview.set_visible(False)
            self.form.set_visible(True)
            self.result.set_text("")
            for key, row in self.rows.items():
                row.set_text("○  " + _(STEPS[key][0]))
            self.log.get_buffer().set_text("")
            self.go.set_sensitive(bool(self.users))
            self.back.set_sensitive(True)

        def back_to_overview(self, *_args):
            if not self.running:
                self.form.set_visible(False)
                self.overview.set_visible(True)

        def copy(self, *_args):
            buf = self.log.get_buffer()
            Gdk.Display.get_default().get_clipboard().set(buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True))

        def begin(self, *_args):
            index = self.user.get_selected()
            if index >= len(self.users):
                self.result.set_text(_("Select a local account."))
                return
            mode = self.mode.get_selected()
            if mode >= len(PAIR_MODES):
                return
            start, enforce = PAIR_MODES[mode]
            data = {"url": self.url.get_text().strip(), "user": self.users[index],
                    "code": self.code.get_text().strip(), "start": start, "enforce": enforce,
                    "gnome": self.gnome.get_active()}
            if not data["code"] and data["url"].rstrip("/") != DEFAULT_URL:
                self.result.set_text(_("For another server, enter an existing pairing code."))
                return
            self.pairing_user = data["user"]
            self.pairing_mode = (start, enforce)
            self.code.set_text("")
            self.qr_box.set_visible(False)
            self.back.set_sensitive(False)
            self.running = True
            self.form.set_visible(False)
            self.waiting.set_visible(True)
            self.progress.set_visible(True)
            for widget in self.heading_widgets:
                widget.set_visible(False)
            GLib.idle_add(self.scroll_top)
            self.cancel_event = threading.Event()
            self.cancel_button.set_sensitive(True)
            self.cancel_button.set_visible(True)
            for widget in (self.go, self.url, self.code, self.user, self.mode, self.gnome):
                widget.set_sensitive(False)
            self.log.get_buffer().set_text("")
            self.result.set_text(_("Waiting for administrator authentication…"))
            for key, row in self.rows.items():
                row.set_text("○  " + _(STEPS[key][0]))
            threading.Thread(target=self.worker, args=(data,), daemon=True).start()

        def stop_waiting(self, *_args):
            self.cancel_event.set()
            self.cancel_button.set_sensitive(False)
            self.result.set_text(_("Stopping the wait…"))

        def worker(self, data):
            rc = 1
            rows = None
            cancel = self.cancel_event
            try:
                with subprocess.Popen(["/usr/bin/pkexec", "--disable-internal-agent", "/usr/libexec/zeitfarm-setup-helper"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True) as proc:
                    proc.stdin.write(json.dumps(data) + "\n")
                    proc.stdin.flush()
                    data.clear()
                    def stop_input():
                        cancel.wait()
                        try:
                            proc.stdin.close()
                        except (OSError, ValueError):
                            pass
                    closer = threading.Thread(target=stop_input, daemon=True)
                    closer.start()
                    # No raw stderr or request data in the diagnostic output.
                    try:
                        for line in proc.stdout:
                            event = parse_event(line)
                            if event:
                                GLib.idle_add(self.event, *event)
                            else:
                                pair = parse_pair(line)
                                if pair:
                                    GLib.idle_add(self.show_pair, *pair)
                                else:
                                    snapshot = parse_inventory(line)
                                    if snapshot is not None:
                                        rows = snapshot
                        rc = proc.wait()
                    finally:
                        cancel.set()
                        closer.join(timeout=1)
            except (OSError, ValueError):
                pass
            finally:
                data.clear()
                GLib.idle_add(self.done, rc, rows)

        def show_pair(self, url, code):
            self.qr_image.set_paintable(None)
            try:
                import io
                import qrcode
                image = qrcode.make(url, box_size=4)
                buf = io.BytesIO()
                image.save(buf, format="PNG")
                self.qr_image.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue())))
            except Exception:
                pass  # The manual code and URL remain available.
            self.qr_code.set_markup('<span size="xx-large" weight="bold">' + code[:3] + " " + code[3:] + '</span>')
            self.qr_label.set_text(_("Scan the QR code or enter the verification code in Devices → Connect a new computer."))
            self.qr_device.set_text(socket.gethostname() + " · " + self.pairing_user)
            self.progress.set_visible(False)
            self.expander.set_expanded(False)
            self.qr_box.set_visible(True)
            GLib.idle_add(self.scroll_top)
            self.result.set_text(_("Waiting for approval…"))
            return False

        def event(self, step, status):
            if step == "admin" and status == "ok":
                self.result.set_text(_("Preparing the device key…"))
            elif step == "key" and status == "ok":
                self.result.set_text(_("Contacting the Zeitfarm server…"))
            elif step == "paired" and status == "ok":
                self.qr_box.set_visible(False)
                self.progress.set_visible(True)
                self.cancel_button.set_visible(False)
                self.result.set_text(_("Saving the configuration…"))
            mark = {"ok": "✓", "failed": "✗", "skipped": "–"}[status]
            self.rows[step].set_text(mark + "  " + _(STEPS[step][0]))
            buf = self.log.get_buffer()
            buf.insert(buf.get_end_iter(), STEPS[step][1] + " … " + STATUSES[status] + "\n")
            return False

        def done(self, rc, rows=None):
            self.running = False
            self.cancel_button.set_visible(False)
            self.qr_box.set_visible(False)
            for widget in (self.go, self.url, self.code, self.user, self.mode, self.gnome):
                widget.set_sensitive(True)
            self.qr_label.set_text("")
            self.qr_code.set_text("")
            self.qr_image.set_paintable(None)
            self.waiting.set_visible(False)
            self.form.set_visible(rc != 0)
            for widget in self.heading_widgets:
                widget.set_visible(True)
            if rc != 0 and not self.log.get_buffer().get_char_count():
                self.log.get_buffer().set_text("Setup exit status: " + str(rc) + "\n")
            GLib.idle_add(self.scroll_top)
            if rc == 0:
                start, enforce = self.pairing_mode
                if not start:
                    message = _("Computer connected. Time metering has not been started.")
                else:
                    current = next((item for item in (rows or []) if item["user"] == self.pairing_user), None)
                    if (current and current["configured"] and current["service"] == "active"
                            and current["enforce"] == enforce):
                        message = (_("Computer connected. Screen locking is configured and the service is active.")
                                   if enforce else _("Computer connected in test mode. Screen locking is disabled."))
                    else:
                        message = _("Computer connected, but the requested activation mode was not confirmed. Check the account status.")
            elif rc in (126, 127):
                message = _("Administrator authentication was cancelled or unavailable.")
                buf = self.log.get_buffer()
                buf.insert(buf.get_end_iter(), "PolicyKit exit status: " + str(rc) + "\n")
            elif rc == 2:
                message = _("Waiting stopped. You can resume the same request before it expires.")
            elif rc == 3:
                message = _("The pairing request expired. Start a new request.")
            elif rc == 4:
                message = _("The pairing request was declined.")
            elif rc == 5:
                message = _("QR pairing is unavailable. Try again or use an existing pairing code.")
            else:
                message = _("Setup not completed. Check the technical details. If configuration was saved, ask an administrator to check the existing installation before retrying.")
            if rc == 0 and self.gnome.get_active() and (rows is None or not any(
                    item["user"] == self.pairing_user and item["gnome"] == "enabled" for item in rows)):
                message += "\n" + _("GNOME display not confirmed; see account status.")
            self.result.set_text(message)
            self.back.set_sensitive(True)
            if rows is not None:
                self.set_inventory(rows)
            if rc == 0:
                self.form.set_visible(False)
                self.overview.set_visible(True)
                if rows is None:
                    self.set_inventory(None)
                self.summary.set_text(message)
            elif rows is not None:
                # A failed final check can still leave a completed enrollment.
                self.go.set_sensitive(bool(self.users) and self.add.get_sensitive())
            return False

    return Wizard().run([])
