import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import zf
from screentime import mac, wire
from screentime.config import ClientConfig


class Tests(unittest.TestCase):
    now = 100

    def boottime(self):
        return self.now

    monotonic = boottime

    def realtime(self):
        return "2026-12-19T00:00:00Z"

    def send(self, topic, payload):
        self.sent.append(wire.decode(payload))

    def setUp(self):
        self.sent, self.locks = [], []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = mac.UsageJournal(Path(tmp.name)/"db", self, "boot")
        self.addCleanup(self.j.close)
        self.m = mac.Meter(ClientConfig("child", "mac", "kid", True), self, self,
                           False, lambda *a: self.locks.append(a), lambda *a: None,
                           journal=self.j)
        self.m.observe(True, SimpleNamespace(id="123"))
        self.m.step()

    def reply(self, seconds):
        msg = wire.message(wire.LEASE, self.sent[0]["id"], lease="abc",
                           action=wire.GRANTED if seconds else wire.LOCK,
                           remaining_s=seconds, granted_s=seconds, metered=True)
        self.m.receive(wire.topic_down("child", "mac"), wire.encode(msg))

    def test_expiry(self):
        self.reply(20)
        self.assertTrue(self.m.client.running)
        self.now += 21
        self.m.step()
        self.assertTrue(self.locks)

    def test_offline(self):
        self.now += 4
        self.m.step()
        self.assertTrue(self.locks)

    def test_denial(self):
        self.reply(0)
        self.assertTrue(self.locks)
        self.m.observe(True, None)
        self.m.observe(True, SimpleNamespace(id="124"))
        self.m.step()
        self.assertEqual(self.locks[-1][0], "124")

    def test_switch(self):
        self.reply(60)
        self.now += 8
        self.m.observe(True, None)
        self.m.step()
        self.assertIsNone(self.m.client)
        self.assertEqual(self.sent[-1]["type"], wire.USAGE_FINAL)
        self.assertTrue(self.j.pending())

    def test_console(self):
        row = dict(kCGSSessionOnConsoleKey=True, kCGSSessionUserIDKey=502,
                   kCGSSessionIDKey=77)
        self.assertEqual(mac.identify([row], 502), "77")
        row["CGSSessionScreenIsLocked"] = True
        self.assertIsNone(mac.identify([row], 502))
        with self.assertRaises(ValueError):
            mac.identify([row], 501)

    def test_guard(self):
        with patch.object(mac, "console", return_value=None), patch.object(mac, "desktop") as d:
            with self.assertRaises(RuntimeError):
                mac.lock_screen(502, "77")
            d.assert_not_called()

    def test_plist(self):
        job = plistlib.loads(plistlib.dumps(zf.job(502, "kid")))
        self.assertEqual(job["ProgramArguments"][-2:], ["run", "kid"])
        self.assertTrue(job["KeepAlive"])

class Enrollment(unittest.TestCase):
    def test_pair_and_load_tls(self):
        import subprocess
        import ssl
        from screentime import pair_client as pc

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def openssl(*args, data=None):
                return subprocess.run(["/usr/bin/openssl", *args], input=data, cwd=root,
                                      capture_output=True, check=True).stdout.decode()
            openssl("req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
                    "-keyout", "ca.key", "-out", "ca.crt", "-subj", "/CN=Test")
            def redeem(url, token, csr):
                cert = openssl("x509", "-req", "-CA", "ca.crt", "-CAkey", "ca.key",
                               "-CAcreateserial", data=csr.encode())
                return dict(principal="zf-pair-"+"a"*32, child="kid", device="zf-dev-"+"b"*32,
                            port=8883, host="example.org", certificate=cert,
                            ca=(root/"ca.crt").read_text())
            args = SimpleNamespace(user="test", url="https://example.org")
            with patch.object(pc, "ROOT", root), patch.object(pc.os, "geteuid", return_value=0), \
                 patch.object(pc.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=502)):
                path = pc.pair(args, read_code=lambda: "x"*43, redeemer=redeem, quiet=True)
            config = mac.load_client(path/"client.toml")
            self.assertFalse(config.enforce)
            self.assertEqual((path/"client.key").stat().st_mode & 0o077, 0)
            ctx = mac.BrokerSettings(**config.broker).tls()
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)


class Diagnostic(unittest.TestCase):
    def test_strict_probe_rejects_unreadable_session(self):
        with patch.object(mac.os, "stat", return_value=SimpleNamespace(st_uid=502)), \
                patch.object(mac.registry, "users", side_effect=OSError), \
                patch.object(mac.subprocess, "check_output", side_effect=OSError):
            with self.assertRaises(OSError):
                mac.console(502, strict=True)

    def test_local_test_uses_no_sudo(self):
        with patch.object(mac.os, "getuid", return_value=502), \
                patch.object(mac.os, "geteuid", return_value=502), \
                patch.object(mac, "console", side_effect=["7", None]), \
                patch.object(mac, "desktop") as d, patch.object(mac.time, "sleep"), \
                patch.object(mac.subprocess, "run") as run:
            mac.lock_screen(502, "7", strict=True)
            d.assert_not_called()
            self.assertEqual(run.call_args.args[0][:4], [mac.sys.executable, "-I", "-S", "-c"])

    def test_daemon_switches_user(self):
        with patch.object(mac.os, "getuid", return_value=0), \
                patch.object(mac, "console", side_effect=["7", None]), \
                patch.object(mac, "desktop") as d, patch.object(mac.time, "sleep"):
            mac.lock_screen(502, "7")
            self.assertEqual(d.call_args.args[0], 502)

    def test_no_consent_no_lock(self):
        import quickcheck
        with patch.object(mac.os, "getuid", return_value=502), \
                patch.object(mac.os, "geteuid", return_value=502), \
                patch.object(mac.sys, "platform", "darwin"), \
                patch.object(mac, "Clock"), patch.object(mac, "read_boot_id"), \
                patch.object(mac, "console", return_value="7"), \
                patch.object(mac, "lock_screen") as lock, \
                patch("builtins.input", return_value=""), patch("builtins.print"):
            quickcheck.main()
            lock.assert_not_called()

    def test_private_interpreter(self):
        self.assertEqual(zf.job(502, "kid")["ProgramArguments"][0],
                         "/Library/Zeitfarm/python/bin/python3.13")


