# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from screentime.downtime import seconds_until_downtime
from screentime.store import Store, LeaseConflict, DowntimeConflict
from screentime.protocol import LeaseKeeper
from test_protocol import FakeClock


def remaining(wall, start=22*60, end=8*60):
    return seconds_until_downtime(wall, start, end, "Europe/Berlin")


def test_midnight_and_boundaries():
    assert remaining("2026-12-16T20:59:30Z") == 30
    assert remaining("2026-12-16T21:00:00Z") == 0
    assert remaining("2026-12-17T03:00:00Z") == 0
    assert remaining("2026-12-17T07:00:00Z") == 14*3600
    assert remaining("2026-12-17T10:00:00Z", 9*60, 12*60) == 0


def test_dst_spring_and_autumn():
    assert remaining("2026-03-29T00:59:30Z", 150, 240) == 30
    assert remaining("2026-03-29T01:00:00Z", 150, 240) == 0
    assert remaining("2026-10-25T00:45:00Z", 120, 150) == 0
    assert remaining("2026-10-25T01:15:00Z", 120, 150) == 0
    assert remaining("2026-10-25T01:30:00Z", 120, 150) > 0


@pytest.fixture
def setup():
    with Store() as store:
        store.migrate()
        store.add_child("child", "ada", "Ada")
        store.add_device("dev", "laptop", "Laptop")
        store.authorise("auth", "laptop", "ada")
        store.credit("credit", "ada", 3600, "test", "2026-12-16T20:00:00Z")
        clock = FakeClock(wall="2026-12-16T20:59:30Z")
        keeper = LeaseKeeper(store, clock, ttl=300)
        yield store, clock, keeper


def test_cap_and_deny_and_resume(setup):
    store, clock, keeper = setup
    store.set_downtime("schedule", "ada", 1320, 480)
    lease = keeper.keep_alive("grant", "ada", "laptop", "s1")
    assert lease.reserved_seconds == 30
    assert lease.reason == "downtime"
    clock.advance(30)
    clock.wall = "2026-12-16T21:00:00Z"
    keeper.sweep()
    assert keeper.keep_alive("night", "ada", "laptop", "s2").should_lock
    assert store.balance("ada").available == 3570
    clock.advance(10*3600)
    clock.wall = "2026-12-17T07:00:00Z"
    assert keeper.keep_alive("morning", "ada", "laptop", "s3").action == "granted"


def test_renewal_caps_at_start(setup):
    store, clock, keeper = setup
    clock.wall = "2026-12-16T20:54:00Z"
    store.set_downtime("schedule", "ada", 1320, 480)
    first = keeper.keep_alive("grant", "ada", "laptop", "s1")
    clock.advance(250)
    clock.wall = "2026-12-16T20:58:10Z"
    second = keeper.keep_alive("renew", "ada", "laptop", "s1")
    assert second.deadline_boottime == first.deadline_boottime + 60
    assert second.reserved_seconds == 360
    assert second.reason == "downtime"


def test_cannot_change_existing_offline_permission(setup):
    store, clock, keeper = setup
    keeper.keep_alive("grant", "ada", "laptop", "s1")
    with pytest.raises(LeaseConflict):
        store.set_downtime("schedule", "ada", 1320, 480,
                           now_boottime=clock.boottime(), recorded_at=clock.realtime())
    assert store.downtime("ada") is None


def test_unlimited_cannot_bypass_downtime(setup):
    store, clock, keeper = setup
    store._conn.execute("UPDATE children SET unlimited=1 WHERE child_id='ada'")
    store.set_downtime("schedule", "ada", 1320, 480)
    assert keeper.keep_alive("grant", "ada", "laptop", "s1").reserved_seconds == 30
    clock.advance(30)
    clock.wall = "2026-12-16T21:00:00Z"
    assert keeper.keep_alive("night", "ada", "laptop", "s2").should_lock
    assert store.balance("ada").available == 3600


