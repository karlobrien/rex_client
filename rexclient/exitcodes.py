"""Exit codes of the command line, one per kind of failure.

0 and 2 keep their usual meanings (success; argparse's usage error). Python itself
exits 1 after an uncaught exception, so 1 means "unexpected".
"""

from __future__ import annotations

import asyncio
import enum

from websockets.exceptions import WebSocketException

from .actions import WaitTimeout
from .conn import RexError
from .keys import KeyError_
from .pane import TargetError
from .tunnel import TunnelError


class Exit(enum.IntEnum):
    OK = 0
    UNEXPECTED = 1
    USAGE = 2          # bad arguments or option combination
    NO_SERVER = 3      # cannot connect to the server, or the connection dropped
    TUNNEL = 4         # --host: ssh could not open the tunnel
    NO_TARGET = 5      # no pane or session matches, or the name is ambiguous
    BAD_KEY = 6        # unknown key or modifier name
    SERVER_ERROR = 7   # the server refused a request
    TIMEOUT = 8        # send --wait: no status report in time


def classify(exc: BaseException) -> Exit | None:
    """The exit code for an error the CLI knows about, or None for anything else."""
    if isinstance(exc, TunnelError):
        return Exit.TUNNEL
    if isinstance(exc, TargetError):
        return Exit.NO_TARGET
    if isinstance(exc, KeyError_):
        return Exit.BAD_KEY
    if isinstance(exc, RexError):
        return Exit.SERVER_ERROR
    if isinstance(exc, WaitTimeout):
        return Exit.TIMEOUT
    if isinstance(exc, (OSError, WebSocketException, asyncio.TimeoutError)):
        return Exit.NO_SERVER
    return None
