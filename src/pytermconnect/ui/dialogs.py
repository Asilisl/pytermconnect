"""Dialogues phase 1 : demande de mot de passe et connexion rapide."""
from __future__ import annotations

from pathlib import Path

import asyncssh
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.config import DEFAULT_PORTS, AuthMethod, SessionConfig, SessionKind
from ..core.credential_vault import SavedSession
from .terminal_widget import TerminalAppearance


def ask_password(parent, host: str) -> str | None:
    from PySide6.QtWidgets import QInputDialog
    pwd, ok = QInputDialog.getText(
        parent, "Authentification SSH",
        f"Mot de passe pour {host} :", QLineEdit.EchoMode.Password,
    )
    return pwd if ok and pwd else None


def ask_host_key(parent, host: str, port: int, key: asyncssh.SSHKey) -> bool:
    fingerprint = key.get_fingerprint()
    answer = QMessageBox.question(
        parent,
        "Vérification de la clé SSH",
        f"La clé d’hôte de {host}:{port} n’est pas encore approuvée.\n\n"
        f"Type : {key.get_algorithm()}\n"
        f"Empreinte : {fingerprint}\n\n"
        "Vérifiez cette empreinte auprès de l’administrateur du serveur "
        "avant de faire confiance à cette clé.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return False

    known_hosts = Path.home() / ".ssh" / "known_hosts"
    try:
        known_hosts.parent.mkdir(parents=True, exist_ok=True)
        entry_host = host if port == 22 else f"[{host}]:{port}"
        public_key = key.export_public_key("openssh").decode("ascii").strip()
        needs_newline = known_hosts.exists() and known_hosts.stat().st_size > 0
        if needs_newline:
            with known_hosts.open("rb") as known_hosts_file:
                known_hosts_file.seek(-1, 2)
                needs_newline = known_hosts_file.read(1) != b"\n"
        with known_hosts.open("a", encoding="utf-8", newline="\n") as known_hosts_file:
            if needs_newline:
                known_hosts_file.write("\n")
            known_hosts_file.write(f"{entry_host} {public_key}\n")
    except OSError as exc:
        QMessageBox.warning(
            parent,
            "Clé SSH non enregistrée",
            f"Impossible d’enregistrer la clé dans {known_hosts} : {exc}",
        )
        return False
    return True


class TerminalAppearanceDialog(QDialog):
    def __init__(self, appearance: TerminalAppearance, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Apparence du terminal")
        self._foreground = appearance.foreground
        self._background = appearance.background

        self.font_combo = QFontComboBox()
        self.font_combo.setCurrentFont(QFont(appearance.font_family))
        self.font_size = QSpinBox()
        self.font_size.setRange(6, 32)
        self.font_size.setValue(appearance.font_size)
        self.foreground_button = QPushButton()
        self.background_button = QPushButton()
        self._update_color_button(self.foreground_button, self._foreground)
        self._update_color_button(self.background_button, self._background)
        self.foreground_button.clicked.connect(self._choose_foreground)
        self.background_button.clicked.connect(self._choose_background)

        form = QFormLayout()
        form.addRow("Police", self.font_combo)
        form.addRow("Taille", self.font_size)
        form.addRow("Couleur du texte", self.foreground_button)
        form.addRow("Couleur de fond", self.background_button)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        apply = QPushButton("Appliquer")
        apply.setDefault(True)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)

    def appearance(self) -> TerminalAppearance:
        return TerminalAppearance(
            self.font_combo.currentFont().family(),
            self.font_size.value(),
            self._foreground,
            self._background,
        )

    def _choose_foreground(self) -> None:
        self._foreground = self._choose_color(self._foreground)
        self._update_color_button(self.foreground_button, self._foreground)

    def _choose_background(self) -> None:
        self._background = self._choose_color(self._background)
        self._update_color_button(self.background_button, self._background)

    def _choose_color(self, current: str) -> str:
        color = QColorDialog.getColor(QColor(current), self)
        return color.name() if color.isValid() else current

    @staticmethod
    def _update_color_button(button: QPushButton, color: str) -> None:
        button.setText(color)
        button.setStyleSheet(f"background-color: {color};")


class MasterPasswordDialog(QDialog):
    def __init__(self, *, create: bool, parent=None) -> None:
        super().__init__(parent)
        self._create = create
        self.setWindowTitle("Créer le coffre" if create else "Déverrouiller le coffre")

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form = QFormLayout()
        form.addRow("Mot de passe maître", self.password_edit)
        self.confirm_edit = None
        if create:
            self.confirm_edit = QLineEdit()
            self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
            form.addRow("Confirmer", self.confirm_edit)

        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #c42b1c;")
        form.addRow(self.error_label)
        if create:
            notice = QLabel(
                "Le mot de passe maître n’est pas enregistré. "
                "S’il est perdu, le coffre ne pourra pas être récupéré."
            )
            notice.setWordWrap(True)
            form.addRow(notice)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        submit = QPushButton("Créer" if create else "Déverrouiller")
        submit.setDefault(True)
        cancel.clicked.connect(self.reject)
        submit.clicked.connect(self._accept_if_valid)
        buttons.addWidget(cancel)
        buttons.addWidget(submit)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)

    def master_password(self) -> str:
        return self.password_edit.text()

    def _accept_if_valid(self) -> None:
        password = self.master_password()
        if not password:
            self.error_label.setText("Le mot de passe maître est obligatoire.")
            return
        if self._create and len(password) < 12:
            self.error_label.setText(
                "Choisissez une phrase secrète d’au moins 12 caractères."
            )
            return
        if self.confirm_edit is not None and password != self.confirm_edit.text():
            self.error_label.setText("Les mots de passe ne correspondent pas.")
            return
        self.accept()


