"""A terminal dashboard: every agent pane and its state on the left, the selected pane's
screen on the right, and a line to type into it. It uses the same core as the CLI:
follow() for state, open_pane/send_prompt/send_keys/read_screen for actions."""

from __future__ import annotations

from typing import AsyncIterator, Awaitable, Callable

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Footer, Header, Input, Static

from .conn import RexConnection, RexError
from .keys import KeyError_
from .model import Model, PaneInfo, terminal_panes
from .notify import Notifier
from .pane import Pane, read_screen, send_keys
from .actions import new_pane, new_session, send_prompt
from .tree import foreground_name, state_label, summary_line, clip
from .watch import Notice, follow

STYLE = {"blocked": "bold red", "error": "red", "done": "green", "working": "yellow", "idle": "dim"}
COLUMNS = ["STATE", "SESSION", "PANE", "APP", "FG", "MESSAGE"]


def pane_cells(model: Model, p: PaneInfo) -> list[Text | str]:
    rec = model.block_summary(p.block_id) or {}
    st = rec.get("state") if rec.get("state") in STYLE else "idle"
    return [
        Text(state_label(rec) if rec else "-", style=STYLE[st] if rec else "dim"),
        p.session,
        f"{p.window} {p.label}".strip(),
        (rec.get("effective_app") or rec.get("app") or ""),
        foreground_name(model.foreground.get(p.block_id)),
        clip(rec.get("msg") or rec.get("title") or "", 40),
    ]


