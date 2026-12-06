# Probe record format

One JSON object per line, UTF-8, no pretty printing, keys sorted. Files are
named `probe-YYYYMMDD.jsonl` after the UTC day and are appended to; the probe
never rewrites a line in place. Mode is 0640, owner root, directory 0750
root:adm — records contain user names and session IDs, so they are not world
readable.

`schema` is the record schema version and is `1` for everything described
here. It is independent of the package version.

## Common fields

| Field | Meaning |
|---|---|
| `schema` | record schema version, currently `1` |
| `kind` | `start`, `snapshot`, `clock_gap`, `error`, `stop` |
| `seq` | per-process counter, strictly increasing |
| `ts` | wall clock in UTC, ISO 8601 with microseconds — for humans only |
| `clocks` | see below |

`clocks` carries the three clocks read as close together as possible:

| Field | Meaning |
|---|---|
| `realtime` | `CLOCK_REALTIME` as epoch seconds. Can jump; never use it for accounting |
| `monotonic` | `CLOCK_MONOTONIC` seconds. Stops during suspend. Metering base |
| `boottime` | `CLOCK_BOOTTIME` seconds. Includes suspend. Deadline base |
| `boot_id` | kernel boot ID; monotonic and boottime values are only comparable within one boot |

## `start`

Written once when the probe starts.

| Field | Meaning |
|---|---|
| `version` | probe version |
| `interval` | sampling interval in seconds |
| `heartbeat` | interval for unchanged snapshots |
| `output` | output directory, or `stdout` |
| `pid`, `user`, `euid` | who started it |

## `snapshot`

A complete observation of all sessions in scope. Written when the start
reason applies, when anything in `changes` is non-empty, or every `heartbeat`
seconds regardless.

| Field | Meaning |
|---|---|
| `reason` | `start`, `change`, `periodic`, `heartbeat`, `resume` |
| `sessions` | map from session ID to a session object |
| `changes` | what changed since the previous snapshot (see below) |

A session object contains `id`, `uid`, `user`, `seat`, `tty`, `display`,
`remote`, `remote_host`, `service`, `type`, `klass`, `active`, `state`,
`idle_hint`, `idle_since_monotonic`, `locked_hint`, `leader`, plus the derived
`is_greeter` and `is_graphical`.

Derived flags are computed by the probe, not reported by logind:
`is_greeter` is true when the class is `greeter` or the user is a known
display manager account; `is_graphical` is true for `x11`, `wayland`, `mir`
or class `user`.

`changes` maps session ID to one of:

- `{"event": "appeared"}` — a session that was not there before;
- `{"event": "vanished"}` — a session that is gone;
- `{"event": "changed", "fields": {"<property>": {"from": …, "to": …}}}`.

Only meaningful properties trigger a change record: `user`, `uid`, `seat`,
`tty`, `display`, `remote`, `service`, `type`, `klass`, `active`, `state`,
`idle_hint`, `locked_hint`. Idle timestamps and session leader PIDs are
stored but churn without telling us anything about someone's screen time.

`state` is logind's session state (`active`, `online`, `closing`, …). It is
*not* a lock state. Whether the screen is locked is only ever reported by
`locked_hint`, which any process inside the session can change.

## `clock_gap`

Written when `CLOCK_BOOTTIME` advanced noticeably more than `CLOCK_MONOTONIC`,
i.e. the machine was suspended, or when the boot ID changed.

| Field | Meaning |
|---|---|
| `monotonic_delta`, `boottime_delta` | elapsed seconds on each clock |
| `suspend_seconds` | `boottime_delta - monotonic_delta`, floored at zero |
| `boot_changed` | the boot ID changed between the two samples |

Threshold is 0.5 s of unexplained boottime. Small negative or sub-second
differences are normal clock-reading noise.

## `error`

| Field | Meaning |
|---|---|
| `message` | what failed |
| `exception` | exception type and text, if any |
| `errors_so_far` | running count |

Errors are logged in full for the first 20 occurrences, then every 100th.
A machine without logind would otherwise fill the disk.

## `stop`

| Field | Meaning |
|---|---|
| `uptime` | seconds the probe ran |
| `records` | number of records written |
| `signal` | how it was asked to stop, or `shutdown` |

## Reading the data

```bash
# every lock/unlock transition
jq -c 'select(.kind=="snapshot") | .changes | to_entries[] | select(.value.fields.locked_hint) | {session: .key, to: .value.fields.locked_hint.to}' \
  /var/log/screentime-probe/probe-*.jsonl

# sessions that were active while reporting a locked screen
jq -c 'select(.kind=="snapshot") | .sessions | to_entries[] | select(.value.active and .value.locked_hint) | .value.id' \
  /var/log/screentime-probe/probe-*.jsonl

# total suspend time observed
jq -s 'map(select(.kind=="clock_gap") | .suspend_seconds) | add // 0' \
  /var/log/screentime-probe/probe-*.jsonl

## Summarising a run

`tools/probe-summary.py` reads these files and reports the measurements H1-H5
from the test plan: lock durations, cycles per day, suspends, cases where
consumption is unclear under an assumed lease length, and volume. It reads
only and is not part of the installed package.

```bash
tools/probe-summary.py /var/log/screentime-probe/probe-*.jsonl
tools/probe-summary.py --json --assume-lease 60 probe-20261206.jsonl | jq .days
```

Days in which the probe ran for less than 20 hours are listed at the end of
the report. A gap in the data is not an absence of screen time, and the tool
refuses to pretend otherwise.
