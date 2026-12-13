"""In-memory picture of the server's sessions, kept current by applying events.

No I/O here. `apply_event` updates what it can from the event itself and returns the
sessions whose view must be fetched again; the caller does the fetching and passes the
result to `set_view`. That keeps the ordering rules testable without a server.

Rules from the server's API guide:
  - events with seq <= the snapshot response's seq are already in the snapshot (caller)
  - session_view_changed carries only a revision, and may arrive out of revision order,
    so fetch the view only when the revision is higher than any seen
  - seeing the same change twice must be harmless
"""

from __future__ import annotations

from dataclasses import dataclass, field

TERMINAL = "com.superlogical.terminal"

# Most urgent first. A pane shows its most urgent record.
URGENCY = ["blocked", "error", "done", "working", "idle"]


def top_record(records: dict[str, dict]) -> dict | None:
    """The record a pane should show: the most urgent state, ties going to the most
    recently updated. An unknown state counts as idle, as the protocol asks."""
    best, best_key = None, None
    for r in records.values():
        st = r.get("state") if r.get("state") in URGENCY else "idle"
        key = (URGENCY.index(st), _neg(r.get("updated_at", "")))
        if best_key is None or key < best_key:
            best, best_key = r, key
    return best


def _neg(ts: str) -> tuple:
    # Sort later timestamps first without parsing: compare as negated code points.
    return tuple(-ord(c) for c in ts)


def blocks_in_view(view: dict) -> list[dict]:
    return [b for w in view.get("windows") or [] for l in w.get("layers") or []
            for b in l.get("blocks") or [] if b.get("block_id")]


@dataclass
class Update:
    changed: bool = False                      # something visible changed already
    refresh: set[str] = field(default_factory=set)  # sessions whose view to fetch again


