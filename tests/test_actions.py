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


def test_new_pane_attaches_then_splits_to_the_right():
    from rexclient import new_pane

    class C(FakeConn):
        async def call(self, method, payload=None):
            self.calls.append((method, payload))
            return {"block_ids": ["block:n1"]} if method == "session.new_split" else {}
    conn = C()
    assert run(new_pane(conn, "session:S", "block:a", label="logs")) == "block:n1"
    assert [m for m, _ in conn.calls] == ["session.attach", "session.new_split"]
    sent = conn.calls[1][1]
    assert sent["anchor_id"] == "block:a" and sent["side"] == "after"
    assert sent["layout"]["block"]["label"] == "logs"


def test_new_session_returns_session_and_first_block():
    from rexclient import new_session

    class C(FakeConn):
        async def call(self, method, payload=None):
            self.calls.append((method, payload))
            return {"session_id": "session:N", "initial_windows": [{"block_ids": ["block:n1"]}]}
    conn = C()
    assert run(new_session(conn, "work")) == ("session:N", "block:n1")
    assert conn.calls[0][1]["label"] == "work"
