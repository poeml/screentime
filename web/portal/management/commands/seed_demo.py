# SPDX-License-Identifier: GPL-3.0-or-later
import os
from datetime import datetime, timezone
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from screentime.store import Store

class Command(BaseCommand):
    help = "Create a disposable ScreenTime ledger with one demo child and 2 hours."

    def handle(self, *args, **options):
        path = Path(settings.SCREENTIME_LEDGER)
        if not settings.SCREENTIME_LEDGER or path.name != ".web-dev-ledger.db":
            raise CommandError("Set SCREENTIME_WEB_LEDGER to a new .web-dev-ledger.db")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError as exc:
            raise CommandError(f"Will not overwrite a ledger: {exc}") from exc
        os.close(fd)
        with Store(str(path)) as store:
            store.migrate()
            store.add_child("demo-child-create", "demo-child", "Demo child")
            store.credit("demo-credit", "demo-child", 7200, "demo",
                         datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.stdout.write(self.style.SUCCESS("Created demo-child with 120 minutes."))
