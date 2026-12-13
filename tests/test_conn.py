import asyncio

import pytest

from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from rexclient.conn import RexConnection


class FakeWS:
    """Stands in for a websockets connection: yields the given messages, then fails the
    way a server that vanished does."""

    def __init__(self, messages, error=None):
        self._messages, self._error = list(messages), error
        self.close_code, self.close_reason = 1006, ""

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for m in self._messages:
            yield m
        if self._error:
            raise self._error

    async def send(self, _):
        pass

    async def close(self):
        pass


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 5))


def test_stream_ends_when_connection_drops_abnormally():
    async def go():
        ws = FakeWS(
            ['{"type":"event","seq":1,"payload":{"type":"x"}}'],
            error=ConnectionClosedError(None, Close(1006, "")),
        )
        conn = RexConnection(ws, {"type": "welcome"})
        got = [ev async for ev in conn.stream()]
        assert [e["seq"] for e in got] == [1]
        assert conn.close_code == 1006
    run(go())


def test_call_after_close_fails_instead_of_hanging():
    async def go():
        conn = RexConnection(FakeWS([]), {"type": "welcome"})
        assert [ev async for ev in conn.stream()] == []
        with pytest.raises(ConnectionError):
            await conn.call("server.status")
    run(go())
