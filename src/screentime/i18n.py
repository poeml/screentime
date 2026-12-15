# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user desktop translations, independent of the service's locale."""
import asyncio
import gettext
import logging
import re
import os
import pwd
import stat
from pathlib import Path
import subprocess

log = logging.getLogger(__name__)
DOMAIN = "screentime"
LOCALE_DIR = "/usr/share/locale"


def safe_languages(language):
    """Accept only locale identifiers, never paths from the user manager."""
    result = []
    for part in (language or "en").split(":"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,80}", part):
            continue
        result.append(part)
        # English is the source catalogue; do not fall through to German.
        if re.split(r"[_\-.@]", part, maxsplit=1)[0].lower() == "en":
            break
    return result or ["en"]


def catalog(language, localedir=LOCALE_DIR):
    """Explicit language list: never inherit the privileged process's locale."""
    return gettext.translation(DOMAIN, localedir=localedir,
                               languages=safe_languages(language), fallback=True)


def language_from_environment(env):
    # LC_ALL overrides LC_MESSAGES; LANGUAGE is the GNU message preference
    # list, unless the effective locale is C/POSIX.
    locale = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG") or ""
    if locale in ("C", "POSIX"):
        return "en"
    return env.get("LANGUAGE") or locale or "en"


def user_language(user):
    """Read an existing user manager, without PAM or manager activation.

    systemctl --user --machine=USER@.host opens a PAM session and can start
    user@UID.service, even for an offline user. Local transport instead
    connects directly to the existing private manager socket. A vanished
    socket is a failed lookup, never a reason to start a user manager.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user or ""):
        return None
    try:
        account = pwd.getpwnam(user)
        if account.pw_uid < 1000 or account.pw_gid == 0:
            return None
        runtime = Path("/run/user") / str(account.pw_uid)
        info = (runtime / "systemd/private").lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != account.pw_uid:
            return None
        # Drop privileges in the subprocess only, without invoking PAM.
        # Do not inherit the root service environment or a bus address.
        credentials = {}
        if os.geteuid() == 0:
            credentials = dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
        elif os.geteuid() != account.pw_uid:
            return None
        result = subprocess.run(
            ["/usr/bin/systemctl", "--user", "--no-pager", "show-environment"],
            env={"XDG_RUNTIME_DIR": str(runtime), "PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            capture_output=True, text=True, timeout=3, check=False, **credentials)
        if result.returncode == 0:
            env = dict(line.split("=", 1) for line in result.stdout.splitlines()
                       if "=" in line and line.split("=", 1)[0] in
                       ("LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"))
            return language_from_environment(env)
    except (KeyError, OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return None


LANGUAGE_REFRESH_SECONDS = 300
LANGUAGE_RETRY_SECONDS = 30


async def watch_language(monitor, translations, changed):
    """Refresh only for a known active, unlocked graphical session.

    SessionMonitor already emits changes and reconciles missed signals.
    No extra polling subprocesses for absent, locked, or inactive sessions.
    Keep the previous catalogue if the lookup fails; never delay enforcement.
    """
    loop = asyncio.get_running_loop()
    previous = None
    due = 0
    while True:
        changed.clear()
        session = monitor.session if monitor.known else None
        if session is None:
            previous = None
            await changed.wait()
            continue
        identity = (session.id, session.uid)
        if identity != previous or loop.time() >= due:
            previous = identity
            success = await asyncio.to_thread(translations.refresh)
            due = loop.time() + (LANGUAGE_REFRESH_SECONDS if success else LANGUAGE_RETRY_SECONDS)
        try:
            await asyncio.wait_for(changed.wait(), max(0, due - loop.time()))
        except asyncio.TimeoutError:
            pass


class DesktopTranslations:
    """One mutable catalogue per client; refresh off the meter's owner thread."""
    def __init__(self, user, localedir=LOCALE_DIR):
        self.user = user
        self.localedir = localedir
        self.language = None
        self._catalog = gettext.NullTranslations()

    def refresh(self):
        language = user_language(self.user)
        if not language:
            return False
        if language == self.language:
            return True
        try:
            # GNU LANGUAGE may contain a colon-separated preference list.
            self._catalog = catalog(language, self.localedir)
            self.language = language
            return True
        except (OSError, ValueError, UnicodeError, EOFError):
            log.warning("could not load desktop translations", exc_info=True)
            return False

    def gettext(self, message):
        return self._catalog.gettext(message)

    def ngettext(self, singular, plural, n):
        return self._catalog.ngettext(singular, plural, n)
