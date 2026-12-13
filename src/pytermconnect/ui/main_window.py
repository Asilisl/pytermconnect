"""Fenêtre principale : dock sessions à gauche, zone d'onglets au centre.

Chaque type de contenu (terminal local, SSH, SFTP, RDP, VNC) est un QWidget
inséré via add_tab() ; l'onglet lui-même reste générique.
"""
from __future__ import annotations

import asyncio
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.config import SessionConfig, SessionKind
from ..core.connection.ssh_session import SSHCallbacks, SSHSession, State
from ..core.credential_vault import (
    InvalidMasterPassword,
    SessionVault,
    VaultError,
    default_vault_path,
)
from ..core.localshell.conpty import LocalShellProcess
from ..core.updater import GitHubReleaseClient, ReleaseInfo, UpdateError
from .dialogs import (
    MasterPasswordDialog,
    QuickConnectDialog,
    SavedSessionDialog,
    TerminalAppearanceDialog,
    ask_host_key,
    ask_password,
)
from .file_browser_widget import FileBrowserWidget
from .rdp_session_widget import RdpSessionWidget
from .session_dock import SessionDock
from .terminal_widget import TerminalAppearance, TerminalWidget
from .tftp_widget import TFTPWidget
from .vnc_session_widget import VncSessionWidget


class _UpdateCheckBridge(QObject):
    result = Signal(object, bool)
    error = Signal(str, bool)


class _UpdateDownloadBridge(QObject):
    result = Signal(str, object)
    error = Signal(str)


