"""While a server's browser sign-in is running, a reload neither connects that server nor fails over it.

The sign-in holds the server's OAuth provider while it waits for the browser. A background connect of
the same server (``reload.mcp``'s reconcile, discovery, the explicit-reload wake) reused that provider
and waited on it for the whole connect timeout (60 s), past Desktop's 30 s request deadline, then
reported the server as "did not connect" and refused the reload. The sign-in reconnects the server
itself when it lands.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from tests.tools.mcp.fixtures import reset_mcp_state

DEAD = {"url": "http://127.0.0.1:9/mcp", "auth": "oauth", "connect_timeout": 2}


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


@pytest.fixture
def signing_in(hermes_home, monkeypatch):
    """``notes`` has a sign-in waiting for its browser callback, registered as connection cards and the
    gateway's ``mcp.servers.oauth.start`` register it."""
    from tools.connectors import mcp_oauth as connectors

    hermes_home.write_config({"approvals": {"mcp_reload_confirm": False}, "mcp_servers": {"notes": DEAD}})
    home = str(hermes_home.path.expanduser().resolve(strict=False))
    flow = SimpleNamespace(worker_done=False)
    monkeypatch.setattr(connectors, "_ACTIVE", {(home, "notes"): flow})
    return flow


def _reload(home):
    from gateway import session_ancillary

    runner = SimpleNamespace(config=SimpleNamespace(multiplex_profiles=False),
                             _mcp_reload_refresh_cached_agents=lambda *a: None)
    connection = SimpleNamespace(actor=SimpleNamespace(capabilities={"session:control"}),
                                 authority=SimpleNamespace(runner=runner, profile_id=str(home)))
    return asyncio.run(session_ancillary.reload_mcp(connection, SimpleNamespace(session_id=None), {"confirm": True}))


def test_reconcile_does_not_connect_a_server_mid_sign_in(signing_in):
    from tools.mcp.models import get_runtime_store
    from tools.mcp.runtime import reconcile_mcp_servers_with_config

    assert reconcile_mcp_servers_with_config()["added"] == []
    store = get_runtime_store()
    assert not store.connecting and not store.connect_errors and not store.servers


@pytest.mark.usefixtures("authority_cwd_in_tmp")
def test_reload_is_not_refused_for_a_server_mid_sign_in(hermes_home, signing_in):
    from persistence.core.errors import AuthorityRefusal

    result = _reload(hermes_home.path)
    assert result["status"] == "reloaded" and result["unavailable"] == ["notes"]

    signing_in.worker_done = True  # the sign-in ended without connecting it: now it did not connect
    with pytest.raises(AuthorityRefusal) as refused:
        _reload(hermes_home.path)
    assert refused.value.reason == "mcp_servers_unavailable"
