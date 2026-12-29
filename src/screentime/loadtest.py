# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated synthetic server benchmark; never uses a real broker or ledger."""
import argparse
import cProfile
import heapq
import json
import pstats
import random
import tempfile
from pathlib import Path
from time import perf_counter
from datetime import datetime, timezone

from . import wire
from .server import Server
from .server_metrics import ServerMetrics
from .store import Store

class Clock:
    def __init__(self):
        self.now = 0.0

    def boottime(self):
        return self.now

    def monotonic(self):
        return self.now

    def realtime(self):
        return datetime.fromtimestamp(1800000000 + self.now, timezone.utc).isoformat()

class Broker:
    def __init__(self):
        self.last = None
        self.publications = 0

    def subscribe(self, topic, handler):
        pass

    def publish(self, topic, payload, retain=False):
        self.publications += 1
        # The benchmark is synchronous; retain only the last directed reply.
        if topic.endswith("/down"):
            self.last = wire.decode(payload)

def benchmark(clients=1000, active_ratio=.3, locked_ratio=.2, duration=600,
              poll=5, history=0, seed=1, profile=False):
    if (type(clients) is not int or clients < 1 or duration < 1 or poll < 1
            or not 0 <= active_ratio <= 1 or not 0 <= locked_ratio <= 1
            or active_ratio + locked_ratio > 1 or history < 0):
        raise ValueError("Invalid benchmark parameters")
    active = int(clients * active_ratio)
    locked = int(clients * locked_ratio)
    rng = random.Random(seed)
    clock = Clock()
    broker = Broker()
    metrics = ServerMetrics()
    stats = {"requests": 0, "unexpected_replies": 0}
    with tempfile.TemporaryDirectory(prefix="zeitfarm-loadtest-") as directory:
        path = Path(directory) / "ledger.db"
        with Store(str(path)) as store:
            store.migrate()
            setup_start = perf_counter()
            for i in range(clients):
                child, device = f"child-{i}", f"device-{i}"
                store.add_child(f"c/{i}", child, child)
                store.add_device(f"d/{i}", device, device)
                store.authorise(f"a/{i}", device, child, trusted_meter=True)
                for j in range(history):
                    store.credit(f"history/{i}/{j}/plus", child, 300, "synthetic", clock.realtime())
                    store.credit(f"history/{i}/{j}/minus", child, -300, "synthetic", clock.realtime())
                if i < active:
                    store.credit(f"budget/{i}", child, duration + 1800, "synthetic", clock.realtime())
            setup_s = perf_counter() - setup_start
            server = Server(store, clock, broker, metrics=metrics, web_commands=True)
            server.start()
            metrics.drain()
            broker.publications = 0
            queue = []
            leases = {}
            started = {}
            for i in range(active):
                heapq.heappush(queue, (rng.uniform(0, min(5, duration / 2)), i, "hello"))
            for i in range(active, active + locked):
                heapq.heappush(queue, (rng.uniform(0, min(poll, duration)), i, "access"))
            heapq.heappush(queue, (5, -1, "sweep"))
            profiler = cProfile.Profile() if profile else None
            if profiler:
                profiler.enable()
            real_start = perf_counter()

            def request(i, kind, **fields):
                stats["requests"] += 1
                op = f"load/{i}/{stats['requests']}"
                broker.last = None
                server.on_message(wire.topic_up(f"child-{i}", f"device-{i}"),
                                  wire.encode(wire.message(kind, op, **fields)))
                answer = broker.last
                if answer is None or answer["id"] != op:
                    stats["unexpected_replies"] += 1
                    return None
                return answer

            while queue:
                at, i, event = heapq.heappop(queue)
                if at >= duration:
                    break
                clock.now = at
                if event == "sweep":
                    server.sweep()
                    heapq.heappush(queue, (at + 5, -1, "sweep"))
                elif event == "access":
                    answer = request(i, wire.ACCESS_CHECK)
                    if answer and (answer["type"] != wire.ACCESS_STATUS or answer["possible"]):
                        stats["unexpected_replies"] += 1
                    heapq.heappush(queue, (at + poll, i, event))
                else:
                    fields = {"session": "synthetic", "durable_usage": True}
                    if event == "beat":
                        fields["lease"] = leases[i]
                    answer = request(i, wire.HELLO if event == "hello" else wire.BEAT, **fields)
                    if answer and answer["type"] == wire.LEASE and answer["action"] != wire.LOCK:
                        leases[i] = answer["lease"]
                        started.setdefault(i, at)
                        delay = max(1, answer["remaining_s"] - answer["chunk_s"] / 3)
                        heapq.heappush(queue, (at + delay + .01, i, "beat"))
                    elif answer:
                        stats["unexpected_replies"] += 1

            clock.now = duration
            for i, lease in leases.items():
                answer = request(i, wire.USAGE_FINAL, lease=lease, used_s=int(duration - started[i]))
                if answer and answer["type"] != wire.USAGE_ACK:
                    stats["unexpected_replies"] += 1
            server.sweep()
            elapsed = perf_counter() - real_start
            if profiler:
                profiler.disable()
                pstats.Stats(profiler).strip_dirs().sort_stats("cumulative").print_stats(25)
            timings = metrics.drain()
            problems = store.check_invariants()
            for i in range(clients):
                used = int(duration - started[i]) if i in started else 0
                balance = store.balance(f"child-{i}")
                expected_credit = history * 300 + (duration + 1800 if i < active else 0)
                if (balance.credited != expected_credit or balance.spent != history * 300 + used
                        or balance.reserved or (i < active and i not in started)):
                    problems.append(f"unexpected final balance: synthetic child {i}")
            sizes = sum(p.stat().st_size for p in Path(directory).glob("ledger.db*"))
            return {"clients": clients, "active": active, "locked": locked,
                    "simulated_seconds": duration, "poll_seconds": poll,
                    "history_pairs_per_child": history, "setup_seconds": round(setup_s, 3),
                    "processing_seconds": round(elapsed, 3), **stats,
                    "requests_per_wall_second": round(stats["requests"] / max(elapsed, 1e-9), 2),
                    "broker_publications": broker.publications, "sqlite_bytes": sizes,
                    "invariant_problems": problems, "timings": timings}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=1000)
    parser.add_argument("--active-ratio", type=float, default=.3)
    parser.add_argument("--locked-ratio", type=float, default=.2)
    parser.add_argument("--duration", type=int, default=600, help="simulated seconds, not wall time")
    parser.add_argument("--poll", type=int, default=5)
    parser.add_argument("--history", type=int, default=0, help="credit/debit pairs per account")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--profile", action="store_true", help="print cProfile cumulative hotspots")
    args = parser.parse_args(argv)
    try:
        report = benchmark(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return int(bool(report["unexpected_replies"] or report["invariant_problems"]))

if __name__ == "__main__":
    raise SystemExit(main())
