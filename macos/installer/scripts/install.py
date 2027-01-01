# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate a complete staged client before changing any live program files."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import plistlib
import pwd
import stat
import subprocess
import sys
import tomllib

VERSION = "0.8.2"
APP = "Zeitfarm.app"
NOTICES = "screentime/Zeitfarm Hinweise.app"
LAUNCHER = (b"#!/bin/sh\nexec /Library/Zeitfarm/python/bin/python3.13 -ISB "
            b"/Library/Zeitfarm/screentime/setup_app.py\n")
ICON = "87c90cfb808ea8372086d373b8b6d695530ebbf39bc59991f9927d76cc80abb6"
# Fingerprint of the installed text files, excluding runtime, bundles, private
# data and generated state. 0.1.7 kept the 0.1.6 parent application.
LEGACY = {
    "6e82e1cec476543748b2ed9bdfe9a5db82a721e017f7d6b03192256ae552e413": "0.8.1",
    "f65080c3e70018201cd5bb7b29a39174ffdc3949fd813d692aa9115a545a7f3d": "0.8.0",
    "eb21d2f227c7e28c749b98fd2e9d70d93c3ee5a465a3a92ddb47a08939b9c559": "0.1.12",
    "1a9c3ac520a052b8eda4275cb947fec016f19b3f967c8903648e0ff92a7023c6": "0.1.11",
    "4e2a7f304bfd35967bf9cfd7473f5f9d759beadfa3031e59c364c26f850d3720": "0.1.10",
    "1c9774e72b37f17999679a3e26503ea11e05ce647b9e44f64eff998da946bd6a": "0.1.9",
    "5f92bc67d7e2ba7de57be7c08869c5bb6c49c87635fda71ba983684454dcd1fb": "0.1.4",
    "9a236ea93151a9d4ef65efc71518bd0b17fc42d5652e496621e321a02acbaa62": "0.1.8",
    "2ff6e60f542e04fab8d3559708c76a4ca62c2b1db558155a3e5b0eadc29cd63d": "0.1.5",
    "af095a7f3a0e05c3383293c0cc45e53730febb56ab17cbe7ee99f21c209f6afa": "0.1.6",
    "60f1d386f3a7463e35d7549596792d476fb2cea1b43fccc533b61b93d1e75401": "0.1.7"
}
OWNER = 0
ADMIN = 80


def check(ok, message):
    if not ok:
        raise RuntimeError("Zeitfarm: " + message)


def exists(path):
    return path.is_symlink() or path.exists()


def safe(path, directory=False):
    st = path.lstat()
    right_type = stat.S_ISDIR if directory else stat.S_ISREG
    check(right_type(st.st_mode) and st.st_uid == OWNER and not st.st_mode & 0o022,
          f"Fremder Eintrag oder unsichere Rechte: {path}")
    return st


def program_files(base):
    return ["LICENSE", "README.md", "uninstall.sh", "zf.py",
            *sorted("screentime/" + f.name for f in (base / "screentime").glob("*.py"))]


def fingerprint(base):
    result = hashlib.sha256()
    for name in program_files(base):
        safe(base / name)
        result.update(name.encode() + b"\0" + hashlib.sha256((base / name).read_bytes()).digest())
    return result.hexdigest()


def parent_info(version):
    return dict(CFBundleExecutable="Zeitfarm", CFBundleName="Zeitfarm",
                CFBundleDisplayName="Zeitfarm", CFBundleIdentifier="de.zeitfarm.setup",
                CFBundlePackageType="APPL", CFBundleShortVersionString=version,
                CFBundleVersion={"0.8.0": "800", "0.8.1": "801", VERSION: "802"}.get(version, version.replace(".", "").lstrip("0")),
                CFBundleIconFile="Zeitfarm.icns", NSHighResolutionCapable=True,
                LSMinimumSystemVersion="14.0" if version == "0.1.5" else "12.0")


def make_parent(base, icon):
    files = {"Info.plist": plistlib.dumps(parent_info(VERSION)),
             "MacOS/Zeitfarm": LAUNCHER, "Resources/Zeitfarm.icns": icon}
    for name, payload in files.items():
        dest = base / APP / "Contents" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        dest.chmod(0o755 if name.startswith("MacOS") else 0o644)
    for name in ("", "Contents", "Contents/MacOS", "Contents/Resources"):
        (base / APP / name).chmod(0o755)


