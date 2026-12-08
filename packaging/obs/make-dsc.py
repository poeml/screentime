#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an unsigned Debian source package from this repository.

OBS's Debian builder takes a *.dsc and unpacks it with dpkg-source. It uses
the dsc's Build-Depends to decide what to install into the build environment,
and dpkg-checkbuilddeps then compares those against debian/control. If the two
lists disagree, the build fails with "unmet build dependencies" -- so this
script copies Build-Depends straight out of debian/control instead of
duplicating it by hand.

Deliberately dependency-free: it needs no dpkg-dev, so that a source package
can be produced anywhere, including a machine that only has python3.

Usage: packaging/obs/make-dsc.py [--out DIR] [--dist UNRELEASED]
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import shutil
import subprocess
import tarfile
import time

REPO = pathlib.Path(__file__).resolve().parents[2]

# Reproducible mtime: the timestamp of the initial packaging commit would be
# nicer, but a constant is enough to make repeated runs byte-identical.
MTIME = int(time.mktime(time.strptime("2026-12-06 12:00:00", "%Y-%m-%d %H:%M:%S")))

EXCLUDE_TOP = {
    ".git",
    "build",
    "dist",
    ".pytest_cache",
    ".venv",
    ".env",
    "staticfiles",
    "__pycache__",
    "src/screentime.egg-info",
    "debian",
}
EXCLUDE_IN_DEBIAN = {
    "debian/tmp",
    "debian/screentime-probe",
    "debian/screentime",
    "debian/screentime-web",
    "debian/.debhelper",
    "debian/files",
    "debian/debhelper-build-stamp",
}