class SavedSessionDialog(QDialog):
    def __init__(self, saved: SavedSession | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Modifier la session" if saved else "Nouvelle session")
        config = saved.config if saved else None
        self._original_config = config
        self._session_kind = config.kind if config else SessionKind.SSH
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("SSH", SessionKind.SSH)
        self.kind_combo.addItem("FTP", SessionKind.FTP)
        self.kind_combo.addItem("FTP sécurisé (FTPS)", SessionKind.FTPS)
        self.kind_combo.addItem("TFTP", SessionKind.TFTP)
        self.kind_combo.addItem("Bureau à distance (RDP)", SessionKind.RDP)
        self.kind_combo.addItem("Bureau distant (VNC)", SessionKind.VNC)
        self.kind_combo.setCurrentIndex(self.kind_combo.findData(self._session_kind))
        self.name_edit = QLineEdit(config.name if config else "")
        self.host_edit = QLineEdit(config.host if config else "")
        self.username_edit = QLineEdit(config.username if config else "")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(config.effective_port if config else 22)
        self.auth_combo = QComboBox()
        self.auth_label = QLabel("Authentification SSH")
        self.auth_combo.addItem("Mot de passe", AuthMethod.PASSWORD)
        self.auth_combo.addItem("Clé privée", AuthMethod.PUBLIC_KEY)
        self.auth_combo.addItem("Agent SSH", AuthMethod.AGENT)
        if config:
            self.auth_combo.setCurrentIndex(
                self.auth_combo.findData(config.auth_method)
            )
        self.key_edit = QLineEdit(config.key_path if config else "")
        self.password_edit = QLineEdit(saved.password if saved and saved.password else "")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ftp_passive = QCheckBox("Mode passif")
        self.ftp_passive.setChecked(config.ftp_passive if config else True)
        self.password_row = QWidget()
        password_layout = QHBoxLayout(self.password_row)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.addWidget(self.password_edit)
        self.key_row = QWidget()
        key_layout = QHBoxLayout(self.key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key_edit)
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse_key)
        key_layout.addWidget(browse)

        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #c42b1c;")
        self.rdp_width = QSpinBox()
        self.rdp_width.setRange(640, 7680)
        self.rdp_width.setValue(config.rdp_width if config else 1920)
        self.rdp_height = QSpinBox()
        self.rdp_height.setRange(480, 4320)
        self.rdp_height.setValue(config.rdp_height if config else 1080)
        self.rdp_fullscreen = QCheckBox("Plein écran")
        self.rdp_fullscreen.setChecked(config.rdp_fullscreen if config else True)
        self.rdp_width_label = QLabel("Largeur distante")
        self.rdp_height_label = QLabel("Hauteur distante")

        self.key_label = QLabel("Chemin de clé privée")
        self.username_label = QLabel("Utilisateur")
        self.password_label = QLabel("Mot de passe SSH")
        form = QFormLayout()
        form.addRow("Nom", self.name_edit)
        form.addRow("Type", self.kind_combo)
        form.addRow("Hôte", self.host_edit)
        form.addRow(self.username_label, self.username_edit)
        form.addRow("Port", self.port_spin)
        form.addRow(self.auth_label, self.auth_combo)
        form.addRow(self.key_label, self.key_row)
        form.addRow(self.password_label, self.password_row)
        form.addRow(self.rdp_width_label, self.rdp_width)
        form.addRow(self.rdp_height_label, self.rdp_height)
        form.addRow(self.rdp_fullscreen)
        form.addRow(self.ftp_passive)
        form.addRow(self.error_label)
        self.auth_combo.currentIndexChanged.connect(self._update_auth_fields)
        self.kind_combo.currentIndexChanged.connect(self._update_protocol_fields)
        self._update_protocol_fields()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        save = QPushButton("Enregistrer")
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._accept_if_valid)
        buttons.addWidget(cancel)
        buttons.addWidget(save)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)

    def saved_session(self) -> tuple[SessionConfig, str | None] | None:
        kind = SessionKind(self.kind_combo.currentData())
        auth_method = (
            AuthMethod.PASSWORD
            if kind in {
                SessionKind.RDP,
                SessionKind.VNC,
                SessionKind.FTP,
                SessionKind.FTPS,
                SessionKind.TFTP,
            }
            else AuthMethod(self.auth_combo.currentData())
        )
        if self._original_config is None:
            config = SessionConfig(
                name=self.name_edit.text().strip(),
                kind=kind,
                host=self.host_edit.text().strip(),
                username=self.username_edit.text().strip(),
                port=self.port_spin.value(),
                auth_method=auth_method,
                key_path=self.key_edit.text().strip(),
                rdp_width=self.rdp_width.value(),
                rdp_height=self.rdp_height.value(),
                rdp_fullscreen=self.rdp_fullscreen.isChecked(),
                ftp_passive=self.ftp_passive.isChecked(),
            )
        else:
            config = SessionConfig.from_dict(self._original_config.to_dict())
            config.name = self.name_edit.text().strip()
            config.kind = kind
            config.host = self.host_edit.text().strip()
            config.username = self.username_edit.text().strip()
            config.port = self.port_spin.value()
            config.auth_method = auth_method
            config.key_path = self.key_edit.text().strip()
            config.rdp_width = self.rdp_width.value()
            config.rdp_height = self.rdp_height.value()
            config.rdp_fullscreen = self.rdp_fullscreen.isChecked()
            config.ftp_passive = self.ftp_passive.isChecked()
        try:
            config.validate()
        except ValueError as exc:
            self.error_label.setText(str(exc))
            return None
        password = self.password_edit.text() or None
        if config.auth_method is not AuthMethod.PASSWORD:
            password = None
        self.error_label.clear()
        return config, password

    def _accept_if_valid(self) -> None:
        if self.saved_session() is not None:
            self.accept()

    def _browse_key(self) -> None:
        key_path, _ = QFileDialog.getOpenFileName(self, "Choisir une clé SSH")
        if key_path:
            self.key_edit.setText(key_path)

    def _update_auth_fields(self) -> None:
        auth_method = AuthMethod(self.auth_combo.currentData())
        kind = SessionKind(self.kind_combo.currentData())
        is_ssh = kind is SessionKind.SSH
        show_key = is_ssh and auth_method is AuthMethod.PUBLIC_KEY
        show_password = (
            kind not in {SessionKind.TFTP, SessionKind.VNC}
            and (not is_ssh or auth_method is AuthMethod.PASSWORD)
        )
        self.key_row.setVisible(show_key)
        self.key_label.setVisible(show_key)
        self.password_row.setVisible(show_password)
        self.password_label.setVisible(show_password)

    def _update_protocol_fields(self) -> None:
        kind = SessionKind(self.kind_combo.currentData())
        if kind is not self._session_kind:
            self.password_edit.clear()
            previous_default_port = DEFAULT_PORTS[self._session_kind]
            if self.port_spin.value() == previous_default_port:
                self.port_spin.setValue(DEFAULT_PORTS[kind])
            self._session_kind = kind

        is_rdp = kind is SessionKind.RDP
        is_ssh = kind is SessionKind.SSH
        is_ftp = kind in {SessionKind.FTP, SessionKind.FTPS}
        self.auth_label.setVisible(is_ssh)
        self.auth_combo.setVisible(is_ssh)
        self.username_label.setVisible(kind not in {SessionKind.TFTP, SessionKind.VNC})
        self.username_edit.setVisible(kind not in {SessionKind.TFTP, SessionKind.VNC})
        self.rdp_width_label.setVisible(is_rdp)
        self.rdp_width.setVisible(is_rdp)
        self.rdp_height_label.setVisible(is_rdp)
        self.rdp_height.setVisible(is_rdp)
        self.rdp_fullscreen.setVisible(is_rdp)
        self.ftp_passive.setVisible(is_ftp)
        password_labels = {
            SessionKind.RDP: "Mot de passe RDP",
            SessionKind.FTP: "Mot de passe FTP",
            SessionKind.FTPS: "Mot de passe FTPS",
            SessionKind.SSH: "Mot de passe SSH",
        }
        self.password_label.setText(password_labels.get(kind, "Mot de passe"))
        self.password_label.setVisible(kind not in {SessionKind.TFTP, SessionKind.VNC})
        self.password_edit.setVisible(kind not in {SessionKind.TFTP, SessionKind.VNC})
        self._update_auth_fields()


