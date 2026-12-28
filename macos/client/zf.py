#!/Library/Zeitfarm/python/bin/python3.13 -I
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import asyncio
import fcntl
import json
import logging
import os
from pathlib import Path
import plistlib
import pwd
import re
import subprocess
import sys
import time

BASE = Path("/Library/Zeitfarm")
if Path("/etc/ssl/cert.pem").is_file():
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
if Path(__file__).resolve().parent == BASE:
    sys.path[:0] = [str(BASE), str(BASE / "vendor")]
from screentime import mac, pair_client, setup_status
from screentime.pair_signer import atomic_write

PAIRS = pair_client.ROOT / "pairs"


def label(uid):
    return "de.zeitfarm.client." + str(uid)


def job(uid, user):
    return dict(Label=label(uid), RunAtLoad=True, KeepAlive=True,
                ThrottleInterval=5, Umask=0o077,
                ProgramArguments=[str(BASE / "python/bin/python3.13"), "-I",
                                  str(BASE / "zf.py"), "run", user],
                StandardErrorPath=f"/var/db/zeitfarm/{uid}.log")


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True,
                          text=True, errors="replace", timeout=10)


def fail_ctl(action, result):
    message = result.stderr.strip() or result.stdout.strip()
    raise RuntimeError(f"launchctl {action} (Exit {result.returncode}): {message}")


def inspect_service(service):
    info = launchctl("print", service)
    if not info.returncode:
        return info.stdout
    if info.returncode == 113 or "Could not find service" in info.stderr:
        return None
    fail_ctl("print", info)


def process_id(info):
    match = re.search(r"^\s*pid\s*=\s*(\d+)\s*$", info or "", re.MULTILINE)
    return int(match.group(1)) if match else None


