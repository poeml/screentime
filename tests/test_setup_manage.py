import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from screentime import setup_manage

class ManageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.identity = "zf-pair-" + "a"*32
        self.directory = self.root / "pairs" / self.identity
        self.directory.mkdir(parents=True)
        self.config = self.directory / "client.toml"
        self.original = '[client]\nchild="child"\ndevice="device"\nuser="kid"\nenforce=false\n[broker]\nhost="mqtt.example.org"\n'
        self.config.write_text(self.original)

    def test_edit_preserves_identity(self):
        with patch.object(setup_manage, "validate_account"), patch.object(setup_manage, "systemctl") as ctl, patch.object(setup_manage.setup_inventory, "service_state", side_effect=["inactive", "active"]):
            setup_manage.manage({"operation":"edit","id":self.identity,"user":"other","enforce":True,"start":True}, self.root)
        config = setup_manage.load_client(self.config)
        self.assertEqual((config.child, config.device, config.user, config.enforce), ("child","device","other",True))
        self.assertEqual([c.args[:2] for c in ctl.call_args_list], [("disable","--now"),("enable","--now")])

    def test_remove_requires_confirmed_stop(self):
        with patch.object(setup_manage, "systemctl"), patch.object(setup_manage.setup_inventory, "service_state", return_value="active"):
            with self.assertRaises(RuntimeError):
                setup_manage.manage({"operation":"remove","id":self.identity}, self.root)
        self.assertTrue(self.config.exists())

    def test_remove_only_selected(self):
        other = self.root / "pairs" / ("zf-pair-" + "b"*32)
        other.mkdir()
        with patch.object(setup_manage, "systemctl"), patch.object(setup_manage.setup_inventory, "service_state", return_value="inactive"):
            setup_manage.manage({"operation":"remove","id":self.identity}, self.root)
        self.assertFalse(self.directory.exists())
        self.assertTrue(other.exists())

    def test_reject_path_and_legacy(self):
        for identity in ("../outside", "legacy"):
            with self.assertRaises(ValueError):
                setup_manage.manage({"operation":"remove","id":identity}, self.root)

    def test_remove_disables_only_removed_users_extension(self):
        with patch.object(setup_manage, "systemctl"), patch.object(setup_manage.setup_inventory, "service_state", return_value="inactive"), patch.object(setup_manage.setup_gnome, "configure", return_value="disabled") as configure:
            self.assertTrue(setup_manage.manage({"operation":"remove","id":self.identity}, self.root))
        configure.assert_called_once_with("kid", "disable")

    def test_cleanup_failure_does_not_restore_pairing(self):
        with patch.object(setup_manage, "systemctl"), patch.object(setup_manage.setup_inventory, "service_state", return_value="inactive"), patch.object(setup_manage.setup_gnome, "configure", return_value="unavailable"):
            self.assertFalse(setup_manage.manage({"operation":"remove","id":self.identity}, self.root))
        self.assertFalse(self.directory.exists())
