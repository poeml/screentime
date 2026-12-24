# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the parent UI without system credentials, a live service or a server."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import plistlib
import socket
import sys
import tempfile
import subprocess
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import zf
from screentime import setup_app as ui, setup_bridge as b, setup_helper as helper

URL = "https://zeitfarm.de/app/pair/00000000-0000-0000-0000-000000000001/"
TAG = "a"*32


class PipeEndpoint:
    """Test fallback for environments which forbid creating local sockets."""
    def __init__(self, inbound, outbound):
        self.inbound, self.outbound = inbound, outbound
    def fileno(self):
        return self.inbound
    def recv(self,n):
        return os.read(self.inbound,n)
    def sendall(self,data):
        os.write(self.outbound,data)
    def close(self):
        for fd in (self.inbound,self.outbound):
            try:
                os.close(fd)
            except OSError:
                pass
        self.inbound = self.outbound = -1
    def __enter__(self):
        return self
    def __exit__(self,*args):
        self.close()


@contextmanager
def local_transport():
    try:
        socket.socket(socket.AF_UNIX).close()
    except PermissionError:
        x, y = os.pipe()
        u, v = os.pipe()
        r, w = os.pipe()
        try:
            with PipeEndpoint(x, v) as right, PipeEndpoint(u, y) as left:
                server = MagicMock()
                server.__enter__.return_value = server
                server.fileno.return_value = r
                server.accept.return_value = (right,None)
                left.settimeout = lambda *a: None
                left.connect = lambda *a: os.write(w,b"x")
                with patch.object(socket,"socket",side_effect=[server,left]):
                    yield
        finally:
            os.close(r)
            os.close(w)
    else:
        yield


class BridgeTests(unittest.TestCase):
    def test_allowed_targets(self):
        for args in (("list",501,"none",0,"none"), ("pair",501,"mac-kid",503,TAG),
                     ("enforce",501,"kid",503,"none")):
            b.validate(*args)
        for args in (("shell",501,"kid",503,"none"), ("stop",501,"kid",501,"none"),
                     ("pair",501,"kid",503,"../bad"), ("stop",501,"$(bad)",503,"none"),
                     ("stop",501,"kid",0,"none"), ("list",501,"kid",503,"none")):
            self.assertRaises(b.SetupError, b.validate, *args)

    def test_strict_approval_links(self):
        b.validate_qr(URL,"000001")
        for bad in (URL+"?token=leak", URL.replace("https", "http"), URL.replace(".de", ".de.net"), ""):
            self.assertRaises(b.SetupError, b.validate_qr, bad, "123456")
        self.assertRaises(b.SetupError, b.validate_qr, URL, "12345")

    def test_osascript_has_only_allowlisted_arguments(self):
        with patch.object(b.os, "getuid", return_value=501), patch.object(b.subprocess, "Popen") as p:
            child = p.return_value.__enter__.return_value
            child.returncode = 0
            child.communicate.return_value = (b'{"accounts":[]}',b"")
            self.assertEqual(b.request("stop",dict(user="kid",uid=503),None,None),[])
            argv = p.call_args.args[0]
            self.assertEqual(argv[0],"/usr/bin/osascript")
            self.assertEqual(argv[3:],["stop","501","kid","503","none"])
            self.assertIn("quoted form",argv[2])
            self.assertNotIn("password",argv[2])
            self.assertNotIn("shell",p.call_args.kwargs)
            child.returncode = 1
            child.communicate.return_value = (b"", b"User canceled (-128)")
            with self.assertRaisesRegex(b.SetupError,"cancelled"):
                b.request("list",None,None,None)

    def test_local_approval_and_eof_cancellation(self):
        with local_transport(), tempfile.TemporaryDirectory(dir="/tmp") as tmp, \
             patch.object(b, "channel_dir", return_value=Path(tmp)/"user"), \
             patch.object(b, "peer_uid", side_effect=lambda s: os.getuid() if threading.current_thread() is threading.main_thread() else 0):
            stop = threading.Event()
            proc = SimpleNamespace(poll=lambda:None)
            result = []
            def report(url, code):
                result.append((url,code))
                stop.set()
            with b.listener(TAG) as server:
                worker = threading.Thread(target=b.receive_approval,
                    args=(server,proc,report,stop,time.monotonic()+3))
                worker.start()
                with b.connect_parent(TAG,os.getuid()) as channel:
                    self.assertFalse(channel.is_set())
                    channel.show(URL,"001234")
                    self.assertTrue(channel.wait(2))
                worker.join(3)
                self.assertFalse(worker.is_alive())
                self.assertEqual(result,[(URL,"001234")])
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_wrong_peer(self):
        with local_transport(), tempfile.TemporaryDirectory(dir="/tmp") as tmp, \
             patch.object(b, "channel_dir", return_value=Path(tmp)/"user"), \
             patch.object(b, "peer_uid", return_value=os.getuid()+1), b.listener(TAG):
            with self.assertRaises(b.SetupError), b.connect_parent(TAG, os.getuid()):
                pass


