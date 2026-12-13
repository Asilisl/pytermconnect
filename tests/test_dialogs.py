from PySide6.QtWidgets import QDialog, QMessageBox

from pytermconnect.core.config import AuthMethod, SessionConfig, SessionKind
from pytermconnect.core.credential_vault import SavedSession
from pytermconnect.ui import dialogs
from pytermconnect.ui.dialogs import (
    MasterPasswordDialog,
    QuickConnectDialog,
    SavedSessionDialog,
    TerminalAppearanceDialog,
)
from pytermconnect.ui.terminal_widget import TerminalAppearance


def test_quick_connect_supports_private_key_authentication(qapp):
    dialog = QuickConnectDialog()
    dialog.host_edit.setText("example.test")
    dialog.user_edit.setText("alice")
    dialog.auth_combo.setCurrentIndex(1)
    dialog.key_edit.setText(r"C:\keys\id_ed25519")

    config = dialog.session_config()

    assert config is not None
    assert config.auth_method is AuthMethod.PUBLIC_KEY
    assert config.key_path == r"C:\keys\id_ed25519"
    assert config.port == 22


def test_quick_connect_supports_ftp(qapp):
    dialog = QuickConnectDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.FTP)
    )
    dialog.host_edit.setText("server.example")
    dialog.user_edit.setText("alice")

    config = dialog.session_config()

    assert config is not None
    assert config.kind is SessionKind.FTP
    assert config.host == "server.example"
    assert config.username == "alice"
    assert config.effective_port == 21
    dialog.close()


def test_quick_connect_supports_vnc(qapp):
    dialog = QuickConnectDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.VNC)
    )
    dialog.host_edit.setText("desktop.example")

    config = dialog.session_config()

    assert config is not None
    assert config.kind is SessionKind.VNC
    assert config.effective_port == 5900
    assert dialog.user_edit.isHidden()
    dialog.close()


def test_terminal_appearance_dialog_returns_selected_settings(qapp):
    appearance = TerminalAppearance(
        font_family="Consolas",
        font_size=12,
        foreground="#abcdef",
        background="#123456",
    )
    dialog = TerminalAppearanceDialog(appearance)
    dialog.font_size.setValue(18)

    selected = dialog.appearance()

    assert selected.font_size == 18
    assert selected.foreground == "#abcdef"
    assert selected.background == "#123456"
    dialog.close()


def test_saved_ftp_session_uses_passive_mode(qapp):
    dialog = SavedSessionDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.FTP)
    )
    dialog.name_edit.setText("ftp")
    dialog.host_edit.setText("server.example")
    dialog.username_edit.setText("alice")
    dialog.password_edit.setText("secret")
    dialog.ftp_passive.setChecked(False)

    saved = dialog.saved_session()

    assert saved is not None
    config, password = saved
    assert config.kind is SessionKind.FTP
    assert config.effective_port == 21
    assert not config.ftp_passive
    assert password == "secret"
    dialog.close()


def test_saved_tftp_session_has_no_authentication(qapp):
    dialog = SavedSessionDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.TFTP)
    )
    dialog.name_edit.setText("tftp")
    dialog.host_edit.setText("server.example")

    saved = dialog.saved_session()

    assert saved is not None
    config, password = saved
    assert config.kind is SessionKind.TFTP
    assert config.effective_port == 69
    assert password is None
    assert dialog.password_edit.isHidden()
    dialog.close()


def test_master_password_dialog_requires_confirmation(qapp):
    dialog = MasterPasswordDialog(create=True)
    dialog.password_edit.setText("short")
    dialog.confirm_edit.setText("different")
    dialog._accept_if_valid()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.error_label.text()

    dialog.password_edit.setText("a-long-master-passphrase")
    dialog.confirm_edit.setText("a-long-master-passphrase")
    dialog._accept_if_valid()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.close()


def test_saved_session_dialog_returns_config_and_password(qapp):
    saved = SavedSession(
        "id",
        SessionConfig(
            name="prod",
            host="server.example",
            username="alice",
            scrollback_lines=900,
            tags=["production"],
        ),
        "secret",
    )
    dialog = SavedSessionDialog(saved)
    config, password = dialog.saved_session()

    assert config.host == "server.example"
    assert config.username == "alice"
    assert config.scrollback_lines == 900
    assert config.tags == ["production"]
    assert password == "secret"
    assert dialog.key_row.isHidden()
    assert not dialog.password_row.isHidden()

    dialog.auth_combo.setCurrentIndex(
        dialog.auth_combo.findData(AuthMethod.PUBLIC_KEY)
    )
    assert not dialog.key_row.isHidden()
    assert dialog.password_row.isHidden()
    dialog.close()


def test_saved_session_dialog_creates_fullscreen_rdp_profile(qapp):
    dialog = SavedSessionDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.RDP)
    )
    dialog.name_edit.setText("remote office")
    dialog.host_edit.setText("desktop.example")
    dialog.username_edit.setText("alice")
    dialog.password_edit.setText("rdp-secret")

    saved = dialog.saved_session()

    assert saved is not None
    config, password = saved
    assert config.kind is SessionKind.RDP
    assert config.port == 3389
    assert config.rdp_fullscreen
    assert config.rdp_width == 1920
    assert config.rdp_height == 1080
    assert password == "rdp-secret"
    dialog.close()


def test_saved_vnc_session_uses_external_viewer_auth(qapp):
    dialog = SavedSessionDialog()
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.VNC)
    )
    dialog.name_edit.setText("remote desktop")
    dialog.host_edit.setText("desktop.example")

    saved = dialog.saved_session()

    assert saved is not None
    config, password = saved
    assert config.kind is SessionKind.VNC
    assert config.effective_port == 5900
    assert password is None
    assert dialog.username_edit.isHidden()
    assert dialog.password_edit.isHidden()
    dialog.close()


def test_switching_protocol_does_not_reuse_saved_password(qapp):
    saved = SavedSession(
        "ssh-id",
        SessionConfig(name="prod", host="server.example"),
        "ssh-secret",
    )
    dialog = SavedSessionDialog(saved)

    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(SessionKind.RDP)
    )

    assert dialog.password_edit.text() == ""
    dialog.close()


def test_accepted_host_key_is_saved_for_nonstandard_port(tmp_path, monkeypatch):
    class _Key:
        def get_fingerprint(self):
            return "SHA256:fingerprint"

        def get_algorithm(self):
            return "ssh-ed25519"

        def export_public_key(self, format_name):
            assert format_name == "openssh"
            return b"ssh-ed25519 AAAATEST"

    monkeypatch.setattr(dialogs.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        dialogs.QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )

    assert dialogs.ask_host_key(None, "example.test", 2200, _Key())
    assert (tmp_path / ".ssh" / "known_hosts").read_text() == (
        "[example.test]:2200 ssh-ed25519 AAAATEST\n"
    )


def test_rejected_host_key_is_not_saved(tmp_path, monkeypatch):
    class _Key:
        def get_fingerprint(self):
            return "SHA256:fingerprint"

        def get_algorithm(self):
            return "ssh-ed25519"

    monkeypatch.setattr(dialogs.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        dialogs.QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.No,
    )

    assert not dialogs.ask_host_key(None, "example.test", 22, _Key())
    assert not (tmp_path / ".ssh" / "known_hosts").exists()
