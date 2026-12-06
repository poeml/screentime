"""The three clocks ScreenTime must never confuse.

* ``CLOCK_MONOTONIC`` advances while the machine runs and stops during
  suspend.  It is the right base for *metering* interactive use (DESIGN §3):
  a suspended machine does not consume credit.
* ``CLOCK_BOOTTIME`` behaves like ``CLOCK_MONOTONIC`` but includes suspend
  time.  It is the right base for *hard lease deadlines* (DESIGN §5), so a
  lease that expired while the machine slept cannot be revived on resume.
* ``CLOCK_REALTIME`` may jump in either direction.  It is for human-readable
  logs only and must never produce credit.

Every sample also carries the kernel boot ID, because monotonic and boottime
values are only comparable within one boot.
"""

# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version.  See LICENSE for the full text.
#

from __future__ import annotations

import time
from dataclasses import dataclass, asdict

BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"

try:  # CLOCK_BOOTTIME is Linux-only; the probe is Linux-only, but keep it tidy.
    _CLOCK_BOOTTIME = time.CLOCK_BOOTTIME
except AttributeError:  # pragma: no cover
    _CLOCK_BOOTTIME = None


def read_boot_id(path: str = BOOT_ID_PATH) -> str:
    """Return the kernel boot ID, or ``"unknown"`` if it cannot be read."""
    try:
        with open(path, encoding="ascii") as handle:
            return handle.read().strip()
    except OSError:
        return "unknown"


@dataclass(frozen=True)
class ClockSample:
    """One reading of all three clocks plus the boot identity."""

    realtime: float
    monotonic: float
    boottime: float
    boot_id: str

    def as_dict(self) -> dict:
        return asdict(self)


def sample(boot_id_path: str = BOOT_ID_PATH) -> ClockSample:
    """Read all clocks as close together as possible."""
    return ClockSample(
        realtime=time.time(),
        monotonic=time.monotonic(),
        boottime=(
            time.clock_gettime(_CLOCK_BOOTTIME) if _CLOCK_BOOTTIME is not None
            else time.monotonic()
        ),
        boot_id=read_boot_id(boot_id_path),
    )


@dataclass(frozen=True)
class ClockGap:
    """Difference between two consecutive samples.

    ``suspend_seconds`` is the part of the interval the machine spent
    suspended: boottime advanced by that much more than monotonic time.
    """

    monotonic_delta: float
    boottime_delta: float
    suspend_seconds: float
    boot_changed: bool


def compare(before: ClockSample, after: ClockSample) -> ClockGap:
    """Compare two samples of the same process."""
    mono = after.monotonic - before.monotonic
    boot = after.boottime - before.boottime
    return ClockGap(
        monotonic_delta=mono,
        boottime_delta=boot,
        suspend_seconds=max(0.0, boot - mono),
        boot_changed=before.boot_id != after.boot_id,
    )
