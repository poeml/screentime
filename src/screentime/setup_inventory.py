# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only, allowlisted local inventory for the privileged setup helper."""
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import pair_client, setup_gnome
from .config import load_client

PRINCIPAL = re.compile(r"zf-pair-[0-9a-f]{32}")
PROBLEMS = {"", "legacy", "legacy_missing_tls", "missing_tls", "invalid"}
STATES = {"active", "inactive", "failed", "activating", "deactivating", "reloading", "unknown"}

def service_state(unit):
    try:
        result = subprocess.run(["/usr/bin/systemctl", "show", "--property=ActiveState",
                                 "--value", unit], capture_output=True, text=True, timeout=5)
        value = result.stdout.strip()
        return value if result.returncode == 0 and value in STATES else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"

def portal_host(directory):
    try:
        data = json.loads((directory / "request.json").read_text())
        url = urlsplit(data["url"])
        if url.scheme == "https" and url.hostname and not url.username and not url.password:
            host = url.hostname
            if re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", host):
                return host
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return ""

def inventory(root=None):
    root = pair_client.ROOT if root is None else root
    rows = []
    candidates = []
    if (root / "client.toml").exists():
        candidates.append(("legacy", root, "screentime-client.service"))
    for directory in sorted((root / "pairs").glob("zf-pair-*")):
        if PRINCIPAL.fullmatch(directory.name) and directory.is_dir() and not directory.is_symlink():
            candidates.append((directory.name, directory, "screentime-client@" + directory.name + ".service"))
    for identity, directory, unit in candidates:
        row = {"id": identity, "user": "", "host": "", "configured": False,
               "enforce": False, "service": service_state(unit), "gnome": "unavailable",
               "problem": "legacy" if identity == "legacy" else "invalid"}
        try:
            config = load_client(directory / "client.toml")
            if not isinstance(config.user, str) or type(config.enforce) is not bool:
                raise ValueError("Invalid local configuration")
            row["user"] = config.user[:128]
            row["host"] = portal_host(directory)
            row["enforce"] = config.enforce
            tls = all(isinstance(config.broker.get(key), str) and config.broker[key]
                      and Path(config.broker[key]).is_file()
                      for key in ("ca_file", "cert_file", "key_file"))
            row["configured"] = identity != "legacy" and tls
            row["problem"] = ("legacy" if tls else "legacy_missing_tls") if identity == "legacy" else ("" if tls else "missing_tls")
            row["gnome"] = setup_gnome.configure(config.user)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        rows.append(row)
    return rows

def parse_inventory(line):
    """Validate helper output before rendering; no arbitrary configuration data."""
    try:
        obj = json.loads(line)
        if not isinstance(obj, dict) or set(obj) != {"inventory"} or not isinstance(obj["inventory"], list):
            return None
        rows = obj["inventory"]
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"id", "user", "host", "configured", "enforce", "service", "gnome", "problem"}:
                return None
            if not all(isinstance(row[k], str) for k in ("id", "user", "host", "service", "gnome", "problem")):
                return None
            if row["id"] != "legacy" and not PRINCIPAL.fullmatch(row["id"]):
                return None
            if len(row["user"]) > 128 or len(row["host"]) > 253 or row["service"] not in STATES:
                return None
            if row["gnome"] not in setup_gnome.STATES or row["problem"] not in PROBLEMS:
                return None
            if type(row["configured"]) is not bool or type(row["enforce"]) is not bool:
                return None
        return rows
    except (ValueError, TypeError, KeyError):
        return None
