"""Tests du modèle SessionConfig — aucun Qt requis ici (vitesse de CI)."""
import pytest

from pytermconnect.core.config import (
    AuthMethod,
    SessionConfig,
    SessionKind,
    TunnelConfig,
    TunnelKind,
)


def test_default_ports():
    assert SessionConfig(name="srv").effective_port == 22
    assert SessionConfig(
        name="ftp",
        kind=SessionKind.FTP,
    ).effective_port == 21
    assert SessionConfig(
        name="ftps",
        kind=SessionKind.FTPS,
    ).effective_port == 21
    assert SessionConfig(
        name="tftp",
        kind=SessionKind.TFTP,
    ).effective_port == 69
    assert SessionConfig(name="pc", kind=SessionKind.RDP).effective_port == 3389
    assert SessionConfig(name="pc", kind=SessionKind.VNC).effective_port == 5900
    assert SessionConfig(name="srv", port=2222).effective_port == 2222


def test_roundtrip_serialization():
    session = SessionConfig(
        name="prod-web",
        kind=SessionKind.SSH,
        host="web.example.com",
        username="admin",
        auth_method=AuthMethod.PUBLIC_KEY,
        key_path=r"C:\Users\me\.ssh\id_ed25519",
        tags=["prod", "web"],
        scrollback_lines=12000,
        ftp_passive=False,
        tunnels=[
            TunnelConfig(
                kind=TunnelKind.LOCAL,
                listen_port=8080,
                dest_host="intranet.internal",
                dest_port=80,
            )
        ],
    )
    restored = SessionConfig.from_dict(session.to_dict())

    assert restored == session
    assert restored.tunnels[0].kind is TunnelKind.LOCAL
    assert restored.auth_method is AuthMethod.PUBLIC_KEY
    assert restored.scrollback_lines == 12000
    assert not restored.ftp_passive


def test_from_dict_with_minimal_data():
    session = SessionConfig.from_dict({"name": "minimal"})
    assert session.kind is SessionKind.SSH
    assert session.tunnels == []
    assert session.effective_port == 22
    assert session.scrollback_lines == 5000


@pytest.mark.parametrize("kwargs", [
    {"name": ""},                                   # pas de nom
    {"name": "x", "host": ""},                     # SSH sans hôte
    {"name": "x", "host": "h",
     "auth_method": AuthMethod.PUBLIC_KEY},       # clé sans chemin
])
def test_validate_rejects_invalid(kwargs):
    with pytest.raises(ValueError):
        SessionConfig(**kwargs).validate()


def test_unknown_kind_rejected():
    with pytest.raises(ValueError):
        SessionConfig.from_dict({"name": "x", "kind": "telnet"})


def test_scrollback_limit_must_not_be_negative():
    with pytest.raises(ValueError):
        SessionConfig(name="srv", host="host", scrollback_lines=-1).validate()


@pytest.mark.parametrize(
    ("rdp_width", "rdp_height"),
    [(639, 800), (1280, 479), (7681, 1080), (1920, 4321)],
)
def test_rdp_resolution_must_be_within_supported_range(rdp_width, rdp_height):
    session = SessionConfig(
        name="desktop",
        kind=SessionKind.RDP,
        host="desktop.example",
        rdp_width=rdp_width,
        rdp_height=rdp_height,
    )

    with pytest.raises(ValueError):
        session.validate()