"""Transfert TFTP simple : le protocole ne permet pas de lister les dossiers."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.config import SessionConfig
from ..core.connection.tftp_client import TFTPClient, TFTPError


class _TFTPBridge(QObject):
    result = Signal(str)
    error = Signal(str)
    progress = Signal(int)


class TFTPWidget(QWidget):
    def __init__(
        self,
        config: SessionConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._client = TFTPClient(config.host, config.effective_port)
        self._bridge = _TFTPBridge(self)
        self._bridge.result.connect(self._on_result)
        self._bridge.error.connect(self._on_error)
        self._bridge.progress.connect(self._on_progress)

        self.status_label = QLabel(
            "TFTP ne permet pas de parcourir ou modifier des dossiers."
        )
        self.remote_edit = QLineEdit()
        self.remote_edit.setPlaceholderText("Nom du fichier distant")
        upload = QPushButton("Téléverser")
        download = QPushButton("Télécharger")
        upload.clicked.connect(self._upload)
        download.clicked.connect(self._download)

        row = QHBoxLayout()
        row.addWidget(QLabel("Fichier distant"))
        row.addWidget(self.remote_edit)
        row.addWidget(upload)
        row.addWidget(download)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addLayout(row)
        layout.addStretch(1)

    def stop(self) -> None:
        pass

    def _upload(self) -> None:
        local_path, _ = QFileDialog.getOpenFileName(self, "Choisir un fichier")
        remote_name = self.remote_edit.text().strip()
        if local_path and remote_name:
            self._run("upload", local_path, remote_name)

    def _download(self) -> None:
        remote_name = self.remote_edit.text().strip()
        if not remote_name:
            return
        local_path, _ = QFileDialog.getSaveFileName(
            self,
            "Enregistrer sous",
            remote_name,
        )
        if local_path:
            self._run("download", remote_name, local_path)

    def _run(self, operation: str, *args) -> None:
        thread = threading.Thread(
            target=self._worker,
            args=(operation, *args),
            daemon=True,
        )
        thread.start()

    def _worker(self, operation: str, *args) -> None:
        try:
            if operation == "upload":
                self._client.upload(
                    Path(args[0]),
                    args[1],
                    progress=self._bridge.progress.emit,
                )
            else:
                self._client.download(
                    args[0],
                    Path(args[1]),
                    progress=self._bridge.progress.emit,
                )
        except (TFTPError, OSError, ValueError) as exc:
            self._bridge.error.emit(str(exc))
        else:
            self._bridge.result.emit(operation)

    def _on_result(self, operation: str) -> None:
        self.status_label.setText(
            "Téléversement terminé."
            if operation == "upload"
            else "Téléchargement terminé."
        )

    def _on_error(self, message: str) -> None:
        self.status_label.setText(message)

    def _on_progress(self, current: int) -> None:
        self.status_label.setText(f"Transfert : {current} octets")
