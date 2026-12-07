# The message format

Protocol version 1.  Everything here is implemented in `src/screentime/wire.py`
and exercised by `tests/test_wire.py`, `tests/test_server.py` and
`tests/test_client.py`.

## Topics

```
screentime/v1/<child>/<device>/up     client  -> server   requests
screentime/v1/<child>/<device>/down   server  -> client   leases
screentime/v1/<child>/state           server  -> home     retained account state
screentime/v1/<child>/cmd             home    -> server   commands
screentime/v1/<child>/ack             server  -> home     command results
```

The version is in the topic *and* in the body; an old client must be visibly
wrong, not subtly wrong.  A broker ACL binds each machine's certificate to its
own `<child>/<device>` subtree, so a device can only speak for itself.

## Envelope

```json
{"v": 1, "type": "beat", "id": "laptop/beat/7", "session": "4"}
```

* `v` — protocol version, integer, must be `1`.
* `type` — one of the names below.
* `id` — the *operation id*.  A retry repeats it; the server answers from its
  command log instead of granting twice.

## Deadlines are durations

No message carries a timestamp that means anything on the other side.  A lease
says how long it has left, and each side counts with its own `CLOCK_BOOTTIME`:

```json
{"v":1,"type":"lease","id":"laptop/beat/7","action":"granted",
 "lease":"ada@laptop/2026-12-07T08:00:00Z",
 "granted_s":900,"remaining_s":900,"chunk_s":900,"available_s":14100}
```

Server and client clocks differ, time zones differ, NTP jumps; a duration does
not care.

## Client to server

| type | fields | meaning |
| --- | --- | --- |
| `hello` | `session` | a session just started, give me time |
| `beat` | `session`, `lease` | still running, renew if needed |
| `bye` | `session`, `lease`, `used_s` | clean end, here is what I used |

A client never sends a length, a chunk size, a balance or a child name.  The
topic carries identity; the server carries policy (ADR 0005).

## Server to client

```json
{"type":"lease","action":"granted|renewed|continued|lock", ...}
```

* `granted` — a new lease; `remaining_s` is what it is worth.
* `renewed` — the same lease, extended; `remaining_s` is the total left.
* `continued` — nothing to do yet; keep the deadline you have.
* `lock` — no time (or a revocation): end the session now.

`lock` also arrives unprompted, on `<child>/<device>/down`, when a parent
revokes.  That is the one message the client must handle outside its heartbeat
rhythm, so the screen goes dark when the button is pressed and not up to a
renewal interval later.

## Home to server

| type | fields | meaning |
| --- | --- | --- |
| `policy/set` | `chunk_s` | length of one grant, multiple of 300 |
| `revoke` | `reason` | end the session now, refuse new time until lifted |
| `unblock` | — | lift a revocation |

`revoke` is deliberately sticky: settling the current lease alone would be
followed by a fresh grant a second later, because the budget is untouched.

## Server to home

`state`, retained:

```json
{"v":1,"type":"state","id":"state/ada/1000",
 "child":"ada","credited_s":14400,"reserved_s":900,"available_s":13500,
 "chunk_s":900,"blocked":false,
 "lease":{"device":"laptop","remaining_s":880,"reserved_s":900},
 "updated_at":"2026-12-07T08:00:00Z"}
```

`credited_s` is everything ever given to this child, not what is left: it does
not fall when a block is spent.  `reserved_s` is bound by open leases and
`available_s = credited_s - spent - reserved_s`, where the spent part is the
ledger's negative rows.  Until 0.4.7 `credited_s` was the net figure; a
dashboard that subtracted a block from it double-counted, and one that labelled
it "total given" showed a number that shrank all evening.

Retained so a restarted dashboard learns the current state without waiting for
something to happen.  `updated_at` is for humans; it decides nothing.

`ack`, per command: `{"ok": true}` or `{"ok": false, "error": "..."}`.

## Failure behaviour

* **Malformed or foreign version** — dropped with a log line; never an exception
  in the message loop.
* **No answer** — the client keeps its local deadline and retries the same
  operation id every 30 s.  Silence is not a refusal.
* **Deadline passed** — the client locks, without asking (that is the train).
* **Server restarted** — it settles leases past their deadline at startup and
  keeps the rest; clients renew into the same lease.
