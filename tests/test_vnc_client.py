import pytest

from pytermconnect.core.config import SessionConfig, SessionKind
from pytermconnect.core.connection import vnc_client


def _vnc_config(**kwargs):
    values = {"host": "desktop.example"}
    values.update(kwargs)
    return SessionConfig(name="office", kind=SessionKind.VNC, **values)


def test_vnc_target_uses_host_and_port():
    assert vnc_client.vnc_target(_vnc_config()) == "desktop.example::5900"
    assert vnc_client.vnc_target(_vnc_config(port=5901)) == "desktop.example::5901"


def test_vnc_target_rejects_line_breaks():
    with pytest.raises(ValueError, match="hôte"):
        vnc_client.vnc_target(_vnc_config(host="host.example\nredirect"))


def test_vncviewer_discovery_is_windows_only(monkeypatch):
    monkeypatch.setattr(vnc_client.sys, "platform", "linux")

    with pytest.raises(OSError, match="Windows"):
        vnc_client.vncviewer_executable()
