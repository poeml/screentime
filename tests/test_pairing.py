"""Pairing authority, actual OpenSSL issuance, ACL and tombstone regressions."""
import tempfile
from pathlib import Path
import subprocess
import unittest

from screentime import accounts, pair_signer
from screentime.store import Store, NotAuthorised, StoreError
from screentime.protocol import LeaseKeeper
from test_protocol import FakeClock

DEVICE = "zf-dev-" + "a" * 32
PRINCIPAL = "zf-pair-" + "b" * 32


class PairAuthorityTest(unittest.TestCase):
    def test_register_shared_device_and_revoke_without_refunding(self):
        with Store() as store:
            store.migrate()
            store.add_child("c1", "one", "One")
            store.add_child("c2", "two", "Two")
            store.credit("credit", "one", 3600, "test", "2026-12-09T12:00:00Z")
            accounts.register_device(store, "one", DEVICE, "PC", PRINCIPAL)
            accounts.register_device(store, "one", DEVICE, "PC", PRINCIPAL)
            accounts.register_device(store, "two", DEVICE, "PC", "zf-pair-" + "c"*32)
            keeper = LeaseKeeper(store, FakeClock())
            keeper.keep_alive("grant", "one", DEVICE, "s1")
            reserved = store.balance("one").reserved
            accounts.revoke_device(store, "one", DEVICE, PRINCIPAL)
            accounts.register_device(store, "one", DEVICE, "PC", PRINCIPAL)  # old replay
            self.assertEqual(store.balance("one").reserved, reserved)
            with self.assertRaises(NotAuthorised):
                keeper.keep_alive("next", "one", DEVICE, "s1")
            self.assertEqual(accounts.snapshot(store, "one", 0)["devices"], [])
            self.assertEqual(len(accounts.snapshot(store, "two", 0)["devices"]), 1)

    def test_revoke_before_registration_prevents_late_creation(self):
        with Store() as store:
            store.migrate()
            store.add_child("c1", "one", "One")
            accounts.revoke_device(store, "one", DEVICE, PRINCIPAL)
            with self.assertRaises(StoreError):
                accounts.register_device(store, "one", DEVICE, "PC", PRINCIPAL)


class SignerTest(unittest.TestCase):
    def test_signing_overrides_csr_identity_and_preserves_acl(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "private").mkdir()
            def openssl(*args):
                return subprocess.run(["openssl", *map(str, args)], check=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
            openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=Test CA", "-addext", "basicConstraints=critical,CA:TRUE",
                    "-keyout", base/"private/ca.key", "-out", base/"ca.crt")
            openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=server",
                    "-addext", "basicConstraints=critical,CA:TRUE",
                    "-keyout", base/"key", "-out", base/"csr")
            csr = (base/"csr").read_text()
            data = {"action": "issue", "principal": PRINCIPAL, "child": "one",
                    "device": DEVICE, "csr": csr}
            fragments = []
            refresh = lambda base: fragments.append(pair_signer.acl_fragment(base))
            reply = pair_signer.handle(data, base, refresh)
            self.assertEqual(reply, pair_signer.handle(data, base, refresh))
            (base/"cert").write_text(reply["certificate"])
            subject = openssl("x509", "-in", base/"cert", "-noout", "-subject").decode()
            self.assertIn(PRINCIPAL, subject)
            self.assertNotIn("CN = server", subject)
            openssl("verify", "-purpose", "sslclient", "-CAfile", base/"ca.crt", base/"cert")
            self.assertIn("topic write screentime/v1/one/" + DEVICE + "/up", fragments[-1])
            self.assertNotIn("/cmd", fragments[-1])
            with self.assertRaises(ValueError):
                pair_signer.handle(dict(data, csr=csr+"\n"), base, refresh)
            pair_signer.handle(dict(data, action="revoke"), base, refresh)
            self.assertNotIn(PRINCIPAL, fragments[-1])
            with self.assertRaises(ValueError):
                pair_signer.handle(data, base, refresh)


class PairPreflightTest(unittest.TestCase):
    def test_legacy_config_rejected_before_any_prompt(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from screentime import pair_client
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "client.toml").write_text("")
            with patch.object(pair_client, "ROOT", base), \
                 patch.object(pair_client.os, "geteuid", return_value=0), \
                 patch.object(pair_client.os, "umask"), \
                 patch("builtins.input") as login, \
                 patch.object(pair_client.getpass, "getpass") as code:
                with self.assertRaisesRegex(ValueError, "Existing legacy"):
                    pair_client.pair(SimpleNamespace(user=None))
                login.assert_not_called()
                code.assert_not_called()

    def test_existing_login_rejected_before_code_prompt(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from screentime import pair_client
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            pair = base / "pairs" / ("zf-pair-" + "a" * 32)
            pair.mkdir(parents=True)
            (pair / "client.toml").write_text('[client]\nuser="ada"\n')
            with patch.object(pair_client, "ROOT", base), \
                 patch.object(pair_client.os, "geteuid", return_value=0), \
                 patch.object(pair_client.os, "umask"), \
                 patch.object(pair_client.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1000)), \
                 patch.object(pair_client.getpass, "getpass") as code:
                with self.assertRaisesRegex(ValueError, "already configured"):
                    pair_client.pair(SimpleNamespace(user="ada"))
                code.assert_not_called()

    def test_pairing_writes_requested_enforcement_before_start(self):
        import tomllib
        from unittest.mock import patch
        from types import SimpleNamespace
        from screentime import pair_client
        for start, enforce in ((False, True), (True, True), (True, False)):
            with tempfile.TemporaryDirectory() as root:
                base = Path(root)
                reply = {"child": "ada", "device": DEVICE, "principal": PRINCIPAL,
                         "host": "mqtt.example.org", "port": 8883,
                         "certificate": "cert", "ca": "ca"}
                def openssl(command):
                    if "genpkey" in command or "-new" in command:
                        Path(command[command.index("-out") + 1]).write_text("test")
                    return "public key"
                def systemctl(*args, **kwargs):
                    config = base / "pairs" / PRINCIPAL / "client.toml"
                    self.assertIs(tomllib.loads(config.read_text())["client"]["enforce"], enforce)
                with patch.object(pair_client, "ROOT", base), \
                     patch.object(pair_client.os, "geteuid", return_value=0), \
                     patch.object(pair_client.os, "umask"), \
                     patch.object(pair_client.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1000)), \
                     patch.object(pair_client, "run", side_effect=openssl), \
                     patch.object(pair_client, "redeem", return_value=reply), \
                     patch.object(pair_client.subprocess, "run", side_effect=systemctl) as service:
                    final = pair_client.pair(SimpleNamespace(user="ada", url="https://example.org", start=start, enforce=enforce),
                                             read_code=lambda: "a"*32, quiet=True)
                self.assertIs(tomllib.loads((final / "client.toml").read_text())["client"]["enforce"], enforce)
                self.assertEqual(service.call_count, 2 if start else 0)
