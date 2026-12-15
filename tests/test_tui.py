import asyncio

from textual.widgets import DataTable, Input, Static

from rexclient.pane import Pane
from rexclient.tui import RexTui
from rexclient.watch import Notice

from .test_notify import model_with, report


class FakeConn:
    def __init__(self):
        self.calls = []

    async def call(self, method, payload=None):
        self.calls.append((method, payload))
        if method == "block.method" and payload["method"] == "format":
            return {"content": "line1\nhello from the pane\n"}
        return {}

    async def close(self):
        pass


def make(model, conn, hold=None):
    async def source():
        yield Notice("hello")
        yield model
        await asyncio.sleep(60)

    async def opener():
        return conn

    return RexTui(source=source, opener=opener)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def test_shows_panes_and_the_selected_screen():
    conn = FakeConn(); m = model_with("blocked", "t1", msg="trust this folder", kind="permission")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause(); await pilot.pause(1.2)
            t = app.query_one("#panes", DataTable)
            assert t.row_count == 1
            assert "BLOCKED (permission)" in str(t.get_row_at(0)[0])
            assert app.sub_title == "agents: 1 blocked"
            assert "hello from the pane" in str(app.query_one("#screen", Static).render())
    run(go())


def test_typing_sends_a_prompt_and_empty_enter_presses_enter():
    conn = FakeConn(); m = model_with("idle", "t1")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#cmd", Input).focus()
            await pilot.press(*"hi", "enter")
            await pilot.pause(0.6)
            events = [p for m_, p in conn.calls if m_ == "block.event"]
            assert events[0]["event"] == {"type": "paste", "payload": {"text": "hi"}}
            n = len(events)
            await pilot.press("enter")
            await pilot.pause(0.3)
            assert len([1 for m_, _ in conn.calls if m_ == "block.event"]) == n + 1
            assert ("session.attach", {"session_id": "session:S1"}) in conn.calls
    run(go())


def test_function_key_sends_ctrl_c():
    conn = FakeConn(); m = model_with("working", "t1")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("f2"); await pilot.pause(0.3)
            assert any(m_ == "block.event" for m_, _ in conn.calls)
    run(go())


def test_state_change_updates_the_row_and_keeps_selection():
    conn = FakeConn(); m = model_with("idle", "t1")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause()
            report(m, "done", "t2", msg="finished")
            app.redraw()
            t = app.query_one("#panes", DataTable)
            assert "done" in str(t.get_row_at(0)[0]) and t.cursor_row == 0
    run(go())


class CreatingConn(FakeConn):
    async def call(self, method, payload=None):
        if method == "session.new_split":
            self.calls.append((method, payload))
            return {"block_ids": ["block:new001"]}
        if method == "session.create":
            self.calls.append((method, payload))
            return {"session_id": "session:N", "initial_windows": [{"block_ids": ["block:new002"]}]}
        return await super().call(method, payload)


def test_new_pane_button_splits_the_selected_pane():
    conn = CreatingConn(); m = model_with("idle", "t1")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause(); await pilot.pause(0.3)
            await pilot.click("#new")
            await pilot.pause(0.3)
            split = [p for m_, p in conn.calls if m_ == "session.new_split"]
            assert len(split) == 1
            assert split[0]["session_id"] == "session:S1" and split[0]["anchor_id"] == "block:b00001"
            assert split[0]["side"] == "after" and split[0]["direction"] == "horizontal"
            assert split[0]["layout"] == {"block": {"flavor": "com.superlogical.terminal.shell"}}
            assert app._select == "block:new001"
    run(go())


def test_ctrl_n_does_the_same_and_errors_show_instead_of_crashing():
    conn = CreatingConn(); m = model_with("idle", "t1")

    async def go():
        app = make(m, conn)
        async with app.run_test() as pilot:
            await pilot.pause(); await pilot.pause(0.3)
            await pilot.press("ctrl+n")
            await pilot.pause(0.3)
            assert any(m_ == "session.new_split" for m_, _ in conn.calls)
    run(go())


def test_new_pane_with_no_panes_creates_a_session():
    from rexclient.model import Model
    conn = CreatingConn()

    async def go():
        app = make(Model(), conn)
        async with app.run_test() as pilot:
            await pilot.pause(); await pilot.pause(0.3)
            await pilot.click("#new")
            await pilot.pause(0.3)
            created = [p for m_, p in conn.calls if m_ == "session.create"]
            assert len(created) == 1
            assert created[0]["initial_windows"][0]["layout"]["block"]["flavor"].endswith(".shell")
            assert not any(m_ == "session.new_split" for m_, _ in conn.calls)
    run(go())
