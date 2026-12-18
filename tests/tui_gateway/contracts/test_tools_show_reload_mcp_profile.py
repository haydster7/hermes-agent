"""``tools.show`` / ``reload.mcp`` declare the ``profile`` Desktop's session router sends.

Both verbs are served by the session owner (``gateway/session_ancillary.show_tools`` /
``.reload_mcp``), whose handlers accept ``profile``, and Desktop adds it to every session-owned RPC
on a socket shared by several profiles. The declared params forbade it, so the owner logged "params
accepted by ... violates its wire contract" after every such call (an error under strict contract
checking), and the standalone dispatcher refused the call with 4000 before the handler ran.
"""
import pytest

from tui_gateway.contracts.registry import METHODS, check_params_accepted, validate_params


@pytest.mark.parametrize('name, params', [
    ('reload.mcp', {'session_id': 'local-1', 'confirm': True, 'profile': 'research'}),
    ('tools.show', {'session_id': 'local-1', 'profile': 'research'}),
])
def test_the_routed_profile_is_part_of_the_contract(name, params):
    contract = METHODS[name]
    assert validate_params(contract, params) == (params, None)
    check_params_accepted(contract, params)  # raises under the test isolation env on a gap


def test_the_shared_session_scoped_reads_stay_closed():
    """``tools.list`` / ``toolsets.list`` resolve no profile: an extra key is still a client bug."""
    for name in ('tools.list', 'toolsets.list'):
        assert 'profile' in (validate_params(METHODS[name], {'session_id': 's', 'profile': 'x'})[1] or ''), name


def test_the_standalone_dispatcher_reaches_reload_mcp_with_a_profile(monkeypatch):
    """Before the fix the sidecar answered 4000 ("client and backend out of sync") for this call."""
    from tui_gateway import server

    seen = {}

    def handler(rid, params):
        seen.update(params)
        return {'jsonrpc': '2.0', 'id': rid, 'result': {'status': 'cancelled'}}

    monkeypatch.setitem(server._methods, 'reload.mcp', handler)
    reply = server.handle_request({'jsonrpc': '2.0', 'id': 7, 'method': 'reload.mcp',
                                         'params': {'answer': 'cancel', 'profile': 'research'}})
    assert 'error' not in reply, reply
    assert seen['profile'] == 'research'
