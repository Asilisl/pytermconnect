"""Point d'entrée : câble asyncio et Qt ensemble via qasync.

Règle d'or du projet :
aucun appel réseau ni opération bloquante dans le thread GUI.
AsyncSSH et Qt partagent la boucle qasync.
"""
import asyncio
import ctypes
import sys
from pathlib import Path

import qasync
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import __version__
from .core.credential_vault import (
    InvalidMasterPassword,
    SessionVault,
    VaultError,
    default_vault_path,
)
from .ui.dialogs import MasterPasswordDialog
from .ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "PyTermConnect"
        )
    app.setApplicationName("PyTermConnect")
    app.setOrganizationName("PyTermConnect")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(
        QIcon(str(Path(__file__).resolve().parent / "assets" / "logo.ico"))
    )

    vault = SessionVault(default_vault_path())
    vault_dialog = MasterPasswordDialog(create=not vault.contains_vault)
    if vault_dialog.exec() == QDialog.DialogCode.Accepted:
        try:
            if vault.contains_vault:
                vault.unlock(vault_dialog.master_password())
            else:
                vault.create(vault_dialog.master_password())
        except (InvalidMasterPassword, VaultError, OSError) as exc:
            QMessageBox.warning(None, "Coffre indisponible", str(exc))

    # Une seule boucle d'événements pour Qt ET asyncio.
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    window = MainWindow(vault)
    window.show()
    window.check_for_updates()

    with loop:
        loop.run_forever()
    return 0