"""Act on one pane: find it, type into it, read its screen, wait for an agent in it."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass

from .conn import RexConnection, RexError
from .keys import parse_key
from .model import TERMINAL, URGENCY, blocks_in_view, top_record

SETTLED = ("done", "idle", "blocked", "error")


class TargetError(Exception):
    """The target named nothing, or more than one thing."""


@dataclass
class Pane:
    session_id: str
    block_id: str


# -- finding a pane -----------------------------------------------------------

def _context() -> dict | None:
    """Where we are, when this runs inside a Rex pane: lets an empty target mean 'here'."""
    bid = os.environ.get("REX_BLOCK")
    return {"block_id": bid} if bid else None


def _describe(c: dict) -> str:
    return f"{c.get('kind')} {(c.get('block_id') or c.get('session_id') or '')[-6:]} " \
           f"{c.get('label', '')!r} ({c.get('where', '')})"


async def _resolve(conn: RexConnection, kind: str, query: str, session: str | None) -> dict:
    args: dict = {"kinds": [kind], "queries": [query]}
    ctx = _context()
    if ctx:
        args["context"] = ctx
    if session and kind != "session":
        args["scope"] = {"session": session}
    res = (await conn.call("target.resolve", args))["results"][0]
    if res["status"] == "ambiguous":
        opts = "; ".join(_describe(c) for c in res.get("candidates") or [])
        raise TargetError(f"{query!r} matches more than one {kind}: {opts}")
    return res


async def resolve_pane(conn: RexConnection, target: str, session: str | None = None) -> Pane:
    """Find one terminal pane. `target` is a block ID or the end of one, or the label of a
    session that has exactly one terminal. An empty target means the pane we run in."""
    res = await _resolve(conn, "block", target, session)
    if res["status"] == "resolved":
        t = res["target"]
        return Pane(t["session_id"], t["block_id"])

    sres = await _resolve(conn, "session", target, None)
    if sres["status"] != "resolved":
        raise TargetError(f"no pane or session matches {target!r}"
                          + (f" ({res.get('reason')})" if res.get("reason") else ""))
    sid = sres["target"]["session_id"]
    attached = await conn.call("session.attach", {"session_id": sid})
    try:
        terms = [b for b in blocks_in_view(attached["view"]) if b.get("creator_name") == TERMINAL]
    finally:
        await conn.call("session.detach", {"session_id": sid})
    if len(terms) == 1:
        return Pane(sid, terms[0]["block_id"])
    if not terms:
        raise TargetError(f"session {target!r} has no terminal")
    opts = ", ".join(f"{b['block_id'][-6:]} {b.get('label', '')!r}" for b in terms)
    raise TargetError(f"session {target!r} has {len(terms)} terminals; name one of: {opts}")


# -- acting -------------------------------------------------------------------

async def send_text(conn: RexConnection, pane: Pane, text: str) -> None:
    """Paste text. A paste is delivered as one input, with bracketed paste if the program
    asked for it, so newlines inside it are not mistaken for Enter presses."""
    await conn.call("block.event", {"session_id": pane.session_id, "block_id": pane.block_id,
                                    "event": {"type": "paste", "payload": {"text": text}}})


async def send_keys(conn: RexConnection, pane: Pane, specs: list[str]) -> None:
    events = [parse_key(s) for s in specs]  # parse all first: don't half-send a bad list
    for ev in events:
        await conn.call("block.event", {"session_id": pane.session_id, "block_id": pane.block_id,
                                        "event": {"type": "key", "payload": ev}})


async def read_screen(conn: RexConnection, pane: Pane, fmt: str = "text", trim: bool = True,
                      unwrap: bool = False) -> str:
    args = {"format": fmt, "trim": trim, "unwrap": unwrap}
    res = await conn.call("block.method", {"session_id": pane.session_id, "block_id": pane.block_id,
                                           "method": "format", "args": args})
    return res["content"]


async def read_status(conn: RexConnection, pane: Pane) -> dict | None:
    res = await conn.call("block.method", {"session_id": pane.session_id, "block_id": pane.block_id,
                                           "method": "program_status", "args": {}})
    return top_record({r.get("id", ""): r for r in res.get("records") or []})


# -- waiting for an agent -----------------------------------------------------

class Settle:
    """Decides when an agent has finished what it was asked to do.

    Built from the pane's status just before the input is sent. After that, a new report
    (one whose updated_at differs from the starting one) in a resting state means the
    agent has finished or needs us: done, idle, blocked or error. A `working` report is
    progress, not an answer. A report identical to the starting one is stale.
    """

    def __init__(self, before: dict | None):
        self._start = (before or {}).get("updated_at")

    def update(self, rec: dict | None) -> str | None:
        """Feed the pane's current top record; returns the settled state, or None."""
        if not rec or rec.get("updated_at") == self._start:
            return None
        st = rec.get("state") if rec.get("state") in URGENCY else "idle"
        return st if st in SETTLED else None


async def wait_settled(conn: RexConnection, pane: Pane, before: dict | None,
                       timeout: float, poll: float = 0.5) -> str | None:
    """Poll until the agent in `pane` settles; returns its state, or None on timeout."""
    settle = Settle(before)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = settle.update(await read_status(conn, pane))
        if state:
            return state
        await asyncio.sleep(poll)
    return None
