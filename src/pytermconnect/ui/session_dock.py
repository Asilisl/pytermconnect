"""Panneau de gestion des sessions SSH enregistrées."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.config import SessionKind
from ..core.credential_vault import SavedSession


class SessionDock(QDockWidget):
    add_requested = Signal()
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    connect_requested = Signal(str)
    unlock_requested = Signal()
    lock_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Sessions", parent)
        self.setObjectName("SessionDock")
        self.setMinimumWidth(250)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)

        self.vault_status = QLabel()
        self.vault_status.setWordWrap(True)
        layout.addWidget(self.vault_status)

        self.session_list = QListWidget()
        self.session_list.itemDoubleClicked.connect(self._connect_selected)
        self.session_list.currentItemChanged.connect(self._update_buttons)
        layout.addWidget(self.session_list)

        row_one = QHBoxLayout()
        self.add_button = QPushButton("Ajouter")
        self.edit_button = QPushButton("Modifier")
        self.delete_button = QPushButton("Supprimer")
        self.add_button.clicked.connect(self.add_requested.emit)
        self.edit_button.clicked.connect(self._edit_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        row_one.addWidget(self.add_button)
        row_one.addWidget(self.edit_button)
        row_one.addWidget(self.delete_button)
        layout.addLayout(row_one)

        row_two = QHBoxLayout()
        self.connect_button = QPushButton("Se connecter")
        self.vault_button = QPushButton()
        self.connect_button.clicked.connect(self._connect_selected)
        self.vault_button.clicked.connect(self._toggle_vault)
        row_two.addWidget(self.connect_button)
        row_two.addWidget(self.vault_button)
        layout.addLayout(row_two)

        self._unlocked = False
        self._configured = False
        self._update_state()
        self.setWidget(container)

    def set_sessions(self, sessions: tuple[SavedSession, ...]) -> None:
        selected_id = self.selected_session_id()
        self.session_list.clear()
        selected_item = None
        for session in sessions:
            config = session.config
            endpoint = f"{config.username}@{config.host}" if config.username else config.host
            protocol = {
                SessionKind.SSH: "SSH",
                SessionKind.FTP: "FTP",
                SessionKind.FTPS: "FTPS",
                SessionKind.TFTP: "TFTP",
                SessionKind.RDP: "RDP",
                SessionKind.VNC: "VNC",
                SessionKind.LOCAL_SHELL: "LOCAL",
            }.get(config.kind, "?")
            item = QListWidgetItem(
                f"[{protocol}] {config.name}  —  {endpoint}:{config.effective_port}"
            )
            item.setData(Qt.ItemDataRole.UserRole, session.id)
            self.session_list.addItem(item)
            if session.id == selected_id:
                selected_item = item
        if selected_item is not None:
            self.session_list.setCurrentItem(selected_item)
        self._update_buttons()

    def set_vault_state(self, *, unlocked: bool, configured: bool) -> None:
        self._unlocked = unlocked
        self._configured = configured
        self._update_state()

    def selected_session_id(self) -> str | None:
        item = self.session_list.currentItem()
        if item is None:
            return None
        return str(item.data(Qt.ItemDataRole.UserRole))

    def _update_state(self) -> None:
        if self._unlocked:
            self.vault_status.setText("Coffre déverrouillé")
        elif self._configured:
            self.vault_status.setText("Coffre verrouillé. Déverrouillez-le pour accéder aux sessions.")
        else:
            self.vault_status.setText("Aucun coffre configuré.")
        self.vault_button.setText("Verrouiller" if self._unlocked else "Déverrouiller")
        self.add_button.setEnabled(self._unlocked)
        self.session_list.setEnabled(self._unlocked)
        self._update_buttons()

    def _update_buttons(self, *_args) -> None:
        has_selection = self._unlocked and self.selected_session_id() is not None
        self.edit_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)
        self.connect_button.setEnabled(has_selection)

    def _edit_selected(self) -> None:
        session_id = self.selected_session_id()
        if session_id is not None:
            self.edit_requested.emit(session_id)

    def _delete_selected(self) -> None:
        session_id = self.selected_session_id()
        if session_id is not None:
            self.delete_requested.emit(session_id)

    def _connect_selected(self, *_args) -> None:
        session_id = self.selected_session_id()
        if session_id is not None:
            self.connect_requested.emit(session_id)

    def _toggle_vault(self) -> None:
        if self._unlocked:
            self.lock_requested.emit()
        else:
            self.unlock_requested.emit()
