import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from websockets.exceptions import ConnectionClosedError

from rexclient import (KeyError_, RexError, TargetError, WaitTimeout, __main__ as cli)
from rexclient.exitcodes import Exit, classify
from rexclient.tunnel import TunnelError

from .test_pane import FakeConn

ROOT = Path(__file__).resolve().parent.parent


def test_codes_are_distinct():
    values = [int(e) for e in Exit]
    assert len(values) == len(set(values))


@pytest.mark.parametrize("exc, code", [
    (TunnelError("x"), Exit.TUNNEL),
    (TargetError("x"), Exit.NO_TARGET),
    (KeyError_("x"), Exit.BAD_KEY),
    (RexError("c", "m", 400), Exit.SERVER_ERROR),
    (WaitTimeout("x"), Exit.TIMEOUT),
    (FileNotFoundError("sock"), Exit.NO_SERVER),
    (ConnectionRefusedError(), Exit.NO_SERVER),
    (ConnectionError("closed"), Exit.NO_SERVER),
    (ConnectionClosedError(None, None), Exit.NO_SERVER),
    (asyncio.TimeoutError(), Exit.NO_SERVER),
])
def test_classify(exc, code):
    assert classify(exc) is code


def test_unknown_errors_are_not_classified():
    assert classify(ValueError("bug")) is None


def cli_run(*argv, timeout=20):
    return subprocess.run([sys.executable, "-m", "rexclient", *argv], cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout)


def test_missing_socket_exits_3_with_a_message(tmp_path):
    r = cli_run("--socket", str(tmp_path / "none.sock"), "tree")
    assert r.returncode == Exit.NO_SERVER
    assert r.stderr.startswith("error:") and "Traceback" not in r.stderr


def test_bad_notify_state_exits_2():
    r = cli_run("notify", "--on", "bogus")
    assert r.returncode == Exit.USAGE and "unknown state" in r.stderr


def test_conflicting_options_exit_2(tmp_path):
    assert cli_run("--host", "x", "--socket", "y", "tree").returncode == 2


def test_ssh_failure_exits_4(tmp_path, monkeypatch):
    bad = tmp_path / "bin"
    bad.mkdir()
    ssh = bad / "ssh"
    ssh.write_text("#!/bin/sh\necho 'Permission denied (publickey)' >&2\nexit 255\n")
    ssh.chmod(0o755)
    r = subprocess.run([sys.executable, "-m", "rexclient", "--host", "box", "tree"], cwd=ROOT,
                       capture_output=True, text=True, timeout=20,
                       env={"PATH": f"{bad}:/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode == Exit.TUNNEL and "Permission denied" in r.stderr


def run_main(monkeypatch, conn, *argv):
    async def fake_open(path=None, **kw):
        return conn
    monkeypatch.setattr(cli.RexConnection, "open", fake_open)
    monkeypatch.setattr(sys, "argv", ["rexclient", *argv])
    with pytest.raises(SystemExit) as e:
        cli.main()
    return e.value.code


def test_unknown_pane_exits_5(monkeypatch, capsys):
    class C(FakeConn):
        async def close(self): pass
    assert run_main(monkeypatch, C(), "screen", "nope") == Exit.NO_TARGET
    assert "nope" in capsys.readouterr().err


def test_unknown_key_exits_6(monkeypatch, capsys):
    from .test_pane import blk

    class C(FakeConn):
        async def close(self): pass
    assert run_main(monkeypatch, C(blocks=[blk(0xabc123)]), "key", "abc123", "notakey") == Exit.BAD_KEY


def test_server_rejection_exits_7(monkeypatch):
    class C(FakeConn):
        async def close(self): pass
        async def call(self, method, payload=None):
            raise RexError("denied", "no", 403)
    assert run_main(monkeypatch, C(), "tree") == Exit.SERVER_ERROR


def test_wait_timeout_exits_8(monkeypatch, capsys):
    from .test_pane import blk

    class C(FakeConn):
        async def close(self): pass

    async def timed_out(*a, **k):
        raise WaitTimeout("no new status report")
    monkeypatch.setattr(cli, "send_prompt", timed_out)
    assert run_main(monkeypatch, C(blocks=[blk(0xabc123)]), "send", "abc123", "hi", "--wait", "1") == Exit.TIMEOUT
    assert "timed out" in capsys.readouterr().err
