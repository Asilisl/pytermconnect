"""Widget terminal : pyte (émulation) + rendu batché par frame + saisie.

Architecture :
- incoming_data(bytes) : les producteurs (SSH, ConPTY) y poussent leurs octets ;
- un QTimer (~16 ms, une frame) alimente pyte puis rafraîchit l'affichage ;
- le focus clavier est sur TerminalView, qui délègue chaque frappe à
  TerminalWidget.handle_key() via core.keyboard.encode_key().
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

import pyte
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeyEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QInputDialog, QPlainTextEdit, QTextEdit, QVBoxLayout, QWidget
from pyte.screens import Char, Margins

from ..core.keyboard import encode_key


class ScrollbackScreen(pyte.Screen):
    """pyte.Screen + capture des lignes qui sortent par le haut/bas.

    index() et reverse_index() sont appelées à chaque scroll par le parseur,
    avant que le contenu ne soit perdu.
    """

    def __init__(self, cols: int, rows: int, scrollback: int = 5000) -> None:
        super().__init__(cols, rows)
        self.scrollback_lines: deque[tuple[RenderRun, ...] | str] = deque(maxlen=scrollback)
        self.scrollback_appends = 0
        self.scrollback_dropped = 0
        self.scrollback_front_changes = 0

    def _row_cells(self, row: int) -> tuple[Char, ...]:
        return tuple(self.buffer[row][x] for x in range(self.columns))

    def _row_text(self, row: int) -> str:
        return "".join(cell.data for cell in self._row_cells(row))

    def _row_runs(self, row: int) -> tuple[RenderRun, ...]:
        return TerminalRenderer.runs_for_cells(self._row_cells(row))

    def _append_scrollback(self, line: tuple[RenderRun, ...], *, front: bool = False) -> None:
        if self.scrollback_lines.maxlen == 0:
            return
        if self.scrollback_lines.maxlen is not None \
                and len(self.scrollback_lines) == self.scrollback_lines.maxlen:
            self.scrollback_dropped += 1
        if front:
            self.scrollback_lines.appendleft(line)
            self.scrollback_front_changes += 1
        else:
            self.scrollback_lines.append(line)
            self.scrollback_appends += 1

    def index(self) -> None:
        """Scroll vers le haut : la ligne du haut de la région sort de l'écran."""
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == bottom:  # un scroll va avoir lieu dans la région
            self._append_scrollback(self._row_runs(top))
        super().index()

    def reverse_index(self) -> None:
        """Scroll vers le bas : la ligne du bas de la région sort de l'écran."""
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == top:
            self._append_scrollback(self._row_runs(bottom), front=True)
        super().reverse_index()


@dataclass(frozen=True, slots=True)
class RenderRun:
    text: str
    foreground: str
    background: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikeout: bool = False


@dataclass(frozen=True, slots=True)
class TerminalAppearance:
    font_family: str = "Consolas"
    font_size: int = 10
    foreground: str = "#d4d4d4"
    background: str = "#1e1e1e"


