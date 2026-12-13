"""Render a Model as text: a tree of sessions, windows and panes, or a status table."""

from __future__ import annotations

from .model import TERMINAL, URGENCY, Model, blocks_in_view


def short(id_: str | None) -> str:
    """Last six hex digits, the form the CLI uses for short IDs."""
    return (id_ or "?")[-6:]


def clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


# -- one pane's status ------------------------------------------------------

def state_label(rec: dict) -> str:
    st = rec.get("state") if rec.get("state") in URGENCY else "idle"
    if st == "blocked":
        return "BLOCKED" + (f" ({rec['kind']})" if rec.get("kind") else "")
    if st == "error":
        return "ERROR"
    if st == "working" and isinstance(rec.get("progress"), int):
        return f"working {rec['progress']}%"
    return st


def foreground_name(fg: dict | None) -> str:
    """The name to show for a foreground process: script, then argv0, then name."""
    if not fg:
        return ""
    base = lambda p: p.rsplit("/", 1)[-1]
    return base(fg.get("script", "")) or base(fg.get("argv0", "")).lstrip("-") or fg.get("name", "")


def pane_note(model: Model, bid: str) -> str:
    """'[BLOCKED (permission)] app=claude "Apply changes?"  fg=claude' for one pane."""
    rec = model.block_summary(bid)
    parts = []
    if rec:
        parts.append(f"[{state_label(rec)}]")
        app = rec.get("effective_app") or rec.get("app")
        if app:
            parts.append(f"app={app}")
        text = rec.get("msg") or rec.get("title")
        if text:
            parts.append(repr(clip(text, 40)))
    fg = foreground_name(model.foreground.get(bid))
    if fg:
        parts.append(f"fg={fg}")
    return " ".join(parts)


# -- tree --------------------------------------------------------------------

def _layout_lines(node, blocks: dict[str, dict], focused, notes: dict[str, str]) -> list[str]:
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
            sub = _layout_lines(split.get(name), blocks, focused, notes)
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
    note = f"  {notes[bid]}" if bid in notes and notes[bid] else ""
    return [f"pane {short(bid)} [{flavor}] {label!r}{mark}{owner}{note}"]


def render_view(session: dict, view: dict, notes: dict[str, str] | None = None) -> list[str]:
    notes = notes or {}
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
            for line in _layout_lines(layer.get("layout"), blocks, focused, notes):
                out.append("      " + line)
    return out


def summary_line(model: Model) -> str:
    counts = model.counts()
    if not counts:
        return ""
    return "agents: " + ", ".join(f"{counts[s]} {s}" for s in URGENCY if s in counts)


def render_model(model: Model) -> list[str]:
    """Text lines for every session a Model holds, in server order."""
    if not model.order:
        return ["(no sessions)"]
    lines: list[str] = []
    if (s := summary_line(model)):
        lines.append(s)
    for sid in model.order:
        info = {"session_id": sid, "label": model.labels.get(sid, "")}
        view = model.views.get(sid)
        if view is None:
            lines.append(f"session {short(sid)}  {info['label']!r}  (loading)")
            continue
        notes = {b["block_id"]: pane_note(model, b["block_id"]) for b in blocks_in_view(view)}
        lines.extend(render_view(info, view, notes))
    return lines


# -- status table ------------------------------------------------------------

def status_rows(model: Model) -> list[list[str]]:
    """One row per terminal pane: session, window, pane, label, state, app, fg, message."""
    rows = []
    for sid in model.order:
        view = model.views.get(sid)
        if not view:
            continue
        for wi, w in enumerate(view.get("windows") or [], 1):
            for l in w.get("layers") or []:
                for b in l.get("blocks") or []:
                    bid = b.get("block_id")
                    if not bid or b.get("creator_name") != TERMINAL:
                        continue
                    rec = model.block_summary(bid) or {}
                    rows.append([
                        model.labels.get(sid, "") or short(sid),
                        f"{wi}:{w.get('label', '')}",
                        short(bid),
                        b.get("label", ""),
                        state_label(rec) if rec else "-",
                        (rec.get("effective_app") or rec.get("app") or "") if rec else "",
                        foreground_name(model.foreground.get(bid)),
                        clip(rec.get("msg") or rec.get("title") or "", 40) if rec else "",
                    ])
    return rows


HEADER = ["SESSION", "WINDOW", "PANE", "LABEL", "STATE", "APP", "FG", "MESSAGE"]


def render_status(model: Model) -> list[str]:
    rows = status_rows(model)
    if not rows:
        return ["(no terminals)"]
    table = [HEADER] + rows
    widths = [max(len(r[i]) for r in table) for i in range(len(HEADER))]
    return ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in table]
