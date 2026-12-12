"""Création sécurisée de fichiers de connexion pour le client mstsc Windows."""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from ..config import SessionConfig, SessionKind


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def protect_rdp_password(password: str) -> str:
    """Protège un mot de passe au format DPAPI attendu dans un fichier .rdp."""
    if sys.platform != "win32":
        raise OSError("La protection DPAPI des mots de passe RDP nécessite Windows.")

    plaintext = password.encode("utf-16-le")
    input_buffer = ctypes.create_string_buffer(plaintext)
    input_blob = _DataBlob(
        len(plaintext),
        ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_ubyte)),
    )
    output_blob = _DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    if not crypt32.CryptProtectData(
        ctypes.byref(input_blob),
        "PyTermConnect RDP credential",
        None,
        None,
        None,
        0x1,
        ctypes.byref(output_blob),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        protected = ctypes.string_at(output_blob.pbData, output_blob.cbData)
        return protected.hex().upper()
    finally:
        kernel32.LocalFree(ctypes.cast(output_blob.pbData, wintypes.HLOCAL))


def create_rdp_file(
    config: SessionConfig,
    password: str | None,
    *,
    password_protector=protect_rdp_password,
) -> Path:
    if config.kind is not SessionKind.RDP:
        raise ValueError("La configuration doit être une session RDP.")
    config.validate()
    _validate_rdp_value("hôte", config.host)
    _validate_rdp_value("utilisateur", config.username)
    if not 1 <= config.effective_port <= 65535:
        raise ValueError("Le port RDP doit être compris entre 1 et 65535.")

    host = config.host.strip()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    lines = [
        f"full address:s:{host}:{config.effective_port}",
        f"screen mode id:i:{2 if config.rdp_fullscreen else 1}",
        f"desktopwidth:i:{config.rdp_width}",
        f"desktopheight:i:{config.rdp_height}",
        "session bpp:i:32",
        "authentication level:i:2",
        "enablecredsspsupport:i:1",
        f"prompt for credentials:i:{0 if password else 1}",
    ]
    if config.username:
        lines.append(f"username:s:{config.username}")
    if password:
        lines.append(f"password 51:b:{password_protector(password)}")

    fd, filename = tempfile.mkstemp(prefix="PyTermConnect-", suffix=".rdp")
    written = False
    try:
        with os.fdopen(fd, "w", encoding="utf-16", newline="") as rdp_file:
            rdp_file.write("\r\n".join(lines) + "\r\n")
        written = True
    finally:
        if not written and os.path.exists(filename):
            os.unlink(filename)
    return Path(filename)


def mstsc_executable() -> str:
    if sys.platform != "win32":
        raise OSError("Les connexions RDP natives sont disponibles uniquement sous Windows.")

    windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    executable = windows_dir / "System32" / "mstsc.exe"
    if executable.is_file():
        return str(executable)
    discovered = shutil.which("mstsc.exe")
    if discovered:
        return discovered
    raise FileNotFoundError("Impossible de trouver mstsc.exe.")


def _validate_rdp_value(name: str, value: str) -> None:
    if "\r" in value or "\n" in value:
        raise ValueError(f"La valeur du champ {name} ne peut pas contenir de retour à la ligne.")