class ConsolePlistTests(unittest.TestCase):
    # Exercise the actual plist boundary. The original tests started one step too late.
    def setUp(self):
        self.row = dict(kCGSSessionUserIDKey=502, kCGSSessionOnConsoleKey=True,
                        kCGSSessionIDKey=361)
        self.live = {"IOConsoleUsers": [self.row]}
        self.locked = {"IOConsoleUsers": [dict(self.row, CGSSessionScreenIsLocked=True)]}

    def query(self, root, *, fmt=plistlib.FMT_XML, strict=True):
        data = plistlib.dumps(root, fmt=fmt)
        with patch.object(mac.os, "stat", return_value=SimpleNamespace(st_uid=502)), \
                patch.object(mac.registry, "users", side_effect=OSError), \
                patch.object(mac.subprocess, "check_output", return_value=data):
            return mac.console(502, strict=strict)

    def test_dictionary_root_active(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                self.assertEqual(self.query(self.live, strict=strict), "361")

    def test_dictionary_root_locked(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                self.assertIsNone(self.query(self.locked, strict=strict))

    def test_array_root(self):
        self.assertEqual(self.query([self.live]), "361")
        self.assertIsNone(self.query([self.locked]))
        self.assertEqual(self.query([{}, self.live], fmt=plistlib.FMT_BINARY), "361")

    def test_multiple_users(self):
        other = dict(self.row, kCGSSessionUserIDKey=503, kCGSSessionIDKey=362,
                     kCGSSessionOnConsoleKey=False)
        self.assertEqual(self.query({"IOConsoleUsers": [other, self.row]}), "361")

    def test_missing_ambiguous_malformed(self):
        for root in ({}, [], 1, [self.live, self.live], {"IOConsoleUsers": {}},
                     {"IOConsoleUsers": []}, {"IOConsoleUsers": ["bad"]},
                     {"IOConsoleUsers": [self.row, self.row]}):
            with self.subTest(root=root), self.assertRaises(ValueError):
                self.query(root)

    def test_no_raw_registry_in_error(self):
        secret = "PRIVATE-NAME-TEST"
        root = {"IOConsoleUsers": [{"kCGSSessionUserNameKey": secret}]}
        with self.assertRaises(ValueError) as caught:
            self.query(root)
        self.assertNotIn(secret, str(caught.exception))

    def test_switch_while_reading(self):
        for data in (self.live, {}):
            with patch.object(mac.os, "stat", side_effect=[SimpleNamespace(st_uid=i) for i in (502,503)]), \
                 patch.object(mac.registry, "users", side_effect=OSError), \
                patch.object(mac.subprocess, "check_output", return_value=plistlib.dumps(data)):
                self.assertIsNone(mac.console(502, strict=True))

    def test_quickcheck_uses_dictionary_before_and_after_lock(self):
        import quickcheck
        snapshots = [plistlib.dumps(d) for d in (self.live,self.live,self.locked)]
        with patch.object(mac.os, "getuid", return_value=502), \
                patch.object(mac.os, "geteuid", return_value=502), \
                patch.object(mac.sys, "platform", "darwin"), \
                patch.object(quickcheck.platform, "mac_ver",return_value=("15.8.3",(), "x86_64")), \
                patch.object(quickcheck.platform, "machine",return_value="x86_64"), \
                patch.object(mac, "Clock"), patch.object(mac, "read_boot_id"), \
                patch.object(mac.os, "stat", return_value=SimpleNamespace(st_uid=502)), \
                patch.object(mac.registry, "users", side_effect=OSError), \
                patch.object(mac.subprocess, "check_output", side_effect=snapshots) as reads, \
                patch.object(mac.subprocess, "run") as call, \
                patch.object(mac.time, "sleep"), patch("builtins.input", return_value="ja"), \
                patch("builtins.print"):
            quickcheck.main()
            self.assertEqual(reads.call_count,3)
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0][-1], "502")


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_and_timeout_preserve_session(self):
        row = dict(kCGSSessionUserIDKey=503, kCGSSessionOnConsoleKey=True,
                   kCGSSessionIDKey=266)
        probe = mac.SessionProbe()
        with patch.object(mac, "os", SimpleNamespace(stat=lambda _: SimpleNamespace(st_uid=503))), \
                patch.object(mac.registry, "users", side_effect=[[row], OSError(), [row]]), \
                patch.object(mac.subprocess, "check_output",
                             side_effect=mac.subprocess.TimeoutExpired("ioreg", 1)) as fallback:
            self.assertEqual(await probe.read(503), (True, "266"))
            self.assertEqual(await probe.read(503), (False, None))
            self.assertEqual(await probe.read(503), (True, "266"))
            fallback.assert_called_once()

    def test_uid_is_not_a_session(self):
        with self.assertRaises(ValueError):
            mac.identify([dict(kCGSSessionUserIDKey=503, kCGSSessionOnConsoleKey=True)], 503)

    def test_revoked_lock_request(self):
        with patch.object(mac, "console", return_value="266"), patch.object(mac, "lock_console") as call:
            mac.lock_screen(503, "266", valid=lambda: False)
            call.assert_not_called()
            mac.lock_screen(503, "266", valid=lambda: True)
            call.assert_called_once()
