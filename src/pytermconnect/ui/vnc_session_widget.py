"""Ouvre une session VNC dans le visualiseur VNC installé."""
from __future__ import annotations

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.config import SessionConfig
from ..core.connection.vnc_client import vnc_target, vncviewer_executable


class VncSessionWidget(QWidget):
    def __init__(
        self,
        config: SessionConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._process: QProcess | None = None

        self.status_label = QLabel(
            "La connexion VNC s’ouvre dans le visualiseur VNC installé."
        )
        self.status_label.setWordWrap(True)
        self.open_button = QPushButton("Ouvrir VNC")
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
            executable = vncviewer_executable()
            target = vnc_target(self.config)
        except (OSError, ValueError) as exc:
            self.status_label.setText(f"Impossible de préparer la connexion VNC : {exc}")
            self.open_button.setEnabled(True)
            return

        self._process = QProcess(self)
        self._process.setProgram(executable)
        self._process.setArguments([target])
        self._process.started.connect(self._on_started)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self.status_label.setText("Lancement du visualiseur VNC…")
        self.open_button.setEnabled(False)
        self._process.start()

    def stop(self) -> None:
        if self._process is not None \
                and self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.terminate()
            if not self._process.waitForFinished(2000):
                self._process.kill()
                self._process.waitForFinished(2000)

    def _on_started(self) -> None:
        self.status_label.setText(
            f"Session VNC ouverte pour {self.config.host}. "
            "La fenêtre distante est séparée de PyTermConnect."
        )

    def _on_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self.open_button.setEnabled(True)
        self.status_label.setText(
            "Session VNC terminée."
            if exit_code == 0
            else f"Le visualiseur VNC s’est terminé avec le code {exit_code}."
        )

    def _on_error(self, _error: QProcess.ProcessError) -> None:
        message = self._process.errorString() if self._process is not None else "Erreur inconnue."
        self.open_button.setEnabled(True)
        self.status_label.setText(f"Impossible de lancer le visualiseur VNC : {message}")