class Model:
    def __init__(self) -> None:
        self.order: list[str] = []             # session ids, in session.list order
        self.labels: dict[str, str] = {}
        self.views: dict[str, dict] = {}
        self.attached: set[str] = set()
        self._seen_rev: dict[str, int] = {}    # highest revision seen per session
        # Per terminal block: reported status records by record id ("" is the root),
        # the foreground process, and the seq its last fetch covered.
        self.status: dict[str, dict[str, dict]] = {}
        self.foreground: dict[str, dict] = {}
        self.filled: set[str] = set()
        self._block_seq: dict[str, int] = {}

    # -- snapshot ---------------------------------------------------------
    def set_sessions(self, sessions: list[dict]) -> None:
        """Replace the session list (from session.list or a bootstrap)."""
        ids = [s["session_id"] for s in sessions]
        for sid in [k for k in self.views if k not in set(ids)]:
            self._drop_view_blocks(sid)  # before the views go, so their blocks are known
        self.order = ids
        self.labels = {s["session_id"]: s.get("label", "") for s in sessions}
        for d in (self.views, self._seen_rev):
            for gone in [k for k in d if k not in self.labels]:
                del d[gone]
        self.attached &= set(ids)

    def set_view(self, session_id: str, view: dict) -> bool:
        """Store a fetched view. A view older than the one held is ignored; returns
        whether it was stored."""
        if session_id not in self.labels:
            return False
        rev = int(view.get("revision", 0))
        held = self.views.get(session_id)
        if held is not None and rev < int(held.get("revision", 0)):
            return False
        old_ids = {b["block_id"] for b in blocks_in_view(held)} if held else set()
        self.views[session_id] = view
        for gone in old_ids - {b["block_id"] for b in blocks_in_view(view)}:
            self._drop_block(gone)
        self._seen_rev[session_id] = max(self._seen_rev.get(session_id, -1), rev)
        if view.get("label") is not None:
            self.labels[session_id] = view["label"]
        return True

    def _drop_block(self, bid: str) -> None:
        for d in (self.status, self.foreground, self._block_seq):
            d.pop(bid, None)
        self.filled.discard(bid)

    def _drop_view_blocks(self, sid: str) -> None:
        for b in blocks_in_view(self.views.get(sid) or {}):
            self._drop_block(b["block_id"])

    # -- per-block status -------------------------------------------------
    def unfilled(self, session_id: str) -> list[str]:
        """Terminal blocks of a session whose current status has not been fetched yet."""
        return [b["block_id"] for b in blocks_in_view(self.views.get(session_id) or {})
                if b.get("creator_name") == TERMINAL and b["block_id"] not in self.filled]

    def set_block_state(self, block_id: str, records: list[dict], process: dict | None, seq: int) -> None:
        """Store a fetched snapshot of one block. It covers every event up to `seq`, so
        events at or below it are skipped later, and it replaces whatever was held."""
        self.status[block_id] = {r.get("id", ""): r for r in records or []}
        if process is not None:
            self.foreground[block_id] = process.get("foreground") or process.get("child") or {}
        self._block_seq[block_id] = seq
        self.filled.add(block_id)

    def block_summary(self, block_id: str) -> dict | None:
        return top_record(self.status.get(block_id) or {})

    def counts(self) -> dict[str, int]:
        """How many panes show each state (by their most urgent record)."""
        out: dict[str, int] = {}
        for bid in self.status:
            r = self.block_summary(bid)
            if r:
                st = r.get("state") if r.get("state") in URGENCY else "idle"
                out[st] = out.get(st, 0) + 1
        return out

    def _apply_block_event(self, bid: str, name: str, p: dict, seq: int | None) -> bool:
        if seq is not None and seq <= self._block_seq.get(bid, -1):
            return False  # the fetch that filled this block already includes it
        if name == "program_status_changed":
            rec = p.get("record")
            if not isinstance(rec, dict):
                return False
            rid = p.get("id") or ""
            if self.status.setdefault(bid, {}).get(rid) == rec:
                return False
            self.status[bid][rid] = rec
            return True
        if name == "program_status_removed":
            held = self.status.get(bid) or {}
            gone = [i for i in p.get("ids") or [] if i in held]
            for i in gone:
                del held[i]
            return bool(gone)
        if name == "process_changed":
            fg = p.get("foreground") or {}
            if self.foreground.get(bid) == fg:
                return False
            self.foreground[bid] = fg
            return True
        return False

    # -- events -----------------------------------------------------------
    def apply_event(self, ev: dict, seq: int | None = None) -> Update:
        """Apply one event payload ({"type": ..., "payload": ...}). `seq` is the event's
        seq on the connection; it lets block events already covered by a fetch be skipped.
        Unknown types are skipped, as the protocol asks."""
        t, p = ev.get("type"), ev.get("payload") or {}
        u = Update()

        if t == "session_created":
            s = p.get("session") or {}
            sid = s.get("session_id")
            if sid and sid not in self.labels:
                self.order.append(sid)
                self.labels[sid] = s.get("label", "")
                u.changed = True
                u.refresh.add(sid)  # not attached yet: the caller attaches, which returns the view

        elif t == "session_destroyed":
            sid = p.get("session_id")
            if sid in self.labels:
                self.order.remove(sid)
                self._drop_view_blocks(sid)
                for d in (self.labels, self.views, self._seen_rev):
                    d.pop(sid, None)
                self.attached.discard(sid)
                u.changed = True

        elif t == "session_moved":
            sid, before = p.get("session_id"), p.get("before_session_id")
            if sid in self.labels:
                self.order.remove(sid)
                if before in self.order:
                    self.order.insert(self.order.index(before), sid)
                else:
                    self.order.append(sid)
                u.changed = True

        elif t == "session_event":
            sid = p.get("session_id")
            inner = p.get("event") or {}
            it, ip = inner.get("type"), inner.get("payload") or {}
            if sid in self.labels:
                if it == "session_label_changed":
                    if self.labels[sid] != ip.get("label"):
                        self.labels[sid] = ip.get("label", "")
                        u.changed = True
                elif it == "block_event":
                    if ip.get("creator_name", TERMINAL) == TERMINAL and ip.get("block_id"):
                        u.changed |= self._apply_block_event(
                            ip["block_id"], ip.get("name", ""), ip.get("payload") or {}, seq)
                elif it == "block_closed":
                    if ip.get("block_id") in self.status or ip.get("block_id") in self.foreground:
                        self._drop_block(ip["block_id"])
                        u.changed = True
                elif it == "session_view_changed":
                    rev = int(ip.get("revision", 0))
                    if rev > self._seen_rev.get(sid, -1):
                        self._seen_rev[sid] = rev
                        u.refresh.add(sid)

        return u


@dataclass(frozen=True)
class PaneInfo:
    session_id: str
    session: str      # session label, or short id
    window: str       # "1:main"
    block_id: str
    label: str


def terminal_panes(model: Model) -> list[PaneInfo]:
    """Every terminal pane the model knows, in session, window and layout order."""
    out = []
    for sid in model.order:
        view = model.views.get(sid) or {}
        for wi, w in enumerate(view.get("windows") or [], 1):
            for l in w.get("layers") or []:
                for b in l.get("blocks") or []:
                    if b.get("block_id") and b.get("creator_name") == TERMINAL:
                        out.append(PaneInfo(sid, model.labels.get(sid) or sid[-6:],
                                            f"{wi}:{w.get('label', '')}", b["block_id"], b.get("label", "")))
    return out
