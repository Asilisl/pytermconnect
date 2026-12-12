"""Session SSH interactive — AsyncSSH, sans aucune dépendance Qt.

Communique avec l'UI uniquement via des callbacks (donc testables sans GUI) :
- on_data(bytes)         : données reçues du canal pty
- on_state(State, msg)   : changements d'état du cycle de vie
- on_closed(msg)         : session terminée définitivement
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum, auto

logger = logging.getLogger(__name__)

import asyncssh

from ..config import AuthMethod, SessionConfig


class State(Enum):
    CONNECTING = auto()
    CONNECTED = auto()
    RETRYING = auto()
    CLOSED = auto()
    FAILED = auto()


MAX_RETRIES = 3
RETRY_DELAY_S = 2.0


class AuthenticationCancelled(Exception):
    pass


class HostKeyRejected(Exception):
    pass


@dataclass(slots=True)
class SSHCallbacks:
    on_data: Callable[[bytes], None]
    on_state: Callable[[State, str], None]
    on_closed: Callable[[str], None]


class SSHSession:
    """Pilote une session interactive unique (un pty, un shell)."""

    def __init__(
        self,
        config: SessionConfig,
        cb: SSHCallbacks,
        password_provider: Callable[[], Awaitable[str | None]] | None = None,
        host_key_provider: Callable[[str, int, asyncssh.SSHKey], bool] | None = None,
    ) -> None:
        self.config = config
        self.cb = cb
        self.password_provider = password_provider  # demandé à la 1ʳᵉ connexion si nécessaire
        self.host_key_provider = host_key_provider
        self.state: State = State.CLOSED
        self._conn: asyncssh.SSHClientConnection | None = None
        self._process: asyncssh.SSHClientProcess[bytes] | None = None
        self._task: asyncio.Task | None = None
        self._closing = False
        self._rows, self._cols = 24, 80

    # ------------------------------------------------------------- cycle de vie
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._closing = False
        self._task = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        attempt = 0
        while not self._closing:
            attempt += 1
            self._set_state(State.CONNECTING, f"{self.config.host}:{self.config.effective_port}")
            try:
                await self._connect_once()
                if self._closing:
                    return
                self._set_state(State.CLOSED, "Session terminée par l'hôte.")
                self.cb.on_closed("Session terminée par l'hôte.")
                return  # déconnexion propre → on ne boucle pas
            except AuthenticationCancelled:
                self._set_state(State.CLOSED, "Connexion annulée.")
                return
            except HostKeyRejected:
                self._set_state(State.CLOSED, "Clé d’hôte refusée.")
                self.cb.on_closed("Clé d’hôte refusée.")
                return
            except (asyncssh.Error, OSError) as exc:
                if self._closing:
                    return
                if attempt >= MAX_RETRIES:
                    self._set_state(State.FAILED, f"Échec après {attempt} tentatives : {exc}")
                    self.cb.on_closed(str(exc))
                    return
                self._set_state(
                    State.RETRYING,
                    f"{exc} — nouvelle tentative {attempt + 1}/{MAX_RETRIES} "
                    f"dans {RETRY_DELAY_S}s",
                )
                await asyncio.sleep(RETRY_DELAY_S)

    async def _connect_once(self) -> None:
        kwargs: dict = {
            "host": self.config.host,
            "port": self.config.effective_port,
        }
        if self.config.username:
            kwargs["username"] = self.config.username

        if self.config.auth_method is AuthMethod.PASSWORD:
            password = None
            if self.password_provider is not None:
                password = await self.password_provider()
            if password is None:
                raise AuthenticationCancelled()
            kwargs["password"] = password
        elif self.config.auth_method is AuthMethod.PUBLIC_KEY:
            kwargs["client_keys"] = self.config.key_path
        # AGENT : ne rien passer, OpenSSH-Agent est utilisé par défaut par AsyncSSH.

        key_rejected = False
        if self.host_key_provider is not None:
            provider = self.host_key_provider

            class HostKeyClient(asyncssh.SSHClient):
                def validate_host_public_key(
                    self, host: str, addr: str, port: int, key: asyncssh.SSHKey,
                ) -> bool:
                    nonlocal key_rejected
                    accepted = provider(host, port, key)
                    if not accepted:
                        key_rejected = True
                    return accepted

            kwargs["client_factory"] = HostKeyClient

        try:
            self._conn = await asyncssh.connect(**kwargs)
        except asyncssh.HostKeyNotVerifiable as exc:
            if key_rejected:
                raise HostKeyRejected() from exc
            raise
        try:
            self._process = await self._conn.create_process(
                term_type="xterm-256color",
                term_size=(self._cols, self._rows),
                encoding=None,
            )
            self._set_state(State.CONNECTED, self.config.name)
            while True:
                data = await self._process.stdout.read(65536)
                if not data:
                    break
                self.cb.on_data(data.encode("utf-8", errors="replace") if isinstance(data, str) else data)
        finally:
            self._cleanup_process()

    def _cleanup_process(self) -> None:
        if self._process is not None:
            try:
                self._process.close()
            except Exception as exc:
                logger.debug("Fermeture du shell SSH : %s", exc)
            self._process = None
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    async def stop(self) -> None:
        """Fermeture volontaire (croix d'onglet). Idempotent."""
        self._closing = True
        if self._process is not None:
            self._process.stdin.write_eof()
        self._cleanup_process()
        if self._task is not None and self._task is not asyncio.current_task():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception) as exc:
                logger.debug("Arrêt de la tâche : %s", exc)
            self._task = None

    # ------------------------------------------------------------------ E/S pty
    def write(self, data: bytes) -> None:
        if self._process is not None and not self._process.is_closing():
            self._process.stdin.write(data)

    def resize(self, rows: int, cols: int) -> None:
        self._rows, self._cols = rows, cols
        if self._process is not None:
            try:
                self._process.change_terminal_size(cols, rows)
            except Exception as exc:
                logger.debug("Resize refusé (session fermée ?) : %s", exc)

    # -------------------------------------------------------------------- état
    def _set_state(self, state: State, msg: str = "") -> None:
        self.state = state
        self.cb.on_state(state, msg)