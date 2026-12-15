"""Reach a remote Rex server by forwarding its Unix socket over SSH.

`ssh -N -L <local>:<remote> host` makes the remote server's socket appear as a
local file, so the rest of the client needs no changes. SSH does the login and
encryption, and the server sees the SSH user as the caller.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import time
from typing import Iterator, Sequence


class TunnelError(Exception):
    pass


def _ssh_base(host: str, options: Sequence[str]) -> list[str]:
    if host.startswith("-"):  # would be read as an ssh option
        raise TunnelError(f"invalid host {host!r}")
    cmd = ["ssh", "-o", "BatchMode=yes"]  # keys only; never wait on a prompt
    for opt in options:
        cmd += ["-o", opt]
    return cmd


def _run_ssh(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise TunnelError("ssh not found; install an OpenSSH client") from None
    except subprocess.TimeoutExpired:
        raise TunnelError("timed out talking to the host over ssh") from None


def remote_socket_path(host: str, options: Sequence[str] = (), timeout: float = 15) -> str:
    """The default personal-server socket on the host: /run/user/<uid>/rex/server.sock."""
    r = _run_ssh(_ssh_base(host, options) + ["--", host, "id", "-u"], timeout)
    uid = r.stdout.strip()
    if r.returncode != 0 or not uid.isdigit():
        raise TunnelError(r.stderr.strip() or f"could not read the remote user id (ssh exit {r.returncode})")
    return f"/run/user/{uid}/rex/server.sock"


@contextlib.contextmanager
def ssh_tunnel(
    host: str,
    remote_socket: str | None = None,
    options: Sequence[str] = (),
    timeout: float = 15,
) -> Iterator[str]:
    """Forward the host's Rex socket to a local one for the duration of the block."""
    base = _ssh_base(host, options)  # validates the host before anything is created
    remote = remote_socket or remote_socket_path(host, options, timeout)
    tmp = tempfile.mkdtemp(prefix="rexc-")  # short path: Unix socket paths are limited to ~108 bytes
    local = os.path.join(tmp, "server.sock")
    cmd = base + ["-o", "ExitOnForwardFailure=yes", "-N", "-L", f"{local}:{remote}", "--", host]
    try:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, text=True)
        except FileNotFoundError:
            raise TunnelError("ssh not found; install an OpenSSH client") from None
        try:
            deadline = time.monotonic() + timeout
            while not os.path.exists(local):
                if proc.poll() is not None:
                    raise TunnelError(proc.stderr.read().strip() or f"ssh exited with {proc.returncode}")
                if time.monotonic() > deadline:
                    raise TunnelError(f"ssh did not open the tunnel within {timeout:g}s")
                time.sleep(0.05)
            yield local
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc.stderr:
                proc.stderr.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