def parse_changelog(path: str) -> tuple[str, str, str]:
    """Return (source, version, distribution) from a Debian changelog.

    Read by dpkg-parsechangelog where it exists (build hosts), not by hand:
    the format's trailer rule and continuation lines are easy to
    half-implement, and a half-parser once shipped an unterminated entry
    that every downstream tool flagged.  The fallback parser is stricter
    than the original one was: the trailer is required in the *top* entry,
    not somewhere in the file.  `path` accepts a file path or, for tests,
    the changelog text itself (anything with a newline in it).
    """
    given = str(path)
    if "\n" not in given and pathlib.Path(given).is_file():
        if shutil.which("dpkg-parsechangelog"):
            proc = subprocess.run(
                ["dpkg-parsechangelog", "-l", given],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                raise SystemExit(
                    "dpkg-parsechangelog rejected debian/changelog: "
                    + (proc.stderr.strip() or f"exit {proc.returncode}")
                )
            fields = dict(
                line.split(": ", 1)
                for line in proc.stdout.splitlines()
                if ": " in line
            )
            return fields["Source"], fields["Version"], fields["Distribution"]
        text = pathlib.Path(given).read_text()
    else:
        text = given
    lines = text.splitlines()
    m = re.match(r"^(\S+) \(([^)]+)\) (\S+);", lines[0])
    if not m:
        raise SystemExit(f"cannot parse debian/changelog: {lines[0]!r}")
    # The first entry runs to the next entry heading or to the end of file;
    # its trailer must be inside that span, or the entry is unterminated.
    first = [lines[0]]
    for line in lines[1:]:
        if re.match(r"^\S+ \([^)]+\) \S+;", line):
            break
        first.append(line)
    if not any(re.match(r"^ -- ", line) for line in first[1:]):
        raise SystemExit(
            "debian/changelog has no ' -- Name <mail>  Date' trailer in the "
            "top entry; it is unterminated"
        )
    return m.group(1), m.group(2), m.group(3)


def parse_binary_packages(text: str) -> list[tuple[str, str, str, str]]:
    """Return (name, architecture, section, priority) for each binary stanza."""
    result = []
    for stanza in text.split("\n\n")[1:]:
        fields = parse_control(stanza)
        if "Package" not in fields:
            continue
        result.append(
            (
                fields["Package"][0],
                fields.get("Architecture", ["any"])[0],
                fields.get("Section", ["admin"])[0],
                fields.get("Priority", ["optional"])[0],
            )
        )
    return result


def parse_control(text: str) -> dict[str, list[str]]:
    """Return the source stanza of debian/control as field -> lines."""
    source = text.split("\n\n", 1)[0]
    fields: dict[str, list[str]] = {}
    current = None
    for line in source.splitlines():
        if line.startswith((" ", "\t")):
            if current:
                fields[current].append(line.strip())
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        current = key.strip()
        fields[current] = [value.strip()] if value.strip() else []
    return fields


def _add(tf: tarfile.TarFile, path: pathlib.Path, arcname: str) -> None:
    info = tf.gettarinfo(str(path), arcname=arcname)
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = MTIME
    with open(path, "rb") as handle:
        tf.addfile(info, handle)


def _skip(rel: str) -> bool:
    """True for anything that must not enter the source tarball.

    The test is on path *parts*, not on the whole path: matching only exact
    names let ``build/`` through, and ``build/obs`` holds the tarballs of
    earlier releases -- each of which held the one before it.  Every release
    was therefore about three times the size of the last (94 MB at 0.4.9, from
    a source tree of a few hundred kilobytes) and carried the entire
    packaging history inside itself.
    """
    parts = rel.split("/")
    return (
        any(part in EXCLUDE_TOP for part in parts)
        or rel.startswith("src/screentime.egg-info/")
        or any(part.startswith(".web-dev-ledger.db") or part.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal")) for part in parts)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("build/obs"))
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    source, version, _dist = parse_changelog(str(REPO / "debian/changelog"))
    control = parse_control((REPO / "debian/control").read_text())
    upstream = version.split("-")[0]
    summary = " ".join(control["Build-Depends"])
    homepage = control.get("Homepage", [""])[0]
    maintainer = control["Maintainer"][0]
    binaries = parse_binary_packages((REPO / "debian/control").read_text())

    orig = out / f"{source}_{upstream}.orig.tar.gz"
    prefix = f"{source}-{upstream}"
    with tarfile.open(orig, "w:gz") as tf:
        for path in sorted(REPO.rglob("*")):
            rel = path.relative_to(REPO).as_posix()
            if path.is_dir() or _skip(rel):
                continue
            _add(tf, path, f"{prefix}/{rel}")

    debian_tar = out / f"{source}_{version}.debian.tar.xz"
    with tarfile.open(debian_tar, "w:xz") as tf:
        for path in sorted((REPO / "debian").rglob("*")):
            rel = path.relative_to(REPO).as_posix()
            if path.is_dir() or any(rel == excluded or rel.startswith(excluded + "/") for excluded in EXCLUDE_IN_DEBIAN) or rel.endswith(".substvars"):
                continue
            if "/__pycache__/" in f"/{rel}":
                continue
            _add(tf, path, rel)

    def sums(path: pathlib.Path) -> dict[str, object]:
        data = path.read_bytes()
        return {
            "size": len(data),
            "md5": hashlib.md5(data).hexdigest(),
            "sha1": hashlib.sha1(data).hexdigest(),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    o, d = sums(orig), sums(debian_tar)
    dsc = out / f"{source}_{version}.dsc"
    dsc.write_text(
        f"""Format: 3.0 (quilt)
Source: {source}
Binary: {', '.join(b[0] for b in binaries)}
Architecture: {', '.join(sorted({b[1] for b in binaries}))}
Version: {version}
Maintainer: {maintainer}
Homepage: {homepage}
Standards-Version: {control['Standards-Version'][0]}
Build-Depends: {summary}
Package-List:
{chr(10).join(f' {n} deb {s} {p} arch={a}' for n, a, s, p in binaries)}
Checksums-Sha1:
 {o['sha1']} {o['size']} {orig.name}
 {d['sha1']} {d['size']} {debian_tar.name}
Checksums-Sha256:
 {o['sha256']} {o['size']} {orig.name}
 {d['sha256']} {d['size']} {debian_tar.name}
Files:
 {o['md5']} {o['size']} {orig.name}
 {d['md5']} {d['size']} {debian_tar.name}
"""
    )
    print(f"{dsc.name}\n{orig.name}\n{debian_tar.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
