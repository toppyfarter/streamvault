from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import LANGUAGES, get_language_display, tr
from ui.fluent import PALETTES, FluentIconLabel


class _LanguagePopup(QFrame):
    languageSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("LanguageSearchPopup")
        self.setMinimumWidth(310)
        self.setMaximumHeight(360)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.search_icon = FluentIconLabel("search", size=14, muted=True)
        self.search_input = QLineEdit()
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_items)
        self.search_input.returnPressed.connect(self._select_first_or_current)
        search_row.addWidget(self.search_icon)
        search_row.addWidget(self.search_input, 1)
        lay.addLayout(search_row)

        self.list_widget = QListWidget()
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.list_widget, 1)

        self._current_code = "default"
        self._detected_code = "en"
        self._active_ui_lang = "en"

    def apply_palette(self, theme: str) -> None:
        p = PALETTES.get(theme, PALETTES["dark"])
        self.setStyleSheet(
            f"""
            QFrame#LanguageSearchPopup {{
                background-color: {p['card']};
                border: 1px solid {p['border_strong']};
                border-radius: 8px;
            }}
            QListWidget {{
                background-color: {p['input_bg']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                padding: 4px;
                outline: 0;
            }}
            QListWidget::item {{
                padding: 6px 10px;
                border-radius: 5px;
            }}
            QListWidget::item:hover {{
                background-color: {p['nav_hover']};
            }}
            QListWidget::item:selected {{
                background-color: {p['accent_subtle']};
                color: {p['accent']};
                font-weight: 600;
            }}
            """
        )

    def populate(self, current_code: str, detected_code: str, active_ui_lang: str) -> None:
        self._current_code = current_code
        self._detected_code = detected_code
        self._active_ui_lang = active_ui_lang
        self.search_input.setPlaceholderText(tr(active_ui_lang, "lang_search_placeholder"))
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self._filter_items("")

    def _filter_items(self, query: str) -> None:
        q = (query or "").strip().lower()
        self.list_widget.clear()

        detected_name = get_language_display(self._detected_code)
        default_label = tr(self._active_ui_lang, "lang_default_label", lang=detected_name)
        default_haystack = f"default auto {detected_name} {self._detected_code}".lower()

        if not q or q in default_haystack:
            item = QListWidgetItem(default_label)
            item.setData(Qt.UserRole, "default")
            self.list_widget.addItem(item)
            if self._current_code == "default":
                self.list_widget.setCurrentItem(item)

        for code, display_name in LANGUAGES:
            haystack = f"{display_name} {code}".lower()
            if q and q not in haystack:
                continue
            item = QListWidgetItem(f"{display_name}  [{code}]")
            item.setData(Qt.UserRole, code)
            self.list_widget.addItem(item)
            if self._current_code == code:
                self.list_widget.setCurrentItem(item)

        if self.list_widget.count() == 0:
            empty_item = QListWidgetItem(tr(self._active_ui_lang, "lang_no_results"))
            empty_item.setFlags(Qt.NoItemFlags)
            self.list_widget.addItem(empty_item)

    def _select_first_or_current(self) -> None:
        item = self.list_widget.currentItem()
        if item is None or not (item.flags() & Qt.ItemIsEnabled):
            for i in range(self.list_widget.count()):
                cand = self.list_widget.item(i)
                if cand and (cand.flags() & Qt.ItemIsEnabled):
                    item = cand
                    break
        if item is not None and (item.flags() & Qt.ItemIsEnabled):
            self._on_item_clicked(item)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        code = item.data(Qt.UserRole)
        if not code:
            return
        self.hide()
        self.languageSelected.emit(str(code))


class LanguageSearchPicker(QWidget):
    """Searchable Windows 11 Fluent language selector with IP-localized Default option."""

    languageChanged = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_code = "default"
        self._detected_code = "en"
        self._active_ui_lang = "en"

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._button = QPushButton()
        self._button.setCursor(Qt.PointingHandCursor)
        self._button.setMinimumWidth(260)
        self._button.setFixedHeight(34)
        self._button.clicked.connect(self._open_popup)
        lay.addWidget(self._button)

        self._popup = _LanguagePopup(self)
        self._popup.languageSelected.connect(self._on_picked)
        self.refreshTheme()
        self._update_button_text()

    def currentCode(self) -> str:
        return self._current_code

    def setLanguageState(self, current_code: str, detected_code: str, active_ui_lang: str) -> None:
        self._current_code = current_code or "default"
        self._detected_code = detected_code or "en"
        self._active_ui_lang = active_ui_lang or "en"
        self._update_button_text()

    def refreshTheme(self) -> None:
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES.get(theme, PALETTES["dark"])
        self._button.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p['btn_bg']};
                color: {p['text']};
                border: 1px solid {p['btn_border']};
                border-radius: 6px;
                padding: 6px 12px;
                text-align: left;
                font-size: 13px;
            }}
            QPushButton:hover {{
                background-color: {p['btn_hover']};
            }}
            """
        )
        self._popup.apply_palette(theme)

    def _update_button_text(self) -> None:
        if self._current_code == "default":
            detected_name = get_language_display(self._detected_code)
            label = tr(self._active_ui_lang, "lang_default_label", lang=detected_name)
        else:
            label = get_language_display(self._current_code)
        self._button.setText(f"{label}   ▾")

    def _open_popup(self) -> None:
        self.refreshTheme()
        self._popup.populate(self._current_code, self._detected_code, self._active_ui_lang)
        self._popup.setMinimumWidth(max(310, self._button.width()))
        pos = self._button.mapToGlobal(QPoint(0, self._button.height() + 4))
        self._popup.move(pos)
        self._popup.show()
        self._popup.search_input.setFocus()

    def _on_picked(self, code: str) -> None:
        self._current_code = code
        self._update_button_text()
        self.languageChanged.emit(code)
