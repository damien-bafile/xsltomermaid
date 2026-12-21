"""The Details panel's FetchXML view: a Dataverse FetchXML query over the diagram's tables."""

from __future__ import annotations

from PySide6.QtCore import (
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QFont,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .excel_to_mermaid import Schema, without_system_columns
from .fetchxml_query import MAX_TOP, generate_fetchxml
from .highlight import XML, RuleHighlighter


class FetchXmlTab(QWidget):
    """A FetchXML query linking the diagram's tables on their foreign keys, with
    the columns chosen in the Columns view, and the options that shape it.

    The window gives it the drawn schema (:meth:`set_schema`); Copy asks the
    window (:attr:`copy_requested`), which checks the diagram is current.
    """

    copy_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.root = QComboBox()
        self.root.setToolTip("The table in <entity>; links branch out from it.")
        self.join = QComboBox()
        self.join.addItem("INNER JOIN", "INNER")
        self.join.addItem("LEFT JOIN", "LEFT")
        self.join.setToolTip(
            "INNER keeps only rows that match in every table; LEFT (FetchXML "
            "outer) keeps every row of the start table."
        )
        self.top = QSpinBox()
        self.top.setRange(0, MAX_TOP)
        self.top.setValue(100)
        self.top.setSpecialValueText("No limit")
        self.top.setToolTip(
            f'fetch top="n" (at most {MAX_TOP:,}). 0 means no limit.'
        )
        # Size to their longest value so the narrow panel never clips them.
        self.join.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.join.setMinimumWidth(
            self.join.fontMetrics().horizontalAdvance("INNER JOIN") + 44
        )
        self.top.setMinimumWidth(
            self.top.fontMetrics().horizontalAdvance("No limit") + 48
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        for r, (text, widget) in enumerate((
            ("Start table:", self.root),
            ("&Join:", self.join),
            ("Row limit:", self.top),
        )):
            label = QLabel(text)
            label.setBuddy(widget)
            widget.setAccessibleName(text.replace("&", "").rstrip(":"))
            grid.addWidget(label, r, 0)
            grid.addWidget(widget, r, 1, 1, 2 if widget is self.root else 1)
        # Dynamics data: statecode = 0 is the active record.
        self.active = QCheckBox("Active records only")
        self.active.setToolTip(
            "Keep rows with statecode = 0 (active) in every table that has a "
            "statecode column."
        )
        self.active.toggled.connect(lambda _on: self.refresh())
        self.copy_btn = QPushButton("Copy FetchXML")
        self.copy_btn.setToolTip(
            "Copy the query to the clipboard (Ctrl+Shift+F)."
        )
        self.copy_btn.clicked.connect(self.copy_requested.emit)
        grid.addWidget(self.copy_btn, 2, 2, Qt.AlignRight)
        grid.addWidget(self.active, 3, 1, 1, 2)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(QFont("Menlo, Consolas, monospace"))
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.view.setAccessibleName("FetchXML query")
        self.highlighter = RuleHighlighter(self.view.document(), self.view, XML)
        self.view.setPlaceholderText(
            "A FetchXML query linking the diagram's tables on their foreign keys "
            "appears here once tables are selected."
        )
        layout.addWidget(self.view, 1)
        self._schema: Schema | None = None
        self._full: Schema | None = None
        self.root.currentIndexChanged.connect(lambda _i: self.refresh())
        self.join.currentIndexChanged.connect(lambda _i: self.refresh())
        self.top.valueChanged.connect(lambda _v: self.refresh())

    def set_schema(self, schema: Schema, full: Schema | None = None,
                   hide_system: bool = False):
        """The drawn tables; ``full`` is the whole sheet (filters look columns
        up there). Start table keeps its choice when it's still drawn."""
        if hide_system:
            schema = without_system_columns(schema)  # out of the attributes too
        self._schema, self._full = schema, full
        current = self.root.currentText()
        names = [t.name for t in schema.tables]
        self.root.blockSignals(True)
        self.root.clear()
        self.root.addItems(names)
        if current in names:
            self.root.setCurrentText(current)
        self.root.blockSignals(False)
        self.refresh()

    def refresh(self):
        """Write the query for the current tables and options."""
        if self._schema is None or not self._schema.tables:
            self.view.setPlainText("")
            return
        self.view.setPlainText(
            generate_fetchxml(
                self._schema,
                root=self.root.currentText() or None,
                join=self.join.currentData(),
                top=self.top.value(),
                active_only=self.active.isChecked(),
                full_schema=self._full,
            )
        )

    def text(self) -> str:
        return self.view.toPlainText()

    def retheme(self):
        self.highlighter.retheme()
