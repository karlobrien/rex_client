import os
import stat
import sys

import pytest

from rexclient.tunnel import TunnelError, remote_socket_path, ssh_tunnel

# A stand-in for ssh. `id -u` answers 1234; `-L local:remote` creates the local
# socket path (a plain file is enough: the tunnel only waits for it to exist)
# and stays up until killed. FAKE_SSH_FAIL makes it exit with an error instead.
FAKE = """#!{py}
import os, sys, time
a = sys.argv[1:]
if os.environ.get("FAKE_SSH_FAIL"):
    sys.stderr.write(os.environ["FAKE_SSH_FAIL"] + "\\n"); sys.exit(255)
open(os.environ["FAKE_SSH_LOG"], "a").write(" ".join(a) + "\\n")
if "id" in a:
    print(1234); sys.exit(0)
if "-L" in a:
    local = a[a.index("-L") + 1].split(":")[0]
    open(local, "w").close()
    time.sleep(60)
"""


@pytest.fixture
def fake_ssh(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    exe = bin_ / "ssh"
    exe.write_text(FAKE.format(py=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    monkeypatch.delenv("FAKE_SSH_FAIL", raising=False)
    return log


def test_remote_socket_uses_the_remote_user_id(fake_ssh):
    assert remote_socket_path("me@box") == "/run/user/1234/rex/server.sock"


def test_tunnel_yields_a_local_socket_and_cleans_up(fake_ssh):
    with ssh_tunnel("me@box") as local:
        assert os.path.exists(local)
        folder = os.path.dirname(local)
    assert not os.path.exists(folder)
    forward = [l for l in fake_ssh.read_text().splitlines() if "-L" in l][0]
    assert f"{local}:/run/user/1234/rex/server.sock" in forward
    assert "BatchMode=yes" in forward and forward.endswith("-- me@box")


def test_explicit_remote_socket_skips_the_uid_lookup(fake_ssh):
    with ssh_tunnel("box", remote_socket="/run/rex/server.sock"):
        pass
    lines = fake_ssh.read_text().splitlines()
    assert not any(" id " in f" {l} " for l in lines)
    assert any(":/run/rex/server.sock" in l for l in lines)


def test_options_are_passed_to_ssh(fake_ssh):
    with ssh_tunnel("box", remote_socket="/s", options=["IdentityFile=/k"]):
        pass
    assert "-o IdentityFile=/k" in fake_ssh.read_text()


def test_ssh_failure_reports_its_message(fake_ssh, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_FAIL", "Permission denied (publickey)")
    with pytest.raises(TunnelError, match="Permission denied"):
        with ssh_tunnel("box", remote_socket="/s"):
            pass


def test_uid_lookup_failure_reports_ssh_message(fake_ssh, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_FAIL", "No route to host")
    with pytest.raises(TunnelError, match="No route to host"):
        remote_socket_path("box")


def test_host_that_looks_like_an_option_is_refused(fake_ssh):
    with pytest.raises(TunnelError):
        with ssh_tunnel("-oProxyCommand=evil", remote_socket="/s"):
            pass


def test_missing_ssh_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(TunnelError, match="ssh not found"):
        with ssh_tunnel("box", remote_socket="/s"):
            pass
