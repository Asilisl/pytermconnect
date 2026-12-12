import sys

import pytest

from pytermconnect.core.config import SessionConfig, SessionKind
from pytermconnect.core.connection import rdp_client


def _rdp_config(**kwargs):
    values = {
        "host": "desktop.example",
        "username": "alice",
        "rdp_width": 1920,
        "rdp_height": 1080,
        "rdp_fullscreen": True,
    }
    values.update(kwargs)
    return SessionConfig(
        name="office",
        kind=SessionKind.RDP,
        **values,
    )


def test_rdp_file_uses_dpapi_blob_and_fullscreen_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(rdp_client.tempfile, "tempdir", str(tmp_path))
    password = "do-not-write-this-in-plaintext"
    rdp_file = rdp_client.create_rdp_file(
        _rdp_config(),
        password,
        password_protector=lambda value: "AABBCC" if value == password else "",
    )
    try:
        contents = rdp_file.read_text(encoding="utf-16")
        assert "full address:s:desktop.example:3389" in contents
        assert "screen mode id:i:2" in contents
        assert "desktopwidth:i:1920" in contents
        assert "desktopheight:i:1080" in contents
        assert "password 51:b:AABBCC" in contents
        assert password not in contents
    finally:
        rdp_file.unlink(missing_ok=True)


def test_rdp_file_rejects_line_breaks_in_host():
    with pytest.raises(ValueError, match="hôte"):
        rdp_client.create_rdp_file(
            _rdp_config(host="host.example\nredirect:s:0"),
            None,
            password_protector=lambda _password: "",
        )


def test_rdp_password_protection_is_windows_only(monkeypatch):
    monkeypatch.setattr(rdp_client.sys, "platform", "linux")

    with pytest.raises(OSError, match="Windows"):
        rdp_client.protect_rdp_password("example password")


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI est propre à Windows")
def test_dpapi_protects_rdp_password_in_generated_file():
    password = "synthetic test password"

    rdp_file = rdp_client.create_rdp_file(_rdp_config(), password)
    try:
        contents = rdp_file.read_text(encoding="utf-16")
        password_line = next(
            line for line in contents.splitlines() if line.startswith("password 51:b:")
        )
        protected = password_line.partition(":")[2].partition(":")[2]
        assert protected
        assert len(protected) % 2 == 0
        assert password not in contents
    finally:
        rdp_file.unlink(missing_ok=True)
