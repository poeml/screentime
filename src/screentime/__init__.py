"""ScreenTime – device-spanning screen time credits for Debian/GNOME.

The tree contains the ledger and the lease protocol, the probe that measured
the logind behaviour they rely on, and the two daemons that use them.  See
DESIGN.md for the architecture and docs/adr for the decisions.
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

__version__ = "0.2.0"
__all__ = ["__version__"]
