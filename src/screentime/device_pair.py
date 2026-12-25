# SPDX-License-Identifier: GPL-3.0-or-later
"""Device-initiated enrollment using the same local key/config writer."""
import hashlib
import json
import re
import secrets
import socket
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import pair_client
from .pair_signer import validate_identity, atomic_write

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def post(base, action, payload):
    parsed = urllib.parse.urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", parsed.path)):
        raise ValueError("Invalid portal URL")
    request = urllib.request.Request(base.rstrip("/") + "/api/v1/device-pair/" + action + "/",
        data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        response = urllib.request.build_opener(pair_client.NoRedirect()).open(request, timeout=40)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, {}
    with response:
        raw = response.read(pair_client.MAX_REPLY + 1)
        if len(raw) > pair_client.MAX_REPLY:
            raise ValueError("Pairing response too large")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Invalid pairing response")
        return response.status, result

class PairFlowError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__("Device pairing " + status)


def pending_token(path):
    now = time.time()
    try:
        saved = json.loads(path.read_text())
        token = saved["token"]
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid saved device token")
        if 0 <= now - float(saved["created"]) < 600:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    atomic_write(path, json.dumps({"token": token, "created": now}).encode())
    return token


def pair_qr(args, show_pair, *, progress=None, quiet=False, cancel=None):
    if not args.user:
        pair_client.check_legacy()
        args.user = input("Local Linux login of the child: ").strip()
    cancel = cancel if cancel is not None else threading.Event()
    state = pair_client.ROOT / "pairs" / (".qr-" + digest(args.user + "\0" + args.url.rstrip("/")) + ".json")
    def read_code():
        if cancel.is_set():
            raise PairFlowError("cancelled")
        return pending_token(state)
    def report(step):
        if step == "saved":
            try:
                state.unlink(missing_ok=True)
            except OSError:
                pass
        if progress:
            progress(step)
    def redeem(base, code, csr):
        if cancel.is_set():
            raise PairFlowError("cancelled")
        status, reply = post(base, "start", {"token_hash": digest(code), "csr_hash": digest(csr),
             "platform": {"darwin": "macos", "win32": "windows", "linux": "linux"}.get(sys.platform, ""),
             "hostname": socket.gethostname()[:100], "login": args.user})
        if status == 410:
            raise PairFlowError("expired")
        if status != 200:
            raise PairFlowError("unavailable")
        handle = str(uuid.UUID(reply["id"]))
        control = reply["code"]
        if not isinstance(control, str) or not re.fullmatch(r"[0-9]{6}", control):
            raise ValueError("Invalid control code")
        deadline = time.monotonic() + min(600, max(0, int(reply["expires_in"])))
        show_pair(base.rstrip("/") + "/pair/" + handle + "/", control)
        interval = max(5, min(30, int(reply["interval"])))
        while time.monotonic() < deadline:
            if cancel.wait(min(interval, max(0, deadline - time.monotonic()))):
                raise PairFlowError("cancelled")
            if time.monotonic() >= deadline:
                break
            try:
                status, result = post(base, "poll", {"code": code, "csr": csr})
            except OSError:
                continue
            if status in (202, 429, 503):
                if status == 429:
                    interval = min(30, interval + 5)
                continue
            if status == 403:
                raise PairFlowError("declined")
            if status in (404, 410):
                raise PairFlowError("expired")
            if status != 200 or result.get("v") != 1:
                raise ValueError("Invalid enrollment response")
            validate_identity(result["principal"], result["child"], result["device"])
            if (not isinstance(result["host"], str) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", result["host"])
                    or type(result["port"]) is not int or not 1 <= result["port"] <= 65535):
                raise ValueError("Invalid broker address")
            return result
        raise PairFlowError("expired")
    try:
        return pair_client.pair(args, read_code=read_code, progress=report, quiet=quiet, redeemer=redeem)
    except PairFlowError as exc:
        if exc.status in ("expired", "declined"):
            try:
                state.unlink(missing_ok=True)
            except OSError:
                pass
        raise
