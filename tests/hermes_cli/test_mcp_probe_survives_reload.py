"""A connection probe cancelled by a concurrent MCP reload retries instead of escaping as an HTTP 500.

``reload.mcp`` runs a wildcard ``shutdown_mcp_servers()``, whose ``_stop_mcp_loop`` cancels every
task on the shared MCP loop. Desktop tests a server (``POST /api/mcp/servers/<name>/test``) while
the same install or toggle reloads MCP, so a probe still connecting was cancelled. Its empty
``concurrent.futures.CancelledError`` crossed ``asyncio.to_thread`` as an ``asyncio.CancelledError``,
the route's ``except Exception`` missed it, and Starlette answered 500 "No response returned".

The real loop, probe, shutdown and route run here; only the network connect is faked.
"""
from __future__ import annotations

import asyncio
import threading
import types

import pytest

from tests.tools.mcp.fixtures import reset_mcp_state
from tools.mcp import manager as mcp_manager
from tools.mcp.runtime import shutdown_mcp_servers


class _FakeServer:
    def __init__(self) -> None:
        self.initialize_result = None
        self.session = None
        self._tools = [types.SimpleNamespace(name="resolve_library_id", description="a tool")]

    async def shutdown(self) -> None:
        await asyncio.sleep(0)  # a cancel point, like a real session close


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


@pytest.fixture
def stalled_connects(monkeypatch):
    """The first *n* connects stall until a reload cancels them; later ones answer at once."""
    state = {"stall": 0, "calls": 0}
    connecting = threading.Event()

    async def connect(name, config):
        state["calls"] += 1
        if state["calls"] <= state["stall"]:
            connecting.set()
            await asyncio.Event().wait()  # still connecting when the reload lands
        return _FakeServer()

    monkeypatch.setattr(mcp_manager, "_connect_server", connect)

    def arm(stall: int, reloads: int) -> threading.Thread:
        state["stall"] = stall

        def reload_when_connecting() -> None:
            for _ in range(reloads):
                assert connecting.wait(10)
                connecting.clear()
                shutdown_mcp_servers()

        thread = threading.Thread(target=reload_when_connecting, daemon=True)
        thread.start()
        return thread

    return arm, state


def test_probe_cancelled_by_a_reload_retries_and_returns_the_tools(stalled_connects) -> None:
    from hermes_cli.mcp_config import _probe_single_server

    arm, state = stalled_connects
    reloader = arm(stall=1, reloads=1)
    tools = _probe_single_server("context7", {"url": "http://127.0.0.1:9/mcp"})
    reloader.join(10)

    assert tools == [("resolve_library_id", "a tool")]
    assert state["calls"] == 2


def test_probe_cancelled_twice_raises_an_ordinary_exception(stalled_connects) -> None:
    import concurrent.futures

    from hermes_cli.mcp_config import _probe_single_server

    arm, state = stalled_connects
    reloader = arm(stall=2, reloads=2)
    with pytest.raises(Exception, match="interrupted by an MCP reload") as info:
        _probe_single_server("context7", {"url": "http://127.0.0.1:9/mcp"})
    reloader.join(10)

    assert not isinstance(info.value, (asyncio.CancelledError, concurrent.futures.CancelledError))
    assert state["calls"] == 2


@pytest.mark.parametrize(("auth", "tokens_on_disk"), [("oauth", False), ("oauth", True), ("OAuth ", False)])
def test_probe_that_may_open_a_sign_in_is_not_retried(stalled_connects, monkeypatch, auth, tokens_on_disk) -> None:
    """A retry could open a second browser consent for one click. A token file on disk does not rule
    that out (it may hold an expired token whose refresh fails), and ``auth`` is matched the way the
    transport matches it."""
    from hermes_cli import mcp_config
    from hermes_cli.mcp_config import _probe_single_server
    from tools.mcp.auth.flows import force_interactive_oauth

    monkeypatch.setattr(mcp_config, "_oauth_tokens_present", lambda name: tokens_on_disk)
    arm, state = stalled_connects
    reloader = arm(stall=2, reloads=1)
    with force_interactive_oauth(), pytest.raises(Exception, match="interrupted by an MCP reload"):
        _probe_single_server("hugging_face", {"url": "http://127.0.0.1:9/mcp", "auth": auth})
    reloader.join(10)

    assert state["calls"] == 1


def test_background_oauth_probe_with_saved_tokens_still_retries(stalled_connects, monkeypatch) -> None:
    """Where no sign-in can start (the dashboard's status probe), a retry only reuses saved tokens."""
    from hermes_cli import mcp_config
    from hermes_cli.mcp_config import _probe_single_server

    monkeypatch.setattr(mcp_config, "_oauth_tokens_present", lambda name: True)
    arm, state = stalled_connects
    reloader = arm(stall=1, reloads=1)
    tools = _probe_single_server("linear", {"url": "http://127.0.0.1:9/mcp", "auth": "oauth"})
    reloader.join(10)

    assert tools == [("resolve_library_id", "a tool")]
    assert state["calls"] == 2


def test_dashboard_test_route_answers_instead_of_500(stalled_connects, monkeypatch) -> None:
    from starlette.testclient import TestClient

    from hermes_cli import mcp_config
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    servers = {"context7": {"url": "http://127.0.0.1:9/mcp"}}
    monkeypatch.setattr(mcp_config, "_get_mcp_servers", lambda: servers)
    arm, state = stalled_connects
    reloader = arm(stall=1, reloads=1)

    client = TestClient(app, raise_server_exceptions=False)
    client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    resp = client.post("/api/mcp/servers/context7/test", params={"refresh": "true"})
    reloader.join(10)

    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    assert [t["name"] for t in resp.json()["tools"]] == ["resolve_library_id"]
    assert state["calls"] == 2
