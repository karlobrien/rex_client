from rexclient.model import Model


def sess(n, label=""):
    return {"session_id": f"session:{n}", "label": label or f"s{n}"}


def view(rev, label=None):
    v = {"revision": rev, "windows": []}
    if label is not None:
        v["label"] = label
    return v


def vc(sid, rev):
    return {"type": "session_event", "payload": {"session_id": sid, "event": {
        "type": "session_view_changed", "payload": {"revision": rev}}}}


def test_session_created_adds_and_requests_attach():
    m = Model()
    u = m.apply_event({"type": "session_created", "payload": {"session": sess(1)}})
    assert m.order == ["session:1"] and u.changed and u.refresh == {"session:1"}


def test_session_created_twice_is_harmless():
    m = Model()
    m.set_sessions([sess(1)])
    u = m.apply_event({"type": "session_created", "payload": {"session": sess(1)}})
    assert m.order == ["session:1"] and not u.changed and not u.refresh


def test_destroyed_removes_everything():
    m = Model()
    m.set_sessions([sess(1), sess(2)])
    m.set_view("session:1", view(3))
    m.attached.add("session:1")
    u = m.apply_event({"type": "session_destroyed", "payload": {"session_id": "session:1"}})
    assert u.changed and m.order == ["session:2"]
    assert "session:1" not in m.views and "session:1" not in m.attached


def test_moved_before_and_to_end():
    m = Model()
    m.set_sessions([sess(1), sess(2), sess(3)])
    m.apply_event({"type": "session_moved", "payload": {"session_id": "session:3", "before_session_id": "session:1"}})
    assert m.order == ["session:3", "session:1", "session:2"]
    m.apply_event({"type": "session_moved", "payload": {"session_id": "session:3"}})
    assert m.order == ["session:1", "session:2", "session:3"]


def test_view_changed_fetches_only_when_revision_is_higher():
    m = Model()
    m.set_sessions([sess(1)])
    m.set_view("session:1", view(5))
    assert not m.apply_event(vc("session:1", 5)).refresh   # already have it
    assert not m.apply_event(vc("session:1", 4)).refresh   # older
    assert m.apply_event(vc("session:1", 7)).refresh == {"session:1"}
    # 6 arrives after 7 (out of order): 7 was already requested, so 6 needs nothing
    assert not m.apply_event(vc("session:1", 6)).refresh


def test_older_fetched_view_does_not_overwrite_newer():
    m = Model()
    m.set_sessions([sess(1)])
    assert m.set_view("session:1", view(7))
    assert not m.set_view("session:1", view(6))
    assert m.views["session:1"]["revision"] == 7


def test_label_change_updates_label():
    m = Model()
    m.set_sessions([sess(1, "old")])
    u = m.apply_event({"type": "session_event", "payload": {"session_id": "session:1", "event": {
        "type": "session_label_changed", "payload": {"label": "new"}}}})
    assert u.changed and m.labels["session:1"] == "new"


def test_events_for_unknown_session_and_unknown_types_are_skipped():
    m = Model()
    m.set_sessions([sess(1)])
    assert not m.apply_event(vc("session:99", 3)).refresh
    assert not m.apply_event({"type": "from_the_future", "payload": {}}).changed


def test_restart_revision_jump_counts_as_newer():
    m = Model()
    m.set_sessions([sess(1)])
    m.set_view("session:1", view(5))
    assert m.apply_event(vc("session:1", 1_000_005)).refresh == {"session:1"}


def test_backoff_grows_then_caps():
    from rexclient.watch import backoff
    assert [backoff(n) for n in range(6)] == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0]


# -- per-block status (milestone 4) -----------------------------------------

T = "com.superlogical.terminal"


def tview(rev, *bids):
    return {"revision": rev, "windows": [{"layers": [{"blocks": [
        {"block_id": b, "creator_name": T} for b in bids]}]}]}


