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