def bundle(base, relative, version):
    app = base / relative
    safe(app, True)
    notices = relative == NOTICES
    binary = "Hinweise" if notices else "Zeitfarm"
    dirs = {"Contents", "Contents/MacOS", "Contents/Resources"}
    files = {"Contents/Info.plist", "Contents/Resources/Zeitfarm.icns", "Contents/MacOS/" + binary}
    if notices:
        dirs.add("Contents/_CodeSignature")
        files.add("Contents/_CodeSignature/CodeResources")
    for folder in ["", *sorted(dirs)]:
        path = app / folder
        safe(path, True)
        for child in path.iterdir():
            check(str(child.relative_to(app)) in dirs | files, f"Fremde Datei in {app}: {child.name}")
    for name in files:
        safe(app / name)
    contents = app / "Contents"
    executable = contents / "MacOS" / binary
    check(os.access(executable, os.X_OK), f"Starter fehlt: {executable}")
    check(hashlib.sha256((contents / "Resources/Zeitfarm.icns").read_bytes()).hexdigest() == ICON,
          "Programmsymbol verändert.")
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    if notices:
        check(info.get("CFBundleIdentifier") == "de.zeitfarm.hinweise" and
              info.get("CFBundleShortVersionString") == version and
              info.get("CFBundleExecutable") == binary, "Andere Version der Hinweis-App.")
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--all-architectures",
                        str(app)], check=True, timeout=30)
    else:
        check(info == parent_info("0.1.6" if version == "0.1.7" else version) and
              executable.read_bytes() == LAUNCHER, "Abweichende Zeitfarm.app.")


def identify(base, current):
    safe(base, True)
    safe(base / "screentime", True)
    stamp = fingerprint(base)
    version = VERSION if stamp == current else LEGACY.get(stamp)
    check(version, "Unbekannte, geänderte oder unvollständige Installation. Kein Austausch.")
    if version == "0.1.4":
        check(not exists(base / APP), "Fremde Zeitfarm.app.")
    else:
        bundle(base, APP, version)
    if version in ("0.1.7", "0.1.8", "0.1.9", "0.1.10", "0.1.11", "0.1.12", "0.8.0", "0.8.1", VERSION):
        bundle(base, NOTICES, version)
    else:
        check(not exists(base / NOTICES), "Fremde Hinweis-App.")
    for name in ("python", "python/bin", "vendor", "screentime/appkit-13.1"):
        safe(base / name, True)
    for name in ("python/bin/python3.13", "vendor/paho/mqtt/client.py",
                 "screentime/appkit-13.1/objc/__init__.py",
                 "screentime/appkit-13.1/AppKit/__init__.py"):
        safe(base / name)
    check(os.access(base / "python/bin/python3.13", os.X_OK), "Python-Laufzeit nicht ausführbar.")
    return version


def make_status(status, data):
    # 0.1.5 didn't have the read-only status area. A stopped account must still
    # appear paired after upgrade. Never copy passwords, tokens or MQTT details.
    status.mkdir(mode=0o700)
    os.chown(status, OWNER, ADMIN)
    status.chmod(0o750)
    pairs = data / "pairs"
    if not exists(pairs):
        return
    safe(pairs, True)
    for folder in pairs.glob("zf-pair-*"):
        safe(folder, True)
        config = folder / "client.toml"
        safe(config)
        row = tomllib.loads(config.read_text())["client"]
        user = row["user"]
        check(type(row["enforce"]) is bool, "Unbekannter Modus.")
        try:
            uid = pwd.getpwnam(user).pw_uid
        except KeyError:
            continue
        dest = status / f"{uid}.json"
        with dest.open("x") as stream:
            json.dump(dict(user=user, uid=uid, configured=row["enforce"], pid=None,
                           active=None, boot=None, version=None), stream)
        os.chown(dest, OWNER, ADMIN)
        dest.chmod(0o640)


def swap(first, second):
    # Both paths are on /Library's volume. Neither file disappears mid-swap.
    func = ctypes.CDLL(None, use_errno=True).renamex_np
    func.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    func.restype = ctypes.c_int
    if func(os.fsencode(first), os.fsencode(second), 0x2):  # RENAME_SWAP
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(second))


