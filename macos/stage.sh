#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Assemble the same client from a checkout or from a standalone build kit.
set -eu
cd "$(dirname "$0")"
out=${1:?Use an absolute, new destination}
case "$out" in /*) ;; *) exit 2 ;; esac
mkdir "$out" "$out/screentime"
cp client/*.py client/uninstall.sh README.md ../LICENSE "$out/"
cp client/screentime/*.py "$out/screentime/"
for mod in __init__ client client_runtime clock config device_pair mqtt usage_journal wire; do
    cp "../src/screentime/$mod.py" "$out/screentime/"
done
# The client uses only this constant from the server's lease implementation.
grep '^RENEW_FRACTION = ' ../src/screentime/protocol.py > "$out/screentime/protocol.py"
