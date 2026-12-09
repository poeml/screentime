# SPDX-License-Identifier: GPL-3.0-or-later
"""Constrained local CA helper. The web service never reads the CA key.

One JSON request per systemd-activated Unix socket connection. The socket is
the trust boundary: only the configured web service group may use it.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile

BASE = Path("/etc/mosquitto/screentime")
MAX_REQUEST = 16384
MAX_RESPONSE = 65536
BEGIN = "# BEGIN Zeitfarm managed credentials"
END = "# END Zeitfarm managed credentials"
PRINCIPAL = r"zf-pair-[0-9a-f]{32}"
DEVICE = r"zf-dev-[0-9a-f]{32}"
CHILD = r"[A-Za-z0-9._-]{1,128}"


def validate_identity(principal, child, device):
    for value, pattern in ((principal, PRINCIPAL), (child, CHILD), (device, DEVICE)):
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError("Invalid pairing identity")


def run(argv):
    return subprocess.run(argv, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=12).stdout


def atomic_write(path, data, mode=0o600, owner=None):
    """Replace rather than truncate, with the original ACL's permissions."""
    fd, temp = tempfile.mkstemp(prefix=".new-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), mode)
            if owner is not None:
                os.fchown(out.fileno(), *owner)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        dirfd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def records_dir(base):
    return base / "private" / "web-pairings"


def acl_fragment(base):
    lines = [BEGIN]
    directory = records_dir(base)
    if directory.exists():
        for path in sorted(directory.glob("zf-pair-*.json")):
            record = json.loads(path.read_text())
            principal, child, device = (record[k] for k in ("principal", "child", "device"))
            validate_identity(principal, child, device)
            if path.name != principal + ".json":
                raise ValueError("Mismatching managed credential")
            if not record.get("revoked"):
                lines.extend(["", "user " + principal,
                              f"topic write screentime/v1/{child}/{device}/up",
                              f"topic read screentime/v1/{child}/{device}/down"])
    return "\n".join(lines + [END, ""])


def refresh_acl(base):
    path = base / "acl"
    original = path.read_text()
    if BEGIN in original or END in original:
        if original.count(BEGIN) != 1 or original.count(END) != 1:
            raise ValueError("Malformed managed ACL block")
        before, tail = original.split(BEGIN, 1)
        if END not in tail:
            raise ValueError("Malformed managed ACL block")
        _, after = tail.split(END, 1)
        original = before + after
    info = path.stat()
    data = (original.rstrip() + "\n\n" + acl_fragment(base)).encode()
    atomic_write(path, data, stat.S_IMODE(info.st_mode), (info.st_uid, info.st_gid))
    run(["/usr/bin/systemctl", "reload", "screentime-broker.service"])


def handle(data, base=BASE, reload_acl=refresh_acl):
    if not isinstance(data, dict):
        raise ValueError("Invalid request")
    principal, child, device = (data.get(k) for k in ("principal", "child", "device"))
    validate_identity(principal, child, device)
    action = data.get("action")
    if action not in ("issue", "revoke"):
        raise ValueError("Unknown request")
    csr = data.get("csr", "")
    if action == "issue" and (not isinstance(csr, str) or not csr.isascii()
                              or not 1 <= len(csr) <= 8192):
        raise ValueError("Invalid CSR")
    directory = records_dir(base)
    directory.mkdir(mode=0o700, exist_ok=True)
    # Share the lock with broker-setup so regeneration cannot lose access rules.
    with (base / ".pairing.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / (principal + ".json")
        record = json.loads(path.read_text()) if path.exists() else None
        if record and (record["child"], record["device"]) != (child, device):
            raise ValueError("Credential already belongs to a different pair")
        if action == "revoke":
            # A tombstone also prevents reissuance following a partial failure.
            record = {"principal": principal, "child": child, "device": device, "revoked": True}
            atomic_write(path, json.dumps(record).encode())
            reload_acl(base)
            return {"revoked": True}
        fingerprint = hashlib.sha256(csr.encode("ascii")).hexdigest()
        if record:
            if record.get("revoked") or record.get("csr_hash") != fingerprint:
                raise ValueError("Credential unavailable for this CSR")
        else:
            with tempfile.TemporaryDirectory(prefix="zeitfarm-sign-") as tmp:
                tmp = Path(tmp)
                (tmp / "request.pem").write_text(csr, encoding="ascii")
                (tmp / "ext").write_text(
                    "basicConstraints=critical,CA:FALSE\n"
                    "keyUsage=critical,digitalSignature,keyEncipherment\n"
                    "extendedKeyUsage=clientAuth\n"
                    "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n")
                # Override ALL subject fields, never copy CSR extensions. The
                # supplied CSR cannot request the server or web identity.
                cert = run(["/usr/bin/openssl", "x509", "-req", "-in", str(tmp / "request.pem"),
                            "-CA", str(base / "ca.crt"), "-CAkey", str(base / "private" / "ca.key"),
                            "-set_serial", "0x" + os.urandom(19).hex(),
                            "-subj", "/CN=" + principal + "/O=Zeitfarm",
                            "-copy_extensions", "none", "-extfile", str(tmp / "ext"),
                            "-days", "365", "-sha256"]).decode("ascii")
            record = {"principal": principal, "child": child, "device": device,
                      "csr_hash": fingerprint, "certificate": cert, "revoked": False}
            atomic_write(path, json.dumps(record).encode())
        reload_acl(base)
        return {"certificate": record["certificate"], "ca": (base / "ca.crt").read_text()}


def request(socket_path, data):
    raw = json.dumps(data).encode() + b"\n"
    if len(raw) > MAX_REQUEST:
        raise ValueError("Enrollment request too large")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(25)
        conn.connect(socket_path)
        conn.sendall(raw)
        with conn.makefile("rb") as stream:
            reply = stream.readline(MAX_RESPONSE + 1)
    if len(reply) > MAX_RESPONSE or not reply.endswith(b"\n"):
        raise ValueError("Invalid signer reply")
    body = json.loads(reply)
    if body.get("ok") is not True:
        raise RuntimeError("Certificate service refused request")
    return body["data"]


def request_certificate(socket_path, principal, child, device, csr):
    return request(socket_path, {"action": "issue", "principal": principal,
                                 "child": child, "device": device, "csr": csr})


def revoke_certificate(socket_path, principal, child, device):
    return request(socket_path, {"action": "revoke", "principal": principal,
                                 "child": child, "device": device})


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--acl-fragment":
        # The existing root broker setup tool may regenerate the ACL.
        print(acl_fragment(Path(sys.argv[2])), end="")
        return
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST or not raw.endswith(b"\n"):
            raise ValueError("Invalid request")
        result = {"ok": True, "data": handle(json.loads(raw))}
    except Exception as exc:
        # Never log the supplied CSR, bearer code, or private-key material.
        print("Pair signer: " + type(exc).__name__, file=sys.stderr)
        result = {"ok": False}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
