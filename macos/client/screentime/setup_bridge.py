# SPDX-License-Identifier: GPL-3.0-or-later
"""One admin operation per invocation. No password handling or persistent listener."""
import contextlib
import ctypes
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import subprocess
import time

VERSION = "0.1.12"
ACTIONS = ("list", "pair", "enforce", "dry-run", "stop")
CHANGES = ("enforce", "dry-run", "stop")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
PAIR_URL = re.compile(r"https://zeitfarm\.de/app/pair/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/")
SCRIPT = '''on run argv
    set cmd to "/Library/Zeitfarm/python/bin/python3.13 -ISB /Library/Zeitfarm/screentime/setup_helper.py"
    repeat with v in argv
        set cmd to cmd & " " & quoted form of (v as text)
    end repeat
    return do shell script cmd with administrator privileges
end run'''


class SetupError(Exception):
    pass


def validate(action, owner, user, uid, tag):
    if action not in ACTIONS or not 501 <= owner < 2**31:
        raise SetupError("invalid")
    if action == "list":
        if user != "none" or uid != 0:
            raise SetupError("invalid")
    elif not LOGIN.fullmatch(user) or not 501 <= uid < 2**31 or uid == owner:
        raise SetupError("invalid")
    if action == "pair":
        if not re.fullmatch("[a-f0-9]{32}", tag):
            raise SetupError("invalid")
    elif tag != "none":
        raise SetupError("invalid")


def validate_qr(url, code):
    if not PAIR_URL.fullmatch(url) or not re.fullmatch("[0-9]{6}", code):
        raise SetupError("bad_response")


def peer_uid(conn):
    # Both ends verify the kernel's peer credentials. The caller never
    # supplies a path or a command to the elevated helper.
    u, g = ctypes.c_uint(), ctypes.c_uint()
    if ctypes.CDLL(None).getpeereid(conn.fileno(), ctypes.byref(u), ctypes.byref(g)) != 0:
        raise SetupError("channel")
    return u.value


def channel_dir(tag):
    if not re.fullmatch("[a-f0-9]{32}", tag):
        raise SetupError("channel")
    return Path("/private/tmp") / ("zeitfarm-setup-" + tag)


@contextlib.contextmanager
def listener(tag):
    if tag == "none":
        yield None
        return
    folder = channel_dir(tag)
    folder.mkdir(mode=0o700)
    path = folder / "qr"
    try:
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            server.listen(1)
            server.setblocking(False)
            yield server
    finally:
        path.unlink(missing_ok=True)
        folder.rmdir()


class PairChannel:
    """Only sends the approval URL and comparison number. EOF means cancel."""
    def __init__(self, conn):
        self.conn = conn

    def wait(self, seconds):
        return bool(select.select([self.conn], [], [], seconds)[0])

    def is_set(self):
        return self.wait(0)

    def show(self, url, code):
        validate_qr(url, code)
        if self.is_set():
            raise SetupError("cancelled")
        self.conn.sendall(json.dumps([url, code]).encode("ascii") + b"\n")


@contextlib.contextmanager
def connect_parent(tag, owner):
    folder = channel_dir(tag)
    st = folder.lstat()
    if st.st_uid != owner or st.st_mode & 0o077 or folder.is_symlink() or not folder.is_dir():
        raise SetupError("channel")
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(4)
        conn.connect(str(folder / "qr"))
        if peer_uid(conn) != owner:
            raise SetupError("channel")
        yield PairChannel(conn)


def receive_approval(server, proc, report, cancel, deadline):
    conn = None
    data = b""
    shown = False
    try:
        while not cancel.is_set() and proc.poll() is None and time.monotonic() < deadline:
            if shown:
                cancel.wait(.15)
                continue
            if not select.select([conn or server], [], [], .15)[0]:
                continue
            if conn is None:
                conn, _ = server.accept()
                if peer_uid(conn) != 0:
                    raise SetupError("channel")
                continue
            raw = conn.recv(512)
            if not raw:
                return
            data += raw
            if len(data) > 512:
                raise SetupError("channel")
            if b"\n" in data:
                url, code = json.loads(data)
                validate_qr(url, code)
                report(url, code)
                shown = True
    finally:
        if conn:
            conn.close()


def request(action, account, report, cancel):
    owner = os.getuid()
    user, uid = (account["user"], account["uid"]) if account else ("none", 0)
    tag = secrets.token_hex(16) if action == "pair" else "none"
    validate(action, owner, user, uid, tag)
    args = ["/usr/bin/osascript", "-e", SCRIPT, action, str(owner), user, str(uid), tag]
    with listener(tag) as server:
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd="/", close_fds=True) as proc:
            try:
                if server is not None:
                    # Pairing returns one small result, never a streamed log.
                    receive_approval(server, proc, report, cancel, time.monotonic() + 780)
                out, err = proc.communicate(timeout=120 if server else 240)
            except BaseException:
                proc.kill()
                proc.communicate()
                raise
    if proc.returncode:
        raise SetupError("cancelled" if b"-128" in err else "authorization")
    response = json.loads(out)
    if response.get("error"):
        raise SetupError(response["error"])
    return response["accounts"]
