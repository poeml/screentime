# SPDX-License-Identifier: GPL-3.0-or-later
"""Administrator-only management of individual locally enrolled clients."""
import fcntl
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import tomllib
import uuid

from . import pair_client, setup_inventory, setup_gnome
from .config import load_client
from .pair_signer import atomic_write

def systemctl(*args):
    return subprocess.run(["/usr/bin/systemctl", *args], check=True,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=60)

def validate_account(user):
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", user):
        raise ValueError("invalid account")
    account = pwd.getpwnam(user)
    if not 1000 <= account.pw_uid < 60000 or account.pw_gid == 0 or account.pw_shell in (
            "/usr/sbin/nologin", "/bin/false", "/sbin/nologin"):
        raise ValueError("not a desktop account")

def updated_config(raw, user, enforce):
    """Edit only simple generated [client] keys; refuse ambiguous TOML."""
    before = tomllib.loads(raw)
    if not isinstance(before.get("client"), dict):
        raise ValueError("not a paired client configuration")
    expected = tomllib.loads(raw)
    expected["client"].update(user=user, enforce=enforce)
    lines = raw.splitlines(keepends=True)
    in_client = False
    seen = set()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            in_client = line.strip() == "[client]"
        if in_client:
            match = re.fullmatch(r"([ \t]*)(user|enforce)[ \t]*=[^\r\n]*(\r?\n)?", line)
            if match:
                key = match[2]
                if key in seen:
                    raise ValueError("duplicate key")
                seen.add(key)
                value = json.dumps(user) if key == "user" else ("true" if enforce else "false")
                lines[i] = match[1] + key + " = " + value + (match[3] or "")
    result = "".join(lines)
    if seen != {"user", "enforce"} or tomllib.loads(result) != expected:
        raise ValueError("configuration requires manual editing")
    return result

def archive_legacy(root=None):
    """Stop the legacy unit and preserve its configuration, never delete keys."""
    root = pair_client.ROOT if root is None else root
    pairs = root / "pairs"
    pairs.mkdir(mode=0o700, exist_ok=True)
    if pairs.is_symlink() or not pairs.is_dir():
        raise ValueError("invalid pairs directory")
    with (pairs / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = root / "client.toml"
        if config.is_symlink() or not config.is_file():
            raise ValueError("invalid legacy configuration")
        systemctl("disable", "--now", "screentime-client.service")
        if setup_inventory.service_state("screentime-client.service") not in ("inactive", "failed"):
            raise RuntimeError("legacy service stop not confirmed")
        # Private directory protects even old configs containing passwords.
        backup = root / ("legacy-backup-" + uuid.uuid4().hex)
        backup.mkdir(mode=0o700)
        config.rename(backup / "client.toml")
    return True


def manage(data, root=None):
    if not isinstance(data, dict):
        raise ValueError("invalid request")
    op = data.get("operation")
    keys = {"operation", "id"} if op == "remove" else {"operation", "id", "user", "enforce", "start"}
    identity = data.get("id")
    if (op not in ("edit", "remove") or set(data) != keys or not isinstance(identity, str)
            or not setup_inventory.PRINCIPAL.fullmatch(identity)):
        raise ValueError("invalid pairing")
    if op == "edit":
        if type(data["enforce"]) is not bool or type(data["start"]) is not bool:
            raise ValueError("invalid options")
        validate_account(data["user"])
    root = pair_client.ROOT if root is None else root
    pairs = root / "pairs"
    directory = pairs / identity
    unit = "screentime-client@" + identity + ".service"
    # Same lock as enrollment; never edit a directory being installed.
    with (pairs / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("unknown pairing")
        config = directory / "client.toml"
        if config.is_symlink() or not config.is_file():
            raise ValueError("invalid configuration")
        previous = config.read_text()
        if op == "edit":
            load_client(config)
            if (root / "client.toml").exists():
                raise ValueError("legacy configuration present")
            for other in pairs.glob("zf-pair-*/client.toml"):
                if other != config and load_client(other).user == data["user"]:
                    raise ValueError("account already configured")
            changed = updated_config(previous, data["user"], data["enforce"])
        # Stop first and verify; never remove a live client's credentials.
        systemctl("disable", "--now", unit)
        if setup_inventory.service_state(unit) not in ("inactive", "failed"):
            raise RuntimeError("service stop not confirmed")
        if op == "remove":
            try:
                user = load_client(config).user
            except (OSError, ValueError, TypeError, KeyError):
                user = None
            # Rename atomically out of the active namespace before removing.
            # Do not touch the separate durable usage journal.
            tombstone = pairs / (".removed-" + identity)
            if tombstone.exists() or tombstone.is_symlink():
                raise ValueError("previous removal needs manual review")
            directory.rename(tombstone)
            shutil.rmtree(tombstone)
            # Never change another pairing's GNOME preference. If remaining
            # configuration cannot be read, leave the preference alone.
            if not user:
                return False
            try:
                others = list(pairs.glob('zf-pair-*/client.toml'))
                if (root / 'client.toml').exists():
                    others.append(root / 'client.toml')
                if any(load_client(other).user == user for other in others):
                    return True
                return setup_gnome.configure(user, 'disable') in ('disabled', 'missing')
            except (OSError, ValueError, TypeError, KeyError):
                return False
        atomic_write(config, changed.encode())
        if data["start"]:
            systemctl("enable", "--now", unit)
            if setup_inventory.service_state(unit) != "active":
                raise RuntimeError("service start not confirmed")
        return True
