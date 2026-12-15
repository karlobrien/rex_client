"""A client library for the Rex server. Front ends import from here.

Layers, bottom to top: conn (transport), model (state), watch (keeping state current),
pane/keys/actions (doing things), tree (turning state into text).
"""

from .actions import (WaitTimeout, create_demo, destroy_demos, new_pane, new_session, open_pane,
                      send_prompt)
from .conn import RexConnection, RexError
from .keys import KeyError_, parse_key
from .model import Model
from .pane import Pane, TargetError, read_screen, read_status, resolve_pane, send_keys, send_text
from .tree import render_model, render_status, summary_line
from .watch import Notice, follow, snapshot

__all__ = [
    "KeyError_", "Model", "Notice", "Pane", "RexConnection", "RexError", "TargetError",
    "WaitTimeout", "create_demo", "destroy_demos", "follow", "new_pane", "new_session", "open_pane",
    "parse_key",
    "read_screen", "read_status", "render_model", "render_status", "resolve_pane",
    "send_keys", "send_prompt", "send_text", "snapshot", "summary_line",
]
