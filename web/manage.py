#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import os
import secrets
import sys


def information_only(args):
    """Only Django's built-in help/version invocations, never a real command."""
    return (
        not args
        or args in (["--help"], ["-h"], ["--version"])
        or (args[0] == "help" and len(args) <= 2)
    )


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "screentime_web.settings")
    # Django imports settings even for top-level --help. An ephemeral key
    # lets a fresh package explain itself, but is never used to run a command
    # that serves requests, modifies state or requires persistent settings.
    if information_only(sys.argv[1:]):
        # Help must also work for users who cannot read the installed secret.
        # This process will only display information and exit.
        os.environ.update(SCREENTIME_WEB_CONFIG="",
                          SCREENTIME_WEB_SECRET=secrets.token_urlsafe(48),
                          SCREENTIME_WEB_ALLOWED_HOSTS="localhost",
                          SCREENTIME_WEB_HTTPS="0", SCREENTIME_WEB_TRUST_PROXY="0")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
