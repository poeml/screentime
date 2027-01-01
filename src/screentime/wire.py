"""``screentime.wire`` – the messages between client, server and home.

DESIGN §2 and §5.  This module is the contract: the names, the fields, and the
rules that make a message safe to re-send.  It knows nothing about MQTT, so the
whole of it is testable without a broker, and the transport is a thin layer on
top of :func:`encode` and :func:`decode`.

Three rules are enforced here rather than left to callers.

*Deadlines travel as durations.*  A server and a client have different clocks,
different time zones and different ideas of how long an hour is.  No message
carries a timestamp that means anything across the link: a lease says
``remaining_s`` and ``granted_s``, and each side counts from its own monotonic
clock.  Absolute times appear only inside the server's own database, where one
clock rules.

*Every request carries an operation id.*  A reply lost over a flaky link must be
safe to retry, so every request names itself and the server answers a repeat
from its command log instead of granting twice (see :mod:`screentime.store`).

*The version is in the topic and in the body.*  An old client talking to a new
server must be visibly wrong, not subtly wrong.  ``screentime/v1/...`` and
``"v": 1`` both have to agree.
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

import json
import math
import re
from typing import Any

MAX_BYTES = 16 * 1024
MAX_DEPTH = 16

PROTOCOL_VERSION = 1

#: Root of every topic this project uses.
TOPIC_ROOT = "screentime"

# -- message types ---------------------------------------------------------

#: Client asks for time, or asks again for a lease it already holds.
HELLO = "hello"
BEAT = "beat"
BYE = "bye"
RETURNED = "lease/returned"
USAGE_FINAL = "usage/final"
USAGE_ACK = "usage/ack"
ACCESS_CHECK = "access/check"
ACCESS_STATUS = "access/status"
HELLO_ABANDON = "hello/abandon"
HELLO_ABANDON_ACK = "hello/abandon/ack"

#: Server answers a heartbeat.
LEASE = "lease"

#: A committed parent credit/resume: advisory, never a lease.
CREDIT_CHANGED = "credit/changed"
PAUSE_NOTICE = "pause/notice"
RETURN_LEASE = "lease/return"
CONTROL_DONE = "control/done"

#: Server publishes what a parent needs to see, retained.
STATE = "state"

#: Parent sets the grant length for one child (ADR 0005).
POLICY_SET = "policy/set"

#: Parent withdraws the child's time now, and refuses new time until lifted.
REVOKE = "revoke"

#: Parent lifts a revocation.
UNBLOCK = "unblock"

#: Server answers a parent's command.
ACK = "ack"

#: Everything a client may send.  The server accepts nothing else from a
#: machine a child can reach: in particular, no message from a client names a
#: grant length (ADR 0005).
CLIENT_TYPES = frozenset({HELLO, BEAT, BYE, RETURNED, USAGE_FINAL, ACCESS_CHECK, HELLO_ABANDON})

#: Everything a parent may send.
PARENT_TYPES = frozenset({POLICY_SET, REVOKE, UNBLOCK})

#: Everything the server may send.
SERVER_TYPES = frozenset({PAUSE_NOTICE, LEASE, STATE, ACK, CREDIT_CHANGED, RETURN_LEASE, CONTROL_DONE, USAGE_ACK, ACCESS_STATUS, HELLO_ABANDON_ACK})

ALL_TYPES = CLIENT_TYPES | PARENT_TYPES | SERVER_TYPES

#: Actions a lease reply can carry.
GRANTED = "granted"
RENEWED = "renewed"
CONTINUED = "continued"
LOCK = "lock"

# Optional denial reasons. These describe eligibility, not permission to run.
NO_CREDIT = "no_credit"
TIME_UP = "time_up"
PAUSED = "paused"
DOWNTIME = "downtime"
PENDING = "pending"
NOT_AUTHORISED = "not_authorised"
NO_GRANT = "no_grant"
DENIAL_REASONS = frozenset({NO_CREDIT, TIME_UP, PAUSED, DOWNTIME, PENDING, NOT_AUTHORISED, NO_GRANT})


class WireError(ValueError):
    """A message that cannot be trusted: malformed, wrong version, unknown type."""


# -- topics ----------------------------------------------------------------


def topic_up(child_id: str, device_id: str) -> str:
    """Client to server: this device's requests."""
    return f"{TOPIC_ROOT}/v{PROTOCOL_VERSION}/{child_id}/{device_id}/up"


def topic_down(child_id: str, device_id: str) -> str:
    """Server to client: this device's leases."""
    return f"{TOPIC_ROOT}/v{PROTOCOL_VERSION}/{child_id}/{device_id}/down"


