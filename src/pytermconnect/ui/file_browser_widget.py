"""Navigateur FTP/FTPS dans un onglet Qt."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.config import SessionConfig, SessionKind
from ..core.connection.ftp_client import FTPClient, FTPEntry, FTPError


class _FileBridge(QObject):
    result = Signal(str, object)
    error = Signal(str)
    progress = Signal(int, int)


class FileBrowserWidget(QWidget):
    def __init__(
        self,
        config: SessionConfig,
        password: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._client = FTPClient(
            config.host,
            config.effective_port,
            config.username,
            password,
            tls=config.kind is SessionKind.FTPS,
            passive=config.ftp_passive,
        )
        self._bridge = _FileBridge(self)
        self._bridge.result.connect(self._on_result)
        self._bridge.error.connect(self._on_error)
        self._bridge.progress.connect(self._on_progress)
        self._closed = False

        self.status_label = QLabel("Connexion FTP…")
        self.path_label = QLabel("/")
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Nom", "Type", "Taille"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemDoubleClicked.connect(self._item_double_clicked)

        refresh = QPushButton("Actualiser")
        parent_button = QPushButton("Dossier parent")
        upload = QPushButton("Téléverser")
        download = QPushButton("Télécharger")
        mkdir = QPushButton("Nouveau dossier")
        rename = QPushButton("Renommer")
        delete = QPushButton("Supprimer")
        refresh.clicked.connect(self.refresh)
        parent_button.clicked.connect(lambda: self._run("cwd", ".."))
        upload.clicked.connect(self._upload)
        download.clicked.connect(self._download)
        mkdir.clicked.connect(self._mkdir)
        rename.clicked.connect(self._rename)
        delete.clicked.connect(self._delete)

        buttons = QHBoxLayout()
        for button in (
            refresh,
            parent_button,
            upload,
            download,
            mkdir,
            rename,
            delete,
        ):
            buttons.addWidget(button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.path_label)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        self._run("connect")

    def refresh(self) -> None:
        self._run("list")

    def stop(self) -> None:
        self._closed = True
        self._client.close()

    def _run(self, operation: str, *args) -> None:
        if self._closed:
            return
        thread = threading.Thread(
            target=self._worker,
            args=(operation, *args),
            daemon=True,
        )
        thread.start()

    def _worker(self, operation: str, *args) -> None:
        try:
            if operation == "connect":
                self._client.connect()
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "list":
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "cwd":
                payload = self._client.change_directory(args[0])
                payload = (payload, self._client.list_directory())
            elif operation == "mkdir":
                self._client.make_directory(args[0])
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "rename":
                self._client.rename(args[0], args[1])
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "delete":
                self._client.remove(args[0])
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "upload":
                self._client.upload(
                    Path(args[0]),
                    args[1],
                    resume=True,
                    progress=self._bridge.progress.emit,
                )
                payload = (
                    self._client.current_directory,
                    self._client.list_directory(),
                )
            elif operation == "download":
                self._client.download(
                    args[0],
                    Path(args[1]),
                    resume=True,
                    progress=self._bridge.progress.emit,
                )
                payload = None
            else:
                raise FTPError("Opération FTP inconnue.")
        except (FTPError, OSError, ValueError) as exc:
            self._bridge.error.emit(str(exc))
        else:
            self._bridge.result.emit(operation, payload)

    def _on_result(self, operation: str, payload) -> None:
        if operation in {
            "cwd",
            "connect",
            "list",
            "mkdir",
            "rename",
            "delete",
            "upload",
        }:
            path, entries = payload
            self.path_label.setText(path)
            self._populate(entries)
        elif operation == "download":
            self.status_label.setText("Téléchargement terminé.")

    def _on_error(self, message: str) -> None:
        self.status_label.setText(message)

    def _on_progress(self, current: int, total: int) -> None:
        self.status_label.setText(f"Transfert : {current} / {total} octets")

    def _populate(self, entries: list[FTPEntry]) -> None:
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            name = QTableWidgetItem(entry.name)
            name.setData(0x0100, entry)
            self.table.setItem(row, 0, name)
            self.table.setItem(
                row,
                1,
                QTableWidgetItem("Dossier" if entry.is_dir else "Fichier"),
            )
            self.table.setItem(row, 2, QTableWidgetItem(str(entry.size)))
        self.status_label.setText(f"{len(entries)} élément(s)")

    def _selected_entry(self) -> FTPEntry | None:
        item = self.table.currentItem()
        if item is None:
            return None
        entry_item = self.table.item(item.row(), 0)
        return entry_item.data(0x0100) if entry_item is not None else None

    def _item_double_clicked(self, item: QTableWidgetItem) -> None:
        entry = self.table.item(item.row(), 0).data(0x0100)
        if entry.is_dir:
            self._run("cwd", entry.name)

    def _upload(self) -> None:
        local_path, _ = QFileDialog.getOpenFileName(self, "Choisir un fichier")
        if not local_path:
            return
        self._run("upload", local_path, Path(local_path).name)

    def _download(self) -> None:
        entry = self._selected_entry()
        if entry is None or entry.is_dir:
            return
        local_path, _ = QFileDialog.getSaveFileName(
            self,
            "Enregistrer sous",
            entry.name,
        )
        if local_path:
            self._run("download", entry.name, local_path)

    def _mkdir(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "Nouveau dossier",
            "Nom du dossier :",
        )
        if accepted and name.strip():
            self._run("mkdir", name.strip())

    def _rename(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        name, accepted = QInputDialog.getText(
            self,
            "Renommer",
            "Nouveau nom :",
            text=entry.name,
        )
        if accepted and name.strip() and name.strip() != entry.name:
            self._run("rename", entry.name, name.strip())

    def _delete(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        answer = QMessageBox.question(
            self,
            "Supprimer",
            f"Supprimer « {entry.name} » ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run("delete", entry.name)
