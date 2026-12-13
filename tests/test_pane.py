import asyncio

import pytest

from rexclient.pane import Pane, Settle, TargetError, resolve_pane, send_keys

T = "com.superlogical.terminal"


def rec(state, ts):
    return {"state": state, "updated_at": ts}


def test_settle_ignores_the_starting_report():
    s = Settle(rec("done", "t1"))
    assert s.update(rec("done", "t1")) is None  # stale: same report as before we sent


def test_settle_ignores_progress_then_returns_the_resting_state():
    s = Settle(rec("idle", "t1"))
    assert s.update(rec("working", "t2")) is None
    assert s.update(rec("done", "t3")) == "done"


def test_settle_catches_a_report_that_skipped_working():
    s = Settle(rec("idle", "t1"))
    assert s.update(rec("done", "t2")) == "done"  # finished between two polls


def test_settle_reports_blocked_so_a_caller_can_step_in():
    s = Settle(rec("idle", "t1"))
    assert s.update(rec("blocked", "t2")) == "blocked"


def test_settle_with_no_status_before_and_none_after():
    s = Settle(None)
    assert s.update(None) is None
    assert s.update(rec("working", "t1")) is None
    assert s.update(rec("idle", "t2")) == "idle"


class FakeConn:
    """Answers target.resolve from a table and records every other call."""

    def __init__(self, blocks=(), sessions=(), view=None):
        self.blocks, self.sessions, self.view = blocks, sessions, view
        self.calls = []

    async def call(self, method, payload=None):
        self.calls.append((method, payload))
        if method == "target.resolve":
            kind, q = payload["kinds"][0], payload["queries"][0]
            pool = self.blocks if kind == "block" else self.sessions
            hits = [t for t in pool if q in (t.get("label"), t.get("block_id", t.get("session_id"))[-6:])]
            if not hits:
                return {"results": [{"query": q, "status": "not_found"}]}
            if len(hits) > 1:
                return {"results": [{"query": q, "status": "ambiguous", "candidates": hits}]}
            return {"results": [{"query": q, "status": "resolved", "target": hits[0]}]}
        if method == "session.attach":
            return {"view": self.view}
        return {}


def blk(n, label=""):
    return {"kind": "block", "session_id": "session:S", "block_id": f"block:{n:06x}", "label": label}


def run(c):
    return asyncio.run(c)


def test_block_id_suffix_resolves_directly():
    conn = FakeConn(blocks=[blk(0xabc123)])
    assert run(resolve_pane(conn, "abc123")) == Pane("session:S", "block:abc123")


def test_ambiguous_block_is_an_error_that_lists_choices():
    conn = FakeConn(blocks=[blk(1, "shell"), blk(2, "shell")])
    with pytest.raises(TargetError, match="more than one block"):
        run(resolve_pane(conn, "shell"))


def view_with(*bids):
    return {"windows": [{"layers": [{"blocks": [{"block_id": b, "creator_name": T, "label": "sh"}
                                                for b in bids]}]}]}


def test_session_label_with_one_terminal_resolves_to_it():
    conn = FakeConn(sessions=[{"kind": "session", "session_id": "session:S", "label": "work"}],
                    view=view_with("block:only"))
    assert run(resolve_pane(conn, "work")) == Pane("session:S", "block:only")
    assert [c[0] for c in conn.calls][-1] == "session.detach"  # does not stay attached


def test_session_with_several_terminals_asks_which():
    conn = FakeConn(sessions=[{"kind": "session", "session_id": "session:S", "label": "work"}],
                    view=view_with("block:aaaaaa", "block:bbbbbb"))
    with pytest.raises(TargetError, match="2 terminals"):
        run(resolve_pane(conn, "work"))


def test_unknown_target_is_an_error():
    with pytest.raises(TargetError, match="no pane or session"):
        run(resolve_pane(FakeConn(), "nope"))


def test_bad_key_sends_nothing():
    conn = FakeConn()
    with pytest.raises(ValueError):
        run(send_keys(conn, Pane("s", "b"), ["enter", "not-a-key"]))
    assert conn.calls == []
