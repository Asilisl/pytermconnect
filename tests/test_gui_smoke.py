"""Test de fumée GUI — valide que la fenêtre se construit.
Requiert QT_QPA_PLATFORM=offscreen en CI (headless)."""
from PySide6.QtCore import QEvent, QProcess, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from pytermconnect import __version__
from pytermconnect.core.config import SessionConfig, SessionKind
from pytermconnect.core.credential_vault import SessionVault
from pytermconnect.ui import rdp_session_widget, vnc_session_widget
from pytermconnect.ui.main_window import MainWindow
from pytermconnect.ui.rdp_session_widget import RdpSessionWidget
from pytermconnect.ui.terminal_widget import (
    TerminalAppearance,
    TerminalRenderer,
    TerminalWidget,
)
from pytermconnect.ui.vnc_session_widget import VncSessionWidget


def test_main_window_opens(qapp):
    win = MainWindow()
    assert win.tabs.count() == 1          # un onglet au démarrage
    version_label = win.statusBar().findChild(
        QLabel,
        "applicationVersionLabel",
    )
    assert version_label is not None
    assert version_label.text() == f"Version {__version__}"

    win.duplicate_current_tab()
    assert win.tabs.count() == 2

    win.close_tab(1)
    assert win.tabs.count() == 1
    win.close_tab(0)
    assert win.tabs.count() == 0
    win.close()


