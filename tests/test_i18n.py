# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import stat
import os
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

    def test_local_transport_delegates_uid_change_without_pam(self):
        self.assertEqual(user_language("kid"), "de_DE.UTF-8")
        args, kwargs = self.run.call_args
        command = args[0]
        self.assertEqual(command[0], "/usr/bin/systemd-run")
        self.assertIn("--uid=1001", command)
        self.assertIn("--gid=1001", command)
        self.assertIn("--property=RuntimeMaxSec=5s", command)
        self.assertIn("--property=UnsetEnvironment=DBUS_SESSION_BUS_ADDRESS", command)
        self.assertIn("--setenv=XDG_RUNTIME_DIR=/run/user/1001", command)
        self.assertEqual(command[-5:], ["--", "/usr/bin/systemctl", "--user", "--no-pager", "show-environment"])
        self.assertFalse(any("--machine" in arg or "PAMName" in arg for arg in command))
        self.assertNotIn("user", kwargs)
        self.assertNotIn("group", kwargs)
        self.assertEqual(kwargs["env"], {"XDG_RUNTIME_DIR": "/run/user/1001",
                                         "PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        self.assertEqual(kwargs["timeout"], 8)

    def test_failed_spawn_reports_reason(self):
        self.run.side_effect = PermissionError("test denial")
        with self.assertLogs("screentime.i18n", level="WARNING") as logs:
            self.assertIsNone(user_language("kid"))
        self.assertIn("PermissionError", logs.output[0])
        self.assertIn("test denial", logs.output[0])

    def test_empty_manager_environment_is_not_cached_as_english(self):
        self.run.return_value = SimpleNamespace(returncode=0, stdout="OTHER=value\n")
        self.assertIsNone(user_language("kid"))

    def test_nonroot_lookup_only_as_target_user(self):
        with patch("screentime.i18n.os.geteuid", return_value=1001):
            self.assertEqual(user_language("kid"), "de_DE.UTF-8")
        self.assertEqual(self.run.call_args.args[0],
                         ["/usr/bin/systemctl", "--user", "--no-pager", "show-environment"])
        self.run.reset_mock()
        with patch("screentime.i18n.os.geteuid", return_value=1002):
            self.assertIsNone(user_language("kid"))
        self.run.assert_not_called()

    def test_manager_disappears_between_check_and_query(self):
        self.run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="connection lost")
        self.assertIsNone(user_language("kid"))
        self.assertEqual(self.run.call_count, 1)


class CacheTests(unittest.TestCase):
    def test_cache_survives_restart_and_failed_lookup(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("screentime.i18n.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=1001)):
                first = DesktopTranslations("kid", cache_dir=directory)
                with patch("screentime.i18n.user_language", return_value="de_DE.UTF-8"):
                    self.assertTrue(first.refresh())
                self.assertEqual(first.cache_path.stat().st_mode & 0o777, 0o600)
                second = DesktopTranslations("kid", cache_dir=directory)
                self.assertEqual(second.language, "de_DE.UTF-8")
                with patch("screentime.i18n.user_language", return_value=None):
                    self.assertFalse(second.refresh())
                self.assertEqual(second.language, "de_DE.UTF-8")
                other = DesktopTranslations("other", cache_dir=directory)
                self.assertIsNone(other.language)
                with patch("screentime.i18n.user_language", return_value="en_US.UTF-8"):
                    self.assertTrue(second.refresh())
                self.assertEqual(DesktopTranslations("kid", cache_dir=directory).language, "en_US.UTF-8")

    def test_cache_rejects_symlink_and_invalid_locale(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("screentime.i18n.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=1001)):
                first = DesktopTranslations("kid", cache_dir=directory)
                other = Path(directory) / "other"
                other.write_text("de")
                first.cache_path.symlink_to(other)
                self.assertIsNone(DesktopTranslations("kid", cache_dir=directory).language)
                first.cache_path.unlink()
                first.cache_path.write_text("../../tmp")
                first.cache_path.chmod(0o600)
                self.assertIsNone(DesktopTranslations("kid", cache_dir=directory).language)


class LanguageWatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_success_even_across_lock_and_login(self):
        monitor = SimpleNamespace(known=False, desktop_session=None, session=None)
        changed = asyncio.Event()
        translations = DesktopTranslations("kid")
        calls = []

        async def fake_thread(fn):
            calls.append(monitor.desktop_session.id)
            return True

        with patch("screentime.i18n.asyncio.to_thread", side_effect=fake_thread), \
             patch("screentime.i18n.STARTUP_DELAYS", (0, 0, 0)):
            watcher = asyncio.create_task(watch_language(monitor, translations, changed))
            try:
                await asyncio.sleep(.01)
                self.assertEqual(calls, [])
                monitor.known = True
                changed.set()
                await asyncio.sleep(.01)
                self.assertEqual(calls, [])
                # A locked graphical session is sufficient; metering session absent.
                monitor.desktop_session = SimpleNamespace(id="1")
                changed.set()
                await asyncio.wait_for(watcher, 1)
                self.assertEqual(calls, ["1"])
                monitor.desktop_session = SimpleNamespace(id="2")
                changed.set()
                await asyncio.sleep(.02)
                self.assertEqual(calls, ["1"])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def test_bounded_failures_retry_only_on_new_graphical_login(self):
        monitor = SimpleNamespace(known=True, desktop_session=SimpleNamespace(id="1"))
        changed = asyncio.Event()
        exhausted = asyncio.Event()
        calls = []

        async def fake_thread(fn):
            calls.append(monitor.desktop_session.id)
            if len(calls) == 3:
                exhausted.set()
            return monitor.desktop_session.id == "2"

        with patch("screentime.i18n.asyncio.to_thread", side_effect=fake_thread), \
             patch("screentime.i18n.STARTUP_DELAYS", (0, 0, 0)):
            watcher = asyncio.create_task(watch_language(monitor, DesktopTranslations("kid"), changed))
            try:
                await asyncio.wait_for(exhausted.wait(), 1)
                changed.set()
                await asyncio.sleep(.01)
                self.assertEqual(calls, ["1", "1", "1"])
                monitor.known = False
                changed.set()
                await asyncio.sleep(.01)
                self.assertEqual(calls, ["1", "1", "1"])
                monitor.known = True
                changed.set()
                await asyncio.sleep(.01)
                self.assertEqual(calls, ["1", "1", "1"])
                monitor.desktop_session = SimpleNamespace(id="2")
                changed.set()
                await asyncio.wait_for(watcher, 1)
                self.assertEqual(calls, ["1", "1", "1", "2"])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def test_logout_before_lookup_prevents_spawn(self):
        monitor = SimpleNamespace(known=True, desktop_session=SimpleNamespace(id="1"))
        changed = asyncio.Event()
        with patch("screentime.i18n.asyncio.to_thread") as lookup, \
             patch("screentime.i18n.STARTUP_DELAYS", (.03,)):
            watcher = asyncio.create_task(watch_language(monitor, DesktopTranslations("kid"), changed))
            try:
                await asyncio.sleep(.01)
                monitor.desktop_session = None
                changed.set()
                await asyncio.sleep(.05)
                lookup.assert_not_called()
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