def test_disable_remembers_boundaries_and_disables_enforcement(setup):
    store, clock, keeper = setup
    store.set_downtime("schedule", "ada", 1317, 485)
    store.set_downtime("off", "ada", None, None)
    assert store.downtime("ada") is None
    assert tuple(store.downtime_settings("ada")) == (1317, 485, "Europe/Berlin", 0)
    assert store.downtime_remaining("ada", "2026-12-16T22:00:00Z") is None
    store.set_downtime("draft", "ada", 1325, 490, enabled=False)
    assert tuple(store.downtime_settings("ada")) == (1325, 490, "Europe/Berlin", 0)
    store.set_downtime("on", "ada", 1325, 490, enabled=True)
    assert store.downtime_remaining("ada", "2026-12-16T22:00:00Z") == 0


def test_reenabling_downtime_with_live_lease_is_refused(setup):
    store, clock, keeper = setup
    store.set_downtime("draft", "ada", 1320, 480, enabled=False)
    keeper.keep_alive("grant", "ada", "laptop", "s1")
    with pytest.raises(LeaseConflict):
        store.set_downtime("on", "ada", 1320, 480, enabled=True,
                           now_boottime=clock.boottime(), recorded_at=clock.realtime())
    assert store.downtime("ada") is None


def test_schema_10_migration_preserves_active_schedule(tmp_path):
    path = str(tmp_path / "ledger.db")
    with Store(path) as store:
        store.migrate()
        store.add_child("child", "ada", "Ada")
        store.set_downtime("schedule", "ada", 1323, 480)
        store._conn.execute("ALTER TABLE downtime DROP COLUMN enabled")
        store._conn.execute("PRAGMA user_version=10")
    with Store(path) as store:
        assert store.migrate() == 11
        assert tuple(store.downtime_settings("ada")) == (1323, 480, "Europe/Berlin", 1)
        store.set_downtime("off", "ada", None, None)
    with Store(path) as store:
        assert tuple(store.downtime_settings("ada")) == (1323, 480, "Europe/Berlin", 0)


def test_schedule_change_accepts_grant_ending_at_downtime_boundary(setup):
    store, clock, keeper = setup
    clock.wall = "2026-12-16T20:55:00Z"
    grant = keeper.keep_alive("grant", "ada", "laptop", "s1")
    now = dict(now_boottime=clock.boottime(), recorded_at=clock.realtime())
    store.set_downtime("on", "ada", 1320, 480, **now)
    assert store.downtime("ada")[0] == 1320
    assert store.lease(grant.lease_id).deadline_boottime == grant.deadline_boottime
    store.set_downtime("later", "ada", 1380, 480, **now)
    assert store.downtime("ada")[0] == 1380
    assert store.downtime("ada")[1] == 480
    with pytest.raises(DowntimeConflict):
        store.set_downtime("earlier", "ada", 1319, 480, **now)
    assert store.downtime("ada")[0] == 1380
    store.set_downtime("off", "ada", 1319, 480, enabled=False, **now)
    assert store.downtime("ada") is None
    assert store.balance("ada").reserved == grant.reserved_seconds


def test_new_downtime_uses_latest_expiry_including_unlimited(setup):
    store, clock, keeper = setup
    clock.wall = "2026-12-16T20:55:00Z"
    store._conn.execute("UPDATE children SET unlimited=1 WHERE child_id='ada'")
    store.add_device("dev2", "pc2", "Second PC")
    store.authorise("auth2", "pc2", "ada")
    keeper.keep_alive("grant", "ada", "laptop", "s1")
    store.grant_lease("grant2", "lease2", "ada", "pc2", "s2", 600,
                      clock.boottime() + 600, clock.realtime())
    with pytest.raises(DowntimeConflict):
        store.set_downtime("schedule", "ada", 1320, 480,
                           now_boottime=clock.boottime(), recorded_at=clock.realtime())
    assert store.downtime("ada") is None
    clock.advance(600)
    clock.wall = "2026-12-16T21:05:00Z"
    # Expired but not yet reconciled permissions cannot authorize further use.
    store.set_downtime("schedule", "ada", 1320, 480,
                       now_boottime=clock.boottime(), recorded_at=clock.realtime())
    assert store.downtime_remaining("ada", clock.realtime()) == 0


def test_without_clock_readings_conflicting_change_fails_closed(setup):
    store, clock, keeper = setup
    keeper.keep_alive("grant", "ada", "laptop", "s1")
    with pytest.raises(DowntimeConflict):
        store.set_downtime("schedule", "ada", 1380, 480)