class RexTui(App):
    TITLE = "rex"
    CSS = """
    #body { height: 1fr; }
    #panes { width: 3fr; border: round $primary; }
    #right { width: 4fr; }
    #title { height: 1; padding: 0 1; background: $boost; }
    #screen { height: 1fr; border: round $primary; padding: 0 1; overflow: hidden; }
    #bar { height: 3; }
    #cmd { width: 1fr; }
    #new { width: 14; min-width: 14; }
    #conn { height: 1; padding: 0 1; color: $text-muted; }
    """
    BINDINGS = [
        ("ctrl+q", "quit", "Quit"),
        ("ctrl+n", "new_pane", "New pane"),
        ("f1", "focus_panes", "Panes"),
        ("f2", "key('ctrl+c')", "Ctrl+C"),
        ("f3", "key('escape')", "Esc"),
        ("f4", "key('shift+tab')", "Shift+Tab"),
    ]

    def __init__(self, socket: str | None = None,
                 source: Callable[[], AsyncIterator[Model | Notice]] | None = None,
                 opener: Callable[[], Awaitable[RexConnection]] | None = None,
                 alerts: bool = True):
        super().__init__()
        self._source = source or (lambda: follow(socket, name="rex-tui"))
        self._opener = opener or (lambda: RexConnection.open(socket, name="rex-tui-actions"))
        self.model = Model()
        self._conn: RexConnection | None = None
        self._attached: set[str] = set()
        self._keys: list[str] = []
        self._notifier = Notifier() if alerts else None
        self._select: str | None = None  # a block to move the cursor to once it appears

    # -- layout --------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="body"):
            yield DataTable(id="panes", cursor_type="row", zebra_stripes=True)
            with Vertical(id="right"):
                yield Static("no pane selected", id="title")
                yield Static("", id="screen")
        with Horizontal(id="bar"):
            yield Input(placeholder="type to the selected pane, Enter sends; empty Enter presses Enter", id="cmd")
            yield Button("+ New pane", id="new", tooltip="Split the selected pane (Ctrl+N)")
        yield Static("connecting…", id="conn")
        yield Footer()

    def on_mount(self) -> None:
        t = self.query_one("#panes", DataTable)
        t.add_columns(*COLUMNS)
        t.focus()
        self.watch_server()
        self.set_interval(1.0, self.poll_screen)

    # -- state ---------------------------------------------------------------
    @work(exclusive=True, group="follow")
    async def watch_server(self) -> None:
        async for item in self._source():
            if isinstance(item, Notice):
                self.query_one("#conn", Static).update(item.text)
                continue
            self.model = item
            self.query_one("#conn", Static).update("connected")
            self.redraw()
            if self._notifier:
                for a in self._notifier.update(item):
                    self.notify(a.body, title=a.title,
                                severity="error" if a.state in ("blocked", "error") else "information")

    def selected(self) -> PaneInfo | None:
        t = self.query_one("#panes", DataTable)
        if not t.row_count:
            return None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return next((p for p in terminal_panes(self.model) if p.block_id == key), None)

    def redraw(self) -> None:
        t = self.query_one("#panes", DataTable)
        keep = self.selected()
        panes = terminal_panes(self.model)
        t.clear()
        for p in panes:
            t.add_row(*pane_cells(self.model, p), key=p.block_id)
        if self._select and any(p.block_id == self._select for p in panes):
            t.move_cursor(row=t.get_row_index(self._select))
            self._select = None
        elif keep and any(p.block_id == keep.block_id for p in panes):
            t.move_cursor(row=t.get_row_index(keep.block_id))
        self.sub_title = summary_line(self.model)
        self.show_title()

    def show_title(self) -> None:
        p = self.selected()
        self.query_one("#title", Static).update(
            f"{p.session} / {p.window} {p.label}  ({p.block_id[-6:]})" if p else "no pane selected")

    def on_data_table_row_highlighted(self, _) -> None:
        self.show_title()
        self.poll_screen()

    # -- talking to the server -------------------------------------------------
    async def conn(self) -> RexConnection:
        if self._conn is None:
            self._conn = await self._opener()
            self._attached.clear()
        return self._conn

    async def pane_for(self, p: PaneInfo) -> tuple[RexConnection, Pane]:
        conn = await self.conn()
        if p.session_id not in self._attached:
            await conn.call("session.attach", {"session_id": p.session_id})
            self._attached.add(p.session_id)
        return conn, Pane(p.session_id, p.block_id)

    def fail(self, e: Exception) -> None:
        if isinstance(e, (ConnectionError, OSError)):
            self._conn = None  # reopen on the next try
        self.notify(str(e) or type(e).__name__, title="error", severity="error")

    @work(exclusive=True, group="screen")
    async def poll_screen(self) -> None:
        p = self.selected()
        box = self.query_one("#screen", Static)
        if not p:
            box.update("")
            return
        try:
            conn, pane = await self.pane_for(p)
            out = await read_screen(conn, pane, "text")
        except (RexError, ConnectionError, OSError) as e:
            if isinstance(e, (ConnectionError, OSError)):
                self._conn = None
            box.update(Text(f"(cannot read screen: {e})", style="dim"))
            return
        lines = out.rstrip("\n").split("\n")
        box.update(Text("\n".join(lines[-max(box.size.height - 2, 1):])))

    @work(group="act")
    async def act(self, what: str, text: str | None = None, keys: list[str] | None = None) -> None:
        p = self.selected()
        if not p:
            self.notify("select a pane first", severity="warning")
            return
        try:
            conn, pane = await self.pane_for(p)
            if text:
                await send_prompt(conn, pane, text, enter=True)
            else:
                await send_keys(conn, pane, keys or ["enter"])
        except (RexError, KeyError_, ConnectionError, OSError) as e:
            self.fail(e)
            return
        self.poll_screen()

    def on_input_submitted(self, ev: Input.Submitted) -> None:
        self.act("send", text=ev.value or None)
        ev.input.value = ""

    @work(group="act", exclusive=True)
    async def action_new_pane(self) -> None:
        """Split the selected pane, or start a session with one shell if there are no panes."""
        p = self.selected()
        try:
            conn = await self.conn()
            if p:
                self._select = await new_pane(conn, p.session_id, p.block_id)
            else:
                _, self._select = await new_session(conn)
        except (RexError, ConnectionError, OSError) as e:
            self.fail(e)
            return
        self.notify("pane created" if p else "session created with one pane")

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "new":
            self.action_new_pane()
            self.action_focus_panes()

    def action_key(self, spec: str) -> None:
        self.act("key", keys=[spec])

    def action_focus_panes(self) -> None:
        self.query_one("#panes", DataTable).focus()

    async def on_unmount(self) -> None:
        if self._conn:
            await self._conn.close()


def run(socket: str | None = None) -> None:
    RexTui(socket).run()
