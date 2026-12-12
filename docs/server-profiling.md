# Server profiling and capacity planning

## Live aggregate metrics

The server emits one JSON log record per interval (default 60 seconds).
Set `metrics_interval = 0` under `[screentime]` in server.toml to disable
instrumentation; 5–3600 seconds selects an interval. Restart the server to
change this setting; plan a suitable maintenance window.

```sh
journalctl -u screentime-server -o cat --since '10 minutes ago' | grep 'server_metrics '
```

Per operation type the record contains counts, rate, approximate histogram
percentiles (upper bucket bounds), mean and maximum for lock wait, handling
and total. Errors count uncaught exceptions, not ordinary policy refusals.
Metrics include the sweep and web RPCs; no account IDs or payloads are
included. Timings are process-local, not client-to-client or MQTT round-trip
latencies. A quiet server still reports its periodic sweep.

## Isolated benchmark

From a Debian package, install `screentime-loadtest` and run
`screentime-loadtest`; the `python3 -m screentime.loadtest` form below is the
equivalent and needs that package too. It never contacts a real broker.

The following command creates a new temporary WAL database, seeds synthetic
accounts, exercises the real Server, wire messages and Store, verifies final
balances and ledger invariants, then removes the database. It cannot connect
to the live broker or accept a real database path.

```sh
python3 -m screentime.loadtest --clients 1000 --active-ratio .3 --locked-ratio .2 --duration 1800 --poll 5
python3 -m screentime.loadtest --clients 1000 --active-ratio .3 --locked-ratio .2 --duration 1800 --poll 30
python3 -m screentime.loadtest --clients 100 --duration 1800 --history 1000 --profile
```

Use PYTHONPATH=src when running from a checkout. Duration is simulated time;
there is no real-time throttling. Setup time is reported separately. History
is the number of synthetic credit/debit pairs per account. The optional
cProfile output is a cumulative function-level profile of the processing
phase; its instrumentation adds overhead. Compare runs with identical
parameters, hardware and profiling setting. Avoid running large benchmarks
on a busy production machine.

The benchmark covers initial grants, renewal, access checks, durable final
usage and sweeps. It deliberately omits network/TLS, concurrent arrivals,
browser requests, real desktop sessions, reconnection storms and server
crashes. Its throughput is an application/database microbenchmark, not a
claim about connected-client capacity. A separate real-broker test is needed.

## Reduced idle polling

After a confirmed negative access response (no credit or paused), an idle
denied client waits 30–35 seconds before checking again. Other states retain
the five-second checks. A credit/resume hint or newly active session wakes
the check immediately. Positive replies still have their original short
validity; a hint never substitutes for an actual lease.

## Next measurements

Compare five-second and thirty-second workloads, test increasing account
history, and inspect live timing/lock contention. Measure MQTT/TLS separately
with a disposable broker, CA and devices before considering database schema
changes, parallel workers or a PostgreSQL ledger.
