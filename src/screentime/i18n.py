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
import hashlib
import tempfile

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

    Use a short-lived system service for the UID transition, as for desktop
    notifications. The metering process never changes its own credentials.
    No machine transport, PAMName, or user-manager startup fallback.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user or ""):
        log.warning("desktop language lookup: invalid login name")
        return None
    try:
        account = pwd.getpwnam(user)
        if account.pw_uid < 1000 or account.pw_gid == 0:
            log.warning("desktop language lookup: refusing system account")
            return None
        runtime = Path("/run/user") / str(account.pw_uid)
        info = (runtime / "systemd/private").lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != account.pw_uid:
            log.warning("desktop language lookup: invalid manager socket for UID %s", account.pw_uid)
            return None
        command = ["/usr/bin/systemctl", "--user", "--no-pager", "show-environment"]
        env = {"XDG_RUNTIME_DIR": str(runtime), "PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        if os.geteuid() == 0:
            command = [
                "/usr/bin/systemd-run", "--wait", "--pipe", "--collect", "--quiet",
                "--expand-environment=no", f"--uid={account.pw_uid}", f"--gid={account.pw_gid}",
                "--property=NoNewPrivileges=yes", "--property=RuntimeMaxSec=5s",
                "--property=PrivateTmp=yes", "--property=ProtectSystem=strict",
                "--property=ProtectHome=read-only", "--property=WorkingDirectory=/",
                "--property=UnsetEnvironment=DBUS_SESSION_BUS_ADDRESS",
                f"--setenv=XDG_RUNTIME_DIR={runtime}", "--setenv=LC_ALL=C",
                "--", *command,
            ]
        elif os.geteuid() != account.pw_uid:
            log.warning("desktop language lookup: wrong effective UID")
            return None
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=8, check=False)
        if result.returncode != 0:
            log.warning("desktop language lookup failed: exit %s (%s)",
                        result.returncode, (result.stderr or "").strip()[:300] or "no diagnostic")
            return None
        locale_env = dict(line.split("=", 1) for line in result.stdout.splitlines()
                          if "=" in line and line.split("=", 1)[0] in
                          ("LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"))
        if not any(locale_env.values()):
            log.warning("desktop language lookup: manager has no locale yet")
            return None
        language = language_from_environment(locale_env)
        if not valid_language(language):
            log.warning("desktop language lookup: invalid locale")
            return None
        return language
    except (KeyError, OSError, subprocess.SubprocessError, UnicodeError) as exc:
        log.warning("desktop language lookup failed: %s: %s", type(exc).__name__, exc)
        return None


def valid_language(language):
    return (isinstance(language, str) and len(language) <= 256
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,80}", part)
                    for part in language.split(":")))


# Finite startup retries, not an ongoing polling loop. A failed session can
# be retried on a genuinely new graphical login, never on a mere unlock.
STARTUP_DELAYS = (2, 5, 10)


async def watch_language(monitor, translations, changed):
    """One successful lookup per daemon lifetime; at most three per login."""
    attempted = set()
    while True:
        changed.clear()
        session = monitor.desktop_session if monitor.known else None
        if session is None or session.id in attempted:
            await changed.wait()
            continue
        identity = session.id
        attempted.add(identity)
        for delay in STARTUP_DELAYS:
            await asyncio.sleep(delay)
            current = monitor.desktop_session if monitor.known else None
            if current is None or current.id != identity:
                break
            if await asyncio.to_thread(translations.refresh):
                return
        else:
            log.warning("desktop language lookup exhausted; keeping cached/fallback language until next login")


class DesktopTranslations:
    """Independent catalogue and optional root-owned persistent locale cache."""
    def __init__(self, user, localedir=LOCALE_DIR, cache_dir=None):
        self.user = user
        self.localedir = localedir
        self.language = None
        self._catalog = gettext.NullTranslations()
        self.cache_path = None
        if cache_dir is not None:
            try:
                account = pwd.getpwnam(user)
                directory = Path(cache_dir)
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise PermissionError("unsafe locale cache directory")
                key = hashlib.sha256(f"{account.pw_uid}:{user}".encode()).hexdigest()
                self.cache_path = directory / (key + ".locale")
                self._load_cache()
            except (KeyError, OSError, ValueError) as exc:
                log.warning("desktop language cache unavailable: %s", exc)

    def _select(self, language):
        if not valid_language(language):
            raise ValueError("invalid locale")
        self._catalog = catalog(language, self.localedir)
        self.language = language

    def _load_cache(self):
        try:
            fd = os.open(self.cache_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o077 or info.st_size > 256):
                    raise PermissionError("unsafe locale cache")
                language = stream.read(257).decode("ascii").strip()
            self._select(language)
            log.info("desktop language from cache: %s", language)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, UnicodeError, EOFError) as exc:
            log.warning("desktop language cache ignored: %s", exc)

    def _save_cache(self):
        if self.cache_path is None:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self.cache_path.parent)
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                stream.write(self.language)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.cache_path)
        except (OSError, ValueError) as exc:
            log.warning("desktop language cache not saved: %s", exc)
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("desktop language cache cleanup failed: %s", exc)

    def refresh(self):
        language = user_language(self.user)
        if not language:
            return False
        try:
            if language != self.language:
                self._select(language)
            self._save_cache()
            log.info("desktop language selected: %s", language)
            return True
        except (OSError, ValueError, UnicodeError, EOFError):
            log.warning("could not load desktop translations", exc_info=True)
            return False

    def gettext(self, message):
        return self._catalog.gettext(message)

    def ngettext(self, singular, plural, n):
        return self._catalog.ngettext(singular, plural, n)
