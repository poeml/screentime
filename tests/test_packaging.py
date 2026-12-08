# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the source-package builder.

Both tests here are for mistakes that build, install and run without a
complaint, and are only visible in the artefact or in the metadata.
"""

from __future__ import annotations

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "packaging" / "obs" / "make-dsc.py"
    spec = importlib.util.spec_from_file_location("make_dsc", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


make_dsc = _load()


class SkipTest(unittest.TestCase):
    """Whatever is excluded must be excluded at any depth."""

    def test_a_nested_build_directory_is_excluded(self):
        # ``build`` was matched as a whole path, so ``build`` itself was left
        # out and ``build/obs/screentime_0.4.9.orig.tar.gz`` was not -- which
        # made every release about three times the size of the one before.
        self.assertTrue(make_dsc._skip("build/obs/screentime_0.4.9.orig.tar.gz"))
        self.assertTrue(make_dsc._skip("build"))
        self.assertTrue(make_dsc._skip("src/__pycache__/client.cpython-312.pyc"))
        self.assertTrue(make_dsc._skip(".git/objects/ab/cdef"))

    def test_web_development_state_is_excluded(self):
        for path in (".venv/lib/python3/site-packages/django/__init__.py",
                     "web/.env", "web/staticfiles/admin/css/base.css",
                     ".web-dev-ledger.db", "web/.web-dev-ledger.db-wal",
                     "web/db.sqlite3", "web/db.sqlite3-shm"):
            with self.subTest(path=path):
                self.assertTrue(make_dsc._skip(path))
        self.assertFalse(make_dsc._skip("web/portal/templates/portal/dashboard.html"))
        self.assertFalse(make_dsc._skip("web/portal/static/portal/site.css"))

    def test_the_sources_themselves_are_kept(self):
        self.assertFalse(make_dsc._skip("src/screentime/client.py"))
        self.assertFalse(make_dsc._skip("docs/setup.md"))
        # "building" merely starts with "build"; it is not a build directory.
        self.assertFalse(make_dsc._skip("src/screentime/building.py"))


class ChangelogTest(unittest.TestCase):
    """dpkg tolerates an unterminated changelog; every reader does not."""

    def test_the_trailer_is_required(self):
        with self.assertRaises(SystemExit) as caught:
            make_dsc.parse_changelog(
                "screentime (1.0-1) unstable; urgency=medium\n\n  * a change\n"
            )
        self.assertIn("trailer", str(caught.exception))

    def test_the_trailer_present_is_fine(self):
        source, version, dist = make_dsc.parse_changelog(
            "screentime (1.0-1) unstable; urgency=medium\n\n  * a change\n\n"
            " -- A Parent <a@example.org>  Mon, 07 Dec 2026 21:00:00 +0100\n"
        )
        self.assertEqual((source, version, dist), ("screentime", "1.0-1", "unstable"))

    def test_this_repository_changelog_is_terminated(self):
        source, version, _dist = make_dsc.parse_changelog(
            (ROOT / "debian" / "changelog").read_text()
        )
        self.assertEqual(source, "screentime")
        self.assertTrue(version)
