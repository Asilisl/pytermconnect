"""Mapping touches → séquences ANSI, transparent pour le layout clavier.

Règles :
1. Les touches spéciales reconnues sont converties en séquences terminal,
   même si Qt fournit aussi un caractère de contrôle.
2. Les caractères de contrôle non associés à une touche spéciale sont transmis
   tels quels (Ctrl+X sous Windows → text()="\x03").
3. Si Qt fournit un caractère imprimable — quel que soit le layout (AZERTY,
   AltGr, touches mortes) — on l'envoie tel quel. AltGr = Ctrl+Alt sur
   Windows : on ne doit surtout PAS interpréter ces modificateurs ici.
4. Les autres touches sans texte n'envoient rien.
"""
from __future__ import annotations

_SPECIAL_KEYS: dict[str, bytes] = {
    "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D",
    "home": b"\x1b[H", "end": b"\x1b[F",
    "pgup": b"\x1b[5~", "pgdown": b"\x1b[6~",
    "insert": b"\x1b[2~", "delete": b"\x1b[3~",
    "f1": b"\x1bOP", "f2": b"\x1bOQ", "f3": b"\x1bOR", "f4": b"\x1bOS",
    "f5": b"\x1b[15~", "f6": b"\x1b[17~", "f7": b"\x1b[18~",
    "f8": b"\x1b[19~", "f9": b"\x1b[20~", "f10": b"\x1b[21~",
    "f11": b"\x1b[23~", "f12": b"\x1b[24~",
}


def encode_key(text: str, key: str, modifiers: frozenset[str]) -> bytes | None:
    if key == "enter":
        return b"\r"
    if key == "backspace":
        return b"\x7f"
    if key == "tab":
        return b"\t"
    if key == "esc":
        return b"\x1b"
    if key in _SPECIAL_KEYS:
        seq = _SPECIAL_KEYS[key]
        return b"\x1b" + seq if "alt" in modifiers else seq

    # 1. Octet de contrôle fourni par Qt (raccourcis Ctrl+X sur Windows)
    if text and (ord(text[0]) < 32 or ord(text[0]) == 127):
        return text.encode("utf-8")

    # 2. Caractère imprimable déjà résolu par le layout → transparence totale
    if text:
        return text.encode("utf-8")

    return None

_CTRL: dict[str, bytes] = {chr(i): bytes([i]) for i in range(1, 27)}  # ^A..^Z
_CTRL.update({" ": b"\x00", "@": b"\x00", "[": b"\x1b", "\\": b"\x1c", "]": b"\x1d",
              "^": b"\x1e", "_": b"\x1f", "?": b"\x7f"})