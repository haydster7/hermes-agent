"""A named profile's Desktop chats from its own standalone gateway open once the host multiplexes.

A profile that ran its own gateway keyed its LOCAL chats in the launch namespace: the receipt's
route, its entry key AND the ``sessions`` row's ``session_key`` are all ``agent:main:local:dm:<id>``.
Served by the multiplexed host, the same profile recomputes the route as ``agent:<name>:local:...``.
``_promote_legacy_local_route`` reads the receipt as that twin, but the stored-row check still
compared the row's legacy key with the new route, so every such chat refused as ``stored identity
mismatch`` and Desktop showed "storage unavailable".

The test drives the real runtimes: a standalone gateway launched from the profile's home creates the
chat, then a multiplexed gateway serving that profile restores it.
"""
import contextlib

import pytest

from tests.gateway.test_moved_store_session_restore import _serving, _shutdown
from tests.gateway.test_session_authorities_multiplex import _reserve_homes


@contextlib.asynccontextmanager
async def _standalone(home, monkeypatch):
    """A gateway launched from *home* alone, as a per-profile service unit ran it."""
    from gateway.config import GatewayConfig
    from gateway.run import GatewayRunner
    from gateway.run_runtime import initialize_gateway_runtime
    from gateway.runtime_ownership import process_ownership
    monkeypatch.setenv('HERMES_HOME', str(home))
    config = GatewayConfig()
    config.multiplex_profiles = False
    config._runtime_profile_homes = (('default', home),)
    runner = None
    process_ownership.reserve([home])
    try:
        runner = GatewayRunner(config)
        await initialize_gateway_runtime(runner)
        yield runner.session_authorities.launch
    finally:
        _shutdown(runner)
        process_ownership.release(home)


def _create_local(authority, tmp_path, request_id):
    from gateway.session_authorities import owner_scope
    from gateway.session_contract import SessionActor
    from gateway.session_local import create_local_session
    actor = SessionActor('owner', authority.profile_id, frozenset({'session:create', 'session:read'}), 'socket')
    with owner_scope(authority):
        return create_local_session(authority, actor, {'request_id': request_id, 'source': 'gui',
                                                       'cwd': str(tmp_path), 'model': 'frozen',
                                                       'toolsets': []}).session_id


@pytest.mark.asyncio
async def test_a_standalone_profiles_chat_opens_once_the_host_multiplexes(tmp_path, monkeypatch, caplog):
    import logging
    from gateway.session_authorities import owner_scope
    from gateway.session_local_recovery import restore_local_session

    root, homes = _reserve_homes(tmp_path, monkeypatch)
    alpha_home = homes[1][1]
    async with _standalone(alpha_home, monkeypatch) as alone:
        sid = _create_local(alone, tmp_path, 'before-multiplex')
        assert alone.persistence.sessions.get(sid).session_key == f'agent:main:local:dm:{sid}'

    monkeypatch.setenv('HERMES_HOME', str(root))
    with caplog.at_level(logging.WARNING):
        async with _serving(root, homes, alpha_home) as alpha:
            refused = [r.getMessage() for r in caplog.records if 'receipt refused' in r.getMessage()]
            assert not refused, refused
            assert sid in alpha.sessions, 'the chat was not restored at boot'
            alpha.sessions.clear()  # and a first touch (a Desktop resume) restores it too
            with owner_scope(alpha):
                restored = restore_local_session(alpha, sid)
            live = alpha.sessions[restored.session_id]
            assert (live.source.profile, live.route) == ('alpha', f'agent:alpha:local:dm:{sid}')


@pytest.mark.asyncio
async def test_a_legacy_row_for_another_chat_still_refuses(tmp_path, monkeypatch):
    """Only the receipt's own legacy key is accepted: a row keyed for a different chat is refused."""
    from gateway.session_authorities import owner_scope
    from gateway.session_local_recovery import restore_local_session
    from persistence.core.errors import AuthorityRefusal
    from tests.fixtures.storage_holder import raw_holder

    root, homes = _reserve_homes(tmp_path, monkeypatch)
    alpha_home = homes[1][1]
    async with _standalone(alpha_home, monkeypatch) as alone:
        sid = _create_local(alone, tmp_path, 'crossed')
        raw_holder(alone.persistence)._execute_write(lambda conn: conn.execute(
            'UPDATE sessions SET session_key=? WHERE id=?', ('agent:main:local:dm:someone-else', sid)))

    monkeypatch.setenv('HERMES_HOME', str(root))
    async with _serving(root, homes, alpha_home) as alpha:
        assert sid not in alpha.sessions
        with owner_scope(alpha), pytest.raises(AuthorityRefusal):
            restore_local_session(alpha, sid)
