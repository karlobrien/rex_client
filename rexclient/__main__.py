import argparse
import asyncio
import json
import sys
import time

from .conn import RexConnection
from .keys import KeyError_
from .model import Model
from .pane import TargetError, read_screen, read_status, resolve_pane, send_keys, send_text, wait_settled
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


async def with_pane(args, action):
    """Open a connection, find the pane named on the command line, attach to its session
    (the server requires it), and run `action(conn, pane)`."""
    conn = await RexConnection.open(args.socket)
    try:
        try:
            pane = await resolve_pane(conn, args.target, args.session)
        except TargetError as e:
            sys.exit(f"error: {e}")
        await conn.call("session.attach", {"session_id": pane.session_id})
        return await action(conn, pane)
    finally:
        await conn.close()


async def cmd_send(args) -> None:
    text = sys.stdin.read() if args.text == "-" else args.text

    async def act(conn, pane):
        before = await read_status(conn, pane) if args.wait else None
        await send_text(conn, pane, text)
        if args.enter:
            await asyncio.sleep(0.2)  # let the program take the paste before the key
            await send_keys(conn, pane, ["enter"])
        if args.wait:
            state = await wait_settled(conn, pane, before, args.wait)
            if state is None:
                sys.exit(f"timed out after {args.wait:g}s without a new status report "
                         "(does the program in this pane report status?)")
            print(f"settled: {state}", file=sys.stderr)

    await with_pane(args, act)


async def cmd_key(args) -> None:
    async def act(conn, pane):
        try:
            await send_keys(conn, pane, args.keys)
        except KeyError_ as e:
            sys.exit(f"error: {e}")

    await with_pane(args, act)


async def cmd_screen(args) -> None:
    async def act(conn, pane):
        out = await read_screen(conn, pane, args.format, trim=not args.no_trim, unwrap=args.unwrap)
        if args.lines:
            out = "\n".join(out.rstrip("\n").split("\n")[-args.lines:])
        print(out.rstrip("\n") if args.format == "text" else out)

    await with_pane(args, act)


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
    def pane_args(sp):
        sp.add_argument("target", help="block ID (or its last 6 characters), or the label of a "
                                       "session with one terminal; '' means the pane this runs in")
        sp.add_argument("-s", "--session", help="search for the block only in this session")

    sp = sub.add_parser("send", help="type text into a pane (as one paste)")
    pane_args(sp)
    sp.add_argument("text", help="the text, or - to read it from stdin")
    sp.add_argument("--enter", action="store_true", help="press Enter after the text")
    sp.add_argument("--wait", type=float, metavar="SECS",
                    help="then wait up to SECS for the agent's status to settle (done/idle/blocked/error)")
    sp = sub.add_parser("key", help="press keys in a pane, e.g. enter ctrl+c up shift+tab")
    pane_args(sp)
    sp.add_argument("keys", nargs="+")
    sp = sub.add_parser("screen", help="print what a pane shows")
    pane_args(sp)
    sp.add_argument("--format", choices=["text", "html", "vt"], default="text")
    sp.add_argument("--lines", type=int, metavar="N", help="only the last N lines")
    sp.add_argument("--no-trim", action="store_true", help="keep trailing spaces")
    sp.add_argument("--unwrap", action="store_true", help="join lines the terminal wrapped")
    sub.add_parser("demo", help="create a throwaway demo session")
    sub.add_parser("demo-clean", help="destroy demo sessions")
    args = p.parse_args()
    handlers = {"server": cmd_status, "status": cmd_status_table, "tree": cmd_tree, "watch": cmd_watch, "send": cmd_send, "key": cmd_key, "screen": cmd_screen, "demo": cmd_demo, "demo-clean": cmd_demo_clean}
    try:
        asyncio.run(handlers[args.cmd](args))
    except KeyboardInterrupt:
        pass


main()
