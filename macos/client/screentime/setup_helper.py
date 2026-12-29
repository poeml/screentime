# SPDX-License-Identifier: GPL-3.0-or-later
"""One-shot setup helper. Invoked only by an authenticated system operation."""
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import plistlib
import pwd
import subprocess
import sys
from types import SimpleNamespace

BASE = Path("/Library/Zeitfarm")
if __name__ == "__main__":
    if (sys.platform != "darwin" or os.geteuid() != 0 or
            Path(__file__).resolve() != BASE / "screentime/setup_helper.py"):
        raise SystemExit("Open Zeitfarm.app from the installed copy.")
    os.umask(0o077)
    os.chdir("/")
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", HOME="/var/root", LANG="en_US.UTF-8")
    sys.path[:0] = [str(BASE), str(BASE / "vendor")]

import zf
from screentime import device_pair, mac, pair_client, setup_status
from screentime.setup_bridge import LOGIN, SetupError, connect_parent, validate

DAEMONS = Path("/Library/LaunchDaemons")


def admin(user):
    groups = subprocess.check_output(["/usr/bin/id", "-G", user], timeout=6, text=True)
    if not groups.split() or not all(g.isdecimal() for g in groups.split()):
        raise SetupError("accounts")
    return "80" in groups.split()


def local_accounts():
    listing = subprocess.check_output(["/usr/bin/dscl", ".", "-list", "/Users", "UniqueID"],
                                      text=True, timeout=12)
    result = {}
    seen = set()
    for line in listing.splitlines():
        items = line.split()
        if len(items) != 2 or not items[1].isdecimal():
            continue
        name, uid = items[0], int(items[1])
        if not 501 <= uid < 2**31:
            continue
        if uid in seen:
            raise SetupError("accounts")
        seen.add(uid)
        if not LOGIN.fullmatch(name) or name.lower() in ("guest", "nobody", "root"):
            continue
        account = pwd.getpwnam(name)
        if account.pw_name != name or account.pw_uid != uid or pwd.getpwuid(uid).pw_name != name:
            raise SetupError("accounts")
        if not admin(name):
            result[name] = uid
    return dict(sorted(result.items(), key=lambda item: item[0].lower()))


def read_configurations():
    configs = {}
    for path in zf.PAIRS.glob("zf-pair-*/client.toml"):
        cfg = mac.load_client(path)
        if cfg.user in configs:
            raise SetupError("duplicate")
        configs[cfg.user] = (path, cfg)
    return configs


def describe(user, uid, configs, boot):
    plist = DAEMONS / (zf.label(uid) + ".plist")
    registered = zf.inspect_service("system/" + zf.label(uid))
    loaded = registered is not None
    startup = plist.exists()
    configured = actual = None
    item = {}
    if configs is None:
        item = setup_status.read(user, uid)
        paired = item is not None
        if paired:
            configured = item["configured"]
            actual = setup_status.confirmed(item, boot, zf.process_id(registered), mac.VERSION)
    elif user in configs:
        paired = True
        path, cfg = configs[user]
        configured = cfg.enforce
        actual = zf.confirmed_mode(path, registered, boot)
        try:
            item = json.loads(path.with_name("running.json").read_bytes())
        except (OSError, ValueError):
            item = {}
    else:
        paired = False
    if (plist.is_symlink() or
            (startup and plistlib.loads(plist.read_bytes()) != zf.job(uid, user)) or
            (loaded and not startup) or (not paired and (loaded or startup))):
        state = "conflict"
    elif not paired:
        state = "new"
    elif not loaded and not startup:
        state = "off"
    elif not loaded or actual is None or actual is not configured:
        state = "unknown"
    else:
        state = "on" if actual else "test"
    pid = zf.process_id(registered)
    running = (item.get("version") if isinstance(item, dict) and pid and
               item.get("pid") == pid and item.get("boot") == boot else None)
    if not isinstance(running, str) or not zf.re.fullmatch(r"[0-9]{1,5}(?:[.][0-9]{1,5}){2}", running):
        running = None
    return dict(user=user, uid=uid, running_version=running, state=state, loaded=loaded, startup=startup,
                configured=configured, active=actual, pid=zf.process_id(registered),
                service_version=mac.VERSION)


def local_snapshot():
    """Unprivileged read, checked against the live launchd job and boot."""
    if os.stat("/dev/console").st_uid != os.getuid() or not admin(pwd.getpwuid(os.getuid()).pw_name):
        raise SetupError("parent")
    setup_status.check_directory()
    boot = mac.read_boot_id()
    return [describe(name, uid, None, boot) for name, uid in local_accounts().items()]


def snapshot():
    configs = read_configurations()
    boot = mac.read_boot_id()
    accounts = local_accounts()
    rows = [describe(name, uid, configs, boot) for name, uid in accounts.items()]
    for name, uid in accounts.items():
        if name in configs:
            setup_status.publish_config(*configs[name], uid)
    return rows


def execute(action, owner, user, uid, tag):
    validate(action, owner, user, uid, tag)
    if os.stat("/dev/console").st_uid != owner or not admin(pwd.getpwuid(owner).pw_name):
        raise SetupError("parent")
    if action == "list":
        return snapshot()
    if local_accounts().get(user) != uid:
        raise SetupError("accounts")
    zf.PAIRS.mkdir(mode=0o700, exist_ok=True)
    with (zf.PAIRS / f".control-{uid}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = describe(user, uid, read_configurations(), mac.read_boot_id())
        state = current["state"]
        if state == "conflict" or (state == "new") != (action == "pair"):
            raise SetupError("changed")
        if action == "pair":
            args = SimpleNamespace(user=user, url=pair_client.DEFAULT_URL, enforce=False)
            with connect_parent(tag, owner) as channel:
                device_pair.pair_qr(args, channel.show, quiet=True, cancel=channel)
        else:
            # Use precisely the same lock, mode switching, stop and confirmation
            # as zf.py. Never transmit command output, paths or private keys.
            with contextlib.redirect_stdout(io.StringIO()):
                zf.control(action, user, uid)
    accounts = snapshot()
    wanted = {"pair": "off", "stop": "off", "enforce": "on", "dry-run": "test"}[action]
    if not any(row["uid"] == uid and row["user"] == user and row["state"] == wanted
               for row in accounts):
        raise SetupError("unconfirmed")
    return accounts


def main(args):
    try:
        action, owner, user, uid, tag = args
        return dict(accounts=execute(action, int(owner), user, int(uid), tag))
    except device_pair.PairFlowError as exc:
        return dict(error=exc.status)
    except SetupError as exc:
        return dict(error=str(exc))
    except BlockingIOError:
        return dict(error="busy")
    except Exception as exc:
        # Keep detailed contents out of the parent session, including failures.
        return dict(error="operation", kind=type(exc).__name__)


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:]), separators=(",", ":")))