class TerminalRenderer:
    """Construit le texte affichable depuis l'état pyte.

    Les couleurs pyte sont déjà normalisées en RGB, y compris les 256 couleurs.
    """

    @staticmethod
    def runs(screen: ScrollbackScreen, show_cursor: bool = True) -> list[RenderRun]:
        runs: list[RenderRun] = []
        for index, line in enumerate(screen.scrollback_lines):
            if isinstance(line, str):
                row_runs = [RenderRun(line, "default", "default")] if line else []
            elif line and isinstance(line[0], RenderRun):
                row_runs = list(line)
            else:
                row_runs = TerminalRenderer.runs_for_cells(line)
            if index:
                runs.append(RenderRun("\n", "default", "default"))
            runs.extend(row_runs)
        visible = TerminalRenderer.visible_runs(screen, show_cursor)
        if screen.scrollback_lines:
            runs.append(RenderRun("\n", "default", "default"))
        runs.extend(visible)
        return runs

    @staticmethod
    def visible_runs(screen: ScrollbackScreen, show_cursor: bool = True) -> list[RenderRun]:
        runs: list[RenderRun] = []
        for y in range(screen.lines):
            cursor_x = None
            if (
                show_cursor
                and not screen.cursor.hidden
                and screen.columns
                and y == screen.cursor.y
            ):
                cursor_x = min(screen.cursor.x, screen.columns - 1)
            cells = []
            for x in range(screen.columns):
                cells.append(
                    TerminalRenderer._cell(screen.buffer[y][x], cursor=x == cursor_x)
                )
            if y:
                runs.append(RenderRun("\n", "default", "default"))
            runs.extend(TerminalRenderer._runs_for_styled_cells(cells))
        return runs

    @staticmethod
    def runs_for_cells(cells: tuple[Char, ...]) -> tuple[RenderRun, ...]:
        styled_cells = [TerminalRenderer._cell(cell) for cell in cells]
        return tuple(TerminalRenderer._runs_for_styled_cells(styled_cells))

    @staticmethod
    def _runs_for_styled_cells(
        cells: list[tuple[str, tuple[str, str, bool, bool, bool, bool]]],
    ) -> list[RenderRun]:
        cells = TerminalRenderer._trim_line(cells)
        runs = []
        current_style = None
        text = []
        for char, style in cells:
            if current_style is not None and style != current_style:
                runs.append(TerminalRenderer._run("".join(text), current_style))
                text.clear()
            current_style = style
            text.append(char)
        if text:
            runs.append(TerminalRenderer._run("".join(text), current_style))
        return runs

    @staticmethod
    def _cell(
        cell: Char, cursor: bool = False,
    ) -> tuple[str, tuple[str, str, bool, bool, bool, bool]]:
        foreground, background = cell.fg, cell.bg
        if cell.reverse:
            foreground, background = background, foreground
        char = cell.data
        if cursor:
            foreground, background = background, foreground
            char = "█"
        style = (
            foreground, background, cell.bold, cell.italics,
            cell.underscore, cell.strikethrough,
        )
        return char, style

    @staticmethod
    def _trim_line(
        cells: list[tuple[str, tuple[str, str, bool, bool, bool, bool]]],
    ) -> list[tuple[str, tuple[str, str, bool, bool, bool, bool]]]:
        while cells and cells[-1] == (" ", ("default", "default", False, False, False, False)):
            cells.pop()
        return cells

    @staticmethod
    def _run(text: str, style: tuple[str, str, bool, bool, bool, bool]) -> RenderRun:
        return RenderRun(text, *style)

    @staticmethod
    def render(screen: ScrollbackScreen, show_cursor: bool = True) -> str:
        return "".join(run.text for run in TerminalRenderer.runs(screen, show_cursor))

    @staticmethod
    def render_into(
        view: QPlainTextEdit,
        screen: ScrollbackScreen,
        show_cursor: bool,
        foreground: str = "#d4d4d4",
        background: str = "#1e1e1e",
    ) -> None:
        cursor = QTextCursor(view.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()
        TerminalRenderer._insert_runs(
            cursor, TerminalRenderer.runs(screen, show_cursor), foreground, background,
        )
        view.setTextCursor(cursor)

    @staticmethod
    def render_visible_into(
        view: QPlainTextEdit, screen: ScrollbackScreen, show_cursor: bool, history_count: int,
        foreground: str = "#d4d4d4", background: str = "#1e1e1e",
    ) -> None:
        document = view.document()
        cursor = QTextCursor(document)
        cursor.setPosition(document.findBlockByNumber(history_count).position())
        cursor.movePosition(
            QTextCursor.MoveOperation.End,
            QTextCursor.MoveMode.KeepAnchor,
        )
        cursor.removeSelectedText()
        TerminalRenderer._insert_runs(
            cursor, TerminalRenderer.visible_runs(screen, show_cursor), foreground, background,
        )
        view.setTextCursor(cursor)

    @staticmethod
    def insert_history(
        view: QPlainTextEdit, lines: list[tuple[RenderRun, ...] | str], history_count: int,
        foreground: str = "#d4d4d4", background: str = "#1e1e1e",
    ) -> None:
        if not lines:
            return
        document = view.document()
        cursor = QTextCursor(document)
        cursor.setPosition(document.findBlockByNumber(history_count).position())
        for line in lines:
            if isinstance(line, str):
                runs = [RenderRun(line, "default", "default")]
            else:
                runs = list(line)
            TerminalRenderer._insert_runs(cursor, runs, foreground, background)
            cursor.insertText("\n")
        view.setTextCursor(cursor)

    @staticmethod
    def drop_oldest_history(view: QPlainTextEdit, count: int) -> None:
        if not count:
            return
        document = view.document()
        cursor = QTextCursor(document)
        cursor.setPosition(document.findBlockByNumber(count).position(),
                           QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()

    @staticmethod
    def _insert_runs(
        cursor: QTextCursor,
        runs: list[RenderRun],
        default_foreground: str = "#d4d4d4",
        default_background: str = "#1e1e1e",
    ) -> None:
        for run in runs:
            text_format = QTextCharFormat()
            text_format.setForeground(TerminalRenderer._qcolor(run.foreground, default_foreground))
            text_format.setBackground(TerminalRenderer._qcolor(run.background, default_background))
            text_format.setFontWeight(QFont.Weight.Bold if run.bold else QFont.Weight.Normal)
            text_format.setFontItalic(run.italic)
            text_format.setFontUnderline(run.underline)
            text_format.setFontStrikeOut(run.strikeout)
            cursor.insertText(run.text, text_format)

    @staticmethod
    def _qcolor(value: str, default: str) -> QColor:
        if value == "default":
            return QColor(default)
        return QColor(value if value.startswith("#") else f"#{value}")


class TerminalView(QPlainTextEdit):
    """Zone d'affichage du terminal — c'est ELLE qui a le focus clavier.

    QPlainTextEdit consomme lui-même les événements clavier, donc un simple
    keyPressEvent sur le widget parent n'est jamais appelé. Cette sous-classe
    intercepte les frappes et les délègue au TerminalWidget.
    """

    def __init__(self, term: TerminalWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._term = term

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._term.handle_key(event):
            event.accept()   # consommé : ni propagation, ni navigation de focus
        else:
            super().keyPressEvent(event)

    def focusNextPrevChild(self, next: bool) -> None:
        return None  # Tab ne quitte jamais le terminal (priorité au pty)


class TerminalWidget(QWidget):
    """Un onglet terminal complet, agnostique du producteur."""

    def __init__(
        self,
        parent: QWidget | None = None,
        scrollback_lines: int = 5000,
        appearance: TerminalAppearance | None = None,
    ) -> None:
        super().__init__(parent)
        self._pending = bytearray()          # octets reçus pas encore traités
        self._lock = threading.Lock()        # pushé depuis threads ConPTY
        self._dirty = False

        self.view = TerminalView(self)
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.appearance = appearance or TerminalAppearance()
        self._apply_appearance()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

        # Émulateur : taille initiale recalculée au premier resizeEvent
        self.screen = ScrollbackScreen(80, 24, scrollback=scrollback_lines)
        self.stream = pyte.ByteStream(self.screen)
        self._has_rendered = False
        self._rendered_scrollback_count = 0
        self._rendered_scrollback_appends = 0
        self._rendered_scrollback_dropped = 0
        self._rendered_scrollback_front_changes = 0
        self._search_query = ""
        self._search_position = 0

        self._render_timer = QTimer(self)
        self._render_timer.timeout.connect(self._tick)
        self._render_timer.start(16)  # ~60 fps, cœur du "rendu batché"

        self._cursor_on = True
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._blink)
        self._blink_timer.start(500)  # cadence de clignotement

        self._on_write = lambda data: None  # branché par le producteur (SSH/ConPTY)
        self._on_resize = lambda rows, cols: None
        self._on_broadcast = lambda source, data: None

    # ----------------------------------------------------------- côté producteur
    def attach_writer(self, on_write, on_resize) -> None:
        """Branché par MainWindow : redirige la saisie vers SSH ou ConPTY."""
        self._on_write = on_write
        self._on_resize = on_resize

    def set_broadcast_writer(self, on_broadcast) -> None:
        """Reçoit la source et les octets à diffuser aux autres terminaux."""
        self._on_broadcast = on_broadcast

    def write_payload(self, payload: bytes, *, broadcast: bool = True) -> None:
        self._on_write(payload)
        if broadcast:
            self._on_broadcast(self, payload)

    def apply_appearance(self, appearance: TerminalAppearance) -> None:
        self.appearance = appearance
        self._apply_appearance()

    def zoom(self, steps: int) -> None:
        size = min(32, max(6, self.appearance.font_size + steps))
        if size != self.appearance.font_size:
            self.apply_appearance(
                TerminalAppearance(
                    self.appearance.font_family,
                    size,
                    self.appearance.foreground,
                    self.appearance.background,
                )
            )

    def _apply_appearance(self) -> None:
        font = QFont(self.appearance.font_family)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(self.appearance.font_size)
        self.view.setFont(font)
        self.view.setStyleSheet(
            "QPlainTextEdit { "
            f"background: {self.appearance.background}; "
            f"color: {self.appearance.foreground}; "
            "}"
        )
        self._has_rendered = False
        self._dirty = True

    def incoming_data(self, data: bytes) -> None:
        """Thread-safe : appelé depuis asyncio (même thread Qt) ou ConPTY."""
        with self._lock:
            self._pending.extend(data)

    # --------------------------------------------------------------- rendu batché
    def _tick(self) -> None:
        with self._lock:
            pending = bytes(self._pending)
            self._pending.clear()
        if pending:
            self.stream.feed(pending)
            self._dirty = True
        if self._dirty:
            scrollbar = self.view.verticalScrollBar()
            was_at_bottom = scrollbar.value() == scrollbar.maximum()
            scroll_position = scrollbar.value()
            history = self.screen.scrollback_lines
            added = self.screen.scrollback_appends - self._rendered_scrollback_appends
            dropped = self.screen.scrollback_dropped - self._rendered_scrollback_dropped
            front_changed = (
                self.screen.scrollback_front_changes
                != self._rendered_scrollback_front_changes
            )
            expected_count = self._rendered_scrollback_count + added - dropped
            full_render = (
                not self._has_rendered
                or front_changed
                or len(history) != expected_count
                or dropped > self._rendered_scrollback_count
            )
            if full_render:
                TerminalRenderer.render_into(
                    self.view,
                    self.screen,
                    self._cursor_on,
                    self.appearance.foreground,
                    self.appearance.background,
                )
            else:
                if dropped:
                    TerminalRenderer.drop_oldest_history(self.view, dropped)
                existing_count = self._rendered_scrollback_count - dropped
                if added:
                    TerminalRenderer.insert_history(
                        self.view,
                        list(history)[existing_count:],
                        existing_count,
                        self.appearance.foreground,
                        self.appearance.background,
                    )
                TerminalRenderer.render_visible_into(
                    self.view,
                    self.screen,
                    self._cursor_on,
                    len(history),
                    self.appearance.foreground,
                    self.appearance.background,
                )
            if was_at_bottom:
                scrollbar.setValue(scrollbar.maximum())
            else:
                adjusted_position = max(0, scroll_position - dropped)
                if adjusted_position >= self._rendered_scrollback_count - dropped:
                    adjusted_position += added
                scrollbar.setValue(adjusted_position)
            self._highlight_search()
            self._has_rendered = True
            self._rendered_scrollback_count = len(history)
            self._rendered_scrollback_appends = self.screen.scrollback_appends
            self._rendered_scrollback_dropped = self.screen.scrollback_dropped
            self._rendered_scrollback_front_changes = self.screen.scrollback_front_changes
            self._dirty = False

    def _blink(self) -> None:
        self._cursor_on = not self._cursor_on
        self._dirty = True  # re-rendu léger : seul le caractère curseur change

    # ---------------------------------------------------------------- dimension
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        fm = self.view.fontMetrics()
        cols = max(20, self.view.viewport().width() // fm.horizontalAdvance("M"))
        rows = max(5, self.view.viewport().height() // fm.lineSpacing())
        if (cols, rows) != (self.screen.columns, self.screen.lines):
            self.screen.resize(rows, cols)
            self._on_resize(rows, cols)
            self._dirty = True

    # -------------------------------------------------------------------- saisie
    def handle_key(self, event: QKeyEvent) -> bool:
        """Retourne True si la frappe a été consommée (envoyée au pty)."""
        if event.key() == Qt.Key.Key_F3 and self._search_query:
            self.find_next()
            return True
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier \
                and event.key() == Qt.Key.Key_F:
            self.search_buffer()
            return True
        # Copier intelligent : Ctrl+C copie s'il y a une sélection, sinon ^C part au pty.
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier \
                and event.key() == Qt.Key.Key_C and self.view.textCursor().hasSelection():
            self.view.copy()
            return True
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier \
                and event.key() == Qt.Key.Key_V:
            self.paste()
            return True

        modifiers = {
            name for name, mask in (
                ("ctrl", Qt.KeyboardModifier.ControlModifier),
                ("alt", Qt.KeyboardModifier.AltModifier),
            ) if event.modifiers() & mask
        }
        key_name = _qt_key_to_logical(event.key())
        payload = encode_key(event.text(), key_name, frozenset(modifiers))
        if payload:
            self.write_payload(payload)
            return True
        return False

    def search_buffer(self) -> None:
        query, accepted = QInputDialog.getText(
            self, "Rechercher dans le terminal", "Texte à rechercher :", text=self._search_query
        )
        if not accepted:
            return
        self._search_query = query
        self._search_position = self.view.textCursor().position()
        self._highlight_search(jump=True)

    def find_next(self) -> None:
        cursor = self.view.textCursor()
        if cursor.hasSelection():
            start = cursor.selectionEnd()
        else:
            start = self._search_position + max(1, len(self._search_query))
        self._highlight_search(jump=True, start_position=start)

    def _highlight_search(self, jump: bool = False, start_position: int | None = None) -> None:
        if not self._search_query:
            self.view.setExtraSelections([])
            return
        document = self.view.document()
        search_start = self._search_position if start_position is None else start_position
        start = min(search_start, max(0, document.characterCount() - 1))
        cursor = QTextCursor(document)
        cursor.setPosition(start)
        match = document.find(self._search_query, cursor)
        if match.isNull() and start:
            match = document.find(self._search_query)
        if match.isNull():
            self.view.setExtraSelections([])
            return

        selection = QTextEdit.ExtraSelection()
        selection.cursor = match
        text_format = QTextCharFormat()
        text_format.setBackground(QColor("#665c00"))
        selection.format = text_format
        self.view.setExtraSelections([selection])
        self._search_position = match.selectionStart()
        if jump:
            self.view.setTextCursor(match)
            self.view.ensureCursorVisible()

    def paste(self) -> None:
        text = self.view.clipboard().text()
        if not text:
            return
        # \r\n et \n → \r
        payload = text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8")
        self.write_payload(payload)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.view.setFocus()  # redonner le focus à la vue (elle gère le clavier)


def _qt_key_to_logical(key) -> str:
    mapping = {
        Qt.Key.Key_Return: "enter", Qt.Key.Key_Enter: "enter",
        Qt.Key.Key_Backspace: "backspace", Qt.Key.Key_Tab: "tab",
        Qt.Key.Key_Escape: "esc",
        Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down",
        Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right",
        Qt.Key.Key_Home: "home", Qt.Key.Key_End: "end",
        Qt.Key.Key_PageUp: "pgup", Qt.Key.Key_PageDown: "pgdown",
        Qt.Key.Key_Insert: "insert", Qt.Key.Key_Delete: "delete",
    }
    mapping.update({getattr(Qt.Key, f"Key_F{i}"): f"f{i}" for i in range(1, 13)})
    return mapping.get(key, "")