# SPDX-License-Identifier: GPL-3.0-or-later
"""Only temporary directories. No installed copy, system accounts or jobs needed."""
import json
import os
from pathlib import Path
import plistlib
import pwd
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import install as pkg


def portable_swap(a, b):
    tmp = a.with_name(".previous")
    a.rename(tmp)
    b.rename(a)
    tmp.rename(b)


def files(root):
    return {f.relative_to(root): (f.read_bytes(), f.stat().st_mode, f.stat().st_ino)
            for f in root.rglob("*") if f.is_file() and not f.is_symlink()}


class Package(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base, self.data, self.link, self.jobs = self.targets = [
            self.root / k for k in ("installed", "data", "Zeitfarm.app", "jobs")]
        self.jobs.mkdir()
        self.stage = self.root / "stage" / "Client"
        self.icon = Path("Zeitfarm.icns").read_bytes()
        self.user = pwd.getpwuid(os.getuid()).pw_name
        for mock in (patch.object(pkg, "OWNER", os.getuid()), patch.object(pkg, "ADMIN", os.getgid()),
                     patch.dict(pkg.LEGACY), patch.object(pkg.subprocess, "run")):
            mock.start()
            self.addCleanup(mock.stop)
        if sys.platform != "darwin":
            swap = patch.object(pkg, "swap", portable_swap)
            swap.start()
            self.addCleanup(swap.stop)
        self.program(self.stage, pkg.VERSION)

    def program(self, base, version, source=Path(".")):
        (base / "screentime").mkdir(parents=True)
        for name in pkg.program_files(source):
            shutil.copyfile(source / name, base / name)
            (base / name).chmod(0o644)
        if version != pkg.VERSION and source == Path("."):
            (base / "zf.py").write_text(version)
            (base / "screentime/clock.py").unlink()
            pkg.LEGACY[pkg.fingerprint(base)] = version
        for key in ("python/bin/python3.13", "vendor/paho/mqtt/client.py",
                    "screentime/appkit-13.1/objc/__init__.py",
                    "screentime/appkit-13.1/AppKit/__init__.py"):
            path = base / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime")
            path.chmod(0o755)
        if version == "0.1.4":
            return
        pkg.make_parent(base, self.icon)
        info = pkg.parent_info("0.1.6" if version == "0.1.7" else version)
        (base / pkg.APP / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        if version in ("0.1.7", "0.1.8", "0.1.9", "0.1.10", "0.1.11", "0.1.12", "0.8.0", "0.8.1", pkg.VERSION):
            folder = base / pkg.NOTICES / "Contents"
            for name in ("Resources", "MacOS", "_CodeSignature"):
                (folder / name).mkdir(parents=True)
            (folder / "Resources/Zeitfarm.icns").write_bytes(self.icon)
            (folder / "_CodeSignature/CodeResources").touch()
            (folder / "MacOS/Hinweise").touch(mode=0o755)
            (folder / "Info.plist").write_bytes(plistlib.dumps(dict(
                CFBundleIdentifier="de.zeitfarm.hinweise", CFBundleShortVersionString=version,
                CFBundleExecutable="Hinweise")))

    def existing(self, version="0.1.6", source=Path(".")):
        self.program(self.base, version, source)
        self.data.mkdir(mode=0o700)
        conf = self.data / "pairs" / ("zf-pair-" + "0" * 32)
        conf.mkdir(parents=True)
        (conf / "client.toml").write_text(f'[client]\nuser="{self.user}"\nenforce=false\n')
        (conf / "client.key").write_bytes(os.urandom(32))
        (self.data / "usage").mkdir()
        (self.data / "usage/open.db").write_bytes(os.urandom(300))
        (self.jobs / "de.zeitfarm.client.501.plist").write_bytes(b"running")
        if version == "0.1.4":
            return
        if version != "0.1.5":
            pkg.make_status(self.base / "Status", self.data)
        self.link.symlink_to(self.base / pkg.APP)

    def apply(self):
        pkg.install(self.stage, *self.targets)

    def test_new_and_repeat_repairs_link(self):
        self.apply()
        self.assertTrue(self.link.is_dir())
        self.assertEqual(list(self.jobs.iterdir()), [])
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertEqual(self.data.stat().st_mode & 0o777, 0o700)
        before = files(self.base)
        self.link.unlink()
        self.program(self.stage, pkg.VERSION)
        self.apply()
        self.assertTrue(self.link.is_dir())
        self.assertEqual(before, files(self.base))

    def upgrade(self, version, source=Path(".")):
        self.existing(version, source)
        keep = (self.data, self.jobs, self.base / "python", self.base / "vendor",
                self.base / "screentime/appkit-13.1")
        before = list(map(files, keep))
        stamp = pkg.fingerprint(self.stage)
        self.apply()
        self.assertEqual(list(map(files, keep)), before)
        self.assertEqual(pkg.identify(self.base, stamp), pkg.VERSION)
        self.assertTrue(self.link.samefile(self.base / pkg.APP))
        state = self.base / "Status" / f"{os.getuid()}.json"
        self.assertIs(json.loads(state.read_bytes())["configured"], False)

    def test_upgrade_081(self):
        self.upgrade("0.8.1")

    def test_upgrade_080(self):
        self.upgrade("0.8.0")

    def test_upgrade_014(self):
        self.upgrade("0.1.4")

    def test_upgrade_012(self):
        self.upgrade("0.1.12")

    def test_upgrade_011(self):
        self.upgrade("0.1.11")

    def test_upgrade_010(self):
        self.upgrade("0.1.10")

    def test_upgrade_019(self):
        self.upgrade("0.1.9")

    def test_upgrade_018(self):
        self.upgrade("0.1.8")

    def test_upgrade_015(self):
        self.upgrade("0.1.5")

    def test_upgrade_016(self):
        self.upgrade("0.1.6")

    def test_upgrade_017(self):
        self.upgrade("0.1.7")

    def test_rollback_after_replacement(self):
        self.existing("0.1.5")
        before = files(self.base), files(self.data)
        with patch.object(pkg, "ensure_link", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                self.apply()
        self.assertEqual((files(self.base), files(self.data)), before)
        self.assertFalse((self.base / "Status").exists())
        self.assertTrue(self.link.is_dir())

    def test_custom_source_is_kept(self):
        self.existing()
        (self.base / "screentime/mac.py").write_bytes(b"custom")
        before = files(self.base)
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(files(self.base), before)

    def test_unrelated_link_is_kept(self):
        self.existing()
        self.link.unlink()
        self.link.symlink_to(self.data)
        before = files(self.base)
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(files(self.base), before)
        self.assertTrue(self.link.samefile(self.data))

    def test_orphan_data_blocks_fresh_install(self):
        self.data.mkdir()
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertFalse(self.base.exists())
        self.assertTrue(self.data.is_dir())

    def test_foreign_bundle_file_is_kept(self):
        self.existing("0.1.7")
        extra = self.base / pkg.NOTICES / "Contents/extra"
        extra.write_text("custom")
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(extra.read_text(), "custom")
