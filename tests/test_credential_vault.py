import json

import pytest

from pytermconnect.core.config import AuthMethod, SessionConfig, SessionKind
from pytermconnect.core.credential_vault import (
    InvalidMasterPassword,
    SessionVault,
    VaultLockedError,
)


def _session(name="prod", host="server.example"):
    return SessionConfig(
        name=name,
        host=host,
        username="alice",
        auth_method=AuthMethod.PASSWORD,
    )


def test_vault_encrypts_session_and_password_and_reopens(tmp_path):
    path = tmp_path / "sessions.vault"
    vault = SessionVault(path)
    vault.create("correct horse battery staple")
    session_id = vault.add_session(_session(), "secret-password")

    encrypted_file = path.read_text(encoding="utf-8")
    assert "secret-password" not in encrypted_file
    assert "server.example" not in encrypted_file
    assert "correct horse battery staple" not in encrypted_file
    assert vault.sessions[0].password is None

    vault.lock()
    reopened = SessionVault(path)
    reopened.unlock("correct horse battery staple")

    saved = reopened.get_session(session_id)
    assert saved.config.host == "server.example"
    assert saved.password == "secret-password"


def test_vault_rejects_wrong_master_password(tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("correct horse battery staple")
    vault.lock()

    with pytest.raises(InvalidMasterPassword):
        vault.unlock("incorrect password")

    assert not vault.is_unlocked


def test_vault_requires_a_strong_master_password(tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")

    with pytest.raises(ValueError, match="12 caractères"):
        vault.create("too-short")

    assert not vault.contains_vault


def test_vault_updates_and_removes_sessions(tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("correct horse battery staple")
    session_id = vault.add_session(_session(), "old-secret")
    vault.update_session(session_id, _session(name="staging"), "new-secret")

    assert vault.get_session(session_id).config.name == "staging"
    assert vault.get_session(session_id).password == "new-secret"

    vault.remove_session(session_id)
    assert vault.sessions == ()


def test_vault_lock_clears_session_access(tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("correct horse battery staple")
    vault.add_session(_session(), "secret-password")

    vault.lock()

    with pytest.raises(VaultLockedError):
        _ = vault.sessions


def test_vault_rejects_tampered_envelope(tmp_path):
    path = tmp_path / "sessions.vault"
    vault = SessionVault(path)
    vault.create("correct horse battery staple")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["ciphertext"] = "AAAA"
    path.write_text(json.dumps(envelope), encoding="utf-8")
    vault.lock()

    with pytest.raises(InvalidMasterPassword):
        vault.unlock("correct horse battery staple")


def test_vault_persists_rdp_credentials_encrypted(tmp_path):
    path = tmp_path / "sessions.vault"
    vault = SessionVault(path)
    vault.create("correct horse battery staple")
    session_id = vault.add_session(
        SessionConfig(
            name="office",
            kind=SessionKind.RDP,
            host="desktop.example",
            username="alice",
            rdp_width=1920,
            rdp_height=1080,
            rdp_fullscreen=True,
        ),
        "rdp-secret",
    )
    encrypted_file = path.read_text(encoding="utf-8")
    assert "rdp-secret" not in encrypted_file
    vault.lock()

    reopened = SessionVault(path)
    reopened.unlock("correct horse battery staple")
    saved = reopened.get_session(session_id)

    assert saved.config.kind is SessionKind.RDP
    assert saved.config.rdp_fullscreen
    assert saved.password == "rdp-secret"
