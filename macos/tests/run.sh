#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d "${TMPDIR:-/tmp}/zeitfarm-tests.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
/bin/sh stage.sh "$tmp/client"
cp native/Zeitfarm.icns tests/test_*.py installer/scripts/install.py "$tmp/client/"
cd "$tmp/client"
python3 -B -m unittest discover -v
