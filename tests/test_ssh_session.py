import asyncio

import asyncssh
import pytest

from pytermconnect.core.config import AuthMethod, SessionConfig
from pytermconnect.core.connection import ssh_session
from pytermconnect.core.connection.ssh_session import (
    MAX_RETRIES,
    SSHCallbacks,
    SSHSession,
    State,
)


class _Channel:
    def __init__(self):
        self.reads = [b"shell output", b""]

    async def read(self, size):
        return self.reads.pop(0)

class _Writer:
    def write(self, data):
        self.data = data

    def write_eof(self):
        pass


class _Process:
    def __init__(self):
        self.stdin = _Writer()
        self.stdout = _Channel()
        self.resize = None

    def change_terminal_size(self, width, height):
        self.resize = (width, height)

    def is_closing(self):
        return False

    def close(self):
        pass


class _Connection:
    def __init__(self):
        self.process = _Process()

    async def create_process(self, **kwargs):
        self.session_options = kwargs
        return self.process

    def close(self):
        pass


def _session(config, states=None, received=None):
    states = states if states is not None else []
    callbacks = SSHCallbacks(
        on_data=lambda data: received.append(data) if received is not None else None,
        on_state=lambda state, message: states.append((state, message)),
        on_closed=lambda message: None,
    )
    return SSHSession(config, callbacks), states


@pytest.mark.parametrize(
    ("auth_method", "key_path", "password", "expected_auth"),
    [
        (AuthMethod.PASSWORD, "", "secret", ("password", "secret")),
        (AuthMethod.PUBLIC_KEY, r"C:\keys\id_ed25519", None,
         ("client_keys", r"C:\keys\id_ed25519")),
        (AuthMethod.AGENT, "", None, (None, None)),
    ],
)
def test_connection_uses_selected_auth_without_disabling_host_checks(
    monkeypatch, auth_method, key_path, password, expected_auth
):
    captured = {}
    connection = _Connection()

    async def fake_connect(**kwargs):
        captured.update(kwargs)
        return connection

    async def password_provider():
        return password

    monkeypatch.setattr(ssh_session.asyncssh, "connect", fake_connect)
    config = SessionConfig(
        name="srv",
        host="example.test",
        auth_method=auth_method,
        key_path=key_path,
    )
    session, _ = _session(config)
    if auth_method is AuthMethod.PASSWORD:
        session.password_provider = password_provider

    received = []
    session.cb.on_data = received.append
    asyncio.run(session._connect_once())

    auth_key, auth_value = expected_auth
    if auth_key is not None:
        assert captured[auth_key] == auth_value
    else:
        assert "password" not in captured
        assert "client_keys" not in captured
    assert "known_hosts" not in captured
    assert connection.session_options["term_type"] == "xterm-256color"
    assert connection.session_options["term_size"] == (80, 24)
    assert received == [b"shell output"]
    assert session._conn is None


def test_terminal_resize_uses_width_then_height(monkeypatch):
    connection = _Connection()

    async def fake_connect(**kwargs):
        return connection

    monkeypatch.setattr(ssh_session.asyncssh, "connect", fake_connect)
    session, _ = _session(
        SessionConfig(name="srv", host="example.test", auth_method=AuthMethod.AGENT)
    )
    asyncio.run(session._connect_once())
    session._process = connection.process
    session.write(b"shell input")
    session.resize(35, 100)

    assert connection.process.stdin.data == b"shell input"
    assert connection.process.resize == (100, 35)


def test_connection_retries_three_total_attempts(monkeypatch):
    session, states = _session(SessionConfig(name="srv", host="example.test"))
    attempts = 0

    async def fail_connect():
        nonlocal attempts
        attempts += 1
        raise OSError("offline")

    async def skip_delay(seconds):
        return None

    session._connect_once = fail_connect
    monkeypatch.setattr(ssh_session.asyncio, "sleep", skip_delay)
    asyncio.run(session._run())

    assert attempts == MAX_RETRIES
    assert states[-1][0] is State.FAILED


def test_rejected_host_key_does_not_retry(monkeypatch):
    attempts = 0

    async def reject_host_key(**kwargs):
        nonlocal attempts
        attempts += 1
        client = kwargs["client_factory"]()
        assert not client.validate_host_public_key(
            "example.test", "127.0.0.1", 22, object()
        )
        raise asyncssh.HostKeyNotVerifiable("Host key is not trusted")

    monkeypatch.setattr(ssh_session.asyncssh, "connect", reject_host_key)
    config = SessionConfig(
        name="srv", host="example.test", auth_method=AuthMethod.AGENT,
    )
    callbacks = SSHCallbacks(
        on_data=lambda data: None,
        on_state=lambda state, message: None,
        on_closed=lambda message: None,
    )
    session = SSHSession(config, callbacks, host_key_provider=lambda *args: False)

    asyncio.run(session._run())

    assert attempts == 1
    assert session.state is State.CLOSED
