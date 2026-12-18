"""Every cold probe on the shared MCP loop holds it until it finishes.

``hermes tools`` lists each server's tools through ``probe_mcp_server_tools``, which connects every
enabled server on the shared loop without registering them. A standalone probe
(``_probe_single_server``, behind ``POST /api/mcp/servers/<name>/test``) that finished while that
listing was still connecting ran the idle stop, saw no registered or connecting servers, and
drained the loop: the listing came back empty.
"""
from __future__ import annotations

import asyncio
import threading
import types

import pytest

from tests.tools.mcp.fixtures import reset_mcp_state
from tools.mcp import manager as mcp_manager
from tools.mcp import transport as mcp_transport
from tools.mcp.models import get_runtime_store


class _FakeServer:
    def __init__(self) -> None:
        self.initialize_result = None
        self.session = None
        self._tools = [types.SimpleNamespace(name="list_things", description="lists things")]

    async def shutdown(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def test_standalone_probe_finishing_does_not_drain_a_listing_in_flight(monkeypatch) -> None:
    from hermes_cli.mcp_config import _probe_single_server

    monkeypatch.setattr(mcp_transport, "_load_mcp_config", lambda: {"listed": {"url": "http://127.0.0.1:9/mcp"}})
    monkeypatch.setattr(mcp_manager._conn, "_ensure_mcp_sdk", lambda: True)
    listing_connecting = threading.Event()
    probe_done = threading.Event()

    async def connect(name, config):
        if name == "listed":
            listing_connecting.set()
            await asyncio.to_thread(probe_done.wait, 10)
        return _FakeServer()

    monkeypatch.setattr(mcp_manager, "_connect_server", connect)
    listing: dict = {}
    thread = threading.Thread(target=lambda: listing.update(mcp_manager.probe_mcp_server_tools()), daemon=True)
    thread.start()
    assert listing_connecting.wait(10)
    try:
        assert _probe_single_server("probed", {"url": "http://127.0.0.1:9/mcp"})
    finally:
        probe_done.set()
    thread.join(15)

    assert listing == {"listed": [("list_things", "lists things")]}
    assert get_runtime_store().loop is None, "the last probe out still stops the idle loop"
