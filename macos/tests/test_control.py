# SPDX-License-Identifier: GPL-3.0-or-later
"""launchd lifecycle tests. No real launchctl or system directories."""
import asyncio
import json
from pathlib import Path
import plistlib
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import zf
from screentime import mac

SERVICE = "system/de.zeitfarm.client.503"
BOOT = "boot-example"


def result(code=0, out="", error=""):
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=out, stderr=error)


def running(pid):
    return result(out=f"{SERVICE} = {{\n\tstate = running\n\tpid = {pid}\n}}\n")


def missing():
    return result(113, error="Bad request.\nCould not find service")


class ControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "client.toml"
        self.path.write_text('[client]\nuser = "test1"\nchild = "test"\ndevice = "mac"\n'
                             'enforce = false\n[broker]\nhost = "example.org"\n')
        self.spec = zf.job(503, "test1")
        self.plist = self.root / "test.plist"
        self.plist.write_bytes(plistlib.dumps(self.spec))
        self.ctl = self.enterContext(patch.object(zf, "launchctl"))
        self.enterContext(patch.object(zf.time, "sleep"))

    def receipt(self, pid, mode, boot=BOOT):
        (self.root/"running.json").write_text(json.dumps(
            dict(pid=pid, boot=boot, enforce=mode, version=mac.VERSION)))

    def activate(self, mode=True):
        return zf.activate(SERVICE, self.plist, self.spec, self.path, mode, BOOT)

    def changes(self):
        return [c.args for c in self.ctl.call_args_list if c.args[0] != "print"]

    def test_old_version_restarts_exactly_once_even_if_enforce_unchanged(self):
        (self.root/"running.json").write_text(json.dumps(dict(pid=99, boot=BOOT, enforce=True)))
        def simulate(*args):
            if args[0] == "kill":
                self.receipt(100, True)
                return result()
            return running(100 if self.changes() else 99)
        self.ctl.side_effect = simulate
        self.assertEqual(self.activate(), 100)
        self.assertEqual(self.activate(), 100)
        self.assertEqual(self.changes(), [("kill", "SIGTERM", SERVICE)])

    def test_change_without_bootout_or_bootstrap(self):
        for old in (True, False):
            with self.subTest(was=old):
                self.ctl.reset_mock()
                self.receipt(100,old)
                before = self.plist.stat().st_ino
                def simulate(*args):
                    if args[0]=="kill":
                        self.receipt(101,not old)
                        return result()
                    return running(101 if self.changes() else 100)
                self.ctl.side_effect = simulate
                self.assertEqual(self.activate(not old),101)
                self.assertEqual(self.changes(), [("kill","SIGTERM",SERVICE)])
                self.assertEqual(before,self.plist.stat().st_ino)

    def test_legacy_job_without_receipt_restarts_once(self):
        self.ctl.side_effect = [running(120),result(),running(120),result(out="waiting"),running(121)]
        self.receipt(121,True)
        self.assertEqual(self.activate(),121)
        self.assertEqual(self.changes(), [("kill","SIGTERM",SERVICE)])

    def test_idempotent(self):
        self.receipt(210,True)
        self.ctl.return_value = running(210)
        self.assertEqual(self.activate(),210)
        self.assertEqual(self.changes(),[])

    def test_restart_after_failed_legacy_bootstrap(self):
        self.ctl.side_effect = [missing(),result(),running(160)]
        self.receipt(160,True)
        self.assertEqual(self.activate(),160)
        self.assertEqual(self.changes(), [("bootstrap","system",str(self.plist))])

    def test_eio_while_draining(self):
        self.plist.unlink()
        self.ctl.side_effect = [missing(),result(5),missing(),result(5),missing(),
                                result(),running(301)]
        self.receipt(301,False)
        self.assertEqual(self.activate(False),301)
        self.assertEqual(plistlib.loads(self.plist.read_bytes()),self.spec)
        self.assertEqual([x[0] for x in self.changes()],["bootstrap"]*3)

    def test_eio_registered_meanwhile(self):
        self.ctl.side_effect = [missing(),result(5),running(302),running(302)]
        self.receipt(302,True)
        self.assertEqual(self.activate(),302)
        self.assertEqual(len(self.changes()),1)

    def test_permanent_eio_not_masked(self):
        self.ctl.side_effect = lambda *a: missing() if a[0]=="print" else result(5)
        with self.assertRaisesRegex(RuntimeError, "Exit 5"):
            self.activate()
        self.assertTrue(self.plist.exists())
        self.assertEqual(len(self.changes()),6)

    def test_idle_registration_not_bootstrapped(self):
        self.ctl.side_effect = [result(out="waiting"),result(),running(550)]
        self.receipt(550,True)
        self.assertEqual(self.activate(),550)
        self.assertEqual(self.changes(),[("kickstart",SERVICE)])

    def test_unexpected_error_is_not_absence(self):
        self.ctl.return_value = result(1,error="Not permitted")
        with self.assertRaisesRegex(RuntimeError, "Not permitted"):
            self.activate()
        self.assertEqual(self.changes(),[])

    def test_failed_bootout_preserves_plist(self):
        self.ctl.side_effect=[running(20),result(5),running(20)]
        with self.assertRaisesRegex(RuntimeError,"bootout"):
            zf.stop(SERVICE,self.plist)
        self.assertTrue(self.plist.exists())

    def test_stop_waits_until_unloaded(self):
        self.ctl.side_effect=[running(20),result(),running(20),missing()]
        with patch("builtins.print"):
            zf.stop(SERVICE,self.plist)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.ctl.call_count,4)

    def test_wrong_mode_times_out(self):
        self.receipt(12,False)
        self.ctl.side_effect=[running(11),result(),running(12)]
        with patch.object(zf.time,"monotonic",side_effect=[0,1,25]):
            with self.assertRaisesRegex(RuntimeError,"nicht bestätigt"):
                self.activate()

    def test_reject_stale_receipt(self):
        self.receipt(234,True,"previous")
        self.assertIsNone(zf.confirmed_mode(self.path,running(234).stdout,BOOT))
        self.receipt(234,True)
        self.assertIsNone(zf.confirmed_mode(self.path,running(235).stdout,BOOT))

    def test_change_only_mode(self):
        original=self.path.read_bytes()
        zf.save_mode(self.path, False, True)
        self.assertTrue(mac.load_client(self.path).enforce)
        zf.save_mode(self.path, True, False)
        self.assertEqual(original,self.path.read_bytes())


