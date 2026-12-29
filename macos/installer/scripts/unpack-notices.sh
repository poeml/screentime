#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Same restoration and verification during package build and installation.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export COPYFILE_DISABLE=1
umask 022
dest=${1:?Missing destination}
app="$dest/Zeitfarm Hinweise.app"
[ -d "$dest" ] && [ ! -e "$app" ] && [ ! -L "$app" ] || exit 1
tar -xf Hinweise.tar -C "$dest" --no-same-owner
chmod -R a+rX,go-w "$app"
chmod 755 "$app/Contents/MacOS/Hinweise"
codesign --verify --strict --all-architectures --verbose=4 "$app"
