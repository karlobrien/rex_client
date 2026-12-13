from rexclient.model import TERMINAL, Model
from rexclient.notify import Notifier


def model_with(state, ts, msg="", kind=""):
    m = Model()
    m.set_sessions([{"session_id": "session:S1", "label": "work"}])
    m.set_view("session:S1", {"revision": 1, "windows": [{"layers": [{"blocks": [
        {"block_id": "block:b00001", "creator_name": TERMINAL, "label": "agent"}]}]}]})
    rec = {"id": "", "state": state, "updated_at": ts, "msg": msg, "kind": kind, "app": "claude"}
    m.set_block_state("block:b00001", [rec], None, 1)
    return m


def report(m, state, ts, **kw):
    rec = {"id": "", "state": state, "updated_at": ts, "app": "claude", **kw}
    m.status["block:b00001"] = {"": rec}


def test_first_model_is_a_baseline_and_alerts_nothing():
    assert Notifier().update(model_with("blocked", "t1")) == []


def test_new_blocked_report_alerts_once():
    n = Notifier(); m = model_with("idle", "t1"); n.update(m)
    report(m, "blocked", "t2", kind="permission", msg="trust this folder")
    [a] = n.update(m)
    assert (a.state, a.kind, a.where) == ("blocked", "permission", "work / agent")
    assert a.title == "claude: blocked (permission)" and "trust this folder" in a.body
    assert n.update(m) == []  # same report again: no repeat


def test_states_not_asked_for_are_ignored():
    n = Notifier(); m = model_with("idle", "t1"); n.update(m)
    report(m, "working", "t2")
    assert n.update(m) == []
    report(m, "done", "t3")
    assert [a.state for a in n.update(m)] == ["done"]


def test_done_reported_again_alerts_again():
    n = Notifier(); m = model_with("done", "t1"); n.update(m)
    report(m, "done", "t2")
    assert len(n.update(m)) == 1


def test_a_new_model_after_reconnect_is_a_new_baseline():
    n = Notifier(); n.update(model_with("idle", "t1"))
    assert n.update(model_with("blocked", "t9")) == []
    m = model_with("idle", "t1"); n.update(m)
    report(m, "error", "t2")
    assert [a.state for a in n.update(m)] == ["error"]


def test_on_can_be_narrowed():
    n = Notifier(on=["blocked"]); m = model_with("idle", "t1"); n.update(m)
    report(m, "done", "t2")
    assert n.update(m) == []
