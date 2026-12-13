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

    # -- snapshot ---------------------------------------------------------
    def set_sessions(self, sessions: list[dict]) -> None:
        """Replace the session list (from session.list or a bootstrap)."""
        ids = [s["session_id"] for s in sessions]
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
        self.views[session_id] = view
        self._seen_rev[session_id] = max(self._seen_rev.get(session_id, -1), rev)
        if view.get("label") is not None:
            self.labels[session_id] = view["label"]
        return True

    # -- events -----------------------------------------------------------
    def apply_event(self, ev: dict) -> Update:
        """Apply one event payload ({"type": ..., "payload": ...}). Unknown types are
        skipped, as the protocol asks."""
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
                elif it == "session_view_changed":
                    rev = int(ip.get("revision", 0))
                    if rev > self._seen_rev.get(sid, -1):
                        self._seen_rev[sid] = rev
                        u.refresh.add(sid)

        return u
