"""Keep a Model current from a live control connection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import AsyncIterator

from websockets.exceptions import WebSocketException

from .conn import RexConnection, RexError
from .model import Model

BACKOFF_START = 0.5
BACKOFF_MAX = 5.0


def backoff(attempt: int) -> float:
    """Seconds to wait before reconnect attempt number `attempt` (0 is the first)."""
    return min(BACKOFF_START * (2 ** attempt), BACKOFF_MAX)


async def attach(conn: RexConnection, model: Model, sid: str) -> None:
    """Attach to one session; the result carries its current view."""
    res = await conn.call("session.attach", {"session_id": sid})
    model.attached.add(sid)
    model.set_view(sid, res["view"])


async def fill(conn: RexConnection, model: Model, sid: str) -> None:
    """Fetch current status and foreground process for the session's terminal blocks that
    have not been fetched yet. Events only report changes, so this is how a block that
    already has a status when we arrive gets shown."""
    for bid in model.unfilled(sid):
        base = {"session_id": sid, "block_id": bid}
        try:
            st, seq = await conn.call_seq("block.method", {**base, "method": "program_status", "args": {}})
        except RexError:
            continue  # block closed meanwhile, or not a terminal; try again on the next change
        try:
            proc = await conn.call("block.method", {**base, "method": "process", "args": {}})
        except RexError:
            proc = None  # not available everywhere (the docs say Windows can differ)
        model.set_block_state(bid, (st or {}).get("records") or [], proc, seq)


async def refresh(conn: RexConnection, model: Model, sid: str) -> None:
    """Bring one session's view up to date, attaching first if needed."""
    if sid not in model.attached:
        await attach(conn, model, sid)
    else:
        model.set_view(sid, await conn.call("session.view", {"session_id": sid}))
    await fill(conn, model, sid)


async def sync(conn: RexConnection, model: Model) -> int:
    """Take a full snapshot into `model`. Returns the seq it covers: events at or below
    it are already in the snapshot and must be skipped."""
    ids = [s["session_id"] for s in (await conn.call("session.list"))["sessions"] or []]
    boot, seq = await conn.call_seq(
        # "all" rather than "session": block events carry program status and process changes
        "session.bootstrap", {"event_scope": "all", "attach_session_ids": ids}
    )
    model.set_sessions(boot["attach_all"]["sessions"] or [])
    for a in boot.get("attached_sessions") or []:
        sid = a["session"]["session_id"]
        model.attached.add(sid)
        model.set_view(sid, a["view"])
    # A session created between list and bootstrap is listed but not attached.
    for sid in list(model.order):
        if sid not in model.attached:
            try:
                await attach(conn, model, sid)
            except RexError:
                pass  # destroyed meanwhile; its session_destroyed event will follow
    for sid in list(model.order):
        try:
            await fill(conn, model, sid)
        except RexError:
            pass
    return seq


async def snapshot(conn: RexConnection) -> Model:
    """A complete one-off picture of the server, with block status filled in."""
    model = Model()
    await sync(conn, model)
    return model


async def changes(conn: RexConnection, model: Model) -> AsyncIterator[Model]:
    """Sync `model`, then apply events until the connection closes. Yields the model after
    the initial snapshot and then once per burst of changes (the same object each time)."""
    skip_to = await sync(conn, model)
    yield model
    dirty = False
    async for msg in conn.stream():
        if msg.get("seq", 0) <= skip_to:
            continue
        upd = model.apply_event(msg.get("payload") or {}, msg.get("seq"))
        dirty |= upd.changed
        for sid in upd.refresh:
            try:
                await refresh(conn, model, sid)
                dirty = True
            except RexError:
                pass  # session went away before we could look; its destroy event follows
        # Report once per burst, not once per event.
        if dirty and conn.events.empty():
            yield model
            dirty = False


@dataclass
class Notice:
    """A change in the connection itself, as opposed to the data: connecting, losing it."""
    text: str


async def follow(
    path: str | None = None, name: str = "rex-client"
) -> AsyncIterator[Model | Notice]:
    """Run until cancelled, reconnecting whenever the connection is lost. Yields a Model
    whenever something changed and a Notice when the connection state does.

    Each connection starts from a fresh Model and snapshot: events missed while
    disconnected are gone, and seq starts again at 1. The reconnect token from the last
    welcome is sent so that the server can keep this client's identity if it still holds it.
    """
    token: str | None = None
    attempt = 0
    while True:
        try:
            conn = await RexConnection.open(path, name=name, reconnect_token=token)
        except (OSError, WebSocketException, RuntimeError, asyncio.TimeoutError) as e:
            wait = backoff(attempt)
            yield Notice(f"cannot connect ({type(e).__name__}: {e}); retrying in {wait:.1f}s")
            attempt += 1
            await asyncio.sleep(wait)
            continue

        resumed = (conn.welcome.get("client") or {}).get("resumed")
        if token is not None:
            yield Notice(f"reconnected (client {'resumed' if resumed else 'is new'})")
        token = conn.reconnect_token or token
        attempt = 0
        try:
            async for model in changes(conn, Model()):
                yield model
        except (ConnectionError, WebSocketException) as e:
            yield Notice(f"connection lost ({type(e).__name__}: {e})")
        finally:
            await conn.close()
        why = f"code={conn.close_code}" + (f", reason={conn.close_reason!r}" if conn.close_reason else "")
        yield Notice(f"connection closed ({why}); reconnecting")
        await asyncio.sleep(backoff(0))
