"""Client FTP/FTPS sans dépendance Qt."""
from __future__ import annotations

import ftplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class FTPError(Exception):
    """Erreur explicite du client FTP/FTPS."""


@dataclass(frozen=True, slots=True)
class FTPEntry:
    name: str
    is_dir: bool
    size: int = 0


class FTPClient:
    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        *,
        tls: bool,
        passive: bool,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.tls = tls
        self.passive = passive
        self._ftp: ftplib.FTP | ftplib.FTP_TLS | None = None

    def connect(self) -> None:
        try:
            if self.tls:
                ftp: ftplib.FTP | ftplib.FTP_TLS = ftplib.FTP_TLS(
                    context=ssl.create_default_context()
                )
                ftp.connect(self.host, self.port, timeout=15)
                ftp.login(self.username, self.password)
                ftp.prot_p()
            else:
                ftp = ftplib.FTP()
                ftp.connect(self.host, self.port, timeout=15)
                ftp.login(self.username, self.password)
            ftp.set_pasv(self.passive)
        except (ftplib.all_errors, OSError, ssl.SSLError) as exc:
            raise FTPError(f"Connexion FTP impossible : {exc}") from exc
        self._ftp = ftp

    def close(self) -> None:
        if self._ftp is None:
            return
        try:
            self._ftp.quit()
        except ftplib.all_errors:
            try:
                self._ftp.close()
            except ftplib.all_errors:
                pass
        self._ftp = None

    @property
    def current_directory(self) -> str:
        ftp = self._require_connection()
        try:
            return ftp.pwd()
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible de lire le dossier courant : {exc}") from exc

    def list_directory(self, path: str = ".") -> list[FTPEntry]:
        ftp = self._require_connection()
        try:
            rows = list(ftp.mlsd(path))
        except ftplib.all_errors:
            return self._list_directory_fallback(path)

        entries = []
        for name, facts in rows:
            if name in {".", ".."}:
                continue
            kind = str(facts.get("type", "")).lower()
            try:
                size = int(facts.get("size", 0))
            except (TypeError, ValueError):
                size = 0
            entries.append(FTPEntry(name, kind == "dir", size))
        return sorted(entries, key=lambda entry: (not entry.is_dir, entry.name.lower()))

    def _list_directory_fallback(self, path: str) -> list[FTPEntry]:
        ftp = self._require_connection()
        try:
            names = ftp.nlst(path)
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible de lister {path} : {exc}") from exc

        entries = []
        original = ftp.pwd()
        for name in names:
            basename = name.rstrip("/").rsplit("/", 1)[-1]
            if basename in {"", ".", ".."}:
                continue
            is_dir = False
            try:
                ftp.cwd(name)
                is_dir = True
            except ftplib.all_errors:
                pass
            finally:
                try:
                    ftp.cwd(original)
                except ftplib.all_errors:
                    pass
            try:
                size = int(ftp.size(name) or 0)
            except ftplib.all_errors:
                size = 0
            entries.append(FTPEntry(basename, is_dir, size))
        return sorted(entries, key=lambda entry: (not entry.is_dir, entry.name.lower()))

    def change_directory(self, path: str) -> str:
        ftp = self._require_connection()
        try:
            ftp.cwd(path)
            return ftp.pwd()
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible d'ouvrir {path} : {exc}") from exc

    def make_directory(self, name: str) -> None:
        try:
            self._require_connection().mkd(name)
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible de créer {name} : {exc}") from exc

    def remove(self, name: str) -> None:
        try:
            self._require_connection().delete(name)
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible de supprimer {name} : {exc}") from exc

    def rename(self, old_name: str, new_name: str) -> None:
        try:
            self._require_connection().rename(old_name, new_name)
        except ftplib.all_errors as exc:
            raise FTPError(f"Impossible de renommer {old_name} : {exc}") from exc

    def upload(
        self,
        local_path: Path,
        remote_name: str,
        *,
        resume: bool,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        ftp = self._require_connection()
        local_size = local_path.stat().st_size
        remote_size = self._remote_size(remote_name)
        offset = remote_size if resume and remote_size is not None else 0
        if offset > local_size:
            raise FTPError("Le fichier distant est plus grand que le fichier local.")
        if offset == local_size:
            return

        try:
            with local_path.open("rb") as local_file:
                if offset:
                    local_file.seek(offset)
                sent = offset

                def callback(chunk: bytes) -> None:
                    nonlocal sent
                    sent += len(chunk)
                    if progress is not None:
                        progress(sent, local_size)

                ftp.storbinary(
                    f"STOR {remote_name}",
                    local_file,
                    callback=callback,
                    rest=offset or None,
                )
        except (ftplib.all_errors, OSError) as exc:
            raise FTPError(f"Impossible de téléverser {remote_name} : {exc}") from exc

    def download(
        self,
        remote_name: str,
        local_path: Path,
        *,
        resume: bool,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        ftp = self._require_connection()
        remote_size = self._remote_size(remote_name)
        local_size = local_path.stat().st_size if local_path.exists() else 0
        offset = local_size if resume and local_size else 0
        if remote_size is not None and offset > remote_size:
            raise FTPError("Le fichier local est plus grand que le fichier distant.")
        if remote_size is not None and offset == remote_size:
            return

        try:
            with local_path.open("ab" if offset else "wb") as local_file:
                received = offset

                def callback(chunk: bytes) -> None:
                    nonlocal received
                    local_file.write(chunk)
                    received += len(chunk)
                    if progress is not None:
                        progress(received, remote_size or received)

                ftp.retrbinary(
                    f"RETR {remote_name}",
                    callback,
                    rest=offset or None,
                )
        except (ftplib.all_errors, OSError) as exc:
            raise FTPError(f"Impossible de télécharger {remote_name} : {exc}") from exc

    def _remote_size(self, remote_name: str) -> int | None:
        try:
            return int(self._require_connection().size(remote_name))
        except (ftplib.all_errors, TypeError, ValueError):
            return None

    def _require_connection(self) -> ftplib.FTP | ftplib.FTP_TLS:
        if self._ftp is None:
            raise FTPError("Connexion FTP non ouverte.")
        return self._ftp
