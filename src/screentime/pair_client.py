# SPDX-License-Identifier: GPL-3.0-or-later
"""Root-only Linux enrollment. Generate the private key on the device."""
import argparse
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request

from .pair_signer import atomic_write, run, validate_identity

ROOT = Path("/etc/screentime")
DEFAULT_URL = "https://zeitfarm.de/app"
MAX_REPLY = 65536


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Enrollment endpoint redirected; refusing to send the code elsewhere")


def redeem(url, code, csr):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", parsed.path)
            or parsed.query or parsed.fragment):
        raise ValueError("Use the HTTPS base URL of your Zeitfarm portal")
    req = urllib.request.Request(url.rstrip("/") + "/api/v1/pair/",
          data=json.dumps({"code": code, "csr": csr}).encode(),
          headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=40) as response:
            raw = response.read(MAX_REPLY + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Pairing refused (HTTP {exc.code}); check the code or retry") from None
    if len(raw) > MAX_REPLY:
        raise ValueError("Pairing reply too large")
    data = json.loads(raw)
    if data.get("v") != 1:
        raise ValueError("Unknown enrollment response")
    validate_identity(data["principal"], data["child"], data["device"])
    if (not isinstance(data["host"], str) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", data["host"])
            or type(data["port"]) is not int or not 1 <= data["port"] <= 65535):
        raise ValueError("Invalid broker address")
    return data


def check_legacy():
    if (ROOT / "client.toml").exists():
        raise ValueError("Existing legacy client.toml; stop and migrate that client explicitly first")


def check_login(pairs, user):
    for cfg in pairs.glob("zf-pair-*/client.toml"):
        with cfg.open("rb") as stream:
            current = tomllib.load(stream)
        if current["client"]["user"] == user:
            raise ValueError("This Linux login is already configured; do not run two clients for it")


def pair(args, *, read_code=None, progress=None, quiet=False, redeemer=None):
    enforce = getattr(args, "enforce", False)
    if type(enforce) is not bool:
        raise ValueError("Invalid enforcement option")
    device_flow = redeemer is not None
    redeemer = redeemer or redeem
    report = progress or (lambda step: None)
    read_code = read_code or (lambda: getpass.getpass("Pairing code: "))
    if os.geteuid() != 0:
        raise ValueError("Run screentime-pair as root")
    os.umask(0o077)
    check_legacy()  # before asking even for the login
    user = args.user or input("Local Linux login of the child: ").strip()
    if not user or pwd.getpwnam(user).pw_uid < 1000:
        raise ValueError("Select an existing, non-system Linux account")
    ROOT.mkdir(mode=0o755, exist_ok=True)
    pairs = ROOT / "pairs"
    pairs.mkdir(mode=0o700, exist_ok=True)
    with (pairs / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if device_flow else 0))
        except BlockingIOError:
            raise RuntimeError("Another enrollment is in progress") from None
        # Repeat under the lock, so concurrent pairing cannot create two
        # clients for the same login. Only ask for a code after preflight.
        check_legacy()
        check_login(pairs, user)
        code = read_code().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}" if device_flow else r"[A-Za-z0-9_-]{32}", code):
            raise ValueError("Invalid pairing code")
        pending = pairs / (".pending-" + hashlib.sha256(code.encode()).hexdigest())
        pending.mkdir(mode=0o700, exist_ok=True)
        meta = pending / "request.json"
        identity = {"user": user, "url": args.url.rstrip("/")}
        if meta.exists() and json.loads(meta.read_text()) != identity:
            raise ValueError("Retry with the same portal and local Linux login")
        atomic_write(meta, json.dumps(identity).encode())
        key, csr = pending / "client.key", pending / "client.csr"
        if not key.exists():
            if csr.exists():
                raise ValueError("Incomplete saved enrollment")
            run(["/usr/bin/openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                 "rsa_keygen_bits:3072", "-out", str(key)])
        if not csr.exists():
            run(["/usr/bin/openssl", "req", "-new", "-key", str(key), "-out", str(csr),
                 "-subj", "/CN=Zeitfarm enrollment"])
        report("key")
        data = redeemer(args.url, code, csr.read_text())
        atomic_write(pending / "client.crt", data["certificate"].encode("ascii"))
        atomic_write(pending / "ca.crt", data["ca"].encode("ascii"))
        run(["/usr/bin/openssl", "verify", "-purpose", "sslclient", "-CAfile",
             str(pending / "ca.crt"), str(pending / "client.crt")])
        pub = run(["/usr/bin/openssl", "pkey", "-in", str(key), "-pubout"])
        certpub = run(["/usr/bin/openssl", "x509", "-in", str(pending / "client.crt"), "-pubkey", "-noout"])
        if pub != certpub:
            raise ValueError("Returned certificate does not match local key")
        report("paired")
        principal = data["principal"]
        final = pairs / principal
        if final.exists():
            raise ValueError("Credential already installed")
        q = lambda value: json.dumps(str(value), ensure_ascii=False)
        config = ("[client]\n"
                  f"child = {q(data['child'])}\ndevice = {q(data['device'])}\n"
                  f"user = {q(user)}\nenforce = {str(enforce).lower()}\n\n"
                  "[broker]\n"
                  f"host = {q(data['host'])}\nport = {data['port']}\n"
                  f"ca_file = {q(final / 'ca.crt')}\n"
                  f"cert_file = {q(final / 'client.crt')}\n"
                  f"key_file = {q(final / 'client.key')}\n")
        atomic_write(pending / "client.toml", config.encode())
        os.rename(pending, final)
        unit = f"screentime-client@{principal}.service"
        report("saved")
        if not quiet:
            print(f"Paired {user}. Configuration: {final / 'client.toml'}")
            if enforce:
                print("Screen locking enabled in the configuration; applies when the service runs.")
            else:
                print("Dry run: time IS charged, but screen locking is disabled.")
            print(f"To start: systemctl enable --now {unit}")
        if args.start:
            subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, timeout=30, **({"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if quiet else {}))
            subprocess.run(["/usr/bin/systemctl", "enable", "--now", unit], check=True, timeout=60, **({"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if quiet else {}))
            report("service")
        return final


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--user", help="Existing local Linux username")
    parser.add_argument("--start", action="store_true", help="Start the client immediately")
    parser.add_argument("--enforce", action="store_true", help="Enable actual screen locking (otherwise test mode)")
    parser.add_argument("--qr", action="store_true", help="Request approval on the parent smartphone")
    parser.add_argument("--no-gnome", action="store_true", help="Do not configure the GNOME lock screen display")
    args = parser.parse_args(argv)
    try:
        if args.qr:
            from .device_pair import pair_qr
            final = pair_qr(args, lambda url, code: print(f"Open {url} on your phone. Check code: {code}", flush=True))
        else:
            final = pair(args)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"screentime-pair: {exc}", file=sys.stderr)
        return 1
    if not args.no_gnome:
        # Use the installed config, including when the login was entered
        # interactively. This is a visual preference, not part of enrollment.
        from . import setup_gnome
        try:
            from .config import load_client
            state = setup_gnome.configure(load_client(final / "client.toml").user, "enable")
            if state == "enabled":
                print("GNOME lock screen display enabled for the paired account.")
            elif state != "missing":
                print("GNOME lock screen display not confirmed; check Zeitfarm Setup.", file=sys.stderr)
        except Exception:
            print("GNOME lock screen display not confirmed; check Zeitfarm Setup.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
