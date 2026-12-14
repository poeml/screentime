#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Standalone experimental package. No production build or OBS publication.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
out=$(realpath -m "${1:-$PWD}")
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
uuid=zeitfarm-experimental@zeitfarm.de
dest="$tmp/usr/share/gnome-shell/extensions/$uuid"
install -d "$dest" "$tmp/DEBIAN" "$tmp/usr/share/doc/screentime-gnome-experimental"
install -m 0644 "$here/$uuid/"metadata.json "$here/$uuid/"extension.js "$here/$uuid/"stylesheet.css "$dest/"
install -m 0644 "$here/README.md" "$tmp/usr/share/doc/screentime-gnome-experimental/README.md"
cat > "$tmp/DEBIAN/control" <<'EOF'
Package: screentime-gnome-experimental
Version: 0.1~exp1
Architecture: all
Section: admin
Priority: optional
Maintainer: Zeitfarm experimental package <experimental@zeitfarm.de>
Depends: gnome-shell (>= 48~), gnome-shell (<< 49~)
Description: isolated Zeitfarm GNOME 48 lock screen interaction experiment
 Local UI simulation only. No integration with screen time accounting,
 network services, enrollment, or authentication. Never enabled on install.
EOF
dpkg-deb --root-owner-group --build "$tmp" "$out/screentime-gnome-experimental_0.1~exp1_all.deb"
