"""Remote deployment failure boundaries and real SSH password/command transport."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
from threading import Event
import shlex
import socket
from unittest.mock import MagicMock

import paramiko
from paramiko.common import AUTH_SUCCESSFUL, AUTH_FAILED, OPEN_SUCCEEDED
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("gpu_remote", ROOT / "deploy/gpu/remote.py")
assert spec is not None and spec.loader is not None
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)


@pytest.fixture
def config_file(tmp_path):
    data = yaml.safe_load((ROOT / "deploy/gpu/remote.example.yaml").read_text())
    assert set(data) == {
        "ssh", "runtime", "remote_dir", "gpu_bind_ip", "dcgm_image", "nerdctl_namespace",
    }
    data["ssh"]["password"] = "secret$(do-not-run)'"
    path = tmp_path / "remote.local.yaml"
    path.write_text(yaml.safe_dump(data))
    path.chmod(0o600)
    return path


def test_dcgm_config_and_secret_permissions(config_file):
    value = remote.load_config(config_file)
    assert value["runtime"] == "nerdctl"
    assert value["dcgm_image"] == yaml.safe_load(config_file.read_text())["dcgm_image"]
    config_file.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        remote.load_config(config_file)


@pytest.mark.parametrize("field,value", [("runtime", "containerd"), ("remote_dir", "/"),
                                          ("remote_dir", "/a/../b"), ("extra", "unknown")])
def test_invalid_deployment_config(config_file, field, value):
    config = yaml.safe_load(config_file.read_text())
    config[field] = value
    config_file.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError):
        remote.load_config(config_file)


@pytest.mark.parametrize("fail_up", [False, True])
def test_upload_allowlist_and_dcgm_start_failure(config_file, monkeypatch, fail_up):
    config = remote.load_config(config_file)
    calls = []

    def run(client, argv, **kwargs):
        calls.append((argv, kwargs))
        if fail_up and argv[-1] == "up":
            raise RuntimeError("start failed")

    monkeypatch.setattr(remote, "run", run)
    client = MagicMock()
    if fail_up:
        with pytest.raises(RuntimeError, match="start failed"):
            remote.deploy(client, config)
    else:
        remote.deploy(client, config)
    uploads = client.open_sftp.return_value.__enter__.return_value.put.call_args_list
    assert [Path(c.args[0]).name for c in uploads] == ["dcgm.sh", "dcgm-counters.csv"]
    assert not any("local.yaml" in str(c) for c in uploads)
    assert config["ssh"]["password"] not in str(calls) + str(uploads)
    assert [c[0][-1] for c in calls[2:]] == ["up"]
    assert "--namespace default info" in calls[0][0][-1]


def test_first_host_confirmation_is_persisted_and_noninteractive_rejected(tmp_path, monkeypatch):
    key = paramiko.RSAKey.generate(2048)
    client = paramiko.SSHClient()
    policy = remote.ConfirmHostKey(tmp_path / "ssh/known_hosts")
    monkeypatch.setattr(remote.sys.stdin, "isatty", lambda: False)
    with pytest.raises(paramiko.SSHException, match="Unknown SSH host"):
        policy.missing_host_key(client, "[gpu]:2222", key)
    monkeypatch.setattr(remote.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    with pytest.raises(paramiko.SSHException, match="not accepted"):
        policy.missing_host_key(client, "[gpu]:2222", key)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    policy.missing_host_key(client, "[gpu]:2222", key)
    assert paramiko.HostKeys(str(policy.known_hosts)).check("[gpu]:2222", key)
    assert policy.known_hosts.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("exit_code", [0, 7])
def test_real_ssh_password_transport_drains_output_and_quotes_arguments(capfdbinary, exit_code):
    expected_password = "p@ss'$(not-a-command)"
    captured = []
    client_finished = Event()
    host_key = paramiko.RSAKey.generate(2048)

    class Server(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            return (AUTH_SUCCESSFUL if (username, password) == ("gpu", expected_password)
                    else AUTH_FAILED)

        def check_channel_request(self, kind, chanid):
            return OPEN_SUCCEEDED

        def check_channel_exec_request(self, channel, command):
            captured.append(command.decode())
            return True

    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(10)
        port = listener.getsockname()[1]

        def serve():
            connection, _ = listener.accept()
            with paramiko.Transport(connection) as transport:
                transport.add_server_key(host_key)
                transport.start_server(server=Server())
                channel = transport.accept(10)
                assert channel is not None
                # Exceed SSH window size, exercising output drain before exit-status wait.
                channel.sendall(b"x" * 3_000_000)
                channel.send_exit_status(exit_code)
                channel.shutdown_write()
                channel.recv(1)
                # Client stdin EOF precedes stdout drain; keep transport alive until the client finishes.
                assert client_finished.wait(10)

        future = pool.submit(serve)
        with paramiko.SSHClient() as client:
            client.get_host_keys().add(f"[127.0.0.1]:{port}", "ssh-rsa", host_key)
            client.connect("127.0.0.1", port=port, username="gpu", password=expected_password,
                           look_for_keys=False, allow_agent=False, timeout=10)
            argv = ["bash", "/dir with spaces/dcgm.sh", "docker", "up"]
            env = {"DCGM_EXPORTER_IMAGE": "image:tag; $(touch /never)"}
            if exit_code:
                with pytest.raises(RuntimeError, match="exit 7"):
                    remote.run(client, argv, env=env, timeout=10)
            else:
                remote.run(client, argv, env=env, timeout=10)
        client_finished.set()
        future.result(timeout=10)
    assert shlex.split(captured[0]) == ["env", "DCGM_EXPORTER_IMAGE=" + env["DCGM_EXPORTER_IMAGE"], *argv]
    assert expected_password not in captured[0]
    assert capfdbinary.readouterr().out == b"x" * 3_000_000