def ensure_link(link, target):
    if not exists(link):
        old = os.umask(0o022)
        try:
            link.symlink_to(target)
        finally:
            os.umask(old)
    valid_link(link, target)
    if stat.S_IMODE(link.lstat().st_mode) not in (0o755, 0o777):
        subprocess.run(["/bin/chmod", "-h", "755", str(link)], check=True)
    check(link.is_dir() and link.lstat().st_mode & 0o044 == 0o044, "Verweis nicht lesbar.")


def valid_link(link, target):
    check(link.is_symlink() and link.lstat().st_uid == OWNER and
          os.readlink(link) == str(target), "Fremder Eintrag unter Programme. Kein Austausch.")


def install(stage, base, data, link, daemons):
    stamp = fingerprint(stage)
    check(identify(stage, stamp) == VERSION, "Fehlerhafte Paketdateien.")
    old = None
    if exists(base):
        old = identify(base, stamp)
        check(stat.S_IMODE(safe(data, True).st_mode) == 0o700, "Datenordner nicht privat.")
        if exists(link):
            valid_link(link, base / APP)
        if exists(base / "Status"):
            st = safe(base / "Status", True)
            check(st.st_gid == ADMIN and stat.S_IMODE(st.st_mode) == 0o750, "Statusrechte abweichend.")
        else:
            make_status(stage / "Status", data)
    else:
        check(not exists(link) and not exists(data) and
              not any(daemons.glob("de.zeitfarm.client.*.plist")), "Verwaiste Installation.")
        make_status(stage / "Status", data)
    created_link = not exists(link)
    created_data = False
    changes = []
    try:
        if old is None:
            data.mkdir(mode=0o700)
            created_data = True
            stage.rename(base)
            changes.append((stage, base, False))
        else:
            names = [] if old == VERSION else [NOTICES, APP, *program_files(stage)]
            if exists(stage / "Status"):
                names.insert(0, "Status")
            for name in names:
                src, dst = stage / name, base / name
                replace = exists(dst)
                if replace:
                    swap(src, dst)
                else:
                    src.rename(dst)
                changes.append((src, dst, replace))
        check(identify(base, stamp) == VERSION, "Abschlussprüfung fehlgeschlagen.")
        ensure_link(link, base / APP)
    except BaseException:
        try:
            if created_link and link.is_symlink() and link.readlink() == base / APP:
                link.unlink()
            for src, dst, replace in reversed(changes):
                if replace:
                    swap(src, dst)
                else:
                    dst.rename(src)
            if created_data:
                data.rmdir()
        except BaseException:
            (stage.parent / "KEEP").touch()
            print("Zeitfarm: Wiederherstellung unvollständig. Sicherung:", stage.parent, file=sys.stderr)
            raise
        raise
    print("Zeitfarm", old or "Neuinstallation", "→", VERSION)


def main():
    check(os.geteuid() == 0 and sys.platform == "darwin", "Nur für das macOS-Paket.")
    stage = Path(sys.argv[1])
    check(stage.parent.parent == Path("/Library") and stage.parent.name.startswith(".Zeitfarm.")
          and stage.name == "Client", "Unerwarteter Paketpfad.")
    safe(stage.parent, True)
    safe(stage, True)
    make_parent(stage, Path("Zeitfarm.icns").read_bytes())
    sys.path[:0] = [str(stage), str(stage / "vendor")]
    import ssl
    import zf
    import paho.mqtt.client
    from screentime import mac, setup_bridge
    check(VERSION == mac.VERSION == setup_bridge.VERSION, "Versionskonflikt.")
    check(ssl.create_default_context().cert_store_stats()["x509_ca"], "Zertifikatsspeicher fehlt.")
    updating = exists(Path("/Library/Zeitfarm"))
    install(stage, Path("/Library/Zeitfarm"), Path("/var/db/zeitfarm"),
            Path("/Applications/Zeitfarm.app"), Path("/Library/LaunchDaemons"))

    if updating:
        # Run the installed modules in a fresh interpreter after the file swaps.
        subprocess.run(["/Library/Zeitfarm/python/bin/python3.13", "-ISB", "-c",
                        "import sys; sys.path[:0]=['/Library/Zeitfarm','/Library/Zeitfarm/vendor']; "
                        "import zf; zf.refresh_loaded(zf.Path('/Library/LaunchDaemons'))"],
                       check=True)


if __name__ == "__main__":
    main()
