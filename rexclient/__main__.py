import argparse
import asyncio
import json

from .conn import RexConnection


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


def main() -> None:
    p = argparse.ArgumentParser(prog="rexclient")
    p.add_argument("--socket", help="path to the server's Unix socket")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="handshake and print server.status")
    args = p.parse_args()
    asyncio.run({"status": cmd_status}[args.cmd](args))


main()
