# Documentation

Start with the [project README](../README.md) and the [parent portal guide](../web/README.md).
The manual [setup checklist](setup.md) and some other guides describe earlier
development stages; check the current changelog before using them on a live system.

## Setting up

- [setup.md](setup.md) — repository, broker, certificates, server, first
  account, client, and what usually breaks.
- [../web/README.md](../web/README.md) — standalone parent web interface (development preview).

## How it works

- [deployment.md](deployment.md) — the deployment as a whole, and the
  alternatives that were not chosen.
- [client-runtime.md](client-runtime.md) — event-driven Linux client and rollout checks.
- [desktop-i18n.md](desktop-i18n.md) — desktop language selection and acceptance tests.
- [unlimited.md](unlimited.md) — per-child unlimited usage and mode changes.
- [ledger.md](ledger.md) — the time account: credits, leases, idempotency.
- [wire.md](wire.md) — topics, envelopes, and why deadlines travel as
  durations.
- [adr/](adr/) — every decision, with its rejected alternatives.

## Measuring

- [server-apparmor.md](server-apparmor.md) — authority confinement, initially in complain mode.

- [server-profiling.md](server-profiling.md) — aggregate live timings and isolated synthetic server benchmark.

- [service.md](service.md) — running the probe as a systemd service.
- [probe-format.md](probe-format.md) — the JSON Lines record schema.
- [probe-findings.md](probe-findings.md) — what the probe runs showed.

## Working on it

- [testplan-0.1.md](testplan-0.1.md) — the Gate 0.1 checklist for a test VM.

The specification is [../DESIGN.md](../DESIGN.md) (German, draft). Both this
index and the specification ship in the package, under
`/usr/share/doc/screentime/`.
