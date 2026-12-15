# rex-client

An unofficial Python client for the [Rex](https://www.superlogical.com/rex) agent
multiplexer's Linux server. It's a learning project: Rex's own GUI isn't available on
Linux yet, so this talks to the server directly to see what it does.

Not affiliated with Superlogical. It was written against Rex server 1.0.1 (API
revision 31) and may break on other versions.

It gives you a command line, a desktop notifier and a terminal dashboard. All three
are built on the same library.

## What it needs

- A running Rex server, reachable on its Unix socket
  (`/run/user/<uid>/rex/server.sock`, or the `unix://` address in `REX_SERVER`).
  `rex server status` shows whether one is running. For a server on another machine,
  see [Remote servers](#remote-servers).
- Python 3.14 or newer and [uv](https://docs.astral.sh/uv/).
- `notify-send` for desktop notifications (optional).

```
uv sync
uv run python -m rexclient --help
```

## Commands

Run each as `uv run python -m rexclient <command>`.

| Command | What it does |
|---|---|
| `server` | Handshake with the server and print `server.status` |
| `status` | One row per terminal pane: agent state, app, foreground process, message |
| `tree` | Sessions, windows, layout and panes |
| `watch` | Print the tree, then again whenever something changes; reconnects on its own |
| `notify` | Desktop notification when an agent is blocked, errors or finishes (`--on`, `--no-desktop`) |
| `tui` | Interactive dashboard: pane table, selected pane's screen, a line to type into it, a button to open a new pane |
| `send TARGET TEXT` | Paste text into a pane (`--enter`, `--wait SECS` to wait for the agent to settle) |
| `key TARGET KEYS...` | Press keys, e.g. `enter ctrl+c up shift+tab` |
| `screen TARGET` | Print what a pane shows (`--format text|html|vt`, `--lines N`) |
| `demo`, `demo-clean` | Create or remove a throwaway three-pane session |

`TARGET` is a block ID (or its last 6 characters), or the label of a session that has
one terminal.

### Dashboard keys

`Tab` moves to the input line, where Enter sends the text to the selected pane. An empty
Enter presses Enter. The `+ New pane` button (or `Ctrl+N`) splits the selected pane and opens a
new shell to its right, or starts a session with one shell if there are no panes. `F2` sends Ctrl+C, `F3` Esc, `F4` Shift+Tab, `F1` returns to the
table and `Ctrl+Q` quits.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Unexpected error (a bug) |
| 2 | Usage error: bad arguments, an unknown `notify --on` state, or conflicting options |
| 3 | Cannot reach the server, or the connection dropped |
| 4 | `--host`: ssh could not open the tunnel |
| 5 | No pane or session matches the name, or it matches more than one |
| 6 | Unknown key or modifier name |
| 7 | The server refused a request |
| 8 | `send --wait` timed out with no new status report |

Errors print `error: <reason>` on stderr. `watch`, `notify` and `tui` keep retrying when
the server is unreachable instead of exiting with 3.

## Remote servers

`--host [USER@]HOST` reaches a Rex server on another machine over SSH. The client runs
`ssh -N -L` to forward the remote server's socket to a temporary local one, runs the
command against it, and closes the tunnel when the command ends.

```
uv run python -m rexclient --host me@homeserver tui
```

- The host needs `sshd` and a running Rex server. SSH does the login and encryption, so
  the server needs no `--allow-anonymous`.
- It uses your normal ssh keys and config, and never asks for a password: set up key
  login first (`ssh me@homeserver` should work without a prompt).
- The remote socket defaults to `/run/user/<uid>/rex/server.sock` for the SSH user. For a
  shared server, pass `--remote-socket /run/rex/server.sock`.
- `--ssh-option OPT` (repeatable) passes `-o OPT` to ssh, e.g.
  `--ssh-option IdentityFile=~/.ssh/other_key`.
- `--host` can't be combined with `--socket`.

## How it's built

```
front ends   __main__.py (CLI)   notify.py   tui.py
presentation tree.py              (state → text)
actions      actions.py  pane.py  keys.py     (do things to a pane)
sync         watch.py                         (snapshot, events, reconnect)
state        model.py                         (pure, no I/O)
transport    conn.py                          (WebSocket, handshake, requests)
             tunnel.py                        (ssh socket forwarding for --host)
```

A front end imports from the package (`from rexclient import follow, open_pane,
send_prompt`). `follow()` is an async iterator that yields the current `Model` after each
burst of changes and a `Notice` when the connection state changes. The model applies the
server's ordering rules (skip events covered by the snapshot, re-fetch a view only when
its revision is higher) and does no I/O, so it's tested without a server.

Agent status comes from the Program Status Protocol (OSC 7501). Programs such as Claude
Code report `idle`, `working`, `done`, `blocked` or `error` on their own, and the server
passes that on.

## Limits

- The screen preview is a text snapshot polled once a second. It has no colors or cursor,
  and it isn't a live terminal view. Streaming the terminal needs the data WebSocket and
  a terminal emulator, which this doesn't have yet.
- Remote servers work through SSH only (`--host`). No direct TCP or Tailscale connections.
- The dashboard can add panes but not close, move or rename them.
- A connected client has full control of the server. The server has no read-only mode that
  I found, so `watch`, `status` and `notify` are read-only only because they never send input.
- `send --wait` polls for a new status report, so it only works with programs that report
  status.

## Tests

```
uv run pytest
```

The tests run without a server, using fake connections and Textual's headless mode.

## License

[MIT](LICENSE)
