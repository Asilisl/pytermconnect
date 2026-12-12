from pytermconnect.core.keyboard import encode_key


def test_printable_characters_pass_through():
    # AZERTY / AltGr / touches mortes : le caractère résolu part tel quel
    assert encode_key("a", "", frozenset()) == b"a"
    assert encode_key("\\", "", frozenset()) == b"\\"       # AltGr+8 (AZERTY)
    assert encode_key("é", "", frozenset()) == "é".encode()


def test_control_bytes_pass_through():
    # Sous Windows, Ctrl+C arrive avec text() = "\x03"
    assert encode_key("\x03", "", frozenset()) == b"\x03"
    assert encode_key("\x04", "", frozenset()) == b"\x04"


def test_nav_keys_without_text():
    assert encode_key("", "enter", frozenset()) == b"\r"
    assert encode_key("", "backspace", frozenset()) == b"\x7f"
    assert encode_key("", "up", frozenset()) == b"\x1b[A"
    assert encode_key("", "up", frozenset({"alt"})) == b"\x1b\x1b[A"
    assert encode_key("", "f5", frozenset()) == b"\x1b[15~"


def test_delete_key_uses_terminal_sequence_even_with_control_text():
    assert encode_key("\x7f", "delete", frozenset()) == b"\x1b[3~"