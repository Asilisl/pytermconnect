"""Modèle de données des sessions — cœur métier, zéro dépendance Qt/asyncio.

Testable en isolation ; c'est la base qui sera sérialisée vers SQLite
(chiffré DPAPI + Fernet) en phase 3 et consommée par AsyncSSH.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class SessionKind(str, Enum):
    SSH = "ssh"
    FTP = "ftp"
    FTPS = "ftps"
    TFTP = "tftp"
    RDP = "rdp"
    VNC = "vnc"
    LOCAL_SHELL = "local_shell"


class AuthMethod(str, Enum):
    PASSWORD = "password"
    PUBLIC_KEY = "public_key"
    AGENT = "agent"


class TunnelKind(str, Enum):
    LOCAL = "local"      # ssh -L
    REMOTE = "remote"    # ssh -R
    DYNAMIC = "dynamic"  # ssh -D (SOCKS)


DEFAULT_PORTS: dict[SessionKind, int] = {
    SessionKind.SSH: 22,
    SessionKind.FTP: 21,
    SessionKind.FTPS: 21,
    SessionKind.TFTP: 69,
    SessionKind.RDP: 3389,
    SessionKind.VNC: 5900,
    SessionKind.LOCAL_SHELL: 0,
}


@dataclass(slots=True)
class TunnelConfig:
    kind: TunnelKind
    listen_host: str = "127.0.0.1"
    listen_port: int = 0
    dest_host: str = ""
    dest_port: int = 0
    auto_start: bool = True

    def to_dict(self) -> dict:
        d = asdict(self)
        d["kind"] = self.kind.value
        return d

    @classmethod
    def from_dict(cls, data: dict) -> TunnelConfig:
        data = dict(data)
        data["kind"] = TunnelKind(data["kind"])
        return cls(**data)


@dataclass(slots=True)
class SessionConfig:
    name: str
    kind: SessionKind = SessionKind.SSH
    host: str = ""
    port: int = 0  # 0 => port par défaut selon le type
    username: str = ""
    auth_method: AuthMethod = AuthMethod.PASSWORD
    key_path: str = ""
    tags: list[str] = field(default_factory=list)
    tunnels: list[TunnelConfig] = field(default_factory=list)
    scrollback_lines: int = 5000
    # Options RDP (consommées à partir de la phase 4)
    rdp_width: int = 1280
    rdp_height: int = 800
    rdp_fullscreen: bool = False
    # FTP/FTPS
    ftp_passive: bool = True

    @property
    def effective_port(self) -> int:
        """Port réel : explicite, sinon port par défaut du protocole."""
        return self.port or DEFAULT_PORTS[self.kind]

    def validate(self) -> None:
        """Lève ValueError si la session est incohérente."""
        if not self.name:
            raise ValueError("Le nom de la session est obligatoire.")
        if self.kind is not SessionKind.LOCAL_SHELL and not self.host:
            raise ValueError(f"La session « {self.name} » nécessite un hôte.")
        if self.auth_method is AuthMethod.PUBLIC_KEY and not self.key_path:
            raise ValueError(
                f"La session « {self.name} » : auth par clé mais key_path est vide."
            )
        if self.scrollback_lines < 0:
            raise ValueError("La limite du scrollback ne peut pas être négative.")
        if self.kind is SessionKind.RDP and not 640 <= self.rdp_width <= 7680:
            raise ValueError("La largeur RDP doit être comprise entre 640 et 7680.")
        if self.kind is SessionKind.RDP and not 480 <= self.rdp_height <= 4320:
            raise ValueError("La hauteur RDP doit être comprise entre 480 et 4320.")

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind.value,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "auth_method": self.auth_method.value,
            "key_path": self.key_path,
            "tags": list(self.tags),
            "tunnels": [t.to_dict() for t in self.tunnels],
            "scrollback_lines": self.scrollback_lines,
            "rdp_width": self.rdp_width,
            "rdp_height": self.rdp_height,
            "rdp_fullscreen": self.rdp_fullscreen,
            "ftp_passive": self.ftp_passive,
        }

    @classmethod
    def from_dict(cls, data: dict) -> SessionConfig:
        tunnels = [TunnelConfig.from_dict(t) for t in data.get("tunnels", [])]
        return cls(
            name=data["name"],
            kind=SessionKind(data.get("kind", SessionKind.SSH.value)),
            host=data.get("host", ""),
            port=data.get("port", 0),
            username=data.get("username", ""),
            auth_method=AuthMethod(data.get("auth_method", AuthMethod.PASSWORD.value)),
            key_path=data.get("key_path", ""),
            tags=list(data.get("tags", [])),
            tunnels=tunnels,
            scrollback_lines=data.get("scrollback_lines", 5000),
            rdp_width=data.get("rdp_width", 1280),
            rdp_height=data.get("rdp_height", 800),
            rdp_fullscreen=data.get("rdp_fullscreen", False),
            ftp_passive=data.get("ftp_passive", True),
        )