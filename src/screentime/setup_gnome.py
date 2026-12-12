# SPDX-License-Identifier: GPL-3.0-or-later
"""Configure only the Zeitfarm extension, with the target user's privileges."""
import os
import pwd
import re
import subprocess
from pathlib import Path

UUID = "zeitfarm@zeitfarm.de"
EXTENSION = Path("/usr/share/gnome-shell/extensions") / UUID / "metadata.json"
SHELL = Path("/usr/bin/gnome-shell")
STATES = {"missing", "enabled", "disabled", "global-disabled", "unavailable"}
# Fixed code, not interpolated with any user input. Gio uses the normal
# dconf backend, including administrator lockdown and the user's defaults.
SCRIPT = r"""
import sys
from gi.repository import Gio
uuid = "zeitfarm@zeitfarm.de"
action = sys.argv[1]
settings = Gio.Settings.new("org.gnome.shell")
enabled = list(settings.get_strv("enabled-extensions"))
disabled = list(settings.get_strv("disabled-extensions"))
if action != "status":
    new_enabled = [x for x in enabled if x != uuid]
    new_disabled = [x for x in disabled if x != uuid]
    if action == "enable":
        new_enabled = enabled if uuid in enabled else enabled + [uuid]
    elif action == "disable":
        new_disabled = disabled if uuid in disabled else disabled + [uuid]
    else:
        sys.exit(1)
    changes = [(key, old, new) for key, old, new in (
        ("enabled-extensions", enabled, new_enabled),
        ("disabled-extensions", disabled, new_disabled)) if old != new]
    if any(not settings.is_writable(key) for key, old, new in changes):
        sys.exit(1)
    settings.delay()
    for key, old, new in changes:
        if not settings.set_strv(key, new):
            settings.revert()
            sys.exit(1)
    settings.apply()
    Gio.Settings.sync()
    # Read through a fresh settings object, not the delayed local values.
    settings = Gio.Settings.new("org.gnome.shell")
    enabled = list(settings.get_strv("enabled-extensions"))
    disabled = list(settings.get_strv("disabled-extensions"))
configured = uuid in enabled and uuid not in disabled
if action == "enable" and not configured or action == "disable" and configured:
    sys.exit(1)
print("global-disabled" if configured and settings.get_boolean("disable-user-extensions")
      else "enabled" if configured else "disabled")
"""

def configure(user, action="status"):
    if action not in ("status", "enable", "disable"):
        return "unavailable"
    if not EXTENSION.is_file() or not SHELL.is_file():
        return "missing"
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", user):
        return "unavailable"
    try:
        account = pwd.getpwnam(user)
        if not 1000 <= account.pw_uid < 60000 or account.pw_gid == 0:
            return "unavailable"
        groups = os.getgrouplist(user, account.pw_gid)
        if 0 in groups:
            return "unavailable"
        runtime = Path(f"/run/user/{account.pw_uid}")
        env = {"HOME": account.pw_dir, "USER": user, "LOGNAME": user,
               "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        command = ["/usr/bin/python3", "-I", "-c", SCRIPT, action]
        if (runtime / "bus").exists():
            env["XDG_RUNTIME_DIR"] = str(runtime)
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
        else:
            # Offline account: a private temporary session bus, not root's
            # dconf database. No user manager or graphical login is started.
            command = ["/usr/bin/dbus-run-session", "--", *command]
        result = subprocess.run(command, env=env, cwd="/", user=account.pw_uid,
                                group=account.pw_gid, extra_groups=groups,
                                capture_output=True, text=True, timeout=15)
        value = result.stdout.strip()
        if result.returncode == 0 and value in {"enabled", "disabled", "global-disabled"}:
            return value
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        pass
    return "unavailable"