class QuickConnectDialog(QDialog):
    """Hôte / utilisateur / port → SessionConfig éphémère (non sauvegardée)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Connexion rapide")
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("SSH", SessionKind.SSH)
        self.kind_combo.addItem("FTP", SessionKind.FTP)
        self.kind_combo.addItem("FTP sécurisé (FTPS)", SessionKind.FTPS)
        self.kind_combo.addItem("TFTP", SessionKind.TFTP)
        self.kind_combo.addItem("Bureau distant (VNC)", SessionKind.VNC)
        form = QFormLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("exemple.com ou utilisateur@exemple.com")
        self.user_edit = QLineEdit()
        self.user_label = QLabel("Utilisateur")
        self.port_edit = QLineEdit("22")
        self.auth_label = QLabel("Authentification")
        self.auth_combo = QComboBox()
        self.auth_combo.addItem("Mot de passe", AuthMethod.PASSWORD)
        self.auth_combo.addItem("Clé privée", AuthMethod.PUBLIC_KEY)
        self.auth_combo.addItem("Agent SSH", AuthMethod.AGENT)
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("Chemin de la clé privée")
        browse_button = QPushButton("Parcourir…")
        browse_button.clicked.connect(self._browse_key)
        key_row = QWidget()
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key_edit)
        key_layout.addWidget(browse_button)
        self.key_row = key_row
        self.key_label = QLabel("Clé privée")
        self.scrollback_spin = QSpinBox()
        self.scrollback_spin.setRange(0, 100000)
        self.scrollback_spin.setValue(5000)
        self.scrollback_label = QLabel("Lignes d’historique")
        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #c42b1c;")

        form.addRow("Hôte", self.host_edit)
        form.addRow("Type", self.kind_combo)
        form.addRow(self.user_label, self.user_edit)
        form.addRow("Port", self.port_edit)
        form.addRow(self.auth_label, self.auth_combo)
        form.addRow(self.key_label, self.key_row)
        form.addRow(self.scrollback_label, self.scrollback_spin)
        form.addRow(self.error_label)
        self.auth_combo.currentIndexChanged.connect(self._update_auth_fields)
        self.kind_combo.currentIndexChanged.connect(self._update_protocol_fields)
        self._update_auth_fields()

        connect_btn = QPushButton("Se connecter")
        connect_btn.setDefault(True)
        connect_btn.clicked.connect(self._accept_if_valid)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(connect_btn)

    def _update_auth_fields(self) -> None:
        is_ssh = self.kind_combo.currentData() == SessionKind.SSH
        self.key_row.setVisible(
            is_ssh
            and AuthMethod(self.auth_combo.currentData()) is AuthMethod.PUBLIC_KEY
        )

    def _update_protocol_fields(self) -> None:
        kind = SessionKind(self.kind_combo.currentData())
        is_ssh = kind is SessionKind.SSH
        is_tftp = kind is SessionKind.TFTP
        is_vnc = kind is SessionKind.VNC
        self.user_label.setVisible(not is_tftp and not is_vnc)
        self.auth_combo.setVisible(is_ssh)
        self.auth_label.setVisible(is_ssh)
        self.key_row.setVisible(is_ssh and self.auth_combo.currentData() == AuthMethod.PUBLIC_KEY)
        self.key_label.setVisible(is_ssh and self.auth_combo.currentData() == AuthMethod.PUBLIC_KEY)
        self.user_edit.setVisible(not is_tftp and not is_vnc)
        self.scrollback_label.setVisible(is_ssh)
        self.scrollback_spin.setVisible(is_ssh)
        self.port_edit.setText(str(DEFAULT_PORTS[kind]))

    def _browse_key(self) -> None:
        key_path, _ = QFileDialog.getOpenFileName(self, "Choisir une clé SSH")
        if key_path:
            self.key_edit.setText(key_path)

    def _accept_if_valid(self) -> None:
        if self.session_config() is not None:
            self.accept()

    def session_config(self) -> SessionConfig | None:
        raw = self.host_edit.text().strip()
        if not raw:
            self.error_label.setText("L’hôte est obligatoire.")
            return None
        try:
            port = int(self.port_edit.text())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.error_label.setText("Le port doit être compris entre 1 et 65535.")
            return None

        # Format accepté : "hôte" ou "utilisateur@hôte"
        user, _, hostname = raw.rpartition("@") if "@" in raw else ("", "", raw)
        user = user or self.user_edit.text().strip()
        kind = SessionKind(self.kind_combo.currentData())
        auth_method = (
            AuthMethod(self.auth_combo.currentData())
            if kind is SessionKind.SSH
            else AuthMethod.PASSWORD
        )
        config = SessionConfig(
            name=hostname,
            kind=kind,
            host=hostname,
            username=user,
            port=port,
            auth_method=auth_method,
            key_path=self.key_edit.text().strip(),
            scrollback_lines=self.scrollback_spin.value(),
        )
        try:
            config.validate()
        except ValueError as exc:
            self.error_label.setText(str(exc))
            return None
        self.error_label.clear()
        return config