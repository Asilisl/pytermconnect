"""Terminal local via ConPTY (pywinpty) — PowerShell/CMD en onglet.

Le pty est lu dans un thread dédié (read() est bloquant) ; les octets
atterrissent dans un buffer protégé par un verrou, que l'UI draine
via son timer de rendu. Aucune dépendance Qt ici.
"""
from __future__ import annotations

import logging
import threading

from winpty import PtyProcess

logger = logging.getLogger(__name__)

class LocalShellProcess:
    def __init__(self, shell: str = "powershell.exe") -> None:
        self.proc = PtyProcess.spawn(shell)
        self._lock = threading.Lock()
        self._buffer = bytearray()
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            while self.proc.isalive():
                data = self.proc.read(1024)  # str en UTF-8
                if not data:
                    break
                with self._lock:
                    self._buffer.extend(data.encode("utf-8", errors="replace"))
        except (EOFError, ConnectionAbortedError, OSError):
            pass
        finally:
            with self._lock:
                self._closed = True

    def drain_output(self) -> bytes:
        """Retire et retourne tout ce qui a été reçu depuis le dernier appel."""
        with self._lock:
            out = bytes(self._buffer)
            self._buffer.clear()
        return out

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed and not self._buffer

    def write(self, data: bytes) -> None:
        if self.proc.isalive():
            self.proc.write(data.decode("utf-8", errors="replace"))

    def resize(self, rows: int, cols: int) -> None:
        # pywinpty expose la méthode sous des noms variables selon la version.
        for name in ("setwinsize", "set_winsize"):
            fn = getattr(self.proc, name, None)
            if callable(fn):
                try:
                    fn(cols, rows)  # attention : (cols, rows) pour ptyprocess-like
                except Exception as exc:
                    logger.debug("Resize du terminal local refusé : %s", exc)
                return

    def terminate(self) -> None:
        try:
            self.proc.terminate(force=True)
        except Exception as exc:
            logger.debug("Terminaison du terminal local : %s", exc)