def blk(sid, bid, name, payload):
    return {"type": "session_event", "payload": {"session_id": sid, "event": {
        "type": "block_event", "payload": {
            "block_id": bid, "creator_name": T, "name": name, "payload": payload}}}}


def rec(state, ts="2026-01-01T00:00:00Z", **kw):
    return {"state": state, "updated_at": ts, **kw}


def model_with_block():
    m = Model()
    m.set_sessions([sess(1)])
    m.set_view("session:1", tview(1, "block:a"))
    return m


def test_unfilled_lists_terminal_blocks_until_fetched():
    m = model_with_block()
    assert m.unfilled("session:1") == ["block:a"]
    m.set_block_state("block:a", [], None, seq=5)
    assert m.unfilled("session:1") == []


def test_status_event_sets_and_removal_clears():
    m = model_with_block()
    u = m.apply_event(blk("session:1", "block:a", "program_status_changed",
                          {"id": "", "record": rec("working", progress=40)}), seq=10)
    assert u.changed and m.block_summary("block:a")["state"] == "working"
    # the same record again changes nothing
    assert not m.apply_event(blk("session:1", "block:a", "program_status_changed",
                                 {"id": "", "record": rec("working", progress=40)}), seq=11).changed
    m.apply_event(blk("session:1", "block:a", "program_status_removed", {"ids": [""]}), seq=12)
    assert m.block_summary("block:a") is None


def test_events_covered_by_a_fetch_are_skipped():
    m = model_with_block()
    m.set_block_state("block:a", [{"id": "", **rec("done")}], None, seq=20)
    # an event the fetch already includes must not roll the state back
    u = m.apply_event(blk("session:1", "block:a", "program_status_changed",
                          {"id": "", "record": rec("working")}), seq=19)
    assert not u.changed and m.block_summary("block:a")["state"] == "done"
    # a later one applies
    m.apply_event(blk("session:1", "block:a", "program_status_changed",
                      {"id": "", "record": rec("working")}), seq=21)
    assert m.block_summary("block:a")["state"] == "working"


def test_most_urgent_record_wins_for_a_pane():
    m = model_with_block()
    for rid, st in (("a", "working"), ("b", "blocked"), ("c", "done")):
        m.apply_event(blk("session:1", "block:a", "program_status_changed",
                          {"id": rid, "record": rec(st)}), seq=None)
    assert m.block_summary("block:a")["state"] == "blocked"
    assert m.counts() == {"blocked": 1}


def test_unknown_state_counts_as_idle():
    m = model_with_block()
    m.apply_event(blk("session:1", "block:a", "program_status_changed",
                      {"id": "", "record": rec("from-the-future")}))
    m.apply_event(blk("session:1", "block:a", "program_status_changed",
                      {"id": "x", "record": rec("working")}))
    assert m.block_summary("block:a")["state"] == "working"


def test_process_changed_tracks_foreground():
    m = model_with_block()
    m.apply_event(blk("session:1", "block:a", "process_changed",
                      {"generation": 1, "foreground": {"pid": 5, "name": "claude"}}))
    assert m.foreground["block:a"]["name"] == "claude"


def test_block_state_is_dropped_when_block_or_session_goes():
    m = model_with_block()
    m.set_block_state("block:a", [{"id": "", **rec("done")}], {"foreground": {"name": "x"}}, 1)
    # block leaves the view
    m.set_view("session:1", tview(2))
    assert "block:a" not in m.status and "block:a" not in m.foreground and "block:a" not in m.filled
    # session destroyed
    m.set_view("session:1", tview(3, "block:b"))
    m.set_block_state("block:b", [{"id": "", **rec("done")}], None, 1)
    m.apply_event({"type": "session_destroyed", "payload": {"session_id": "session:1"}})
    assert "block:b" not in m.status


def test_removed_session_drops_block_state_on_resync():
    m = model_with_block()
    m.set_block_state("block:a", [{"id": "", **rec("done")}], None, 1)
    m.set_sessions([])
    assert not m.status and not m.filled
