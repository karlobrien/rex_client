import argparse
import asyncio
import json
import time

from .conn import RexConnection
from .model import Model
from .tree import render_model, render_status
from .watch import snapshot, watch_forever


async def cmd_status(args) -> None:
    conn = await RexConnection.open(args.socket)
    try:
        w = conn.welcome
        print(f"protocol:     {w['protocol']}")
        print(f"api revision: {w.get('api_revision')} (server speaks up to {w.get('api_server_revision')})")
        print(f"client id:    {w.get('client', {}).get('id')}")
        print(f"max message:  {w['limits']['max_message_bytes']} bytes")
        print(f"features:     {w.get('features')}")
        print()
        status = await conn.call("server.status")
        print(json.dumps(status, indent=2))
    finally:
        await conn.close()


async def cmd_tree(args) -> None:
    conn = await RexConnection.open(args.socket)
    try:
        print("\n".join(render_model(await snapshot(conn))))
    finally:
        await conn.close()


async def cmd_status_table(args) -> None:
    conn = await RexConnection.open(args.socket)
    try:
        print("\n".join(render_status(await snapshot(conn))))
    finally:
        await conn.close()


async def cmd_watch(args) -> None:
    def show(m: Model) -> None:
        print(f"--- {time.strftime('%H:%M:%S')}")
        print("\n".join(render_model(m)), flush=True)

    def state(msg: str) -> None:
        print(f"# {time.strftime('%H:%M:%S')} {msg}", flush=True)

    await watch_forever(args.socket, show, state)


DEMO_LABEL = "rexclient-demo"


async def cmd_demo(args) -> None:
    """Create a throwaway session: one window, a split, and a stacked second pane."""
    conn = await RexConnection.open(args.socket)
    try:
        sh = "com.superlogical.terminal.shell"
        layout = {
            "split": {
                "direction": "horizontal",
                "ratio": 0.6,
                "before": {"block": {"flavor": sh, "label": "editor"}},
                "after": {
                    "split": {
                        "direction": "vertical",
                        "before": {"block": {"flavor": sh, "label": "tests"}},
                        "after": {"block": {"flavor": sh, "label": "logs"}},
                    }
                },
            }
        }
        r = await conn.call(
            "session.create",
            {"label": DEMO_LABEL, "initial_windows": [{"window_label": "main", "layout": layout}]},
        )
        print("created", r["session_id"])
    finally:
        await conn.close()


async def cmd_demo_clean(args) -> None:
    """Destroy every session labelled with the demo label, and nothing else."""
    conn = await RexConnection.open(args.socket)
    try:
        for s in (await conn.call("session.list"))["sessions"] or []:
            if s.get("label") == DEMO_LABEL:
                await conn.call("session.attach", {"session_id": s["session_id"]})
                await conn.call("session.destroy", {"session_id": s["session_id"]})
                print("destroyed", s["session_id"])
    finally:
        await conn.close()


def main() -> None:
    p = argparse.ArgumentParser(prog="rexclient")
    p.add_argument("--socket", help="path to the server's Unix socket")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("server", help="handshake and print server.status")
    sub.add_parser("status", help="one line per terminal pane: agent state, app, foreground process")
    sub.add_parser("tree", help="print sessions, windows and panes")
    sub.add_parser("watch", help="print the tree, then reprint it whenever something changes")
    sub.add_parser("demo", help="create a throwaway demo session")
    sub.add_parser("demo-clean", help="destroy demo sessions")
    args = p.parse_args()
    handlers = {"server": cmd_status, "status": cmd_status_table, "tree": cmd_tree, "watch": cmd_watch, "demo": cmd_demo, "demo-clean": cmd_demo_clean}
    try:
        asyncio.run(handlers[args.cmd](args))
    except KeyboardInterrupt:
        pass


main()
