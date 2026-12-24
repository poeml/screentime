# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal status for local administrators. Never used to grant or deny time."""
import json
import logging
import os
from pathlib import Path
import stat
import sys

from .pair_signer import atomic_write

DIRECTORY = Path("/Library/Zeitfarm/Status")
ADMIN = 80
log = logging.getLogger("zeitfarm.status")


def check_directory():
    st = DIRECTORY.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_gid != ADMIN
            or stat.S_IMODE(st.st_mode) != 0o750):
        raise PermissionError("Unexpected status directory")


def record(user, uid, configured, receipt):
    return dict(user=user, uid=uid, configured=configured,
                pid=receipt.get("pid"), boot=receipt.get("boot"),
                active=receipt.get("enforce"), version=receipt.get("version"))


def publish(user, uid, configured, receipt):
    if sys.platform != "darwin" or os.geteuid() != 0:
        return
    try:
        if Path(__file__).resolve().parents[1] != DIRECTORY.parent:
            return
        check_directory()
        row = record(user, uid, configured, receipt)
        atomic_write(DIRECTORY / f"{uid}.json", json.dumps(row).encode(),
                     mode=0o640, owner=(0, ADMIN))
    except Exception:
        # A display failure must not stop billing, enforcement or settlement.
        log.warning("Could not publish admin status for UID %d", uid, exc_info=True)


def publish_config(path, cfg, uid):
    try:
        data = json.loads(path.with_name("running.json").read_bytes())
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    publish(cfg.user, uid, cfg.enforce, data)


def read(user, uid):
    check_directory()
    path = DIRECTORY / f"{uid}.json"
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_gid != ADMIN
            or stat.S_IMODE(st.st_mode) != 0o640 or st.st_size > 4096):
        raise PermissionError("Unexpected status file")
    item = json.loads(path.read_bytes())
    if (not isinstance(item, dict) or item.get("user") != user or item.get("uid") != uid
            or type(item.get("configured")) is not bool):
        raise ValueError("Unconfirmed account")
    return item


def confirmed(item, boot, pid, version):
    if (pid and item.get("pid") == pid and item.get("boot") == boot
            and item.get("version") == version and type(item.get("active")) is bool):
        return item["active"]
    return None
