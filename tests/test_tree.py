from rexclient.model import Model
from rexclient.tree import foreground_name, pane_note, render_status, state_label, summary_line

T = "com.superlogical.terminal"


def model(records, fg=None):
    m = Model()
    m.set_sessions([{"session_id": "session:1", "label": "work"}])
    m.set_view("session:1", {"revision": 1, "windows": [{"window_id": "window:w", "label": "main", "layers": [
        {"blocks": [{"block_id": "block:abcdef", "creator_name": T, "label": "shell"}]}]}]})
    m.set_block_state("block:abcdef", records, {"foreground": fg} if fg else None, 1)
    return m


def test_state_labels():
    assert state_label({"state": "blocked", "kind": "permission"}) == "BLOCKED (permission)"
    assert state_label({"state": "working", "progress": 40}) == "working 40%"
    assert state_label({"state": "working"}) == "working"
    assert state_label({"state": "weird"}) == "idle"
    assert state_label({"state": "error"}) == "ERROR"


def test_foreground_name_prefers_script_then_argv0_basename():
    assert foreground_name({"argv0": "/usr/bin/bash", "name": "bash"}) == "bash"
    assert foreground_name({"argv0": "-zsh", "name": "zsh"}) == "zsh"
    assert foreground_name({"script": "/home/u/bin/tool.py", "argv0": "python3"}) == "tool.py"
    assert foreground_name(None) == ""


def test_pane_note_and_summary():
    m = model([{"id": "", "state": "blocked", "kind": "permission", "app": "claude",
                "msg": "Apply?", "updated_at": "t"}], fg={"name": "claude"})
    assert pane_note(m, "block:abcdef") == "[BLOCKED (permission)] app=claude 'Apply?' fg=claude"
    assert summary_line(m) == "agents: 1 blocked"


def test_pane_with_no_status_shows_only_foreground():
    m = model([], fg={"name": "sleep"})
    assert pane_note(m, "block:abcdef") == "fg=sleep"
    assert summary_line(m) == ""


def test_status_table_has_header_and_one_row_per_terminal():
    m = model([{"id": "", "state": "done", "app": "x", "updated_at": "t"}])
    lines = render_status(m)
    assert lines[0].split()[:3] == ["SESSION", "WINDOW", "PANE"]
    assert len(lines) == 2 and "done" in lines[1] and "abcdef" in lines[1]


def test_status_table_with_no_terminals():
    assert render_status(Model()) == ["(no terminals)"]
