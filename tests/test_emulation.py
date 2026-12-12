"""Émulation pyte + scrollback — aucun réseau, aucune GUI requise."""
import pyte

from pytermconnect.ui.terminal_widget import ScrollbackScreen, TerminalRenderer


def _feed(screen, stream, data: bytes) -> None:
    stream.feed(data)


def test_basic_text_render():
    screen = ScrollbackScreen(20, 5)
    stream = pyte.ByteStream(screen)
    _feed(screen, stream, b"hello world")
    assert "hello world" in TerminalRenderer.render(screen)


def test_ansi_colors_do_not_leak_into_text():
    screen = ScrollbackScreen(20, 5)
    stream = pyte.ByteStream(screen)
    _feed(screen, stream, b"\x1b[31mrouge\x1b[0m et \x1b[1mgras")
    rendered = TerminalRenderer.render(screen)
    assert "rouge et gras" in rendered
    assert "\x1b" not in rendered


def test_scrollback_captures_scrolled_off_line():
    screen = ScrollbackScreen(20, 5, scrollback=10)
    stream = pyte.ByteStream(screen)
    for i in range(10):
        _feed(screen, stream, f"ligne-{i}\r\n".encode())
    rendered = TerminalRenderer.render(screen)
    for i in range(5, 10):
        assert f"ligne-{i}" in rendered  # les 5 dernières lignes visibles
    assert "ligne-0" in rendered  # capturée dans le scrollback


def test_cursor_at_right_margin_renders_in_last_column():
    screen = ScrollbackScreen(5, 2)
    stream = pyte.ByteStream(screen)
    _feed(screen, stream, b"12345")

    assert TerminalRenderer.render(screen).splitlines()[0] == "1234█"


def test_hidden_cursor_is_not_rendered():
    screen = ScrollbackScreen(10, 2)
    stream = pyte.ByteStream(screen)
    _feed(screen, stream, b"abc\x1b[?25l")

    assert "█" not in TerminalRenderer.render(screen)


def test_256_color_and_text_attributes_are_rendered():
    screen = ScrollbackScreen(10, 2)
    stream = pyte.ByteStream(screen)
    _feed(screen, stream, b"\x1b[38;5;196mR\x1b[1mB")

    runs = TerminalRenderer.runs(screen, show_cursor=False)
    red_run = next(run for run in runs if "R" in run.text)
    bold_run = next(run for run in runs if "B" in run.text)
    assert red_run.foreground == "ff0000"
    assert bold_run.bold