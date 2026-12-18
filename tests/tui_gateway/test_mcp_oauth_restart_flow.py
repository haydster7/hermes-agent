"""Pressing Authenticate again starts a new MCP sign-in instead of answering "already in progress".

A sign-in whose browser tab was closed (or whose provider page failed) leaves its worker waiting up to
5 minutes for a callback that never comes. While it lived, ``mcp.servers.oauth.start`` refused every
retry for that server with ``MCP OAuth for '<srv>' is already in progress``.
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from tui_gateway import mcp_oauth_sessions as sessions

CFG = {"url": "https://mcp.example/notes/mcp"}


@pytest.fixture
def stub_worker(monkeypatch):
    """A worker that snapshots, publishes its URL, then waits for a callback or cancellation, and
    releases its active slot on exit, like ``run_worker``."""
    from tools.connectors import mcp_oauth as connectors

    monkeypatch.setattr(sessions, "_sessions", {})
    monkeypatch.setattr(connectors, "_ACTIVE", {})
    done: dict[str, threading.Event] = {}

    def worker(home, name, _cfg, _reconnect, *, flow, on_done=None):
        done[flow.flow_id] = event = threading.Event()
        flow.backup = flow.inherited_backup or {f"{name}.json": f"before-{flow.flow_id}".encode()}
        try:
            asyncio.run(flow.publish_authorization_url(f"https://idp.example/authorize?state={flow.flow_id}"))
            asyncio.run(flow.wait_for_callback(timeout=30))
            flow.mark_approved()
        except Exception as exc:  # cancellation surfaces as RuntimeError
            flow.mark_error(str(exc))
        finally:
            flow.mark_worker_done()
            with connectors._COMMIT_GUARD:
                if connectors._ACTIVE.get((home, name)) is flow:
                    connectors._ACTIVE.pop((home, name), None)
            if on_done is not None:
                on_done()
            event.set()

    monkeypatch.setattr(sessions, "run_worker", worker)
    return done


def _start(home, name="notes", port=49152):
    return sessions.start_flow(home, name, CFG, client_redirect_uri=f"http://127.0.0.1:{port}/callback")


def test_second_authenticate_replaces_the_stuck_attempt(tmp_path, monkeypatch, stub_worker):
    from tools.connectors.mcp_oauth import AttemptCanceled, _commit

    done = stub_worker
    home = str(tmp_path)
    monkeypatch.setenv("HERMES_HOME", home)
    first = _start(home)
    old_flow = sessions._sessions[first["session_id"]]["flow"]

    second = _start(home)

    assert second["session_id"] != first["session_id"]
    assert done[first["session_id"]].wait(5), "the stuck attempt must be released, not left for 5 minutes"
    assert sessions.poll_flow(first["session_id"], "notes")["status"] == "error"
    assert sessions.poll_flow(second["session_id"], "notes")["status"] == "pending"
    # The new attempt rolls back to the state from before the first one, and a late callback on the
    # first tab cannot commit over the new sign-in.
    newest = sessions._sessions[second["session_id"]]["flow"]
    assert newest.inherited_backup == {"notes.json": f"before-{first['session_id']}".encode()}
    with pytest.raises(AttemptCanceled):
        _commit("notes", CFG, None, old_flow)
    sessions.cancel_flow(second["session_id"], "notes", home)
    assert done[second["session_id"]].wait(5)


def test_another_profile_or_server_is_untouched(tmp_path, monkeypatch, stub_worker):
    done = stub_worker
    home_a, home_b = str(tmp_path / "a"), str(tmp_path / "b")
    monkeypatch.setenv("HERMES_HOME", home_a)

    started = [(_start(home_a)["session_id"], home_a), (_start(home_b, port=49153)["session_id"], home_b),
               (_start(home_a, "tracker", 49154)["session_id"], home_a)]

    for sid, home in started:
        rec = sessions._sessions[sid]
        assert rec["flow"].snapshot()["status"] == "authorization_required" and not rec["flow"].worker_done
        sessions.cancel_flow(sid, rec["server_name"], home)
        assert done[sid].wait(5)
