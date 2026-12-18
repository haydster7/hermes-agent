"""MCP servers that dropped while the host slept reconnect shortly after it wakes.

Connects attempted during or just after a sleep (a macOS dark wake without network, a credential
helper not ready yet) fail and park, and the parked self-probe backs off toward an hour, so those
servers stayed down for up to an hour after the lid opened unless the user reloaded by hand.
"""

from __future__ import annotations

import pytest

from tests.tools.mcp.fixtures import (
    RunningFakeHttpMcpServer,
    force_park_http_server,
    get_server_entry,
    reset_mcp_state,
)
from tests.waiting import wait_until
from tools.mcp.manager import register_mcp_servers
from tools.mcp.models import get_runtime_store
from tools.registry import registry


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


class _Clocks:
    def __init__(self):
        self.wall, self.mono = 1_000_000.0, 50.0

    def awake(self, seconds):
        self.wall += seconds
        self.mono += seconds

    def asleep(self, seconds):  # macOS and Linux stop the monotonic clock
        self.wall += seconds


def test_wake_watch_reconnects_once_two_minutes_after_the_last_wake():
    from gateway.run_profile_reconcile import WakeWatch

    clocks, fired = _Clocks(), []
    tick = WakeWatch(lambda: fired.append(clocks.mono), wall=lambda: clocks.wall, mono=lambda: clocks.mono).tick
    for step in (60, 60, 60):
        clocks.awake(step)
        tick()
    assert fired == [], "no sleep, no reconnect"

    clocks.asleep(900)  # a dark wake ...
    tick()
    clocks.awake(45)
    tick()
    clocks.asleep(3600)  # ... then back to sleep, then the real wake
    tick()
    assert fired == [], "never at the wake itself: the network may not be back"
    clocks.awake(60)
    tick()
    clocks.awake(60)
    tick()
    assert len(fired) == 1, "one reconnect for the run of wakes"
    clocks.awake(600)
    tick()
    assert len(fired) == 1


def test_the_mcp_reconcile_chore_runs_the_wake_recovery(monkeypatch):
    from gateway import run_profile_reconcile

    clocks, woke = _Clocks(), []
    monkeypatch.setattr(run_profile_reconcile.time, "time", lambda: clocks.wall)
    monkeypatch.setattr(run_profile_reconcile.time, "monotonic", lambda: clocks.mono)
    monkeypatch.setattr(run_profile_reconcile, "_reconnect_mcp_after_wake", lambda runner: woke.append(runner))
    monkeypatch.setattr(run_profile_reconcile, "_for_each_served_profile", lambda runner, body: None)
    chore = run_profile_reconcile._mcp_config_reconciler("runner")

    clocks.asleep(1800)
    chore()
    clocks.awake(120)
    chore()

    assert woke == ["runner"]


def test_wake_revives_a_server_parked_in_long_backoff_and_clears_cooldowns():
    from tools.mcp.manager import reconnect_parked_after_wake

    with RunningFakeHttpMcpServer() as srv:
        assert register_mcp_servers({"notes": {"url": srv.url, "trust": "full"}})
        _key, task = get_server_entry("notes")
        force_park_http_server("notes", task)
        task._parked_probe_failures = 8  # the self-probe is now an hour away
        store = get_runtime_store()
        store.connect_failures["never-connected"], store.connect_retry_after["never-connected"] = 3, 9e18

        assert reconnect_parked_after_wake() == ["notes"]

        wait_until(lambda: task.session is not None and registry.get_entry("mcp__notes__read_item") is not None,
                   timeout=10.0, what="notes reconnected after the wake")
        assert not store.connect_failures and not store.connect_retry_after