def test_session_dock_refreshes_when_vault_is_locked(qapp, tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("a-long-master-passphrase")
    vault.add_session(
        SessionConfig(name="prod", host="server.example", username="alice"),
        "secret",
    )
    window = MainWindow(vault)

    assert window.session_dock.session_list.count() == 1
    window.lock_vault()

    assert window.session_dock.session_list.count() == 0
    assert "verrouillé" in window.session_dock.vault_status.text().lower()
    window.close()


def test_saved_rdp_profile_opens_mstsc_tab(monkeypatch, qapp, tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("a-long-master-passphrase")
    session_id = vault.add_session(
        SessionConfig(
            name="office",
            kind=SessionKind.RDP,
            host="desktop.example",
        ),
        "secret",
    )
    monkeypatch.setattr(RdpSessionWidget, "launch", lambda self: None)
    window = MainWindow(vault)

    window.connect_saved_session(session_id)

    assert isinstance(window.tabs.currentWidget(), RdpSessionWidget)
    assert window.tabs.tabText(window.tabs.currentIndex()) == "🖥 office"
    window.close()


def test_saved_vnc_profile_opens_vnc_tab(monkeypatch, qapp, tmp_path):
    vault = SessionVault(tmp_path / "sessions.vault")
    vault.create("a-long-master-passphrase")
    session_id = vault.add_session(
        SessionConfig(
            name="office",
            kind=SessionKind.VNC,
            host="desktop.example",
        ),
        None,
    )
    monkeypatch.setattr(VncSessionWidget, "launch", lambda self: None)
    window = MainWindow(vault)

    window.connect_saved_session(session_id)

    assert isinstance(window.tabs.currentWidget(), VncSessionWidget)
    assert window.tabs.tabText(window.tabs.currentIndex()) == "🖥 office"
    window.close()


def test_vnc_widget_passes_host_and_port_to_viewer(monkeypatch, qapp):
    class _Signal:
        def connect(self, callback):
            self.callback = callback

        def emit(self, *args):
            self.callback(*args)

    class _Process:
        ProcessState = QProcess.ProcessState

        def __init__(self, _parent):
            self.started = _Signal()
            self.finished = _Signal()
            self.errorOccurred = _Signal()
            self._state = self.ProcessState.NotRunning
            self.arguments = []

        def state(self):
            return self._state

        def setProgram(self, program):
            self.program = program

        def setArguments(self, arguments):
            self.arguments = arguments

        def start(self):
            self._state = self.ProcessState.Running
            self.started.emit()

    monkeypatch.setattr(vnc_session_widget, "QProcess", _Process)
    monkeypatch.setattr(
        vnc_session_widget,
        "vncviewer_executable",
        lambda: "vncviewer.exe",
    )
    widget = VncSessionWidget(
        SessionConfig(
            name="office",
            kind=SessionKind.VNC,
            host="desktop.example",
            port=5901,
        )
    )

    widget.launch()

    assert widget._process.program == "vncviewer.exe"
    assert widget._process.arguments == ["desktop.example::5901"]
    assert "ouverte" in widget.status_label.text()
    widget.close()


def test_rdp_widget_passes_only_temp_file_to_mstsc_and_cleans_it(
    monkeypatch, qapp, tmp_path,
):
    class _Signal:
        def connect(self, callback):
            self.callback = callback

        def emit(self, *args):
            self.callback(*args)

    class _Process:
        ProcessState = QProcess.ProcessState

        def __init__(self, _parent):
            self.started = _Signal()
            self.finished = _Signal()
            self.errorOccurred = _Signal()
            self._state = self.ProcessState.NotRunning
            self.arguments = []

        def state(self):
            return self._state

        def setProgram(self, program):
            self.program = program

        def setArguments(self, arguments):
            self.arguments = arguments

        def start(self):
            self._state = self.ProcessState.Running
            self.started.emit()

    rdp_file = tmp_path / "temporary.rdp"

    def create_file(_config, password):
        assert password == "vault-secret"
        rdp_file.write_text("password 51:b:DPAPI_BLOB", encoding="ascii")
        return rdp_file

    monkeypatch.setattr(rdp_session_widget, "QProcess", _Process)
    monkeypatch.setattr(rdp_session_widget, "mstsc_executable", lambda: "mstsc.exe")
    monkeypatch.setattr(rdp_session_widget, "create_rdp_file", create_file)
    widget = RdpSessionWidget(
        SessionConfig(name="office", kind=SessionKind.RDP, host="desktop.example"),
        lambda: "vault-secret",
    )

    widget.launch()

    assert widget._process.arguments == [str(rdp_file)]
    assert "vault-secret" not in widget._process.arguments
    assert "ouverte" in widget.status_label.text()
    widget._process._state = QProcess.ProcessState.NotRunning
    widget._process.finished.emit(0, QProcess.ExitStatus.NormalExit)
    assert not rdp_file.exists()
    assert "terminée" in widget.status_label.text()
    widget.close()


def test_terminal_render_keeps_scrollback_position(qapp):
    terminal = TerminalWidget()
    terminal.resize(600, 400)
    terminal.screen.scrollback_lines.extend(
        f"historique-{i}" for i in range(100)
    )
    terminal.show()
    qapp.processEvents()
    terminal._tick()
    qapp.processEvents()

    scrollbar = terminal.view.verticalScrollBar()
    scrollbar.setValue(20)
    terminal.screen.scrollback_lines.append("nouvelle-ligne")
    terminal._dirty = True
    terminal._tick()
    qapp.processEvents()

    assert scrollbar.value() == 20

    scrollbar.setValue(scrollbar.maximum())
    terminal.screen.scrollback_lines.append("derniere-ligne")
    terminal._dirty = True
    terminal._tick()
    qapp.processEvents()

    assert scrollbar.value() == scrollbar.maximum()
    terminal.close()


def test_terminal_renders_256_color_attributes(qapp):
    terminal = TerminalWidget()
    terminal.stream.feed(b"\x1b[38;5;196mR")
    TerminalRenderer.render_into(terminal.view, terminal.screen, show_cursor=False)

    match = terminal.view.document().find("R")
    assert match.charFormat().foreground().color().name() == "#ff0000"
    terminal.close()


def test_terminal_zoom_changes_font_size_and_obeys_limits(qapp):
    terminal = TerminalWidget()

    terminal.zoom(3)
    assert terminal.view.font().pointSize() == 13

    terminal.zoom(100)
    assert terminal.view.font().pointSize() == 32

    terminal.zoom(-100)
    assert terminal.view.font().pointSize() == 6
    terminal.close()


def test_terminal_default_colors_follow_appearance(qapp):
    terminal = TerminalWidget(appearance=TerminalAppearance(
        foreground="#abcdef",
        background="#123456",
    ))
    terminal.stream.feed(b"styled")
    TerminalRenderer.render_into(terminal.view, terminal.screen, show_cursor=False,
                                 foreground="#abcdef", background="#123456")

    match = terminal.view.document().find("styled")
    assert match.charFormat().foreground().color().name() == "#abcdef"
    assert match.charFormat().background().color().name() == "#123456"
    terminal.close()


def test_terminal_search_cycles_through_matches(qapp):
    terminal = TerminalWidget()
    terminal.view.setPlainText("match one\nmatch two")
    terminal._search_query = "match"
    terminal._search_position = 0

    terminal._highlight_search(jump=True)
    assert terminal.view.textCursor().selectedText() == "match"
    first_match = terminal.view.textCursor().selectionStart()
    terminal.find_next()
    second_match = terminal.view.textCursor().selectionStart()
    terminal.find_next()

    assert second_match > first_match
    assert terminal.view.textCursor().selectionStart() == first_match
    terminal.close()


def test_terminal_scrollback_limit_is_configurable(qapp):
    terminal = TerminalWidget(scrollback_lines=7)
    assert terminal.screen.scrollback_lines.maxlen == 7
    terminal.close()


def test_terminal_incremental_history_matches_emulator(qapp):
    terminal = TerminalWidget(scrollback_lines=3)
    terminal._render_timer.stop()
    terminal._blink_timer.stop()
    terminal._tick()

    for index in range(30):
        terminal.incoming_data(f"ligne-{index}\r\n".encode())
        terminal._tick()
        assert terminal.view.toPlainText() == TerminalRenderer.render(terminal.screen)

    assert len(terminal.screen.scrollback_lines) == 3
    terminal.close()


def test_multi_execution_broadcasts_to_other_terminals(qapp):
    window = MainWindow()
    window.close_tab(0)
    source = TerminalWidget()
    target_one = TerminalWidget()
    target_two = TerminalWidget()
    writes = {source: [], target_one: [], target_two: []}

    for terminal in (source, target_one, target_two):
        terminal.attach_writer(
            lambda payload, terminal=terminal: writes[terminal].append(payload),
            lambda _rows, _cols: None,
        )
        terminal.set_broadcast_writer(window._broadcast_input)
        window.add_tab(terminal, "terminal")

    window._multi_execution_action.setChecked(True)
    key_event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_A,
        Qt.KeyboardModifier.NoModifier,
        "a",
    )
    assert source.handle_key(key_event)

    assert writes[source] == [b"a"]
    assert writes[target_one] == [b"a"]
    assert writes[target_two] == [b"a"]
    window.close()


def test_multi_execution_restores_terminal_keyboard_focus(qapp):
    window = MainWindow()
    window.close_tab(0)
    terminal = TerminalWidget()
    writes = []
    terminal.attach_writer(writes.append, lambda _rows, _cols: None)
    window.add_tab(terminal, "terminal")
    window.show()
    qapp.processEvents()
    terminal.view.setFocus()
    qapp.processEvents()

    window._multi_execution_action.setChecked(True)
    qapp.processEvents()

    assert window._multi_view.splitter.count() == 1
    assert terminal.isVisible()
    assert terminal.view.isVisible()
    assert qapp.focusWidget() is terminal.view
    QTest.keyClick(terminal.view, Qt.Key.Key_A)
    assert writes == [b"a"]

    window._multi_execution_action.setChecked(False)
    qapp.processEvents()

    assert qapp.focusWidget() is terminal.view
    QTest.keyClick(terminal.view, Qt.Key.Key_B)
    assert writes == [b"a", b"b"]
    window.close()


def test_multi_execution_tiles_two_horizontally_and_three_vertically(qapp):
    window = MainWindow()
    window.close_tab(0)
    terminal_one = TerminalWidget()
    terminal_two = TerminalWidget()
    terminal_three = TerminalWidget()

    window.add_tab(terminal_one, "SSH 1")
    window.add_tab(terminal_two, "SSH 2")
    window._multi_execution_action.setChecked(True)

    assert window._multi_view.splitter.orientation() == Qt.Orientation.Horizontal
    assert window.tabs.currentWidget() is window._multi_view
    assert window._multi_view.splitter.count() == 2

    window.add_tab(terminal_three, "SSH 3")

    assert window._multi_view.splitter.orientation() == Qt.Orientation.Vertical
    assert window._multi_view.splitter.count() == 3

    window._multi_execution_action.setChecked(False)

    assert window.tabs.count() == 3
    assert window.tabs.widget(0) is terminal_one
    assert window.tabs.widget(1) is terminal_two
    assert window.tabs.widget(2) is terminal_three
    window.close()