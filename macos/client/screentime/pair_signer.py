# SPDX-License-Identifier: GPL-3.0-or-later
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


