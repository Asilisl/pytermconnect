"""Coffre chiffré pour les sessions et secrets SSH enregistrés."""
from __future__ import annotations

import base64
import binascii
import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .config import SessionConfig

_MAGIC = "PyTermConnectVault"
_VERSION = 1
_SALT_SIZE = 16
_NONCE_SIZE = 12
_KEY_SIZE = 32
_SCRYPT_N = 1 << 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_AAD = b"PyTermConnect credential vault v1"


def default_vault_path() -> Path:
    if os.name == "nt":
        data_dir = Path(os.environ.get(
            "APPDATA", Path.home() / "AppData" / "Roaming",
        ))
    else:
        data_dir = Path(os.environ.get(
            "XDG_DATA_HOME", Path.home() / ".local" / "share",
        ))
    return data_dir / "PyTermConnect" / "sessions.vault"


class VaultError(Exception):
    """Erreur de lecture ou d’utilisation du coffre."""


class InvalidMasterPassword(VaultError):
    """Le mot de passe maître ne permet pas de déchiffrer le coffre."""


class VaultFormatError(VaultError):
    """Le fichier du coffre est invalide ou incompatible."""


class VaultLockedError(VaultError):
    """Une opération nécessite un coffre déverrouillé."""


@dataclass(slots=True)
class SavedSession:
    id: str
    config: SessionConfig
    password: str | None = None


class SessionVault:
    """Chiffre tout le contenu du coffre avec une clé dérivée du mot de passe maître."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._key: bytes | None = None
        self._salt: bytes | None = None
        self._sessions: list[SavedSession] = []

    @property
    def is_unlocked(self) -> bool:
        return self._key is not None

    @property
    def sessions(self) -> tuple[SavedSession, ...]:
        """Retourne les métadonnées sans exposer les mots de passe aux listes."""
        self._require_unlocked()
        return tuple(
            SavedSession(session.id, self._copy_config(session.config))
            for session in self._sessions
        )

    @property
    def contains_vault(self) -> bool:
        return self.path.is_file()

    def create(self, master_password: str) -> None:
        if self.path.exists():
            raise FileExistsError(self.path)
        if len(master_password) < 12:
            raise ValueError("Le mot de passe maître doit contenir au moins 12 caractères.")
        salt = os.urandom(_SALT_SIZE)
        key = self._derive_key(master_password, salt)
        self._write_file(key, salt, [])
        self._key = key
        self._salt = salt
        self._sessions = []

    def unlock(self, master_password: str) -> None:
        self.lock()
        try:
            envelope = json.loads(self.path.read_text(encoding="utf-8"))
            if (
                not isinstance(envelope, dict)
                or envelope.get("magic") != _MAGIC
                or envelope.get("version") != _VERSION
            ):
                raise VaultFormatError("Format de coffre inconnu ou invalide.")
            salt = bytes.fromhex(envelope["salt"])
            nonce = bytes.fromhex(envelope["nonce"])
            ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
            if len(salt) != _SALT_SIZE or len(nonce) != _NONCE_SIZE:
                raise VaultFormatError("Paramètres cryptographiques invalides.")
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
            binascii.Error,
        ) as exc:
            if isinstance(exc, VaultFormatError):
                raise
            raise VaultFormatError("Le fichier du coffre est invalide.") from exc

        key = self._derive_key(master_password, salt)
        try:
            payload = AESGCM(key).decrypt(nonce, ciphertext, _AAD)
        except InvalidTag as exc:
            raise InvalidMasterPassword(
                "Mot de passe maître incorrect ou fichier du coffre altéré."
            ) from exc

        sessions = self._decode_sessions(payload)
        self._key = key
        self._salt = salt
        self._sessions = sessions

    def lock(self) -> None:
        self._key = None
        self._salt = None
        self._sessions.clear()

    def add_session(self, config: SessionConfig, password: str | None = None) -> str:
        self._require_unlocked()
        config.validate()
        session = SavedSession(str(uuid.uuid4()), self._copy_config(config), password)
        self._commit([*self._sessions, session])
        return session.id

    def update_session(
        self, session_id: str, config: SessionConfig, password: str | None = None,
    ) -> None:
        self._require_unlocked()
        config.validate()
        if not any(session.id == session_id for session in self._sessions):
            raise KeyError(session_id)
        candidate = [
            SavedSession(session.id, self._copy_config(config), password)
            if session.id == session_id
            else self._copy_session(session)
            for session in self._sessions
        ]
        self._commit(candidate)

    def remove_session(self, session_id: str) -> None:
        self._require_unlocked()
        candidate = [session for session in self._sessions if session.id != session_id]
        if len(candidate) == len(self._sessions):
            raise KeyError(session_id)
        self._commit(candidate)

    def get_session(self, session_id: str) -> SavedSession:
        self._require_unlocked()
        for session in self._sessions:
            if session.id == session_id:
                return self._copy_session(session)
        raise KeyError(session_id)

    def _commit(self, sessions: list[SavedSession]) -> None:
        self._require_unlocked()
        assert self._key is not None and self._salt is not None
        self._write_file(self._key, self._salt, sessions)
        self._sessions = sessions

    def _write_file(self, key: bytes, salt: bytes, sessions: list[SavedSession]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        nonce = os.urandom(_NONCE_SIZE)
        payload = json.dumps(
            [self._encode_session(session) for session in sessions],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(nonce, payload, _AAD)
        envelope = {
            "magic": _MAGIC,
            "version": _VERSION,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        }

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as temporary_file:
                json.dump(envelope, temporary_file, separators=(",", ":"))
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_name, self.path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)

    @staticmethod
    def _derive_key(master_password: str, salt: bytes) -> bytes:
        if not master_password:
            raise ValueError("Le mot de passe maître ne peut pas être vide.")
        kdf = Scrypt(
            salt=salt,
            length=_KEY_SIZE,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
        )
        return kdf.derive(master_password.encode("utf-8"))

    def _decode_sessions(self, payload: bytes) -> list[SavedSession]:
        try:
            records = json.loads(payload.decode("utf-8"))
            if not isinstance(records, list):
                raise VaultFormatError("La liste des sessions est invalide.")
            sessions = []
            seen_ids = set()
            for record in records:
                if not isinstance(record, dict):
                    raise VaultFormatError("Une session enregistrée est invalide.")
                session_id = record["id"]
                password = record.get("password")
                if (
                    not isinstance(session_id, str)
                    or session_id in seen_ids
                    or (password is not None and not isinstance(password, str))
                ):
                    raise VaultFormatError("Une session enregistrée est invalide.")
                config = SessionConfig.from_dict(record["config"])
                config.validate()
                sessions.append(SavedSession(session_id, config, password))
                seen_ids.add(session_id)
            return sessions
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise VaultFormatError("Les données déchiffrées du coffre sont invalides.") from exc

    @staticmethod
    def _encode_session(session: SavedSession) -> dict:
        return {
            "id": session.id,
            "config": session.config.to_dict(),
            "password": session.password,
        }

    @staticmethod
    def _copy_session(session: SavedSession) -> SavedSession:
        return SavedSession(
            session.id,
            SessionVault._copy_config(session.config),
            session.password,
        )

    @staticmethod
    def _copy_config(config: SessionConfig) -> SessionConfig:
        return SessionConfig.from_dict(config.to_dict())

    def _require_unlocked(self) -> None:
        if not self.is_unlocked:
            raise VaultLockedError("Le coffre est verrouillé.")

