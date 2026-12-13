"""Render sessions as a text tree: session > window > layer > split/pane."""

from __future__ import annotations

from .conn import RexConnection


def short(id_: str | None) -> str:
    """Last six hex digits, the form the CLI uses for short IDs."""
    return (id_ or "?")[-6:]


def _layout_lines(node: dict | None, blocks: dict[str, dict], focused: str | None) -> list[str]:
    """Lines for one layout node. A node is a leaf (block_id) or a split."""
    if not node:
        return ["(empty)"]
    split = node.get("split")
    if split:
        d = split.get("direction", "?")
        arrow = "left|right" if d == "horizontal" else "top/bottom"
        ratio = split.get("ratio")
        head = f"split {d} ({arrow}) ratio={ratio:.2f}" if isinstance(ratio, (int, float)) else f"split {d}"
        lines = [head]
        for name in ("before", "after"):
            sub = _layout_lines(split.get(name), blocks, focused)
            lines.append(f"├─ {name}: {sub[0]}" if name == "before" else f"└─ {name}: {sub[0]}")
            pad = "│  " if name == "before" else "   "
            lines.extend(pad + s for s in sub[1:])
        return lines
    bid = node.get("block_id")
    b = blocks.get(bid or "", {})
    flavor = b.get("flavor", "?").rsplit(".", 1)[-1]
    label = b.get("label") or ""
    mark = " *" if bid and bid == focused else ""
    owner = f" owner={short(b['owner'])}" if b.get("owner") else ""
    return [f"pane {short(bid)} [{flavor}] {label!r}{mark}{owner}"]


def render_view(session: dict, view: dict) -> list[str]:
    out = [f"session {short(session['session_id'])}  {session.get('label', '')!r}  rev={view.get('revision')}"]
    windows = view.get("windows") or []
    if not windows:
        out.append("  (no windows)")
    active = view.get("active_window_id")
    for wi, w in enumerate(windows, 1):
        mark = " (active)" if w.get("window_id") == active else ""
        out.append(f"  window {wi} {short(w.get('window_id'))}  {w.get('label', '')!r}{mark}")
        focused = w.get("focused_block_id")
        for layer in w.get("layers") or []:
            blocks = {b["block_id"]: b for b in layer.get("blocks") or [] if b.get("block_id")}
            kind = layer.get("kind", "?")
            extra = "" if kind == "tiled" else f" bounds={layer.get('bounds')} state={layer.get('state', 'normal')}"
            out.append(f"    {kind} layer {short(layer.get('layer_id'))}{extra}")
            for line in _layout_lines(layer.get("layout"), blocks, focused):
                out.append("      " + line)
    return out


async def fetch_tree(conn: RexConnection) -> list[str]:
    """One snapshot of every session on the server, as text lines."""
    sessions = (await conn.call("session.list"))["sessions"] or []
    if not sessions:
        return ["(no sessions)"]
    lines: list[str] = []
    for s in sessions:
        # session.view needs the connection attached to the session. attach returns the view.
        attached = await conn.call("session.attach", {"session_id": s["session_id"]})
        lines.extend(render_view(s, attached["view"]))
        await conn.call("session.detach", {"session_id": s["session_id"]})
    return lines


def render_model(model) -> list[str]:
    """Text lines for every session a Model holds, in server order."""
    if not model.order:
        return ["(no sessions)"]
    lines: list[str] = []
    for sid in model.order:
        s = {"session_id": sid, "label": model.labels.get(sid, "")}
        view = model.views.get(sid)
        if view is None:
            lines.append(f"session {short(sid)}  {s['label']!r}  (loading)")
        else:
            lines.extend(render_view(s, view))
    return lines
