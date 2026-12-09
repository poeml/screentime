# Documentation

New here? Read **[setup.md](setup.md)** — the ordered checklist. Everything
else explains *why*, and is best read with a working installation in front of
you.

## Setting up

- [setup.md](setup.md) — repository, broker, certificates, server, first
  account, client, and what usually breaks.
- [home-assistant.md](home-assistant.md) — the parents' dashboard: sensors
  from the retained state topic, a ready-made dashboard, automations.

- [../web/README.md](../web/README.md) — standalone parent web interface (development preview).

## How it works

- [deployment.md](deployment.md) — the deployment as a whole, and the
  alternatives that were not chosen.
- [client-runtime.md](client-runtime.md) — event-driven Linux client and rollout checks.
- [ledger.md](ledger.md) — the time account: credits, leases, idempotency.
- [wire.md](wire.md) — topics, envelopes, and why deadlines travel as
  durations.
- [adr/](adr/) — every decision, with its rejected alternatives.

## Measuring

- [service.md](service.md) — running the probe as a systemd service.
- [probe-format.md](probe-format.md) — the JSON Lines record schema.
- [probe-findings.md](probe-findings.md) — what the probe runs showed.

## Working on it

- [testplan-0.1.md](testplan-0.1.md) — the Gate 0.1 checklist for a test VM.

The specification is [../DESIGN.md](../DESIGN.md) (German, draft). Both this
index and the specification ship in the package, under
`/usr/share/doc/screentime/`.
