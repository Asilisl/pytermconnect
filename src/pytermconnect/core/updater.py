"""Mise à jour de l'application depuis les releases GitHub."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from packaging.version import InvalidVersion, Version


class UpdateError(Exception):
    """Erreur explicite lors de la vérification ou du téléchargement."""


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    msi_url: str
    checksum_url: str | None
    release_url: str


class GitHubReleaseClient:
    def __init__(self, repository: str, current_version: str) -> None:
        self._repository = repository.strip("/")
        self._current_version = current_version

    def latest_release(self) -> ReleaseInfo | None:
        api_url = (
            f"https://api.github.com/repos/{self._repository}/releases/latest"
        )
        request = Request(
            api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "PyTermConnect-Updater",
            },
        )

        try:
            with urlopen(request, timeout=15) as response:
                payload = json.load(response)
        except (HTTPError, URLError, OSError, json.JSONDecodeError) as exc:
            raise UpdateError(
                f"Impossible de contacter GitHub : {exc}"
            ) from exc

        tag = str(payload.get("tag_name", "")).strip()
        version = tag[1:] if tag.lower().startswith("v") else tag
        if not version:
            raise UpdateError("La dernière release GitHub n'a pas de numéro de version.")

        try:
            latest = Version(version)
            current = Version(self._current_version)
        except InvalidVersion as exc:
            raise UpdateError(f"Version de release invalide : {exc}") from exc

        if latest <= current:
            return None

        assets = payload.get("assets", [])
        msi_asset = next(
            (
                asset
                for asset in assets
                if re.fullmatch(
                    r"PyTermConnect-.+-win64\.msi",
                    str(asset.get("name", "")),
                )
            ),
            None,
        )
        if msi_asset is None:
            raise UpdateError(
                "La dernière release ne contient pas de fichier MSI Windows."
            )

        msi_url = str(msi_asset.get("browser_download_url", ""))
        if not msi_url.startswith("https://"):
            raise UpdateError("L'URL du fichier MSI est invalide.")

        msi_name = str(msi_asset.get("name", ""))
        checksum_asset = next(
            (
                asset
                for asset in assets
                if str(asset.get("name", "")) == f"{msi_name}.sha256"
            ),
            None,
        )
        checksum_url = (
            str(checksum_asset.get("browser_download_url", ""))
            if checksum_asset is not None
            else None
        )
        if checksum_url is not None and not checksum_url.startswith("https://"):
            raise UpdateError("L'URL du fichier de somme SHA-256 est invalide.")

        return ReleaseInfo(
            version=version,
            msi_url=msi_url,
            checksum_url=checksum_url,
            release_url=str(payload.get("html_url", "")),
        )

    def download_msi(self, release: ReleaseInfo, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._download(release.msi_url, destination)

        if release.checksum_url is not None:
            checksum_text = self._download_text(release.checksum_url)
            match = re.search(r"\b[0-9a-fA-F]{64}\b", checksum_text)
            if match is None:
                raise UpdateError("Le fichier SHA-256 est invalide.")
            expected = match.group(0).lower()
            actual = hashlib.sha256(destination.read_bytes()).hexdigest()
            if actual != expected:
                destination.unlink(missing_ok=True)
                raise UpdateError(
                    "La somme SHA-256 du MSI téléchargé ne correspond pas."
                )

    def _download(self, url: str, destination: Path) -> None:
        request = Request(
            url,
            headers={
                "Accept": "application/octet-stream",
                "User-Agent": "PyTermConnect-Updater",
            },
        )
        try:
            with (
                urlopen(request, timeout=60) as response,
                destination.open("wb") as output,
            ):
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
        except (HTTPError, URLError, OSError) as exc:
            destination.unlink(missing_ok=True)
            raise UpdateError(
                f"Impossible de télécharger la mise à jour : {exc}"
            ) from exc

    def _download_text(self, url: str) -> str:
        request = Request(
            url,
            headers={"User-Agent": "PyTermConnect-Updater"},
        )
        try:
            with urlopen(request, timeout=15) as response:
                return response.read().decode("ascii")
        except (HTTPError, URLError, OSError, UnicodeDecodeError) as exc:
            raise UpdateError(
                f"Impossible de télécharger la somme SHA-256 : {exc}"
            ) from exc
