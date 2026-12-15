"""Control connection to a local Rex server (protocol rex.control.v1).

Wire format, from the server's own /llms.txt (API revision 31):
  - WebSocket at /api/control, subprotocol "rex.control.v1"
  - every message is one JSON object in one text frame
  - client sends one `hello`, then `request`s; server sends `welcome`,
    `response`s and `event`s
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
from typing import Any, AsyncIterator

from websockets.asyncio.client import unix_connect
from websockets.exceptions import ConnectionClosed

API_REVISION = 31
SUBPROTOCOL = "rex.control.v1"


def default_socket() -> str:
    """Local server socket. REX_SERVER may hold unix:///path; else the systemd user path."""
    env = os.environ.get("REX_SERVER", "")
    if env.startswith("unix://"):
        return env[len("unix://"):]
    return f"/run/user/{os.getuid()}/rex/server.sock"


class RexError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(f"{code} ({status}): {message}")
        self.code, self.message, self.status = code, message, status


class RexConnection:
    def __init__(self, ws, welcome: dict):
        self._ws = ws
        self.welcome = welcome
        self._ids = itertools.count(1)
        self._pending: dict[str, asyncio.Future] = {}
        # Events, then a final None when the connection closes.
        self.events: asyncio.Queue[dict | None] = asyncio.Queue()
        self.close_code: int | None = None
        self.close_reason: str = ""
        self._reader = asyncio.create_task(self._read_loop())

    @classmethod
    async def open(
        cls,
        path: str | None = None,
        name: str = "rex-client",
        reconnect_token: str | None = None,
    ) -> "RexConnection":
        ws = await unix_connect(
            path or default_socket(),
            "ws://localhost/api/control",
            subprotocols=[SUBPROTOCOL],
        )
        hello = {
            "type": "hello",
            "api_revision": API_REVISION,
            "client": {"kind": "other", "platform": "linux", "name": name, "version": "0.1.0"},
        }
        if reconnect_token:
            hello["reconnect_token"] = reconnect_token
        await ws.send(json.dumps(hello, separators=(",", ":")))
        welcome = json.loads(await ws.recv())
        if welcome.get("type") != "welcome" or welcome.get("protocol") != SUBPROTOCOL:
            await ws.close()
            raise ConnectionError(f"unexpected first message: {welcome!r}")
        return cls(ws, welcome)

    async def _read_loop(self) -> None:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "response":
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif kind == "event":
                    await self.events.put(msg)
                # unknown message types are skipped, as the protocol asks
        except ConnectionClosed:
            pass
        finally:
            # Signal the close first, so nothing below can stop a consumer from noticing.
            self.events.put_nowait(None)
            self.close_code = self._ws.close_code
            self.close_reason = self._ws.close_reason or ""
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("control connection closed"))
            self._pending.clear()

    @property
    def reconnect_token(self) -> str | None:
        return (self.welcome.get("client") or {}).get("reconnect_token")

    async def call(self, method: str, payload: dict | None = None) -> Any:
        """Call a method; returns its payload. Raises RexError on failure."""
        return (await self.call_seq(method, payload))[0]

    async def call_seq(self, method: str, payload: dict | None = None) -> tuple[Any, int]:
        """Like call, but also returns the response's seq: events at or below it are
        already reflected in the result."""
        if self._reader.done():
            raise ConnectionError("control connection closed")
        rid = str(next(self._ids))
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        req: dict[str, Any] = {"type": "request", "id": rid, "method": method}
        if payload is not None:
            req["payload"] = payload
        await self._ws.send(json.dumps(req, separators=(",", ":")))
        msg = await fut
        if "error" in msg and msg["error"]:
            e = msg["error"]
            raise RexError(e.get("code", "?"), e.get("message", ""), e.get("status", 0))
        return msg.get("payload"), int(msg.get("seq", 0))

    async def stream(self) -> AsyncIterator[dict]:
        """Yield events until the connection closes."""
        while True:
            ev = await self.events.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        await self._ws.close()
        await asyncio.gather(self._reader, return_exceptions=True)
