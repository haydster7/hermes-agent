"""A server whose connect succeeded but whose tool registration raised must be retried.

Seen after an in-place update: the gateway connected every MCP server, then registering their tools
raised ``ModuleNotFoundError`` because the source tree was still being replaced. Each server stayed
in the runtime store as a live session with zero tools, which every retry path
(``_select_new_servers``, ``_unregistered``) treats as known, so its tools never came back until
a restart.
"""
from __future__ import annotations

import pytest

from tests.tools.mcp.fixtures import RunningFakeHttpMcpServer, reset_mcp_state
from tools.mcp import handlers as mcp_handlers
from tools.mcp import manager as mcp_manager
from tools.mcp.manager import register_mcp_servers
from tools.mcp.models import get_runtime_store
from tools.registry import registry


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def _fail_first_registration(monkeypatch) -> list[str]:
    real = mcp_handlers._register_server_tools
    calls: list[str] = []

    def register(name, server, config):
        calls.append(name)
        if len(calls) == 1:
            raise ModuleNotFoundError("No module named 'tools.mcp.schema'")
        return real(name, server, config)

    monkeypatch.setattr(mcp_handlers, "_register_server_tools", register)
    return calls


def test_failed_registration_leaves_no_toolless_server_behind(monkeypatch) -> None:
    _fail_first_registration(monkeypatch)
    with RunningFakeHttpMcpServer() as srv:
        register_mcp_servers({"flaky": {"url": srv.url, "trust": "full"}})

        store = get_runtime_store()
        with store.lock:
            names = {k[1] if isinstance(k, tuple) else k for k in store.servers}
        assert "flaky" not in names, "a connected server with no registered tools is never retried"
        assert registry.get_entry("mcp__flaky__read_item") is None
        assert mcp_manager._unregistered({"flaky"}, None) == {"flaky"}
        assert mcp_manager._connect_cooldown_active("flaky"), "recorded as a failed connect with a backoff"


def test_failed_registration_is_retried_once_the_cooldown_lapses(monkeypatch) -> None:
    calls = _fail_first_registration(monkeypatch)
    with RunningFakeHttpMcpServer() as srv:
        servers = {"flaky": {"url": srv.url, "trust": "full"}}
        register_mcp_servers(servers)
        assert registry.get_entry("mcp__flaky__read_item") is None

        store = get_runtime_store()
        with store.lock:
            store.connect_retry_after.clear()
        register_mcp_servers(servers)

        assert calls == ["flaky", "flaky"]
        assert registry.get_entry("mcp__flaky__read_item") is not None
