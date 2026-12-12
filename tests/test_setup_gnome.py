import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock
from screentime import setup_gnome, setup_helper

class GnomeTests(unittest.TestCase):
    def test_runs_as_child_and_not_root(self):
        account = SimpleNamespace(pw_uid=1002, pw_gid=1002, pw_dir="/home/kid")
        with patch.object(setup_gnome, "EXTENSION", Mock(is_file=lambda: True)), \
             patch.object(setup_gnome, "SHELL", Mock(is_file=lambda: True)), \
             patch.object(setup_gnome.pwd, "getpwnam", return_value=account), \
             patch.object(setup_gnome.os, "getgrouplist", return_value=[1002]), \
             patch.object(setup_gnome.Path, "exists", return_value=False), \
             patch.object(setup_gnome.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="enabled\n")) as run:
            self.assertEqual(setup_gnome.configure("kid", "enable"), "enabled")
            args, kwargs = run.call_args
            self.assertEqual(args[0][0], "/usr/bin/dbus-run-session")
            self.assertEqual(kwargs["user"], 1002)
            self.assertEqual(kwargs["group"], 1002)
            self.assertEqual(kwargs["env"]["HOME"], "/home/kid")
            self.assertNotIn("DBUS_SESSION_BUS_ADDRESS", kwargs["env"])

    def test_rejects_unpaired_target(self):
        with patch.object(setup_helper.setup_inventory, "inventory", return_value=[]), \
             patch.object(setup_gnome, "configure") as configure:
            with self.assertRaises(ValueError):
                setup_helper.change_extension({"operation": "gnome", "id": "unknown", "enabled": True})
            configure.assert_not_called()

    def test_existing_pairing_resolves_local_account(self):
        with patch.object(setup_helper.setup_inventory, "inventory", return_value=[
                {"id": "pair", "configured": True, "user": "kid"}]), \
             patch.object(setup_gnome, "configure", return_value="enabled") as configure:
            self.assertTrue(setup_helper.change_extension({"operation": "gnome", "id": "pair", "enabled": True}))
            configure.assert_called_once_with("kid", "enable")

    def test_no_gnome_shell_does_not_change_settings(self):
        with patch.object(setup_gnome, "EXTENSION", Mock(is_file=lambda: True)), \
             patch.object(setup_gnome, "SHELL", Mock(is_file=lambda: False)), \
             patch.object(setup_gnome.subprocess, "run") as run:
            self.assertEqual(setup_gnome.configure("kid", "enable"), "missing")
            run.assert_not_called()
