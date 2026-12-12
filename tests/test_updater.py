import io
import json

import pytest

from pytermconnect.core.updater import (
    GitHubReleaseClient,
    ReleaseInfo,
    UpdateError,
)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def test_latest_release_returns_newer_msi_and_checksum(monkeypatch):
    payload = {
        "tag_name": "v0.2.0",
        "html_url": "https://github.com/Asilisl/pytermconnect/releases/tag/v0.2.0",
        "assets": [
            {
                "name": "PyTermConnect-0.2.0-win64.msi",
                "browser_download_url": (
                    "https://github.com/Asilisl/pytermconnect/releases/"
                    "download/v0.2.0/PyTermConnect-0.2.0-win64.msi"
                ),
            },
            {
                "name": "PyTermConnect-0.2.0-win64.msi.sha256",
                "browser_download_url": (
                    "https://github.com/Asilisl/pytermconnect/releases/"
                    "download/v0.2.0/PyTermConnect-0.2.0-win64.msi.sha256"
                ),
            },
        ],
    }
    monkeypatch.setattr(
        "pytermconnect.core.updater.urlopen",
        lambda *_args, **_kwargs: _Response(json.dumps(payload).encode()),
    )

    release = GitHubReleaseClient(
        "Asilisl/pytermconnect", "0.1.0"
    ).latest_release()

    assert release is not None
    assert release.version == "0.2.0"
    assert release.checksum_url is not None


def test_latest_release_returns_none_for_current_version(monkeypatch):
    payload = {"tag_name": "v0.1.0", "assets": []}
    monkeypatch.setattr(
        "pytermconnect.core.updater.urlopen",
        lambda *_args, **_kwargs: _Response(json.dumps(payload).encode()),
    )

    release = GitHubReleaseClient(
        "Asilisl/pytermconnect", "0.1.0"
    ).latest_release()

    assert release is None


def test_download_msi_rejects_invalid_checksum(monkeypatch, tmp_path):
    release = ReleaseInfo(
        version="0.2.0",
        msi_url="https://example.test/PyTermConnect.msi",
        checksum_url="https://example.test/PyTermConnect.msi.sha256",
        release_url="https://example.test/release",
    )
    responses = iter(
        [
            _Response(b"msi-content"),
            _Response(b"0" * 64),
        ]
    )
    monkeypatch.setattr(
        "pytermconnect.core.updater.urlopen",
        lambda *_args, **_kwargs: next(responses),
    )

    with pytest.raises(UpdateError, match="somme SHA-256"):
        GitHubReleaseClient(
            "Asilisl/pytermconnect", "0.1.0"
        ).download_msi(release, tmp_path / "update.msi")

    assert not (tmp_path / "update.msi").exists()
