# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user desktop translations, independent of the service's locale."""
import gettext
import logging
import re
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
    """Ask the target user's systemd manager, not the root service environment.

    Only read locale variables; never execute or source user-owned files.
    The manager might not exist before login, so callers may refresh later.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user or ""):
        return None
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "--user", "--machine=" + user + "@.host",
             "show-environment"], capture_output=True, text=True, timeout=3,
            check=False)
        if result.returncode == 0:
            env = dict(line.split("=", 1) for line in result.stdout.splitlines()
                       if "=" in line)
            return language_from_environment(env)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return None


class DesktopTranslations:
    """One mutable catalogue per client; refresh off the meter's owner thread."""
    def __init__(self, user, localedir=LOCALE_DIR):
        self.user = user
        self.localedir = localedir
        self.language = None
        self._catalog = gettext.NullTranslations()

    def refresh(self):
        language = user_language(self.user)
        if not language or language == self.language:
            return
        try:
            # GNU LANGUAGE may contain a colon-separated preference list.
            self._catalog = catalog(language, self.localedir)
            self.language = language
        except (OSError, ValueError, UnicodeError, EOFError):
            log.warning("could not load desktop translations", exc_info=True)

    def gettext(self, message):
        return self._catalog.gettext(message)

    def ngettext(self, singular, plural, n):
        return self._catalog.ngettext(singular, plural, n)