class _MultiExecutionView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)
        self._containers: dict[TerminalWidget, QGroupBox] = {}

    def add_terminal(self, terminal: TerminalWidget, title: str) -> None:
        container = QGroupBox(title, self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(terminal)
        terminal.show()
        self.splitter.addWidget(container)
        self._containers[terminal] = container
        self.update_layout()

    def remove_terminal(self, terminal: TerminalWidget) -> None:
        container = self._containers.pop(terminal, None)
        if container is None:
            return
        container.layout().removeWidget(terminal)
        container.setParent(None)
        container.deleteLater()
        terminal.setParent(None)
        self.update_layout()

    def update_layout(self) -> None:
        count = len(self._containers)
        orientation = (
            Qt.Orientation.Horizontal
            if count <= 2
            else Qt.Orientation.Vertical
        )
        self.splitter.setOrientation(orientation)
        if count:
            self.splitter.setSizes([1] * count)


class MainWindow(QMainWindow):
    def __init__(self, vault: SessionVault | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PyTermConnect")
        self.resize(1200, 750)
        self._shells: dict[QWidget, LocalShellProcess] = {}
        self._sshs: dict[QWidget, SSHSession] = {}
        self._rdps: dict[QWidget, RdpSessionWidget] = {}
        self._rdp_session_ids: dict[QWidget, str] = {}
        self._vncs: dict[QWidget, VncSessionWidget] = {}
        self._vault = vault or SessionVault(default_vault_path())
        self._settings = QSettings()
        self._update_check_running = False
        self._update_download_running = False
        self._multi_execution_enabled = False
        self._multi_view = _MultiExecutionView(self)
        self._multi_terminals: list[TerminalWidget] = []
        self._multi_original_tabs: dict[
            TerminalWidget,
            tuple[int, str],
        ] = {}
        self._multi_terminal_titles: dict[TerminalWidget, str] = {}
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
        status_bar = self.statusBar()
        status_bar.showMessage("Prêt")
        version_label = QLabel(f"Version {__version__}")
        version_label.setObjectName("applicationVersionLabel")
        status_bar.addPermanentWidget(version_label)
        self.new_local_terminal()

    def check_for_updates(self, *, manual: bool = False) -> None:
        if self._update_check_running:
            return
        self._update_check_running = True
        bridge = _UpdateCheckBridge(self)
        bridge.result.connect(self._on_update_check_result)
        bridge.error.connect(self._on_update_check_error)
        thread = threading.Thread(
            target=self._check_for_updates,
            args=(bridge, manual),
            daemon=True,
        )
        thread.start()

    def _check_for_updates(
        self,
        bridge: _UpdateCheckBridge,
        manual: bool,
    ) -> None:
        try:
            release = GitHubReleaseClient(
                "Asilisl/pytermconnect",
                __version__,
            ).latest_release()
        except UpdateError as exc:
            bridge.error.emit(str(exc), manual)
        else:
            bridge.result.emit(release, manual)

    def _on_update_check_result(
        self,
        release: ReleaseInfo | None,
        manual: bool,
    ) -> None:
        self._update_check_running = False
        if release is None:
            message = "Vous utilisez la dernière version."
            if manual:
                QMessageBox.information(self, "Mises à jour", message)
            else:
                self.statusBar().showMessage(message)
            return

        answer = QMessageBox.question(
            self,
            "Mise à jour disponible",
            f"PyTermConnect {release.version} est disponible.\n\n"
            "Voulez-vous télécharger et installer cette version ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._download_update(release)

    def _on_update_check_error(self, message: str, manual: bool) -> None:
        self._update_check_running = False
        if manual:
            QMessageBox.warning(self, "Mise à jour impossible", message)
        else:
            self.statusBar().showMessage("Vérification des mises à jour impossible")

    def _download_update(self, release: ReleaseInfo) -> None:
        if self._update_download_running:
            return
        self._update_download_running = True
        bridge = _UpdateDownloadBridge(self)
        bridge.result.connect(self._on_update_downloaded)
        bridge.error.connect(self._on_update_download_error)
        destination = Path(tempfile.gettempdir()) / (
            f"PyTermConnect-{release.version}-win64.msi"
        )
        thread = threading.Thread(
            target=self._download_update_worker,
            args=(bridge, release, destination),
            daemon=True,
        )
        thread.start()

    def _download_update_worker(
        self,
        bridge: _UpdateDownloadBridge,
        release: ReleaseInfo,
        destination: Path,
    ) -> None:
        try:
            GitHubReleaseClient(
                "Asilisl/pytermconnect",
                release.version,
            ).download_msi(release, destination)
        except UpdateError as exc:
            bridge.error.emit(str(exc))
        else:
            bridge.result.emit(str(destination), release)

    def _on_update_downloaded(self, path: str, release: ReleaseInfo) -> None:
        self._update_download_running = False
        answer = QMessageBox.question(
            self,
            "Mise à jour prête",
            f"Le MSI {release.version} est téléchargé.\n\n"
            "L'application va se fermer pour lancer l'installation.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Ok,
        )
        if answer != QMessageBox.StandardButton.Ok:
            return
        try:
            subprocess.Popen(
                ["msiexec.exe", "/i", path, "/qb"],
                creationflags=subprocess.DETACHED_PROCESS,
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Installation impossible",
                f"Impossible de lancer le MSI : {exc}",
            )
            return
        self.close()

    def _on_update_download_error(self, message: str) -> None:
        self._update_download_running = False
        QMessageBox.warning(self, "Téléchargement impossible", message)

    def add_tab(self, widget, title: str) -> int:
        """Point d'entrée unique pour tout contenu d'onglet."""
        if self._multi_execution_enabled and isinstance(widget, TerminalWidget):
            self._multi_terminals.append(widget)
            self._multi_terminal_titles[widget] = title
            self._multi_view.add_terminal(widget, title)
            self.tabs.setCurrentWidget(self._multi_view)
            return self.tabs.indexOf(self._multi_view)
        return self.tabs.addTab(widget, title)
    
    def _build_menus(self) -> None:
        session_menu = self.menuBar().addMenu("&Session")
        act_local = QAction("Nouveau terminal local", self)
        act_local.setShortcut(QKeySequence("Ctrl+T"))
        act_local.triggered.connect(self.new_local_terminal)
        session_menu.addAction(act_local)

        act_ssh = QAction("Connexion rapide...", self)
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

        act_multi_execution = QAction("Exécution multiple", self)
        act_multi_execution.setCheckable(True)
        act_multi_execution.setShortcut(QKeySequence("Ctrl+Shift+M"))
        act_multi_execution.toggled.connect(self._toggle_multi_execution)
        session_menu.addAction(act_multi_execution)
        self._multi_execution_action = act_multi_execution

        act_quit = QAction("Quitter", self)
        act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self.close)
        session_menu.addAction(act_quit)

        help_menu = self.menuBar().addMenu("&Aide")
        act_update = QAction("Vérifier les mises à jour…", self)
        act_update.triggered.connect(lambda: self.check_for_updates(manual=True))
        help_menu.addAction(act_update)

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
        for terminal in self._multi_terminals:
            terminal.apply_appearance(self._appearance)
        self._save_appearance()

    def _toggle_multi_execution(self, enabled: bool) -> None:
        if enabled:
            self._enter_multi_execution()
        else:
            self._exit_multi_execution()
        message = (
            "Exécution multiple activée : les saisies sont envoyées à tous les terminaux."
            if enabled
            else "Exécution multiple désactivée."
        )
        self.statusBar().showMessage(message)

    def _broadcast_input(self, source: TerminalWidget, payload: bytes) -> None:
        if not self._multi_execution_enabled:
            return
        for target in self._multi_terminals:
            if target is not source:
                target.write_payload(payload, broadcast=False)

    def _enter_multi_execution(self) -> None:
        self._multi_execution_enabled = True
        active_terminal = self.tabs.currentWidget()
        self._multi_original_tabs.clear()
        self._multi_terminal_titles.clear()
        self._multi_terminals.clear()

        terminal_states = []
        for index in reversed(range(self.tabs.count())):
            widget = self.tabs.widget(index)
            if isinstance(widget, TerminalWidget):
                terminal_states.append((widget, self.tabs.tabText(index), index))
                self.tabs.removeTab(index)

        for widget, title, index in reversed(terminal_states):
            self._multi_original_tabs[widget] = (index, title)
            self._multi_terminal_titles[widget] = title
            self._multi_terminals.append(widget)
            self._multi_view.add_terminal(widget, title)

        self.tabs.addTab(self._multi_view, "Exécution multiple")
        self.tabs.setCurrentWidget(self._multi_view)
        self._multi_view.update_layout()
        focus_terminal = (
            active_terminal
            if isinstance(active_terminal, TerminalWidget)
            and active_terminal in self._multi_terminals
            else self._multi_terminals[0] if self._multi_terminals else None
        )
        if focus_terminal is not None:
            focus_terminal.view.setFocus()

    def _exit_multi_execution(self) -> None:
        self._multi_execution_enabled = False
        focus_widget = self._multi_view.focusWidget()
        focus_terminal = next(
            (
                terminal
                for terminal in self._multi_terminals
                if terminal.view is focus_widget
            ),
            None,
        )
        index = self.tabs.indexOf(self._multi_view)
        if index >= 0:
            self.tabs.removeTab(index)

        for terminal in list(self._multi_terminals):
            title = self._multi_terminal_titles.pop(terminal, "")
            original = self._multi_original_tabs.pop(terminal, None)
            self._multi_view.remove_terminal(terminal)
            if original is None:
                self.tabs.addTab(terminal, title)
            else:
                original_index, _ = original
                self.tabs.insertTab(
                    min(original_index, self.tabs.count()),
                    terminal,
                    title,
                )
            self._multi_terminals.remove(terminal)

        self._multi_original_tabs.clear()
        self._multi_terminal_titles.clear()
        if focus_terminal is not None:
            self.tabs.setCurrentWidget(focus_terminal)
            focus_terminal.view.setFocus()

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
        elif config.kind is SessionKind.VNC:
            self.open_vnc_tab(config)
        elif config.kind is SessionKind.SSH:
            self.open_ssh_tab(config, saved_session_id=session_id)
        elif config.kind in {SessionKind.FTP, SessionKind.FTPS}:
            self.open_file_browser_tab(config, saved_session_id=session_id)
        elif config.kind is SessionKind.TFTP:
            self.open_tftp_tab(config)
        else:
            QMessageBox.warning(
                self,
                "Type de session non pris en charge",
                "Ce type de session ne peut pas être ouvert depuis ce panneau.",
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

    def open_vnc_tab(self, config: SessionConfig) -> None:
        if config.kind is not SessionKind.VNC:
            raise ValueError("La configuration doit être une session VNC.")

        widget = VncSessionWidget(config)
        index = self.add_tab(widget, f"🖥 {config.name}")
        self.tabs.setCurrentIndex(index)
        self._vncs[widget] = widget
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
        widget.set_broadcast_writer(self._broadcast_input)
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
        elif widget in self._vncs:
            self.open_vnc_tab(self._vncs[widget].config)
        elif isinstance(widget, FileBrowserWidget):
            self.open_file_browser_tab(widget.config)
        elif isinstance(widget, TFTPWidget):
            self.open_tftp_tab(widget.config)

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
        if config.kind is SessionKind.SSH:
            self.open_ssh_tab(config)
        elif config.kind in {SessionKind.FTP, SessionKind.FTPS}:
            self.open_file_browser_tab(config)
        elif config.kind is SessionKind.VNC:
            self.open_vnc_tab(config)
        else:
            self.open_tftp_tab(config)

    def open_file_browser_tab(
        self,
        config: SessionConfig,
        saved_session_id: str | None = None,
    ) -> None:
        config.validate()
        password = None
        if saved_session_id is not None:
            try:
                password = self._vault.get_session(saved_session_id).password
            except (VaultError, KeyError):
                password = None
        if password is None:
            password = ask_password(
                self,
                f"{config.username}@{config.host}",
            )
        if password is None:
            return
        widget = FileBrowserWidget(config, password)
        index = self.add_tab(widget, f"📁 {config.name}")
        self.tabs.setCurrentIndex(index)

    def open_tftp_tab(self, config: SessionConfig) -> None:
        config.validate()
        widget = TFTPWidget(config)
        index = self.add_tab(widget, f"📥 {config.name}")
        self.tabs.setCurrentIndex(index)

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
        widget.set_broadcast_writer(self._broadcast_input)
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
        if widget is self._multi_view:
            for terminal in list(self._multi_terminals):
                self._close_widget(terminal)
            self._multi_execution_action.setChecked(False)
            return
        self._close_widget(widget)

    def _close_widget(self, widget: QWidget) -> None:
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
        vnc_session = self._vncs.pop(widget, None)
        if vnc_session is not None:
            vnc_session.stop()
        if isinstance(widget, (FileBrowserWidget, TFTPWidget)):
            widget.stop()
        if widget in self._multi_terminals:
            self._multi_view.remove_terminal(widget)
            self._multi_terminals.remove(widget)
            self._multi_original_tabs.pop(widget, None)
            self._multi_terminal_titles.pop(widget, None)
        else:
            index = self.tabs.indexOf(widget)
            if index >= 0:
                self.tabs.removeTab(index)
        widget.deleteLater()

    def closeEvent(self, event) -> None:
        while self.tabs.count():
            self.close_tab(self.tabs.count() - 1)
        self._vault.lock()
        super().closeEvent(event)