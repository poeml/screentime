#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export COPYFILE_DISABLE=1
umask 077
cd "$(dirname "$0")"
kit=$(pwd -P)
release=$(sed -n 's/^VERSION = "\([0-9.]*\)"$/\1/p' client/screentime/mac.py)
case "$release" in ''|*[!0-9.]*) echo "Ungültige Version" >&2; exit 1 ;; esac
out="$kit/Zeitfarm-$release-universal.pkg"
die() { echo "$*" >&2; exit 1; }
[ "$(uname -s)" = Darwin ] || die "Das Paket wird auf einem Mac gebaut."
[ "$(id -u)" != 0 ] || die "Ohne sudo aus dem eigenen Benutzerkonto starten."
for tool in pkgbuild productbuild pkgutil shasum unzip curl xcrun codesign lipo tar; do
  command -v "$tool" >/dev/null || die "Für den Paketbau fehlt $tool."
done
[ ! -e "$out" ] && [ ! -L "$out" ] || die "Das fertige Paket ist bereits vorhanden. Es bleibt unverändert."
work=$(mktemp -d /private/tmp/zeitfarm-pkg.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
xcode-select -p >/dev/null 2>&1 || die "Apples Command Line Tools fehlen (xcode-select --install)."
echo "1/4  Stelle den Client zusammen und kompiliere die Hinweis-App …"
mkdir "$work/scripts" "$work/packages" "$work/resources"
/bin/sh stage.sh "$work/scripts/Client"
cp installer/scripts/preinstall installer/scripts/postinstall installer/scripts/runtime.sh installer/scripts/install.py native/Zeitfarm.icns "$work/scripts/"
chmod 755 "$work/scripts/preinstall" "$work/scripts/postinstall"
cp installer/resources/*.html "$work/resources/"
cp installer/Distribution.xml "$work/"
app="$work/Zeitfarm Hinweise.app"
bin="$app/Contents/MacOS/Hinweise"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp native/Zeitfarm.icns "$app/Contents/Resources/"
cp native/Info.plist "$app/Contents/"
xcrun --sdk macosx clang -arch x86_64 -arch arm64 -mmacosx-version-min=12.0 \
    -Os -fobjc-arc -fblocks -Wno-deprecated-declarations native/Hinweise.m \
    -framework Cocoa -framework UserNotifications -framework CoreServices -o "$bin"
lipo "$bin" -verify_arch x86_64 arm64
codesign --force --sign - --timestamp=none "$app"
codesign --verify --strict --all-architectures --verbose=4 "$app"
# Keep pkgbuild and pkgutil from interpreting a signed bundle as script files.
# Only the pre-verified, opaque archive travels in the Scripts container.
(cd "$work" && tar -cf scripts/Hinweise.tar --format ustar "Zeitfarm Hinweise.app")
cp installer/scripts/unpack-notices.sh "$work/scripts/"
echo "2/4  Bereite Python, MQTT und AppKit für Intel und Apple Silicon vor …"
(
  cd "$work/scripts"
  . ./runtime.sh
  get_python
  get_paho
  get_menu
  # The original installer selects exactly one architecture at install time.
  case "$arch" in
    x86_64) other=arm64; second=aarch64; checksum=20f92cc152f5aa46ea47acace237833feb7c1b2a538e7845cca186aa69f99041 ;;
    arm64) other=x86_64; second=x86_64; checksum=55b6910ea46be6277d7076bae8a837f941907af146cba5327076a6d3e22d63ae ;;
  esac
  url=$(printf '%s\n' "$pyurl" | sed "s/-$cpu-apple-darwin/-$second-apple-darwin/")
  [ "$url" != "$pyurl" ] || die "Zweite Architektur nicht erkannt."
  obtain "python-$other.tar.gz" "$url" "$checksum"
  unpack_python "$temp"
  mkdir "$temp/vendor"
  unzip -q "$temp/$pahofile" -d "$temp/vendor"
  unpack_menu "$temp/appkit"
  "$temp/python/bin/python3.13" -ISB - "$temp/vendor" "$temp/appkit" <<'PY'
import sys
sys.path[:0] = sys.argv[1:]
import paho.mqtt.client, AppKit, Foundation, objc
print("Lokale Laufzeit und Bibliotheken geladen.")
PY
  "$temp/python/bin/python3.13" -ISB - "$PWD/Client" "$temp/vendor" "$release" <<'PYTEST'
import sys
sys.path[:0] = sys.argv[1:3]
import zf
import pathlib, plistlib, runpy, xml.etree.ElementTree as ET
root = pathlib.Path.cwd()
version = sys.argv[3]
if (runpy.run_path("install.py")["VERSION"] != version
        or plistlib.loads((root.parent / "Zeitfarm Hinweise.app/Contents/Info.plist").read_bytes())["CFBundleShortVersionString"] != version
        or [e.get("version") for e in ET.parse("../Distribution.xml").iter("pkg-ref") if e.get("version")] != [version]):
    raise SystemExit("Uneinheitliche Version in Installer oder Hinweis-App")
from screentime import mac, setup_bridge, __version__
if __version__ != mac.VERSION or mac.VERSION != sys.argv[3] or setup_bridge.VERSION != mac.VERSION:
    raise SystemExit("Uneinheitliche Versionsangaben")
PYTEST
  mkdir payload
  cp "$temp/$pyfile" "$temp/python-$other.tar.gz" "$temp/$pahofile" "$temp/$corefile" "$temp/$cocoafile" payload/
)
echo "3/4  Erzeuge den grafischen Installer …"
pkgbuild --nopayload --scripts "$work/scripts" --identifier de.zeitfarm.offline.client --version "$release" "$work/packages/Client.pkg"
productbuild --distribution "$work/Distribution.xml" --package-path "$work/packages" --resources "$work/resources" "$work/Zeitfarm.pkg"
echo "4/4  Entpacke die fertige Datei zur Kontrolle …"
pkgutil --expand "$work/Zeitfarm.pkg" "$work/check"
script=$(find "$work/check" -type f -name postinstall -print | head -n 1)
if [ -z "$script" ]; then
  pkgutil --expand-full "$work/Zeitfarm.pkg" "$work/full"
  script=$(find "$work/full" -type f -name postinstall -print | head -n 1)
fi
[ -n "$script" ] || die "Installationsskript im Paket nicht gefunden."
unpacked=$(dirname "$script")
for f in preinstall postinstall; do
  [ -x "$unpacked/$f" ] && cmp "$work/scripts/$f" "$unpacked/$f" || die "Fehler bei der Paketprüfung für $f"
done
(cd "$work/scripts" && find . -type f -exec shasum -a 256 {} +) > "$work/files.sha256"
(cd "$unpacked" && shasum -a 256 -c "$work/files.sha256" > "$work/verified") || die "Dateien nach dem Paketbau verändert."
cmp "$work/scripts/Hinweise.tar" "$unpacked/Hinweise.tar" || die "Hinweisarchiv verändert."
mkdir "$work/restored"
(cd "$unpacked" && /bin/sh ./unpack-notices.sh "$work/restored")
diff -r "$app" "$work/restored/Zeitfarm Hinweise.app" || die "Hinweis-App verändert."
# Publish only the validated artifact. Do not follow an existing destination.
(set -C; cat "$work/Zeitfarm.pkg" > "$out")
cmp "$work/Zeitfarm.pkg" "$out"
printf '\nFertig. Das Bauen hat keine Installation gestartet.\n%s\n' "$out"
shasum -a 256 "$out"
