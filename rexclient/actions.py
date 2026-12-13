"""Things a user does to a pane, as plain functions with no UI: no printing, no exiting.
Every front end (CLI, notifier, TUI) calls these and decides how to show errors."""

from __future__ import annotations

import asyncio

from .conn import RexConnection
from .pane import Pane, read_status, resolve_pane, send_keys, send_text, wait_settled

DEMO_LABEL = "rexclient-demo"


class WaitTimeout(Exception):
    """The agent gave no new status report in time."""


async def open_pane(conn: RexConnection, target: str, session: str | None = None) -> Pane:
    """Find the pane `target` names and attach to its session (the server requires that
    before pane methods work). Raises pane.TargetError if it can't be found."""
    pane = await resolve_pane(conn, target, session)
    await conn.call("session.attach", {"session_id": pane.session_id})
    return pane


async def send_prompt(conn: RexConnection, pane: Pane, text: str, enter: bool = False,
                      wait: float | None = None) -> str | None:
    """Type `text` into the pane; optionally press Enter, then wait up to `wait` seconds
    for the agent's status to settle. Returns the settled state (None if not waiting).
    Raises WaitTimeout if it never settles."""
    before = await read_status(conn, pane) if wait else None
    await send_text(conn, pane, text)
    if enter:
        await asyncio.sleep(0.2)  # let the program take the paste before the key
        await send_keys(conn, pane, ["enter"])
    if not wait:
        return None
    state = await wait_settled(conn, pane, before, wait)
    if state is None:
        raise WaitTimeout(f"no new status report within {wait:g}s")
    return state


async def create_demo(conn: RexConnection) -> str:
    """Create a throwaway session: one window, a split, and a stacked second pane."""
    sh = "com.superlogical.terminal.shell"
    layout = {"split": {
        "direction": "horizontal", "ratio": 0.6,
        "before": {"block": {"flavor": sh, "label": "editor"}},
        "after": {"split": {
            "direction": "vertical",
            "before": {"block": {"flavor": sh, "label": "tests"}},
            "after": {"block": {"flavor": sh, "label": "logs"}},
        }},
    }}
    r = await conn.call("session.create", {"label": DEMO_LABEL,
                                           "initial_windows": [{"window_label": "main", "layout": layout}]})
    return r["session_id"]


async def destroy_demos(conn: RexConnection) -> list[str]:
    """Destroy every session labelled with the demo label, and nothing else."""
    gone = []
    for s in (await conn.call("session.list"))["sessions"] or []:
        if s.get("label") == DEMO_LABEL:
            await conn.call("session.attach", {"session_id": s["session_id"]})
            await conn.call("session.destroy", {"session_id": s["session_id"]})
            gone.append(s["session_id"])
    return gone