def confirmed_mode(path, info, boot):
    """Only trust a receipt from the process currently managed by launchd."""
    pid = process_id(info)
    if not pid:
        return None
    try:
        record = json.loads(path.with_name("running.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return None
    if (isinstance(record, dict) and record.get("boot") == boot
            and record.get("version") == mac.VERSION
            and record.get("pid") == pid and type(record.get("enforce")) is bool):
        return record["enforce"]
    return None


def bootstrap(service, plist):
    # Even after 'print' stops finding the job, launchd can still be releasing
    # its label. Retry EIO only, with a bound and a fresh registration check.
    for delay in (0, .3, .7, 1, 2, 3):
        if delay:
            time.sleep(delay)
            if inspect_service(service) is not None:
                return
        result = launchctl("bootstrap", "system", str(plist))
        if not result.returncode:
            return
        if result.returncode != 5:
            break
    if inspect_service(service) is None:
        fail_ctl("bootstrap", result)


def stop(service, plist):
    if inspect_service(service) is not None:
        result = launchctl("bootout", service)
        if result.returncode and inspect_service(service) is not None:
            fail_ctl("bootout", result)
        for _ in range(60):
            if inspect_service(service) is None:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("Entladen nicht bestätigt. Startdatei bleibt erhalten.")
    plist.unlink(missing_ok=True)
    print(f"{service} ist abgemeldet.")


def activate(service, plist, spec, path, mode, boot):
    info = inspect_service(service)
    if plist.is_symlink():
        raise RuntimeError(f"Unerwarteter Link: {plist}")
    if plist.exists():
        if plistlib.loads(plist.read_bytes()) != spec:
            raise RuntimeError(f"Abweichende Startdatei. Bitte prüfen: {plist}")
    else:
        if info is not None:
            raise RuntimeError(f"{service} ist ohne die erwartete Startdatei geladen.")
        atomic_write(plist, plistlib.dumps(spec), mode=0o644)

    previous_pid = process_id(info)
    if confirmed_mode(path, info, boot) is mode:
        return previous_pid
    if info is None:
        bootstrap(service, plist)
    else:
        # Keep the registration. Our asyncio SIGTERM handler persists the final
        # report and closes the journal. KeepAlive then starts a fresh instance.
        args = ("kill", "SIGTERM", service) if previous_pid else ("kickstart", service)
        result = launchctl(*args)
        if result.returncode:
            current = inspect_service(service)
            if current is None:
                bootstrap(service, plist)
            elif process_id(current) == previous_pid:
                fail_ctl(args[0], result)

    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        info = inspect_service(service)
        pid = process_id(info)
        if pid and pid != previous_pid and confirmed_mode(path, info, boot) is mode:
            return pid
        time.sleep(.3)
    raise RuntimeError(f"Start mit enforce={mode} nicht bestätigt. "
                       f"Log prüfen: {spec['StandardErrorPath']}")


def save_mode(path, old, mode):
    if old is mode:
        return
    lines = path.read_text().splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.rstrip("\n") == f"enforce = {str(old).lower()}"]
    if len(matches) != 1:
        raise ValueError("Unerwartetes Konfigurationsformat.")
    lines[matches[0]] = f"enforce = {str(mode).lower()}\n"
    atomic_write(path, "".join(lines).encode())
    if mac.load_client(path).enforce is not mode:
        raise RuntimeError("Konfigurationsänderung konnte nicht bestätigt werden.")


def control(action, user, uid):
    service = "system/" + label(uid)
    plist = Path("/Library/LaunchDaemons") / (label(uid) + ".plist")
    if action == "stop":
        stop(service, plist)
        return
    paths = [p for p in PAIRS.glob("zf-pair-*/client.toml")
             if mac.load_client(p).user == user]
    if len(paths) != 1:
        raise ValueError("Genau eine Kopplung für dieses Konto erwartet.")
    path = paths[0]
    cfg = mac.load_client(path)
    if action == "run":
        asyncio.run(mac.serve(path))
        return
    boot = mac.read_boot_id()
    if action == "status":
        info = inspect_service(service)
        print(f"Konfiguriert: enforce={cfg.enforce}")
        if info is None:
            print(f"{service} ist nicht geladen.")
            raise SystemExit(113)
        actual = confirmed_mode(path, info, boot)
        if actual is None:
            print("Laufender Modus nicht bestätigt. Nach dem Update einmal 'start' aufrufen.")
        else:
            print(f"Aktiv: enforce={actual} (PID {process_id(info)}, Version {mac.VERSION})")
        print(info, end="")
        raise SystemExit(0 if actual is not None and actual is cfg.enforce else 1)
    mac.BrokerSettings(**cfg.broker).tls()
    mac.Clock()
    mode = {"dry-run": False, "enforce": True}.get(action, cfg.enforce)
    save_mode(path, cfg.enforce, mode)
    if cfg.enforce is not mode:
        setup_status.publish_config(path, mac.load_client(path), uid)
    try:
        pid = activate(service, plist, job(uid, user), path, mode, boot)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Konfiguriert: enforce={mode}. Laufender Modus nicht bestätigt. {error}") from error
    print(f"Aktiv: {user}, enforce={mode} (PID {pid}, Version {mac.VERSION})")


def refresh_loaded(daemons):
    """Update only registered Zeitfarm jobs under the normal per-user lock."""
    errors = []
    for plist in sorted(daemons.glob("de.zeitfarm.client.*.plist")):
        try:
            if plist.is_symlink() or not plist.stem.split(".")[-1].isdigit():
                raise ValueError("Unexpected launch daemon")
            uid = int(plist.stem.split(".")[-1])
            if uid < 501 or plist.stem != label(uid):
                raise ValueError("Unexpected account")
            service = "system/" + label(uid)
            if inspect_service(service) is None:
                continue
            user = pwd.getpwuid(uid).pw_name
            with (PAIRS / f".control-{uid}.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if inspect_service(service) is None:
                    continue
                if plistlib.loads(plist.read_bytes()) != job(uid, user):
                    raise ValueError("Unexpected job definition")
                control("start", user, uid)
        except Exception as exc:
            errors.append(f"{plist.name}: {exc}")
    if errors:
        raise RuntimeError("Update installiert, Dienststatus prüfen: " + " / ".join(errors))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["pair", "probe", "test-lock", "run",
                                          "start", "stop", "enforce", "dry-run", "status"])
    parser.add_argument("user")
    parser.add_argument("--url", default=pair_client.DEFAULT_URL)
    parser.add_argument("--classic", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid():
        parser.error("Use sudo on macOS")
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    user, action = args.user, args.action
    account = pwd.getpwnam(user)
    uid = account.pw_uid
    if uid < 501 or account.pw_name != user or user.startswith("-"):
        parser.error("Use a standard account's short name")
    if action == "probe":
        print("boot", mac.read_boot_id(), "continuous", mac.Clock().boottime(),
              "session", mac.console(uid, strict=True))
        return
    if action == "test-lock":
        sid = mac.console(uid, strict=True)
        if not sid:
            parser.error("Log into the unlocked target desktop first")
        mac.lock_screen(uid, sid, strict=True)
        return
    if action == "pair":
        if "80" in subprocess.check_output(["/usr/bin/id", "-G", user], text=True).split():
            parser.error("Refusing to pair an administrator")
        argv = ["--user", user, "--url", args.url]
        raise SystemExit(pair_client.main(argv if args.classic else argv + ["--qr"]))
    if not PAIRS.is_dir():
        parser.error("Keine Kopplungen vorhanden.")
    if action in ("run", "status"):
        control(action, user, uid)
    else:
        # Serialise administrator requests. The daemon must never wait for this lock.
        with (PAIRS / f".control-{uid}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            control(action, user, uid)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Zeitfarm: {exc}\nBetriebszustand mit 'status' prüfen.") from None