class LiveReceipt(unittest.IsolatedAsyncioTestCase):
    async def test_process_receipt_lifecycle(self):
        # Exercise the real async daemon loop with mocked network, console and OS calls.
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"client.toml"
            path.write_text('[client]\nuser = "test1"\nchild = "test"\ndevice = "mac"\n'
                            'enforce = true\n[broker]\nhost = "example.org"\n')
            loop = asyncio.get_running_loop()
            handlers = {}
            journal = MagicMock(boot_id=BOOT)
            journal.pending.return_value=[]
            journal.admissions.return_value=[]
            self.enterContext(patch.object(mac,"read_boot_id",return_value=BOOT))
            clock = MagicMock()
            clock.boottime.return_value = clock.monotonic.return_value = 100.0
            with patch.object(mac.pwd,"getpwnam",return_value=MagicMock(pw_uid=503)), \
                 patch.object(mac,"Clock",return_value=clock), patch.object(mac,"MqttLink"), \
                 patch.object(mac,"console",return_value=None), \
                 patch.object(mac.UsageJournal,"for_client",return_value=journal), \
                 patch.object(loop,"add_signal_handler",side_effect=lambda sig,cb: handlers.update({sig:cb})):
                proc = asyncio.create_task(mac.serve(path))
                for _ in range(100):
                    if (path.parent / "running.json").exists() or proc.done():
                        break
                    await asyncio.sleep(.01)
                if proc.done():
                    proc.result()
                self.assertTrue(zf.confirmed_mode(path,running(mac.os.getpid()).stdout,BOOT))
                handlers[signal.SIGTERM]()
                await asyncio.wait_for(proc,2)
                self.assertFalse(path.with_name("running.json").exists())
                journal.close.assert_called_once()
