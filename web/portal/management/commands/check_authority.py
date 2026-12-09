# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only authority connectivity test, run as the web service user."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from screentime.store import NotFound, StoreError
from portal import ledger


class Command(BaseCommand):
    help = "Check the selected authority using a read-only child snapshot."

    def add_arguments(self, parser):
        parser.add_argument("child_id", help="An existing authority child ID")

    def handle(self, *args, **options):
        mode = settings.SCREENTIME_AUTHORITY
        try:
            state = ledger.snapshot(options["child_id"])
        except NotFound:
            raise CommandError(f"{mode}: authority answered, child does not exist") from None
        except (StoreError, OSError, ValueError) as exc:
            raise CommandError(f"{mode}: no usable snapshot ({exc})") from None
        self.stdout.write(self.style.SUCCESS(
            f"{mode}: confirmed; {state['left_seconds']} seconds remaining; "
            f"{len(state['devices'])} registered device(s); blocked={state['blocked']}"))
