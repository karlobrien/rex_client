import argparse
import asyncio
import json
import os
import sys
import time

from . import notify
from .conn import default_socket
from .exitcodes import Exit, classify
from .tunnel import ssh_tunnel
from .model import URGENCY
from . import (Notice, RexConnection, WaitTimeout, create_demo,
               destroy_demos, follow, open_pane, read_screen, render_model, render_status,
               send_keys, send_prompt, snapshot)


def fail(code: Exit, message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(int(code))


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
    """Open a connection, find the pane named on the command line, and run
    `action(conn, pane)`. Library errors propagate to main(), which turns them into exit codes."""
    conn = await RexConnection.open(args.socket)
    try:
        pane = await open_pane(conn, args.target, args.session)
        return await action(conn, pane)
    finally:
        await conn.close()


async def cmd_send(args) -> None:
    text = sys.stdin.read() if args.text == "-" else args.text

    async def act(conn, pane):
        try:
            state = await send_prompt(conn, pane, text, args.enter, args.wait)
        except WaitTimeout:
            fail(Exit.TIMEOUT, f"timed out after {args.wait:g}s without a new status report "
                               "(does the program in this pane report status?)")
        if state:
            print(f"settled: {state}", file=sys.stderr)

    await with_pane(args, act)


async def cmd_key(args) -> None:
    async def act(conn, pane):
        await send_keys(conn, pane, args.keys)

    await with_pane(args, act)


async def cmd_screen(args) -> None:
    async def act(conn, pane):
        out = await read_screen(conn, pane, args.format, trim=not args.no_trim, unwrap=args.unwrap)
        if args.lines:
            out = "\n".join(out.rstrip("\n").split("\n")[-args.lines:])
        print(out.rstrip("\n") if args.format == "text" else out)

    await with_pane(args, act)


async def cmd_watch(args) -> None:
    async for item in follow(args.socket):
        stamp = time.strftime("%H:%M:%S")
        if isinstance(item, Notice):
            print(f"# {stamp} {item.text}", flush=True)
        else:
            print(f"--- {stamp}")
            print("\n".join(render_model(item)), flush=True)


async def cmd_notify(args) -> None:
    on = [x for x in args.on.split(",") if x]
    bad = set(on) - set(URGENCY)
    if bad:
        fail(Exit.USAGE, f"unknown state {', '.join(sorted(bad))} (choose from {', '.join(URGENCY)})")
    await notify.run(args.socket, on, desktop=not args.no_desktop,
                     out=lambda m: print(f"{time.strftime('%H:%M:%S')} {m}", flush=True))


async def cmd_demo(args) -> None:
    conn = await RexConnection.open(args.socket)
    try:
        print("created", await create_demo(conn))
    finally:
        await conn.close()


async def cmd_demo_clean(args) -> None:
    conn = await RexConnection.open(args.socket)
    try:
        for sid in await destroy_demos(conn):
            print("destroyed", sid)
    finally:
        await conn.close()


def main() -> None:
    p = argparse.ArgumentParser(prog="rexclient")
    p.add_argument("--socket", help="path to the server's Unix socket")
    p.add_argument("--host", metavar="[USER@]HOST",
                   help="reach a Rex server on another machine by forwarding its socket over ssh")
    p.add_argument("--remote-socket", metavar="PATH",
                   help="with --host: the server's socket on that machine "
                        "(default: /run/user/<uid>/rex/server.sock)")
    p.add_argument("--ssh-option", action="append", default=[], metavar="OPT",
                   help="with --host: pass -o OPT to ssh (repeatable), e.g. IdentityFile=~/.ssh/key")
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
    sp = sub.add_parser("notify", help="desktop notification when an agent is blocked, errors or finishes")
    sp.add_argument("--on", default=",".join(notify.DEFAULT_ON), metavar="STATES",
                    help="comma-separated states to notify on (default: %(default)s)")
    sp.add_argument("--no-desktop", action="store_true", help="only print, no notify-send")
    sub.add_parser("tui", help="interactive dashboard of all agent panes")
    sub.add_parser("demo", help="create a throwaway demo session")
    sub.add_parser("demo-clean", help="destroy demo sessions")
    args = p.parse_args()
    if args.host and args.socket:
        p.error("use --host or --socket, not both")
    if (args.remote_socket or args.ssh_option) and not args.host:
        p.error("--remote-socket and --ssh-option need --host")
    try:
        if args.host:
            with ssh_tunnel(args.host, args.remote_socket, args.ssh_option) as local:
                args.socket = local
                dispatch(args)
        else:
            dispatch(args)
    except BrokenPipeError:  # e.g. piped into `head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except Exception as e:
        code = classify(e)
        if code is None:
            raise
        msg = str(e) or type(e).__name__
        if code is Exit.NO_SERVER:
            msg = f"cannot reach the server at {args.socket or default_socket()}: {msg}"
        fail(code, msg)


def dispatch(args) -> None:
    if args.cmd == "tui":  # Textual runs its own event loop
        from .tui import run
        return run(args.socket)
    handlers = {"server": cmd_status, "status": cmd_status_table, "tree": cmd_tree, "watch": cmd_watch, "notify": cmd_notify, "send": cmd_send, "key": cmd_key, "screen": cmd_screen, "demo": cmd_demo, "demo-clean": cmd_demo_clean}
    try:
        asyncio.run(handlers[args.cmd](args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