def topic_state(child_id: str) -> str:
    """Server to parents: retained view of one child's account."""
    return f"{TOPIC_ROOT}/v{PROTOCOL_VERSION}/{child_id}/state"


def topic_command(child_id: str) -> str:
    """Parents to server: commands for one child."""
    return f"{TOPIC_ROOT}/v{PROTOCOL_VERSION}/{child_id}/cmd"


def topic_ack(child_id: str) -> str:
    """Server to parents: the result of a command."""
    return f"{TOPIC_ROOT}/v{PROTOCOL_VERSION}/{child_id}/ack"


def parse_topic(topic: str) -> dict[str, str]:
    """Split a topic into its parts, or raise.

    Shape: ``screentime/v<N>/<child>/<device>/<kind>`` or
    ``screentime/v<N>/<child>/<kind>``.
    """
    parts = topic.split("/")
    if len(parts) < 4 or parts[0] != TOPIC_ROOT:
        raise WireError(f"not a screentime topic: {topic!r}")
    version = parts[1]
    if version != f"v{PROTOCOL_VERSION}":
        raise WireError(
            f"topic is for protocol {version!r}, this code speaks v{PROTOCOL_VERSION}"
        )
    if any(not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", part) for part in parts[2:]):
        raise WireError("invalid topic component")
    if len(parts) == 4:
        return {"child": parts[2], "kind": parts[3]}
    if len(parts) == 5:
        return {"child": parts[2], "device": parts[3], "kind": parts[4]}
    raise WireError(f"not a screentime topic: {topic!r}")


# -- encoding --------------------------------------------------------------


def encode(message: dict[str, Any]) -> str:
    """Serialise a message, refusing anything that would not decode."""
    _check(message)
    _validate_tree(message)
    raw = json.dumps(message, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(raw) > MAX_BYTES:
        raise WireError("message too large")
    return raw


def _validate_tree(value, depth=0):
    if depth > MAX_DEPTH:
        raise WireError("message too deeply nested")
    if isinstance(value, dict):
        for key, item in value.items():
            _validate_tree(key, depth + 1)
            _validate_tree(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_tree(item, depth + 1)
    elif isinstance(value, str) and re.search(r"[\ud800-\udfff]", value):
        raise WireError("invalid Unicode")
    elif isinstance(value, float) and not math.isfinite(value):
        raise WireError("non-finite number")


def decode(raw: bytes | str, *, allowed: frozenset[str] | None = None) -> dict[str, Any]:
    """Parse and check a message.

    ``allowed`` narrows the accepted types: a server decoding a client's
    request passes :data:`CLIENT_TYPES`, so a lease cannot be sent *to* it.
    """
    if len(raw) > MAX_BYTES:
        raise WireError("message too large")
    if isinstance(raw, str) and len(raw.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise WireError("message too large")
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WireError(f"message is not UTF-8: {exc}") from exc
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise WireError(f"message is not JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise WireError("message must be a JSON object")
    _validate_tree(message)
    _check(message, allowed=allowed)
    return message


def _check(message: dict[str, Any], *, allowed: frozenset[str] | None = None) -> None:
    version = message.get("v")
    if type(version) is not int or version != PROTOCOL_VERSION:
        raise WireError(
            f"message is protocol {version!r}, this code speaks v{PROTOCOL_VERSION}"
        )
    kind = message.get("type")
    if not isinstance(kind, str) or not kind:
        raise WireError("message has no type")
    if kind not in ALL_TYPES:
        raise WireError(f"unknown message type {kind!r}")
    if allowed is not None and kind not in allowed:
        raise WireError(f"message type {kind!r} is not accepted here")
    operation = message.get("id")
    if not isinstance(operation, str) or not operation or len(operation) > 1024:
        raise WireError("invalid message id")


def message(kind: str, operation_id: str, **fields: Any) -> dict[str, Any]:
    """Build a message with the version and the id already in place."""
    return {"v": PROTOCOL_VERSION, "type": kind, "id": operation_id, **fields}


# -- field helpers ---------------------------------------------------------


def seconds(value: Any, name: str) -> float:
    """A duration in seconds, non-negative and finite.

    Durations cross the link; absolute times do not.  This is the one place
    that decides what a duration may be.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WireError(f"{name} must be a number of seconds")
    if value != value or value in (float("inf"), float("-inf")):
        raise WireError(f"{name} must be finite")
    if value < 0:
        raise WireError(f"{name} must not be negative")
    try:
        return float(value)
    except OverflowError as exc:
        raise WireError(f"{name} is too large") from exc


def whole_seconds(value: Any, name: str) -> int:
    """An integer number of seconds, as stored in the ledger."""
    number = seconds(value, name)
    if number != int(number):
        raise WireError(f"{name} must be a whole number of seconds")
    return int(number)
