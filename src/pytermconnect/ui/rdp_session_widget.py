"""Ouvre une session dans mstsc et suit le cycle de vie de son fichier temporaire."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.config import SessionConfig
from ..core.connection.rdp_client import create_rdp_file, mstsc_executable


class RdpSessionWidget(QWidget):
    def __init__(
        self,
        config: SessionConfig,
        password_provider: Callable[[], str | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._password_provider = password_provider
        self._process: QProcess | None = None
        self._rdp_file: Path | None = None

        self.status_label = QLabel(
            "La connexion Bureau à distance s’ouvre dans une fenêtre Microsoft mstsc."
        )
        self.status_label.setWordWrap(True)
        self.open_button = QPushButton("Ouvrir mstsc")
        self.open_button.clicked.connect(self.launch)
        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.open_button)
        layout.addStretch(1)

    def launch(self) -> None:
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            return
        if self._process is not None:
            self._process.deleteLater()
            self._process = None

        try:
            executable = mstsc_executable()
            password = self._password_provider()
            self._rdp_file = create_rdp_file(self.config, password)
        except (OSError, ValueError) as exc:
            self.status_label.setText(f"Impossible de préparer la connexion RDP : {exc}")
            self.open_button.setEnabled(True)
            return

        self._process = QProcess(self)
        self._process.setProgram(executable)
        self._process.setArguments([str(self._rdp_file)])
        self._process.started.connect(self._on_started)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self.status_label.setText("Lancement de Microsoft mstsc…")
        self.open_button.setEnabled(False)
        self._process.start()

    def stop(self) -> None:
        if self._process is not None \
                and self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.terminate()
            if not self._process.waitForFinished(2000):
                self._process.kill()
                self._process.waitForFinished(2000)
        self._remove_temporary_file()

    def _on_started(self) -> None:
        self.status_label.setText(
            f"Session mstsc ouverte pour {self.config.host}. "
            "La fenêtre distante est séparée de PyTermConnect."
        )

    def _on_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self._remove_temporary_file()
        self.open_button.setEnabled(True)
        self.status_label.setText(
            "Session mstsc terminée."
            if exit_code == 0
            else f"mstsc s’est terminé avec le code {exit_code}."
        )

    def _on_error(self, _error: QProcess.ProcessError) -> None:
        message = self._process.errorString() if self._process is not None else "Erreur inconnue."
        self._remove_temporary_file()
        self.open_button.setEnabled(True)
        self.status_label.setText(f"Impossible de lancer mstsc : {message}")

    def _remove_temporary_file(self) -> None:
        if self._rdp_file is None:
            return
        try:
            self._rdp_file.unlink(missing_ok=True)
        except OSError as exc:
            self.status_label.setText(
                f"Impossible de supprimer le fichier RDP temporaire "
                f"{self._rdp_file} : {exc}"
            )
        else:
            self._rdp_file = None
