# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import shutil

from screentime.i18n import DesktopTranslations, language_from_environment, safe_languages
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
