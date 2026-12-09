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
import logging
import signal
import sys
import time

from . import config as configuration
from . import enforce, logind
from . import notify
from .notify import desktop_notifier
from .client import Client
from .clock import sample
from .mqtt import BrokerSettings, MqttBroker, MqttLink, MqttUnavailable
from .server import Server
from .store import Store

log = logging.getLogger("screentime")

DRY_RUN_RETRY_SECONDS = 30.0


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
    server = Server(store, SystemClock(), broker, default_chunk=config.chunk_seconds,
                    web_commands=config.web_commands)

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
    try:
        while not stopping:
            server.sweep()
            time.sleep(5)
    finally:
        broker.stop()
        store.close()
    log.info("server stopped")
    return 0


# -- client ----------------------------------------------------------------


def client_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screentime-client", description=__doc__)
    parser.add_argument("--config", default=str(configuration.CLIENT_CONFIG))
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would happen, lock nothing",
    )
    parser.add_argument(
        "--notify-test",
        action="store_true",
        help="send one notification now and exit; says whether it arrived",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    config = configuration.load_client(configuration.Path(args.config))

    if args.notify_test:
        # A countdown that only shows itself an hour before the end is one you
        # cannot test when you set it up.  This is the same call the client
        # makes, with the outcome reported instead of swallowed.
        ok, detail = notify.deliver(
            config.user,
            config.notifications.title,
            "This is a test. Screen time warnings will look like this.",
        )
        print(("ok  " if ok else "FAILED  ") + detail)
        return 0 if ok else 1

    clock = SystemClock()

    #: The session the loop last saw.  Needed when the lock has to happen at a
    #: moment logind cannot be read: not being able to *look up* the session is
    #: no reason to leave it unlocked.
    known_session: str | None = None

    def lock(reason: str) -> None:
        try:
            session = enforce.active_session(config.user)
        except logind.LogindError as exc:
            log.warning("cannot read logind while locking (%s): %s", reason, exc)
            session = None
        if session is None and known_session is not None:
            if args.dry_run or not config.enforce:
                log.warning("would end session %s: %s (dry run)", known_session, reason)
                return
            log.warning("locking session %s from the last known id", known_session)
            enforce.lock_session(known_session)
            return
        if session is None:
            log.warning("no session of %s to end (%s)", config.user, reason)
            return
        if args.dry_run or not config.enforce:
            log.warning("would end session %s: %s (dry run)", session.id, reason)
            return
        enforce.lock_session(session.id)

    client: Client | None = None
    link: MqttLink | None = None
    denied_session: str | None = None
    retry_at = 0.0
    dry_run = args.dry_run or not config.enforce
    stopping = False

    def close_client():
        nonlocal client, link, known_session
        try:
            if client is not None:
                client.goodbye()
        finally:
            if link is not None:
                link.stop()
            client = None
            link = None
            known_session = None

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    broker_failures = 0
    logind_failures = 0
    while not stopping:
        try:
            session = enforce.active_session(config.user)
        except logind.LogindError as exc:
            logind_failures += 1
            # Reported like a failing send: the first time, then every half
            # minute with a count, so a broken logind fills the journal with a
            # handful of lines instead of one per second.
            if logind_failures == 1 or (logind_failures - 1) % 30 == 0:
                log.warning(
                    "cannot read logind%s: %s%s",
                    "" if logind_failures == 1 else f" (attempt {logind_failures})",
                    exc,
                    ""
                    if client is not None
                    else ". No session can be found, so no time is being counted",
                )
            # Not an ended session.  Keep the client, and keep charging: a
            # goodbye here settles the block and stops the clock, which is what
            # a child gains by making logind unreadable.
            if client is not None:
                client.tick()
            time.sleep(1)
            continue
        logind_failures = 0

        if session is None:
            if client is not None:
                close_client()
                log.info("session ended, client stopped")
            denied_session = None
            time.sleep(2)
            continue

        if dry_run and denied_session == session.id and clock.boottime() < retry_at:
            time.sleep(1)
            continue
        if client is None or client.session != session.id:
            if client is not None:
                close_client()
            denied_session = None
            link = MqttLink(_broker(config.broker))
            try:
                link.connect()
                link.loop_start()
            except (MqttUnavailable, OSError) as exc:
                link.stop()
                link = None
                # Retried every ten seconds; reported like the client's failing
                # sends, so an outage that lasts an evening is a handful of
                # lines rather than one every ten seconds.
                broker_failures += 1
                if broker_failures == 1 or (broker_failures - 1) % 6 == 0:
                    log.warning(
                        "cannot reach the broker%s: %s",
                        "" if broker_failures == 1 else f" (attempt {broker_failures})",
                        exc,
                    )
                time.sleep(10)
                continue
            broker_failures = 0
            client = Client(
                config.child,
                config.device,
                session.id,
                link,
                clock,
                lock=lock,
                notify=desktop_notifier(config.user),
                warn_seconds=[
                    m * 60.0 for m in config.notifications.warn_minutes
                ],
                status_seconds=config.notifications.status_minutes * 60.0,
                status_from_seconds=config.notifications.status_from_seconds,
                notice_title=config.notifications.title,
            )
            link.subscribe(
                f"screentime/v1/{config.child}/{config.device}/down", client.on_message
            )
            log.info("watching session %s of %s", session.id, config.user)
        known_session = session.id

        client.tick()
        if client.locked:
            log.info("client denied further use; closing MQTT link")
            if dry_run:
                denied_session = session.id
                retry_at = clock.boottime() + DRY_RUN_RETRY_SECONDS
            close_client()
        time.sleep(1)

    close_client()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(server_main())
