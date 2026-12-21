"""Help menu dialogs: the spreadsheet format and the keyboard shortcuts."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from .excel_to_mermaid import EXPECTED_HEADERS


def show_format_help(parent) -> None:
    """Help › Spreadsheet format: the input the app reads."""
    headers = ", ".join(f"<code>{h}</code>" for h in EXPECTED_HEADERS)
    QMessageBox.information(
        parent,
        "Spreadsheet format",
        "<p><b>One row per database column.</b> The first sheet needs a header "
        "row with at least <code>TableName</code> and <code>ColumnName</code>; "
        "headers can be in any order, case or spacing, and extra columns are "
        "ignored.</p>"
        f"<p>Recognised headers: {headers}.</p>"
        "<p><b>Foreign keys</b> come from <code>ForeignKeyReference</code>, in any "
        "of these forms: <code>dbo.Customer.CustomerID</code>, "
        "<code>Customer.CustomerID</code>, <code>Customer(CustomerID)</code> or "
        "just <code>Customer</code>. Repeat a reference on several columns for a "
        "composite key.</p>"
        "<p><b>From SQL Server:</b> View › T-SQL statement shows a query that "
        "produces this sheet; run it, then paste or export the result to Excel.</p>",
    )

def show_shortcuts_help(parent) -> None:
    """Help › Keyboard shortcuts, in one place."""
    rows = [
        ("Ctrl+N", "New project"),
        ("Ctrl+Shift+O", "Open a project"),
        ("Ctrl+S / Ctrl+Shift+S", "Save project / save project as"),
        ("Ctrl+O", "Open a spreadsheet"),
        ("Ctrl+W", "Close it and go back to the start screen"),
        ("Ctrl+L", "Load a .toml table list"),
        ("Ctrl+Shift+M", "Save the Mermaid source (.mmd)"),
        ("Ctrl+M", "Switch between the diagram and the map"),
        ("Ctrl+J", "Open or close the Query designer"),
        ("Ctrl+I / Ctrl+1–7", "Show the Details panel / one of its views"),
        ("Ctrl+F", "Find tables by name or column (fuzzy)"),
        ("F5 or Ctrl+Enter", "Draw the ticked tables"),
        ("Esc", "Stop drawing; in the diagram or map, clear the selection"),
        ("Ctrl+Z", "Undo the last change to the ticks (in the Query designer: to the query)"),
        ("Ctrl+Y / Ctrl+Shift+Z", "Redo, in the Query designer"),
        ("Alt+K", "Keys only"),
        ("Ctrl+E", "Export"),
        ("Ctrl+Shift+E", "Export the ticked tables and columns (CSV, JSON, Excel)"),
        ("Ctrl+Shift+C / Ctrl+Shift+Q / Ctrl+Shift+F", "Copy the Mermaid / SQL / FetchXML query"),
        ("Ctrl+= / Ctrl+- / Ctrl+0", "Zoom in / out / 100%"),
        ("Diagram: arrows, Enter", "Move between tables, open one"),
        ("Map: drag, Ctrl+click", "Select a region, add or remove a table"),
        ("Map: wheel / Ctrl+wheel / Shift+wheel", "Zoom / scroll up and down / scroll sideways"),
        ("Map: arrows, Space, Enter, Ctrl+A", "Move, select, open, select the cluster"),
        ("Links view: Space / Enter", "Tick the highlighted table / move to it"),
        ("Tables view: Enter / Shift+Enter", "Open a table's columns / its links"),
        ("Columns view: drag a row, or Alt+Up / Alt+Down", "Give the table its own column order"),
        ("Diagram: drag a relationship label", "Move it; drag its dot to rotate "
         "(Shift: 15° steps); double-click to reset"),
    ]
    table = "".join(
        f"<tr><td style='padding:2px 16px 2px 0'><b>{keys}</b></td><td>{what}</td></tr>"
        for keys, what in rows
    )
    QMessageBox.information(parent, "Keyboard shortcuts", f"<table>{table}</table>")
