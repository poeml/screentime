"""``screentime.daemon`` – the two long-running processes.

Both are thin: read a configuration, build the pieces, run a loop.  The loops
are here rather than in :mod:`screentime.server` and :mod:`screentime.client`
because those two must stay free of sleeping, signal handling and file paths.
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

import argparse
import json
import logging
import signal
import sys
import time

from . import config as configuration
from . import notify
from .clock import sample
from .mqtt import BrokerSettings, MqttBroker, MqttUnavailable
from .server import Server
from .server_metrics import ServerMetrics
from .store import Store

log = logging.getLogger("screentime")


class SystemClock:
    """The real clocks, in the shape the lease code expects."""

    def boottime(self) -> float:
        return sample().boottime

    def monotonic(self) -> float:
        return sample().monotonic

    def realtime(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _broker(settings: dict) -> BrokerSettings:
    known = {f for f in BrokerSettings.__dataclass_fields__}
    unknown = set(settings) - known
    if unknown:
        raise configuration.ConfigError(f"unknown broker settings: {', '.join(sorted(unknown))}")
    return BrokerSettings(**settings)


# -- server ----------------------------------------------------------------


def server_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screentime-server", description=__doc__)
    parser.add_argument("--config", default=str(configuration.SERVER_CONFIG))
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    config = configuration.load_server(configuration.Path(args.config))
    store = Store(config.database)
    store.migrate()
    broker = MqttBroker(_broker(config.broker))
    metrics = ServerMetrics() if config.metrics_interval else None
    server = Server(store, SystemClock(), broker, default_chunk=config.chunk_seconds,
                    web_commands=config.web_commands, metrics=metrics)

    stopping = False
    failures = 0

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    # A broker that is not up yet is not a reason to die with a traceback:
    # the unit starts at boot, when mosquitto may still be listening on
    # nothing.  Wait for it, and say so once, plainly.
    while True:
        try:
            broker.start()
            break
        except (MqttUnavailable, OSError) as exc:
            log.warning("broker not reachable yet, retrying in 10s: %s", exc)
            for _ in range(10):
                if stopping:
                    return 0
                time.sleep(1)
    server.start()
    log.info("server started, database %s", config.database)
    if metrics is not None:
        metrics.drain()  # exclude broker startup delays
    next_report = time.monotonic() + config.metrics_interval
    try:
        while not stopping:
            server.sweep()
            if metrics is not None and time.monotonic() >= next_report:
                log.info("server_metrics %s", json.dumps(metrics.drain(), separators=(",", ":")))
                next_report = time.monotonic() + config.metrics_interval
            for _ in range(5):
                time.sleep(1)
                if stopping:
                    break
                server.check_pauses()
    finally:
        broker.stop()
        store.close()
    log.info("server stopped")
    return 0


# -- client ----------------------------------------------------------------


def client_log_formatter(user: str, dry_run: bool) -> logging.Formatter:
    """Identify every record in a process, including MQTT worker threads."""
    return logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s "
        "[user=%(zeitfarm_user)s pid=%(process)d mode=%(zeitfarm_mode)s]: %(message)s",
        defaults={"zeitfarm_user": user or "(none)",
                  "zeitfarm_mode": "dry-run" if dry_run else "enforcing"},
    )


def client_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screentime-client", description=__doc__)
    parser.add_argument("--config", default=str(configuration.CLIENT_CONFIG))
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would happen, lock nothing",
    )
    tests = parser.add_mutually_exclusive_group()
    tests.add_argument(
        "--notify-test",
        action="store_true",
        help="send one notification now and exit; says whether it arrived",
    )
    tests.add_argument("--notify-critical-test", action="store_true",
                       help="send a critical test notification without metering")
    args = parser.parse_args(argv)
    config = configuration.load_client(configuration.Path(args.config))
    dry_run = args.dry_run or not config.enforce
    handler = logging.StreamHandler()
    handler.setFormatter(client_log_formatter(config.user, dry_run))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        handlers=[handler])

    if args.notify_critical_test or args.notify_test:
        from .i18n import DesktopTranslations
        translations = DesktopTranslations(config.user)
        translations.refresh()
        _ = translations.gettext

    if args.notify_critical_test:
        ok, detail = notify.deliver(config.user, _("%(title)s — test warning") % {"title": _(config.notifications.title)},
                                    _("TEST: Your screen time is almost up. Save your work now."),
                                    critical=True)
        print(("ok  " if ok else "FAILED  ") + detail)
        return 0 if ok else 1

    if args.notify_test:
        # A countdown that only shows itself an hour before the end is one you
        # cannot test when you set it up.  This is the same call the client
        # makes, with the outcome reported instead of swallowed.
        ok, detail = notify.deliver(
            config.user,
            _(config.notifications.title),
            _("This is a test. Screen time warnings will look like this."),
        )
        print(("ok  " if ok else "FAILED  ") + detail)
        return 0 if ok else 1

    log.info("starting client; config=%s; enforcement=%s",
             args.config, "off (dry-run)" if dry_run else "on")
    log.debug("pairing: child=%s device=%s", config.child, config.device)
    import asyncio
    from .client_runtime import run_client
    return asyncio.run(run_client(config, SystemClock(), _broker(config.broker), dry_run))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(server_main())