class Helpers(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        base = Path(td.name)
        self.enterContext(patch.object(zf, "PAIRS",base/"pairs"))
        self.enterContext(patch.object(helper,"DAEMONS",base))
        self.config = base/"pairs"/("zf-pair-"+"a"*32)/"client.toml"
        self.plist = base/"de.zeitfarm.client.503.plist"
        self.enterContext(patch.object(helper.mac,"read_boot_id",return_value="boot"))
        self.inspect = self.enterContext(patch.object(zf, "inspect_service",return_value=None))

    def pair(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text('[client]\nuser = "kid"\nchild = "kid123"\n'
             'device = "mac"\nenforce = true\n[broker]\nhost = "example.org"\n')

    def status(self):
        return helper.describe("kid",503,helper.read_configurations(),"boot")

    def test_read_only_confirmed_and_mismatched_states(self):
        self.assertEqual(self.status()["state"], "new")
        self.pair()
        self.assertEqual(self.status()["state"], "off")
        self.plist.write_bytes(plistlib.dumps(zf.job(503,"kid")))
        self.assertEqual(self.status()["state"],"unknown")
        self.inspect.return_value="pid = 125\n"
        self.assertEqual(self.status()["state"],"unknown")
        for pid,active,state in ((124,True,"unknown"),(125,False,"unknown"),(125,True,"on")):
            self.config.with_name("running.json").write_text(json.dumps(dict(
                boot="boot",pid=pid,version=helper.mac.VERSION,enforce=active)))
            row = self.status()
            self.assertEqual(row["state"],state)
            self.assertNotIn("kid123",json.dumps(row))
            self.assertNotIn("example.org",json.dumps(row))
            self.assertNotIn("zf-pair",json.dumps(row))

    def test_foreign_plist_is_protected(self):
        self.plist.write_bytes(plistlib.dumps(zf.job(503,"other")))
        self.assertEqual(self.status()["state"],"conflict")
        self.pair()
        self.assertEqual(self.status()["state"],"conflict")
        self.assertFalse(ui.allowed("conflict"))

    def test_filter_accounts(self):
        def user(name):
            return SimpleNamespace(pw_name=name, pw_uid={"kid":503,"admin":501}[name])
        with patch.object(helper.subprocess,"check_output",
                          side_effect=["_worker 1\nkid 503\nadmin 501\nGuest 201\n", "20 12", "20 80"]), \
             patch.object(helper.pwd,"getpwnam",side_effect=user), \
             patch.object(helper.pwd,"getpwuid",side_effect=lambda u:user("kid" if u==503 else "admin")):
            self.assertEqual(helper.local_accounts(),{"kid":503})

    @contextmanager
    def parent(self, owner=501, uid=503):
        stat = os.stat
        with patch.object(helper,"admin",return_value=True), \
             patch.object(helper.pwd,"getpwuid",return_value=SimpleNamespace(pw_name="parent")), \
             patch.object(helper,"local_accounts",return_value={"kid":uid}), \
             patch.object(helper.os,"stat",new=lambda p,*a,**k: SimpleNamespace(st_uid=owner)
                          if p=="/dev/console" else stat(p,*a,**k)):
            yield

    def test_listing_has_no_side_effects(self):
        with self.parent(), patch.object(zf,"control") as ctl:
            r = helper.main(["list","501","none","0","none"])
            self.assertEqual(r["accounts"][0]["state"],"new")
            self.assertFalse(zf.PAIRS.exists())
            ctl.assert_not_called()

    def test_wrong_console_and_removed_account(self):
        with patch.object(zf,"control") as ctl:
            for owner,uid in ((502,503),(501,504)):
                with self.parent(owner,uid):
                    self.assertIn("error", helper.main(["stop","501","kid","503","none"]))
            ctl.assert_not_called()

    def test_pairing_not_started_for_existing_account(self):
        self.pair()
        with self.parent(), patch.object(helper.device_pair,"pair_qr") as pair:
            self.assertEqual(helper.main(["pair","501","kid","503",TAG]),dict(error="changed"))
            pair.assert_not_called()

    def test_new_account_never_activates_automatically(self):
        with self.parent(), patch.object(zf,"control") as ctl, \
             patch.object(helper,"connect_parent",return_value=nullcontext(MagicMock())), \
             patch.object(helper.device_pair,"pair_qr",side_effect=lambda *a, **k:self.pair()) as pair:
            response = helper.main(["pair","501","kid","503",TAG])
            self.assertEqual(response["accounts"][0]["state"],"off")
            self.assertFalse(pair.call_args.args[0].enforce)
            ctl.assert_not_called()

    def test_full_qr_flow_with_test_ca_and_simulated_portal(self):
        pc = helper.pair_client
        temp_root = zf.PAIRS.parent
        def openssl(*args, data=None):
            return subprocess.run(["/usr/bin/openssl",*args], input=data, capture_output=True,
                                  cwd=temp_root, check=True).stdout.decode()
        openssl("req","-new","-x509","-nodes","-newkey","rsa:2048","-keyout","test.key",
                "-out","test.crt","-subj","/CN=Test")
        received = []
        def post(url, action, payload):
            self.assertEqual(url,pc.DEFAULT_URL)
            received.append(action)
            if action == "start":
                self.assertEqual(payload["login"],"kid")
                self.assertNotIn("code",payload)
                return 200,dict(id=URL.split("/")[-2],code="001234",expires_in=120,interval=5)
            self.assertEqual(action,"poll")
            cert = openssl("x509","-req","-CA","test.crt","-CAkey","test.key",
                           "-CAcreateserial", data=payload["csr"].encode())
            return 200,dict(v=1,principal="zf-pair-"+"a"*32,child="child123",
                device="zf-dev-"+"b"*32,host="example.org", port=8883,
                certificate=cert, ca=(temp_root/"test.crt").read_text())
        chan = MagicMock()
        chan.wait.return_value = chan.is_set.return_value = False
        orig = os.umask(0o077)
        self.addCleanup(os.umask,orig)
        with self.parent(), patch.object(pc,"ROOT",temp_root), \
             patch.object(pc.os,"geteuid",return_value=0), \
             patch.object(pc.pwd,"getpwnam",return_value=SimpleNamespace(pw_uid=503)), \
             patch.object(helper,"connect_parent",return_value=nullcontext(chan)), \
             patch.object(helper.device_pair,"post",side_effect=post), patch.object(zf,"control") as ctl:
            response = helper.main(["pair","501","kid","503",TAG])
        self.assertEqual(response["accounts"][0]["state"],"off")
        self.assertEqual(received,["start","poll"])
        chan.show.assert_called_once_with(URL,"001234")
        ctl.assert_not_called()
        self.assertFalse(helper.mac.load_client(self.config).enforce)
        self.assertNotIn("001234",json.dumps(response))
        self.assertNotIn("child123",json.dumps(response))
        self.assertFalse(list(zf.PAIRS.glob(".qr-*")))

    def test_switch_uses_existing_control_and_rechecks_state(self):
        self.pair()
        with self.parent(), patch.object(zf,"control") as ctl:
            self.assertEqual(helper.main(["enforce","501","kid","503","none"]),dict(error="unconfirmed"))
            ctl.assert_called_once_with("enforce","kid",503)
            self.assertEqual(helper.main(["stop","501","kid","503","none"])["accounts"][0]["state"],"off")

    def test_private_errors_are_not_transmitted(self):
        with patch.object(helper,"execute",side_effect=RuntimeError("secret credential")):
            self.assertNotIn("secret",json.dumps(helper.main(["list","501","none","0","none"])))


class AppTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(ui.allowed("on"),["dry-run","stop"])
        self.assertEqual(ui.allowed("test"),["enforce","stop"])
        self.assertEqual(ui.allowed("new"),["pair"])
        self.assertEqual(ui.allowed("off"),["enforce","dry-run"])
        self.assertEqual(ui.allowed("unknown"),["enforce","dry-run","stop"])
        self.assertFalse(ui.allowed("error"))

    def test_demo_cannot_authorize_or_pair(self):
        class Obj:
            @classmethod
            def alloc(cls):
                return cls()
            def init(self):
                return self
        kit, foundation = MagicMock(), MagicMock()
        foundation.NSObject = Obj
        foundation.NSLocale.preferredLanguages.return_value=["de-DE"]
        objc = SimpleNamespace(typedSelector=lambda sig: lambda func:func)
        kit.NSAlert.alloc.return_value.init.return_value.runModal.return_value = kit.NSAlertSecondButtonReturn
        app = kit.NSApplication.sharedApplication.return_value
        buttons = {}
        def create(name, target, action):
            widget = MagicMock()
            widget.setTag_.side_effect = lambda tag:setattr(widget.tag,"return_value",tag)
            buttons[name] = widget
            return widget
        kit.NSButton.buttonWithTitle_target_action_.side_effect=create
        picker = kit.NSPopUpButton.alloc.return_value.initWithFrame_pullsDown_.return_value
        def click():
            ctrl=app.setDelegate_.call_args.args[0]
            ctrl.pressed_(buttons["Dienst ausschalten"])
            self.assertTrue(buttons["Dienst ausschalten"].setHidden_.call_args.args[0])
            ctrl.pressed_(buttons["Schutz einschalten"])
            picker.tag.return_value=picker.setTag_.call_args.args[0]
            picker.indexOfSelectedItem.return_value=1
            ctrl.pressed_(picker)
            ctrl.pressed_(buttons["Konto koppeln"])
            self.assertFalse(ctrl.windowShouldClose_(None))
            ctrl.pressed_(buttons["Abbrechen"])
            self.assertTrue(ctrl.windowShouldClose_(None))
        app.run.side_effect = click
        with patch.dict(sys.modules,{"objc":objc,"AppKit":kit,"Foundation":foundation}), \
             patch.object(ui,"qr_image") as qr, patch.object(b,"request") as auth:
            ui.run(True)
            qr.assert_called_once()
            auth.assert_not_called()

    def test_auto_load_refresh_and_error_never_escalate(self):
        class Obj:
            @classmethod
            def alloc(cls):
                return cls()
            def init(self):
                return self
        kit, foundation = MagicMock(), MagicMock()
        foundation.NSObject = Obj
        foundation.NSLocale.preferredLanguages.return_value=["de-DE"]
        objc = SimpleNamespace(typedSelector=lambda sig: lambda func:func)
        app = kit.NSApplication.sharedApplication.return_value
        app.modalWindow.return_value = None
        app.isActive.return_value = True
        timer = foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_
        now=[100]
        def exercise():
            tick = timer.call_args.args[1].tick_
            tick(None)
            self.assertEqual(read.call_count,1)
            now[0]+=10
            tick(None)
            self.assertEqual(read.call_count,1)
            now[0]+=21
            tick(None)
            tick(None)
            self.assertEqual(read.call_count,2)
            app.isActive.return_value=False
            now[0]+=50
            tick(None)
            self.assertEqual(read.call_count,2)
            app.isActive.return_value=True
            tick(None)
            tick(None)
            self.assertEqual(read.call_count,3)
        app.run.side_effect = exercise
        with patch.dict(sys.modules,{"objc":objc,"AppKit":kit,"Foundation":foundation}), \
             patch.object(ui.os,"getgroups",return_value=[80]), \
             patch.object(ui.time,"monotonic",side_effect=lambda: now[0]), \
             patch.object(ui.threading,"Thread",side_effect=lambda target,daemon:SimpleNamespace(start=target)), \
             patch.object(helper,"local_snapshot",side_effect=[ui.example(),ui.example(),PermissionError()]) as read, \
             patch.object(b,"request") as auth:
            ui.run(False)
            auth.assert_not_called()


class StatusTests(unittest.TestCase):
    def test_receipt_requires_same_process_boot_and_version(self):
        from screentime import setup_status as st
        data = st.record("kid", 503, True, dict(pid=6700, boot="boot", enforce=True,
                                                 version="0.1.4", credential="secret"))
        self.assertNotIn("secret", json.dumps(data))
        self.assertTrue(st.confirmed(data,"boot",6700,"0.1.4"))
        for args in (("other",6700,"0.1.4"),("boot",9,"0.1.4"),("boot",6700,"other")):
            self.assertIsNone(st.confirmed(data,*args))
        data["active"] = "true"
        self.assertIsNone(st.confirmed(data,"boot",6700,"0.1.4"))

    def test_local_read_never_requests_admin_or_uses_pair_files(self):
        from screentime import setup_status as st
        data = st.record("kid", 503, True, dict(pid=99, boot="boot", enforce=True,version=helper.mac.VERSION))
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            plist=base/"de.zeitfarm.client.503.plist"
            plist.write_bytes(plistlib.dumps(zf.job(503,"kid")))
            original_stat=os.stat
            with patch.object(helper,"DAEMONS",base), patch.object(st,"check_directory"), \
                 patch.object(st,"read",return_value=data), patch.object(helper,"admin",return_value=True), \
                 patch.object(helper,"local_accounts",return_value={"kid":503}), \
                 patch.object(helper,"read_configurations",side_effect=AssertionError), \
                 patch.object(helper.mac,"read_boot_id",return_value="boot"), \
                 patch.object(zf,"inspect_service",return_value="pid = 99\n") as inspect, \
                 patch.object(b,"request",side_effect=AssertionError), \
                 patch.object(os,"stat",new=lambda p,*a,**k: SimpleNamespace(st_uid=os.getuid())
                              if p=="/dev/console" else original_stat(p,*a,**k)):
                self.assertEqual(helper.local_snapshot()[0]["state"],"on")
                inspect.return_value="pid = 102\n"
                self.assertEqual(helper.local_snapshot()[0]["state"],"unknown")
                inspect.return_value=None
                self.assertEqual(helper.local_snapshot()[0]["state"],"unknown")
                plist.unlink()
                self.assertEqual(helper.local_snapshot()[0]["state"],"off")

    def test_directory_must_be_root_admin_and_private(self):
        from screentime import setup_status as st
        import stat
        with patch.object(st,"DIRECTORY") as folder:
            for uid, gid, mode in ((501,80,0o750),(0,20,0o750),(0,80,0o755),(0,80,0o770)):
                folder.lstat.return_value=SimpleNamespace(st_mode=stat.S_IFDIR|mode,st_uid=uid,st_gid=gid)
                self.assertRaises(PermissionError,st.check_directory)
            folder.lstat.return_value=SimpleNamespace(st_mode=stat.S_IFDIR|0o750,st_uid=0,st_gid=80)
            st.check_directory()

    def test_publish_is_isolated_from_enforcement(self):
        from screentime import setup_status as st
        with patch.object(st.sys,"platform","darwin"), patch.object(st.os,"geteuid",return_value=0), \
             patch.object(st,"DIRECTORY",Path(st.__file__).resolve().parents[1]/"Status"), \
             patch.object(st,"check_directory"), patch.object(st,"atomic_write") as write:
            st.publish("kid",503,False,{})
            self.assertEqual(write.call_args.kwargs,dict(mode=0o640,owner=(0,80)))
            write.side_effect=OSError("disk full")
            with self.assertLogs("zeitfarm.status","WARNING"):
                st.publish("kid",503,True,{})

    def test_only_metering_is_explicit(self):
        self.assertEqual(ui.LABELS["dry-run"][0],"Nur abrechnen")
        self.assertIn("abgebucht",ui.EXPLANATIONS["test"][0])
