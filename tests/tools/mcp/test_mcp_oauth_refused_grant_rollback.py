"""A failed or cancelled MCP sign-in does not put back a grant the authorization server already refused.

Every sign-in snapshots the server's OAuth files, removes them, and restores the snapshot when the attempt
fails or is cancelled (``probe_with_rollback``), so a working grant survives a failed re-auth. When the
saved access token had expired and the token endpoint answered its refresh token with ``invalid_grant``,
that restore brought the dead pair back, the next connect replayed it, failed the same way and asked for a
browser again: pressing Authenticate and closing the tab looked like it did nothing.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

pytest.importorskip("mcp.client.auth.oauth2")
from mcp.client.auth import oauth2 as sdk_oauth2
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken

from tests.tools.mcp.fixtures import reset_mcp_state
from tools.mcp.auth import force_interactive_oauth
from tools.mcp.auth.coordinator import MCPOAuthManager, prepare_oauth_config

URL = "https://notes.example/mcp"
AS = "https://notes.example"


@pytest.fixture(autouse=True)
def _clean_mcp(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    with reset_mcp_state():
        yield


def _saved_grant(*, expired: bool = True):
    """What an old sign-in left on disk: client, metadata and a token pair."""
    _cfg, storage = prepare_oauth_config("notes", URL, {})
    asyncio.run(storage.set_client_info(OAuthClientInformationFull(
        client_id="c1", redirect_uris=["http://127.0.0.1:1/callback"], token_endpoint_auth_method="none")))
    storage.save_oauth_metadata(OAuthMetadata(
        issuer=AS, authorization_endpoint=f"{AS}/authorize", token_endpoint=f"{AS}/token",
        response_types_supported=["code"]), server=None)
    asyncio.run(storage.set_tokens(OAuthToken(
        access_token="A-old", token_type="Bearer", expires_in=3600, refresh_token="R-old")))
    if expired:
        path = storage._tokens_path()
        path.write_text(json.dumps({**json.loads(path.read_text()), "expires_at": time.time() - 86400}))
    return storage


def _refresh_answered(status: int, body: bytes) -> None:
    """One request through the real provider: it refreshes the stored token and the token endpoint
    answers *status* / *body*."""
    httpx2 = sdk_oauth2.httpx2
    with force_interactive_oauth():
        provider = MCPOAuthManager().get_or_build_provider("notes", URL, {})

    async def run():
        flow = provider.async_auth_flow(httpx2.Request("POST", URL))
        refresh = await flow.__anext__()
        assert refresh.url == f"{AS}/token" and b"grant_type=refresh_token" in refresh.content
        await flow.asend(httpx2.Response(status, content=body, request=refresh))
        await flow.aclose()

    asyncio.run(run())


def _failed_sign_in(storage) -> None:
    """What ``probe_with_rollback`` does around a sign-in that fails or is cancelled."""
    backup = storage.snapshot()
    storage.remove()
    storage.restore(backup)


INVALID_GRANT = b'{"error":"invalid_grant"}'


@pytest.mark.parametrize("status", [400, 401, 403])
def test_failed_sign_in_does_not_restore_a_refused_grant(status):
    storage = _saved_grant()
    _refresh_answered(status, INVALID_GRANT)

    _failed_sign_in(storage)

    assert not storage._tokens_path().exists(), "the refused grant came back for the next connect to replay"
    assert storage._client_info_path().exists() and storage._meta_path().exists()


@pytest.mark.parametrize("status, body", [
    (400, b'{"error":"invalid_client"}'),  # a client problem, not a verdict on the grant
    (403, b"<html>Request blocked</html>"),  # a proxy page, not the issuer
    (429, b'{"error":"slow_down"}'),
    (503, b"upstream down"),
])
def test_failed_sign_in_keeps_a_grant_the_server_did_not_refuse(status, body):
    storage = _saved_grant()
    _refresh_answered(status, body)

    _failed_sign_in(storage)

    assert json.loads(storage._tokens_path().read_text())["refresh_token"] == "R-old"


def test_refused_refresh_token_is_dropped_but_a_live_access_token_is_kept():
    storage = _saved_grant()
    _refresh_answered(400, INVALID_GRANT)
    path = storage._tokens_path()
    path.write_text(json.dumps({**json.loads(path.read_text()), "expires_at": time.time() + 600}))

    _failed_sign_in(storage)

    restored = json.loads(path.read_text())
    assert restored["access_token"] == "A-old" and "refresh_token" not in restored


def test_a_new_grant_clears_the_refusal():
    storage = _saved_grant()
    _refresh_answered(400, INVALID_GRANT)
    asyncio.run(storage.set_tokens(OAuthToken(
        access_token="A-new", token_type="Bearer", expires_in=3600, refresh_token="R-old")))  # server reissued it

    _failed_sign_in(storage)

    assert json.loads(storage._tokens_path().read_text())["refresh_token"] == "R-old"


def test_failed_sign_in_end_to_end_through_probe_with_rollback(monkeypatch):
    from tools.connectors import mcp_oauth as connectors
    from tools.mcp.auth.flows import DashboardOAuthFlow

    storage = _saved_grant()
    _refresh_answered(400, INVALID_GRANT)

    def closed_tab(*_a, **_k):
        raise RuntimeError("OAuth flow already ended: cancelled by user")

    monkeypatch.setattr("hermes_cli.mcp_config._probe_single_server", closed_tab)
    home = str(storage._tokens_path().parent.parent)
    flow = DashboardOAuthFlow(flow_id="f1", server_name="notes", hermes_home=home, redirect_uri="")
    with pytest.raises(RuntimeError, match="cancelled by user"):
        connectors.probe_with_rollback("notes", {"url": URL, "auth": "oauth"}, home, flow, False)

    assert not storage._tokens_path().exists()
