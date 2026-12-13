"""Préparation des connexions VNC vers un visualiseur externe."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from ..config import SessionConfig, SessionKind


def vnc_target(config: SessionConfig) -> str:
    if config.kind is not SessionKind.VNC:
        raise ValueError("La configuration doit être une session VNC.")
    config.validate()
    _validate_vnc_value("hôte", config.host)
    if not 1 <= config.effective_port <= 65535:
        raise ValueError("Le port VNC doit être compris entre 1 et 65535.")

    host = config.host.strip()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}::{config.effective_port}"


def vncviewer_executable() -> str:
    if sys.platform != "win32":
        raise OSError("Les connexions VNC natives sont disponibles uniquement sous Windows.")

    for executable in ("vncviewer.exe", "tvnviewer.exe", "vncviewer"):
        discovered = shutil.which(executable)
        if discovered:
            return discovered

    program_files = (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA"),
    )
    candidates = (
        ("TigerVNC", "vncviewer.exe"),
        ("TightVNC", "tvnviewer.exe"),
        ("RealVNC", "VNC Viewer", "vncviewer.exe"),
        ("uvnc bvba", "UltraVNC", "vncviewer.exe"),
    )
    for base in program_files:
        if not base:
            continue
        for parts in candidates:
            candidate = Path(base).joinpath(*parts)
            if candidate.is_file():
                return str(candidate)

    raise FileNotFoundError(
        "Impossible de trouver un visualiseur VNC "
        "(TigerVNC, TightVNC, RealVNC ou UltraVNC)."
    )


def _validate_vnc_value(name: str, value: str) -> None:
    if "\r" in value or "\n" in value:
        raise ValueError(f"La valeur du champ {name} ne peut pas contenir de retour à la ligne.")
