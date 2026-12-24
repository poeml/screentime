# SPDX-License-Identifier: GPL-3.0-or-later
# Runtime downloads for the build Mac. Root installs only from the verified package.
die() { echo "$*" >&2; exit 1; }
[ "$(uname -s)" = Darwin ] || die "Nur für macOS."
arch=$(uname -m)
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ]; then arch=arm64; fi
# SHA-256 from the CPython download manifest of uv 0.13.15.
case "$arch" in
  arm64) cpu=aarch64; pysha=20f92cc152f5aa46ea47acace237833feb7c1b2a538e7845cca186aa69f99041 ;;
  x86_64) cpu=x86_64; pysha=55b6910ea46be6277d7076bae8a837f941907af146cba5327076a6d3e22d63ae ;;
  *) die "Unbekannte Architektur: $arch" ;;
esac
pyurl="https://releases.astral.sh/github/python-build-standalone/releases/download/20261211/cpython-3.13.18%2B20261211-$cpu-apple-darwin-install_only_stripped.tar.gz"
pahourl="https://files.pythonhosted.org/packages/c4/cb/00451c3cf31790287768bb12c6bec834f5d292eaf3022afc88e14b8afc94/paho_mqtt-2.1.0-py3-none-any.whl"
pahosha=6db9ba9b34ed5bc6b6e3812718c7e06e2fd7444540df2455d2c51bd58808feee
pyfile=python-$arch.tar.gz
pahofile=paho_mqtt-2.1.0-py3-none-any.whl
umask 077
temp=$(mktemp -d /private/tmp/zeitfarm.XXXXXXXX) || exit 1
stage=
cleanup() {
  rm -rf "$temp"
  case "$stage" in /Library/.Zeitfarm.????????) [ -f "$stage/KEEP" ] || rm -rf "$stage" ;; esac
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
obtain() {
  # Verify the private copy before any extraction. The installer is always offline.
  target="$temp/$1"
  if [ -f "payload/$1" ]; then
    cp "payload/$1" "$target"
  elif [ "$(id -u)" -eq 0 ] || [ -d payload ]; then
    die "Es fehlt payload/$1. Das Paket neu bauen."
  else
    echo "Lade $1 …"
    curl -q --proto '=https' --proto-redir '=https' --fail --location --show-error --retry 2 --connect-timeout 15 --max-time 240 --output "$target" "$2"
  fi
  hash=$(shasum -a 256 < "$target")
  [ "${hash%% *}" = "$3" ] || die "Prüfsumme für $1 falsch. Abbruch."
}
get_python() { obtain "$pyfile" "$pyurl" "$pysha"; }
get_paho() { obtain "$pahofile" "$pahourl" "$pahosha"; }
unpack_python() {
  (umask 022; tar -xzf "$temp/$pyfile" -C "$1" --no-same-owner)
  [ -x "$1/python/bin/python3.13" ] || die "Python-Laufzeit unvollständig."
  "$1/python/bin/python3.13" -IB -c 'import sys,ssl,sqlite3,tomllib,ctypes; assert sys.version_info[:3]==(3,13,18); print(sys.version.split()[0],sys.executable)'
}
# Universal2 CPython 3.13 wheels. Only the interactive menu imports PyObjC.
corefile=pyobjc_core-13.1-cp313-cp313-macosx_10_13_universal2.whl
cocoafile=pyobjc_framework_cocoa-13.1-cp313-cp313-macosx_10_13_universal2.whl
get_menu() {
  obtain "$corefile" "https://files.pythonhosted.org/packages/72/7b/a7302a7acbca02a4ee074825ce03a4dafac769f2a7ab147d6eb45181a9b6/$corefile" 1afdf8c1b153c34f21fe1ec55638752bc319e44cc323b56c3ff330e8e2b4b80c
  obtain "$cocoafile" "https://files.pythonhosted.org/packages/f5/71/afdc9f7c89a5448538ce362c2d4d4592669fe2e13367be84cdd70a0d8ca1/$cocoafile" a1c1de3cdb469d66a7514a4c038f41eb8410f8ae1bbaf5fc56a297cd1607bf7a
}
unpack_menu() {
  mkdir "$1"
  unzip -qo "$temp/$corefile" -d "$1"
  unzip -qo "$temp/$cocoafile" -d "$1"
  chmod -R a+rX,go-w "$1"
}
