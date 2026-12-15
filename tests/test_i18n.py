# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import stat
from types import SimpleNamespace
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import shutil

from screentime.i18n import DesktopTranslations, language_from_environment, safe_languages, user_language, watch_language
from screentime.client import Client
from screentime.client_runtime import denial_message
from screentime import wire
from test_client import FakeLink
from test_protocol import FakeClock


class LanguageTest(unittest.TestCase):
    def test_precedence(self):
        self.assertEqual(language_from_environment({"LANG": "en_US.UTF-8",
            "LC_MESSAGES": "de_DE.UTF-8"}), "de_DE.UTF-8")
        self.assertEqual(language_from_environment({"LC_ALL": "C",
            "LANGUAGE": "de"}), "en")
        self.assertEqual(language_from_environment({"LANG": "de_DE.UTF-8",
            "LANGUAGE": "en:de"}), "en:de")

    def test_locale_paths_are_not_accepted(self):
        self.assertEqual(safe_languages('../../tmp:de_DE.UTF-8'), ['de_DE.UTF-8'])
        self.assertEqual(safe_languages('/tmp'), ['en'])

    @unittest.skipUnless(shutil.which("msgfmt"), "gettext build tool unavailable")
    def test_catalogue_and_per_user_isolation(self):
        source = Path(__file__).resolve().parents[1] / "locale/de/LC_MESSAGES/screentime.po"
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "de/LC_MESSAGES/screentime.mo"
            target.parent.mkdir(parents=True)
            subprocess.run(["msgfmt", "--check", "-o", str(target), str(source)], check=True)
            de = DesktopTranslations("lena", root)
            en = DesktopTranslations("jonas", root)
            with patch("screentime.i18n.user_language", side_effect=["de_DE.UTF-8", "en:de"]):
                de.refresh()
                en.refresh()
            notices = []
            c = Client("lena", "pc", "1", FakeLink(), FakeClock(),
                       notify=lambda title, body: notices.append((title, body)),
                       translations=de)
            c._fire(300, 300)
            self.assertEqual(notices[-1], ("Bildschirmzeit",
                "Du hast nur noch 5 Minuten Bildschirmzeit."))
            self.assertEqual(c._localized_quantity(60), "1 Minute")
            self.assertEqual(c._localized_quantity(1), "1 Sekunde")
            self.assertEqual(c._localized_quantity(2), "2 Sekunden")
            self.assertIn("aufgebraucht", denial_message(wire.NO_CREDIT, de))
            self.assertIn("pausiert", denial_message(wire.PAUSED, de))
            self.assertIn("nicht überprüfen", denial_message("grant expired", de))
            self.assertEqual(en.gettext("Screen time"), "Screen time")
            self.assertEqual(de.gettext("unknown"), "unknown")
            with patch("screentime.i18n.user_language", return_value=None):
                de.refresh()
            self.assertEqual(de.gettext("Screen time"), "Bildschirmzeit")


class ExistingManagerTests(unittest.TestCase):
    def setUp(self):
        account = SimpleNamespace(pw_uid=1001, pw_gid=1001)
        self.enterContext(patch("screentime.i18n.pwd.getpwnam", return_value=account))
        self.enterContext(patch("screentime.i18n.os.geteuid", return_value=0))
        self.lstat = self.enterContext(patch("screentime.i18n.Path.lstat",
            return_value=SimpleNamespace(st_mode=stat.S_IFSOCK, st_uid=1001)))
        self.run = self.enterContext(patch("screentime.i18n.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="LANG=de_DE.UTF-8\nOTHER=value\n")))

    def test_absent_manager_does_not_spawn_any_process(self):
        self.lstat.side_effect = FileNotFoundError
        self.assertIsNone(user_language("kid"))
        self.run.assert_not_called()

    def test_non_socket_or_wrong_owner_is_not_used(self):
        for mode, uid in ((stat.S_IFREG, 1001), (stat.S_IFSOCK, 1002), (stat.S_IFLNK, 1001)):
            self.lstat.return_value = SimpleNamespace(st_mode=mode, st_uid=uid)
            self.assertIsNone(user_language("kid"))
        self.run.assert_not_called()

    def test_local_transport_has_no_pam_or_inherited_bus_address(self):
        self.assertEqual(user_language("kid"), "de_DE.UTF-8")
        args, kwargs = self.run.call_args
        self.assertEqual(args[0], ["/usr/bin/systemctl", "--user", "--no-pager", "show-environment"])
        self.assertEqual(kwargs["user"], 1001)
        self.assertEqual(kwargs["group"], 1001)
        self.assertEqual(kwargs["extra_groups"], [])
        self.assertEqual(kwargs["env"], {"XDG_RUNTIME_DIR": "/run/user/1001",
                                         "PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        self.assertEqual(kwargs["timeout"], 3)

    def test_manager_disappears_between_check_and_query(self):
        self.run.return_value = SimpleNamespace(returncode=1, stdout="")
        self.assertIsNone(user_language("kid"))
        self.assertEqual(self.run.call_count, 1)


class LanguageWatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_known_active_sessions_trigger_refresh(self):
        monitor = SimpleNamespace(known=False, session=None)
        changed = asyncio.Event()
        refreshed = asyncio.Event()
        calls = []

        async def fake_thread(fn):
            calls.append(monitor.session.id)
            refreshed.set()
            return True

        async def settle():
            # Allow the watcher and wait_for's event task to run.
            for _step in range(8):
                await asyncio.sleep(0)

        translations = DesktopTranslations("kid")
        with patch("screentime.i18n.asyncio.to_thread", side_effect=fake_thread):
            watcher = asyncio.create_task(watch_language(monitor, translations, changed))
            try:
                await settle()
                self.assertEqual(calls, [])
                monitor.known = True
                changed.set()
                await settle()
                self.assertEqual(calls, [])
                monitor.session = SimpleNamespace(id="1", uid=1001)
                changed.set()
                await asyncio.wait_for(refreshed.wait(), 1)
                self.assertEqual(calls, ["1"])
                refreshed.clear()
                changed.set()
                await settle()
                self.assertEqual(calls, ["1"])
                # No refresh on a stale session after logind failure.
                monitor.known = False
                changed.set()
                await settle()
                self.assertEqual(calls, ["1"])
                monitor.session = None
                monitor.known = True
                changed.set()
                await settle()
                self.assertEqual(calls, ["1"])
                monitor.session = SimpleNamespace(id="2", uid=1001)
                changed.set()
                await asyncio.wait_for(refreshed.wait(), 1)
                self.assertEqual(calls, ["1", "2"])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)


    async def test_failed_lookup_retries_then_uses_longer_cache_interval(self):
        monitor = SimpleNamespace(known=True, session=SimpleNamespace(id="1", uid=1001))
        changed = asyncio.Event()
        second = asyncio.Event()
        calls = []

        async def fake_thread(fn):
            calls.append(1)
            if len(calls) == 2:
                second.set()
            return len(calls) > 1

        with patch("screentime.i18n.asyncio.to_thread", side_effect=fake_thread), \
             patch("screentime.i18n.LANGUAGE_RETRY_SECONDS", 0.01), \
             patch("screentime.i18n.LANGUAGE_REFRESH_SECONDS", 300):
            watcher = asyncio.create_task(watch_language(monitor, DesktopTranslations("kid"), changed))
            try:
                await asyncio.wait_for(second.wait(), 1)
                self.assertEqual(len(calls), 2)
                changed.set()
                await asyncio.sleep(.03)
                self.assertEqual(len(calls), 2)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
