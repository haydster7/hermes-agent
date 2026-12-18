"""A parked MCP server that a sign-in or reload has reconnected counts as connected at once.

``_park_reason`` is cleared only when the revived session is proven by its first keepalive (up to three
minutes for HTTP). Until then a reload's not-connected check read the stale stamp and refused with
``mcp_servers_unavailable: did not connect: <srv>`` for a server that was live and serving its tools,
typically right after the user finished signing in to it.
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
from tools.mcp.manager import mcp_reload_outcome, mcp_servers_not_connected, register_mcp_servers
from tools.mcp.runtime import reconnect_mcp_server
from tools.registry import registry


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def test_revived_server_is_connected_before_its_first_keepalive(hermes_home) -> None:
    with RunningFakeHttpMcpServer() as srv:
        cfg = {"url": srv.url, "trust": "full"}
        hermes_home.write_config({"mcp_servers": {"notes": cfg}})
        assert register_mcp_servers({"notes": cfg})
        _key, task = get_server_entry("notes")
        force_park_http_server("notes", task)
        assert mcp_servers_not_connected() == ["notes"]

        assert reconnect_mcp_server("notes")  # what a finished sign-in does (reconnect_live)
        wait_until(lambda: task.session is not None and registry.get_entry("mcp__notes__read_item") is not None,
                   timeout=10.0, what="notes revived")

        assert task._park_reason is not None, "precondition: the first keepalive has not run yet"
        assert mcp_servers_not_connected() == []
        assert mcp_reload_outcome() == (["notes"], [])
