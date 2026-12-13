import asyncio

import pytest

from rexclient import Pane, WaitTimeout, open_pane, send_prompt
from rexclient.pane import TargetError

from .test_pane import FakeConn, blk


def run(c):
    return asyncio.run(c)


def test_open_pane_attaches_to_the_panes_session():
    conn = FakeConn(blocks=[blk(0xabc123)])
    pane = run(open_pane(conn, "abc123"))
    assert pane == Pane("session:S", "block:abc123")
    assert ("session.attach", {"session_id": "session:S"}) in conn.calls


def test_open_pane_does_not_attach_when_nothing_matches():
    conn = FakeConn()
    with pytest.raises(TargetError):
        run(open_pane(conn, "nope"))
    assert not any(m == "session.attach" for m, _ in conn.calls)


def test_send_prompt_without_wait_returns_none():
    conn = FakeConn()
    assert run(send_prompt(conn, Pane("s", "b"), "hi")) is None
    assert conn.calls and not any(
        (pl or {}).get("method") == "program_status" for _, pl in conn.calls)  # no status reads


def test_send_prompt_raises_when_status_never_settles(monkeypatch):
    async def never(*a, **k):
        return None
    monkeypatch.setattr("rexclient.actions.wait_settled", never)
    with pytest.raises(WaitTimeout):
        run(send_prompt(FakeConn(), Pane("s", "b"), "hi", wait=1))
