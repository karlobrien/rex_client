"""Turn changes in agent status into alerts. A second front end over the same core: it uses
the model and follow() but none of the text rendering in tree.py.

`Notifier` is pure (Model in, alerts out); `deliver` is the only part that touches the OS.
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass

from .model import TERMINAL, Model, URGENCY, blocks_in_view
from .watch import Notice, follow

DEFAULT_ON = ("blocked", "error", "done")


@dataclass(frozen=True)
class Alert:
    block_id: str
    where: str       # "session / pane label"
    state: str
    kind: str        # for blocked: permission | question | auth
    app: str
    msg: str

    @property
    def title(self) -> str:
        what = f"{self.state} ({self.kind})" if self.kind else self.state
        return f"{self.app + ': ' if self.app else ''}{what}"

    @property
    def body(self) -> str:
        return f"{self.where}\n{self.msg}" if self.msg else self.where


class Notifier:
    """Remembers the last report seen per pane and returns an Alert for each new report
    that is in one of the `on` states. The first model seen is a baseline and alerts
    nothing, so starting the notifier doesn't announce what was already true. A new Model
    object (a reconnect) is a new baseline for the same reason."""

    def __init__(self, on=DEFAULT_ON):
        self.on = set(on)
        self._model: Model | None = None
        self._seen: dict[str, str] = {}   # block_id -> updated_at of the last report seen

    def update(self, model: Model) -> list[Alert]:
        baseline = model is not self._model
        self._model = model
        seen: dict[str, str] = {}
        alerts = []
        for sid in model.order:
            view = model.views.get(sid) or {}
            for b in blocks_in_view(view):
                bid = b["block_id"]
                if b.get("creator_name") != TERMINAL:
                    continue
                rec = model.block_summary(bid)
                if not rec:
                    continue
                stamp = rec.get("updated_at", "")
                seen[bid] = stamp
                state = rec.get("state") if rec.get("state") in URGENCY else "idle"
                if baseline or self._seen.get(bid) == stamp or state not in self.on:
                    continue
                label = b.get("label") or bid[-6:]
                alerts.append(Alert(
                    bid, f"{model.labels.get(sid) or sid[-6:]} / {label}", state,
                    rec.get("kind") or "", rec.get("effective_app") or rec.get("app") or "",
                    rec.get("msg") or rec.get("title") or ""))
        self._seen = seen
        return alerts


async def deliver(alert: Alert, desktop: bool = True) -> None:
    """Show the alert on the desktop (notify-send) if it is installed."""
    if not desktop or not shutil.which("notify-send"):
        return
    urgency = "critical" if alert.state in ("blocked", "error") else "normal"
    proc = await asyncio.create_subprocess_exec(
        "notify-send", "-a", "rex", "-u", urgency, "--", alert.title, alert.body,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await proc.wait()


async def run(path: str | None, on=DEFAULT_ON, desktop: bool = True, out=print) -> None:
    """Follow the server forever, printing and delivering an alert for each new report."""
    notifier = Notifier(on)
    async for item in follow(path, name="rex-notify"):
        if isinstance(item, Notice):
            out(f"# {item.text}")
            continue
        for a in notifier.update(item):
            out(f"{a.title} - {a.where}" + (f" - {a.msg}" if a.msg else ""))
            await deliver(a, desktop)
