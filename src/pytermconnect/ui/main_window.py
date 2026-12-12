"""Fenêtre principale : dock sessions à gauche, zone d'onglets au centre.

Chaque type de contenu (terminal local, SSH, SFTP, RDP) est un QWidget
inséré via add_tab() ; l'onglet lui-même reste générique.
"""
from __future__ import annotations

import asyncio

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import QDialog, QMainWindow, QMessageBox, QTabWidget, QWidget

from ..core.config import SessionConfig, SessionKind
from ..core.connection.ssh_session import SSHCallbacks, SSHSession, State
from ..core.credential_vault import (
    InvalidMasterPassword,
    SessionVault,
    VaultError,
    default_vault_path,
)
from ..core.localshell.conpty import LocalShellProcess
from .dialogs import (
    MasterPasswordDialog,
    QuickConnectDialog,
    SavedSessionDialog,
    TerminalAppearanceDialog,
    ask_host_key,
    ask_password,
)
from .rdp_session_widget import RdpSessionWidget
from .session_dock import SessionDock
from .terminal_widget import TerminalAppearance, TerminalWidget


class MainWindow(QMainWindow):
    def __init__(self, vault: SessionVault | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PyTermConnect")
        self.resize(1200, 750)
        self._shells: dict[QWidget, LocalShellProcess] = {}
        self._sshs: dict[QWidget, SSHSession] = {}
        self._rdps: dict[QWidget, RdpSessionWidget] = {}
        self._rdp_session_ids: dict[QWidget, str] = {}
        self._vault = vault or SessionVault(default_vault_path())
        self._settings = QSettings()
        self._appearance = self._load_appearance()
        try:
            normal_size = int(self._settings.value(
                "terminal/normal_font_size", self._appearance.font_size,
            ))
        except (TypeError, ValueError):
            normal_size = 10
        self._normal_font_size = min(32, max(6, normal_size))

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.setCentralWidget(self.tabs)

        self.session_dock = SessionDock(self)
        self.session_dock.add_requested.connect(self.add_saved_session)
        self.session_dock.edit_requested.connect(self.edit_saved_session)
        self.session_dock.delete_requested.connect(self.delete_saved_session)
        self.session_dock.connect_requested.connect(self.connect_saved_session)
        self.session_dock.unlock_requested.connect(self.unlock_or_create_vault)
        self.session_dock.lock_requested.connect(self.lock_vault)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.session_dock)
        self._refresh_sessions()

        self._build_menus()
        self.statusBar().showMessage("Prêt")
        self.new_local_terminal()

    def add_tab(self, widget, title: str) -> int:
        """Point d'entrée unique pour tout contenu d'onglet."""
        return self.tabs.addTab(widget, title)
    
    def _build_menus(self) -> None:
        session_menu = self.menuBar().addMenu("&Session")
        act_local = QAction("Nouveau terminal local", self)
        act_local.setShortcut(QKeySequence("Ctrl+T"))
        act_local.triggered.connect(self.new_local_terminal)
        session_menu.addAction(act_local)

        act_ssh = QAction("Connexion SSH rapide...", self)
        act_ssh.setShortcut(QKeySequence("Ctrl+Shift+N"))
        act_ssh.triggered.connect(self.quick_connect)
        session_menu.addAction(act_ssh)

        act_saved = QAction("Ajouter une session enregistrée…", self)
        act_saved.triggered.connect(self.add_saved_session)
        session_menu.addAction(act_saved)

        act_vault = QAction("Déverrouiller / créer le coffre…", self)
        act_vault.triggered.connect(self.unlock_or_create_vault)
        session_menu.addAction(act_vault)

        act_duplicate = QAction("Dupliquer l’onglet", self)
        act_duplicate.setShortcut(QKeySequence("Ctrl+Shift+D"))
        act_duplicate.triggered.connect(self.duplicate_current_tab)
        session_menu.addAction(act_duplicate)

        act_search = QAction("Rechercher dans le terminal…", self)
        act_search.setShortcut(QKeySequence("Ctrl+F"))
        act_search.triggered.connect(self.search_current_terminal)
        session_menu.addAction(act_search)

        act_quit = QAction("Quitter", self)
        act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self.close)
        session_menu.addAction(act_quit)

        view_menu = self.menuBar().addMenu("&Affichage")
        view_menu.addAction(self.session_dock.toggleViewAction())
        view_menu.addSeparator()

        zoom_in = QAction("Zoom avant", self)
        zoom_in.setShortcut(QKeySequence("Ctrl+="))
        zoom_in.triggered.connect(lambda: self.zoom_terminal(1))
        view_menu.addAction(zoom_in)

        zoom_out = QAction("Zoom arrière", self)
        zoom_out.setShortcut(QKeySequence("Ctrl+-"))
        zoom_out.triggered.connect(lambda: self.zoom_terminal(-1))
        view_menu.addAction(zoom_out)

        zoom_reset = QAction("Taille normale", self)
        zoom_reset.setShortcut(QKeySequence("Ctrl+0"))
        zoom_reset.triggered.connect(self.reset_terminal_zoom)
        view_menu.addAction(zoom_reset)

        view_menu.addSeparator()
        appearance = QAction("Apparence du terminal…", self)
        appearance.triggered.connect(self.edit_terminal_appearance)
        view_menu.addAction(appearance)

    def _load_appearance(self) -> TerminalAppearance:
        defaults = TerminalAppearance()
        try:
            font_size = int(self._settings.value("terminal/font_size", defaults.font_size))
        except (TypeError, ValueError):
            font_size = defaults.font_size
        font_size = min(32, max(6, font_size))

        foreground = str(self._settings.value(
            "terminal/foreground", defaults.foreground,
        ))
        background = str(self._settings.value(
            "terminal/background", defaults.background,
        ))
        if not QColor(foreground).isValid():
            foreground = defaults.foreground
        if not QColor(background).isValid():
            background = defaults.background

        return TerminalAppearance(
            str(self._settings.value("terminal/font_family", defaults.font_family)),
            font_size,
            foreground,
            background,
        )

    def _save_appearance(self) -> None:
        self._settings.setValue("terminal/font_family", self._appearance.font_family)
        self._settings.setValue("terminal/font_size", self._appearance.font_size)
        self._settings.setValue("terminal/foreground", self._appearance.foreground)
        self._settings.setValue("terminal/background", self._appearance.background)
        self._settings.setValue("terminal/normal_font_size", self._normal_font_size)

    def _apply_appearance(self) -> None:
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if isinstance(widget, TerminalWidget):
                widget.apply_appearance(self._appearance)
        self._save_appearance()

    def _refresh_sessions(self) -> None:
        unlocked = self._vault.is_unlocked
        self.session_dock.set_vault_state(
            unlocked=unlocked,
            configured=self._vault.contains_vault,
        )
        self.session_dock.set_sessions(self._vault.sessions if unlocked else ())

    def unlock_or_create_vault(self) -> bool:
        creating = not self._vault.contains_vault
        dialog = MasterPasswordDialog(create=creating, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            if creating:
                self._vault.create(dialog.master_password())
            else:
                self._vault.unlock(dialog.master_password())
        except (InvalidMasterPassword, VaultError, OSError) as exc:
            QMessageBox.warning(self, "Coffre indisponible", str(exc))
            return False
        self._refresh_sessions()
        return True

    def lock_vault(self) -> None:
        self._vault.lock()
        self._refresh_sessions()

    def add_saved_session(self) -> None:
        if not self._vault.is_unlocked and not self.unlock_or_create_vault():
            return
        dialog = SavedSessionDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        saved = dialog.saved_session()
        if saved is None:
            return
        config, password = saved
        try:
            self._vault.add_session(config, password)
        except (VaultError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Enregistrement impossible", str(exc))
            return
        self._refresh_sessions()

    def edit_saved_session(self, session_id: str) -> None:
        try:
            saved = self._vault.get_session(session_id)
        except (VaultError, KeyError) as exc:
            QMessageBox.warning(self, "Session indisponible", str(exc))
            self._refresh_sessions()
            return
        dialog = SavedSessionDialog(saved, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.saved_session()
        if updated is None:
            return
        config, password = updated
        try:
            self._vault.update_session(session_id, config, password)
        except (VaultError, KeyError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Modification impossible", str(exc))
            return
        self._refresh_sessions()

    def delete_saved_session(self, session_id: str) -> None:
        answer = QMessageBox.question(
            self,
            "Supprimer la session",
            "Supprimer cette session enregistrée ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._vault.remove_session(session_id)
        except (VaultError, KeyError, OSError) as exc:
            QMessageBox.warning(self, "Suppression impossible", str(exc))
            return
        self._refresh_sessions()

    def connect_saved_session(self, session_id: str) -> None:
        try:
            saved = self._vault.get_session(session_id)
        except (VaultError, KeyError) as exc:
            QMessageBox.warning(self, "Session indisponible", str(exc))
            self._refresh_sessions()
            return
        config = saved.config
        saved.password = None
        if config.kind is SessionKind.RDP:
            self.open_rdp_tab(config, session_id)
        elif config.kind is SessionKind.SSH:
            self.open_ssh_tab(config, saved_session_id=session_id)
        else:
            QMessageBox.warning(
                self,
                "Type de session non pris en charge",
                "Seules les sessions SSH et RDP peuvent être ouvertes depuis ce panneau.",
            )

    def open_rdp_tab(self, config: SessionConfig, session_id: str) -> None:
        if config.kind is not SessionKind.RDP:
            raise ValueError("La configuration doit être une session RDP.")

        def provide_password() -> str | None:
            try:
                return self._vault.get_session(session_id).password
            except (VaultError, KeyError):
                return None

        widget = RdpSessionWidget(config, provide_password)
        index = self.add_tab(widget, f"🖥 {config.name}")
        self.tabs.setCurrentIndex(index)
        self._rdps[widget] = widget
        self._rdp_session_ids[widget] = session_id
        widget.launch()

    def zoom_terminal(self, steps: int) -> None:
        self.set_terminal_zoom(self._appearance.font_size + steps)

    def set_terminal_zoom(self, font_size: int) -> None:
        self._appearance = TerminalAppearance(
            self._appearance.font_family,
            min(32, max(6, font_size)),
            self._appearance.foreground,
            self._appearance.background,
        )
        self._apply_appearance()

    def reset_terminal_zoom(self) -> None:
        self.set_terminal_zoom(self._normal_font_size)

    def edit_terminal_appearance(self) -> None:
        dialog = TerminalAppearanceDialog(self._appearance, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._appearance = dialog.appearance()
            self._normal_font_size = self._appearance.font_size
            self._apply_appearance()

    # ------------------------------------------------------------ local (ConPTY)
    def new_local_terminal(self) -> None:
        widget = TerminalWidget(appearance=self._appearance)
        proc = LocalShellProcess("powershell.exe")
        widget.attach_writer(proc.write, proc.resize)
        self.add_tab(widget, "PowerShell")
        self._shells[widget] = proc

        def pump():  # draine le buffer ConPTY vers le widget (thread-safe)
            data = proc.drain_output()
            if data:
                widget.incoming_data(data)
            if proc.closed:
                self.statusBar().showMessage("Terminal local fermé.")
                timer.stop()

        timer = QTimer(widget)
        timer.timeout.connect(pump)
        timer.start(30)

    def duplicate_current_tab(self) -> None:
        widget = self.tabs.currentWidget()
        if widget in self._sshs:
            self.open_ssh_tab(self._sshs[widget].config)
        elif widget in self._shells:
            self.new_local_terminal()
        elif widget in self._rdps:
            self.open_rdp_tab(
                self._rdps[widget].config,
                self._rdp_session_ids[widget],
            )

    def search_current_terminal(self) -> None:
        widget = self.tabs.currentWidget()
        if isinstance(widget, TerminalWidget):
            widget.search_buffer()

    # ---------------------------------------------------------------------- SSH
    def quick_connect(self) -> None:
        dlg = QuickConnectDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        config = dlg.session_config()
        if config is None:
            self.statusBar().showMessage("Hôte manquant.")
            return
        self.open_ssh_tab(config)

    def open_ssh_tab(
        self, config: SessionConfig, saved_session_id: str | None = None,
    ) -> None:
        config.validate()
        widget = TerminalWidget(
            scrollback_lines=config.scrollback_lines,
            appearance=self._appearance,
        )
        self.add_tab(widget, f"⏳ {config.name}")

        async def provide_password() -> str | None:
            if saved_session_id is not None:
                try:
                    saved_session = self._vault.get_session(saved_session_id)
                except (VaultError, KeyError):
                    return None
                if saved_session.password is not None:
                    return saved_session.password
            return ask_password(self, f"{config.username}@{config.host}")

        session = SSHSession(
            config,
            SSHCallbacks(
                on_data=widget.incoming_data,
                on_state=lambda state, msg: self._on_ssh_state(widget, config, state, msg),
                on_closed=lambda msg: self.statusBar().showMessage(f"Fermé : {msg}"),
            ),
            password_provider=provide_password if config.auth_method.value == "password" else None,
            host_key_provider=lambda host, port, key: ask_host_key(
                self, host, port, key,
            ),
        )
        widget.attach_writer(session.write, session.resize)
        self._sshs[widget] = session
        asyncio.ensure_future(session.start())

    def _on_ssh_state(
        self, widget: QWidget, config: SessionConfig, state: State, msg: str,
    ) -> None:
        if widget not in self._sshs:
            return
        icons = {State.CONNECTED: "🟢", State.CONNECTING: "⏳", State.RETRYING: "🔁", State.FAILED: "🔴"}
        icon = icons.get(state, "")
        index = self.tabs.indexOf(widget)
        if index >= 0:
            self.tabs.setTabText(index, f"{icon} {config.name}".strip())
        self.statusBar().showMessage(msg)

    # ------------------------------------------------------------ nettoyage onglets
    def close_tab(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is None:
            return
        proc = self._shells.pop(widget, None)
        if proc is not None:
            proc.terminate()
        session = self._sshs.pop(widget, None)
        if session is not None:
            asyncio.ensure_future(session.stop())
        rdp_session = self._rdps.pop(widget, None)
        self._rdp_session_ids.pop(widget, None)
        if rdp_session is not None:
            rdp_session.stop()
        self.tabs.removeTab(index)
        widget.deleteLater()

    def closeEvent(self, event) -> None:
        for index in reversed(range(self.tabs.count())):
            self.close_tab(index)
        self._vault.lock()
        super().closeEvent(event)