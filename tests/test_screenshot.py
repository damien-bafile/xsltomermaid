"""Headless GUI test: build the window, load the sample, and screenshot it.

Runs Qt with the offscreen platform so it works in CI with no display. The test
asserts the window actually painted something (a PNG of a sensible size).

Run: QT_QPA_PLATFORM=offscreen uv run pytest tests/test_screenshot.py
"""

from __future__ import annotations

import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Keep remembered settings (export format, …) out of the user's real profile.
_SETTINGS_DIR = __import__("tempfile").mkdtemp(prefix="xsltomermaid_test_")
__import__("atexit").register(__import__("shutil").rmtree, _SETTINGS_DIR, True)
os.environ.setdefault("XSLTOMERMAID_SETTINGS", os.path.join(_SETTINGS_DIR, "settings.ini"))
# Needed for the WebEngine (Chromium) diagram render to run headless / as root.
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu --in-process-gpu"
)

import re
import struct
import tempfile
import xml.etree.ElementTree as ET

import pytest

# Skip cleanly if the GUI stack (PySide6 + system libs) isn't importable.
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from xsltomermaid import main as app_module  # noqa: E402
from xsltomermaid.make_sample import ROWS  # noqa: E402


def test_fit_scale_caps_large_exports():
    """A huge diagram at high scale is clamped to stay within the size caps."""
    from xsltomermaid.diagram_view import MAX_PNG_DIM, MAX_PNG_PIXELS, _fit_scale

    # Small diagram: requested scale is kept as-is.
    assert _fit_scale(400, 300, 2.0) == 2.0

    # Large diagram at 4x would be ~768 MP; must clamp under both caps.
    eff = _fit_scale(8000, 6000, 4.0)
    assert eff < 4.0
    assert 8000 * eff <= MAX_PNG_DIM + 1
    assert 6000 * eff <= MAX_PNG_DIM + 1
    assert (8000 * eff) * (6000 * eff) <= MAX_PNG_PIXELS * 1.01

    # Degenerate sizes don't blow up.
    assert _fit_scale(0, 0, 3.0) == 3.0


def test_diagram_options_bar_defaults_to_left_to_right():
    QApplication.instance() or QApplication([])
    bar = app_module.DiagramOptionsBar()

    assert bar.diagram_options().layout_direction == "LR"


def test_column_selector_marks_primary_and_foreign_keys():
    from xsltomermaid.excel_to_mermaid import Column, Table

    app = QApplication.instance() or QApplication([])
    selector = app_module.ColumnSelector()
    selector.show_table(
        Table(
            "dbo",
            "Orders",
            [
                Column("dbo", "Orders", 1, "OrderID", "int", is_primary_key=True,
                       is_nullable=False),
                Column(
                    "dbo",
                    "Orders",
                    2,
                    "CustomerID",
                    "int",
                    foreign_key_reference="dbo.Customer.CustomerID",
                ),
            ],
        )
    )

    rows = [selector._tree.topLevelItem(i) for i in range(2)]
    # Column, type, key, and whether it can be NULL.
    # Key and type share a cell ("PK · int"), so names get the width.
    assert [rows[0].text(i) for i in range(3)] == ["OrderID", "PK · int", "No"]
    assert [rows[1].text(i) for i in range(3)] == ["CustomerID", "FK · int", "Yes"]
    assert rows[1].toolTip(1) == "int · references dbo.Customer.CustomerID"
    assert rows[0].data(1, app_module.Qt.AccessibleTextRole) == "primary key, int"
    assert rows[1].data(2, app_module.Qt.AccessibleTextRole) == "can be null"
    del app


def test_dragging_columns_gives_the_table_its_own_order(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Column, Table

    app = QApplication.instance() or QApplication([])
    table = Table("dbo", "T", [
        Column("dbo", "T", 1, "Id", "int", is_primary_key=True),
        Column("dbo", "T", 2, "b", "int"),
        Column("dbo", "T", 3, "a", "int"),
    ])
    other = Table("dbo", "U", [Column("dbo", "U", 1, "z", "int"), Column("dbo", "U", 2, "y", "int")])
    selector = app_module.ColumnSelector()
    selector._keys_first.setChecked(False)  # on by default; this checks the drag alone
    selector.show_table(table)
    changes = []
    selector.changed.connect(lambda: changes.append(1))
    # What a drop does: move the last row to the top, then say so.
    tree = selector._tree
    tree.insertTopLevelItem(0, tree.takeTopLevelItem(2))
    tree.reordered.emit()
    assert [c.name for c in selector.ordered_columns(table)] == ["a", "Id", "b"]
    assert changes == [1]
    assert selector._sort.currentData() == "dragged"
    assert not selector._keys_first.isEnabled()  # the drag decides the order
    # Other tables keep the shared sort.
    assert [c.name for c in selector.ordered_columns(other)] == ["z", "y"]
    # Picking a sort asks first; No keeps the dragged order.
    from xsltomermaid import column_selector

    answers = [column_selector.QMessageBox.No]
    asked = []
    monkeypatch.setattr(
        column_selector.QMessageBox, "question",
        lambda *a, **k: (asked.append(a[1]), answers.pop(0))[1],
    )
    selector._sort.setCurrentIndex(selector._sort.findData("name"))
    assert asked == ["Replace the dragged order?"]
    assert selector._sort.currentData() == "dragged"
    assert [c.name for c in selector.ordered_columns(table)] == ["a", "Id", "b"]
    # Yes replaces it.
    answers.append(column_selector.QMessageBox.Yes)
    selector._sort.setCurrentIndex(selector._sort.findData("name"))
    assert [c.name for c in selector.ordered_columns(table)] == ["a", "b", "Id"]
    assert [tree.topLevelItem(i).text(0) for i in range(3)] == ["a", "b", "Id"]
    assert selector._sort.findData("dragged") < 0 and selector._keys_first.isEnabled()
    # Filtered rows can't be dragged (the hidden ones would lose their place).
    selector._filter.setText("a")
    assert not tree.dragEnabled()
    del app


def test_sql_query_dock_is_fixed_on_right_and_copyable():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show()
    app.processEvents()
    assert window._sql_dock.isHidden()
    assert not window._sql_dock.toggleViewAction().isChecked()
    window._sql_dock.toggleViewAction().trigger()
    assert window._sql_dock.isVisible()

    assert window.dockWidgetArea(window._sql_dock) == app_module.Qt.RightDockWidgetArea
    assert window._sql_dock.allowedAreas() == app_module.Qt.RightDockWidgetArea
    assert not window._sql_dock.isFloating()
    assert window._sql_dock.features() == app_module.QDockWidget.DockWidgetClosable
    for header in app_module.EXPECTED_HEADERS:
        assert f"[{header}]" in window._sql_query_view.toPlainText()

    window.copy_sql_query()
    assert app.clipboard().text() == app_module.SQL_SERVER_SCHEMA_QUERY
    window._diagram_view.cleanup()
    window.close()
    del app


@pytest.mark.parametrize(
    "mode,keys_first,expected",
    [
        ("order", False, ["zeta", "Id", "ParentId", "alpha"]),
        ("name", False, ["alpha", "Id", "ParentId", "zeta"]),
        ("name_desc", False, ["zeta", "ParentId", "Id", "alpha"]),
        ("type", False, ["alpha", "Id", "ParentId", "zeta"]),
        ("name", True, ["Id", "ParentId", "alpha", "zeta"]),
        ("name_desc", True, ["Id", "ParentId", "zeta", "alpha"]),
    ],
)
def test_column_sorting_preserves_selection_and_source(mode, keys_first, expected):
    from xsltomermaid.excel_to_mermaid import Column, Schema, Table, filter_columns, generate_mermaid

    app = QApplication.instance() or QApplication([])
    table = Table("dbo", "Example", [
        Column("dbo", "Example", 1, "zeta", "varchar"),
        Column("dbo", "Example", 2, "Id", "int", is_primary_key=True),
        Column("dbo", "Example", 3, "ParentId", "int",
               foreign_key_reference="dbo.Parent.Id"),
        Column("dbo", "Example", 4, "alpha", "bit"),
    ])
    selector = app_module.ColumnSelector()
    selector._keys_first.setChecked(False)  # on by default; start from the source order
    selector.show_table(table)
    selector._tree.topLevelItem(0).setCheckState(0, app_module.Qt.Unchecked)
    selector._filter.setText("Id")
    selector._sort.setCurrentIndex(selector._sort.findData(mode))
    selector._keys_first.setChecked(keys_first)

    assert [c.name for c in selector.ordered_columns(table)] == expected
    children = selector._rows()
    assert [c.text(0) for c in children] == expected
    assert next(c for c in children if c.text(0) == "zeta").checkState(0) == app_module.Qt.Unchecked
    assert next(c for c in children if c.text(0) == "alpha").isHidden()
    assert selector.excluded_pairs() == {("example", "zeta")}
    schema = selector.sorted_schema(filter_columns(Schema([table], []), selector.excluded_pairs()))
    assert [c.name for c in schema.tables[0].columns] == [n for n in expected if n != "zeta"]
    mermaid = generate_mermaid(schema)
    positions = [mermaid.index(f" {name}") for name in expected if name != "zeta"]
    assert positions == sorted(positions)
    assert [c.name for c in table.columns] == ["zeta", "Id", "ParentId", "alpha"]
    del app


def test_extracted_data_header_sorting_is_numeric_and_non_destructive():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    rows = [
        [str(order) if h == "ColumnOrder" else name if h == "ColumnName" else ""
         for h in app_module.EXPECTED_HEADERS]
        for order, name in [(10, "zeta"), (2, "Alpha"), (1, "beta")]
    ]
    window._table_model.set_rows(rows)
    order_column = app_module.EXPECTED_HEADERS.index("ColumnOrder")
    name_column = app_module.EXPECTED_HEADERS.index("ColumnName")
    proxy = window._table.model()
    window._table.sortByColumn(order_column, app_module.Qt.AscendingOrder)
    assert [proxy.index(i, order_column).data() for i in range(3)] == ["1", "2", "10"]
    window._table.sortByColumn(order_column, app_module.Qt.DescendingOrder)
    assert [proxy.index(i, order_column).data() for i in range(3)] == ["10", "2", "1"]
    window._table.sortByColumn(name_column, app_module.Qt.AscendingOrder)
    assert [proxy.index(i, name_column).data() for i in range(3)] == ["Alpha", "beta", "zeta"]
    assert window._table_model._rows == rows
    window._diagram_view.cleanup()
    del app


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Each test starts from empty settings: remembered options, recent files
    and window layout must not leak from one test into the next."""
    monkeypatch.setenv("XSLTOMERMAID_SETTINGS", str(tmp_path / "settings.ini"))


def _wait_for(condition, timeout_ms: int = 3000) -> bool:
    """Pump events until ``condition()`` is true (PySide6 lacks QTest.qWaitFor)."""
    import time
    from PySide6.QtTest import QTest

    deadline = time.monotonic() + timeout_ms / 1000
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(20)
    return condition()


def test_diagram_zoom_label_tracks_webengine_zoom():
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")
    app = QApplication.instance() or QApplication([])
    view = diagram_view.DiagramView()
    assert view._zoom_label.text() == "100%"
    for zoom, text in [(1.25, "125%"), (0.5, "50%"), (1.0, "100%")]:
        view._view.setZoomFactor(zoom)
        # The label polls every 200 ms; under a loaded test run a fixed wait
        # can miss the tick, so wait for the condition (up to 3 s) instead.
        _wait_for(lambda: view._zoom_label.text() == text, 3000)
        assert view._zoom_label.text() == text
    view.cleanup()
    assert not view._zoom_timer.isActive()
    del app


def test_schema_to_drawio_creates_table_vertices_and_edges():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import build_schema

    records = [dict(zip(app_module.EXPECTED_HEADERS, row)) for row in ROWS]
    schema = build_schema(records)
    drawio = diagram_view.schema_to_drawio(schema)
    root = ET.fromstring(drawio)

    assert root.tag == "mxfile"
    vertices = root.findall(".//mxCell[@vertex='1']")
    edges = root.findall(".//mxCell[@edge='1']")
    assert len(vertices) == len(schema.tables)
    assert len(edges) == len(schema.relationships)
    assert all("shape=mxgraph.er.entity" in cell.attrib.get("style", "") for cell in vertices)
    assert all("endArrow=ERmany" in cell.attrib.get("style", "") for cell in edges)
    # Every edge must carry a geometry, or Draw.io opens the saved file blank
    # (the import path is lenient, but File > Open is not).
    assert edges, "expected at least one relationship edge"
    assert all(cell.find("mxGeometry") is not None for cell in edges)


def test_svg_dimensions_handles_fractional_and_exponent_sizes():
    import xsltomermaid.diagram_view as diagram_view

    w, h = diagram_view._svg_dimensions('<svg width=".5" height="1e3"></svg>')
    assert w == 0.5
    assert h == 1000.0
    w1, h1 = diagram_view._svg_dimensions('<svg width="1e3px" height="2.5e2pt"></svg>')
    assert w1 == 1000.0
    assert h1 == 250.0
    w0, h0 = diagram_view._svg_dimensions('<svg width="0" height="0"></svg>')
    assert w0 == 0.0
    assert h0 == 0.0
    # A percentage width (Mermaid's useMaxWidth) must fall back to the viewBox,
    # not be read as 100 — otherwise the PDF fallback would size to 100px.
    wp, hp = diagram_view._svg_dimensions(
        '<svg width="100%" viewBox="0 0 3526 6531"></svg>'
    )
    assert wp == 3526.0
    assert hp == 6531.0


def test_schema_to_drawio_dark_variant():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[Table("dbo", "A"), Table("dbo", "B")],
        relationships=[Relationship("A", "B", "AID")],
    )
    light = ET.fromstring(diagram_view.schema_to_drawio(schema))
    dark = ET.fromstring(diagram_view.schema_to_drawio(schema, dark=True))

    # Dark: dark page background, dark box fill + light font, light edge stroke.
    gm_d = dark.find(".//mxGraphModel")
    assert gm_d.attrib.get("background") == "#1e1e1e"
    dv = [c.attrib["style"] for c in dark.findall(".//mxCell[@vertex='1']")]
    assert dv and all("fillColor=#2b2b2b" in s and "fontColor=#e8eaed" in s for s in dv)
    de = [c.attrib["style"] for c in dark.findall(".//mxCell[@edge='1']")]
    assert de and all("strokeColor=#9aa0a6" in s for s in de)

    # Light (default) is unchanged: white fill, no page background, no fontColor.
    gm_l = light.find(".//mxGraphModel")
    assert "background" not in gm_l.attrib
    lv = [c.attrib["style"] for c in light.findall(".//mxCell[@vertex='1']")]
    assert lv and all("fillColor=#ffffff" in s and "fontColor" not in s for s in lv)

    # The Monadelphous variants carry the brand palette into Draw.io.
    brand = ET.fromstring(diagram_view.schema_to_drawio(schema, brand=True))
    bv = [c.attrib["style"] for c in brand.findall(".//mxCell[@vertex='1']")]
    assert bv and all("strokeColor=#e31937" in s and "fontColor=#1c1d33" in s for s in bv)
    brand_dark = ET.fromstring(
        diagram_view.schema_to_drawio(schema, dark=True, brand=True)
    )
    assert brand_dark.find(".//mxGraphModel").attrib["background"] == "#1c1d33"
    bdv = [c.attrib["style"] for c in brand_dark.findall(".//mxCell[@vertex='1']")]
    assert bdv and all(
        "fillColor=#1c1d33" in s and "fontColor=#eaeaea" in s for s in bdv
    )


def test_schema_to_drawio_includes_table_names_and_fk_labels():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import build_schema

    records = [dict(zip(app_module.EXPECTED_HEADERS, row)) for row in ROWS]
    schema = build_schema(records)
    drawio = diagram_view.schema_to_drawio(schema)
    root = ET.fromstring(drawio)
    vertex_values = [
        cell.attrib.get("value", "") for cell in root.findall(".//mxCell[@vertex='1']")
    ]
    edge_values = [
        cell.attrib.get("value", "") for cell in root.findall(".//mxCell[@edge='1']")
    ]
    assert any("<b>Customer</b>" in value for value in vertex_values)
    assert any("<b>Order</b>" in value for value in vertex_values)
    assert "CustomerID" in edge_values


def test_schema_to_excalidraw_scene_is_valid_and_bound():
    import json

    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import build_schema

    records = [dict(zip(app_module.EXPECTED_HEADERS, row)) for row in ROWS]
    schema = build_schema(records)
    scene = json.loads(diagram_view.schema_to_excalidraw(schema))

    assert scene["type"] == "excalidraw"
    by_id = {el["id"]: el for el in scene["elements"]}
    rects = [e for e in scene["elements"] if e["type"] == "rectangle"]
    texts = [e for e in scene["elements"] if e["type"] == "text"]
    arrows = [e for e in scene["elements"] if e["type"] == "arrow"]

    assert len(rects) == len(schema.tables)
    assert len(arrows) == len(schema.relationships)

    # Table names + FK labels present in the text elements.
    joined = "\n".join(t["text"] for t in texts)
    assert "Customer" in joined and "Order" in joined and "CustomerID" in joined

    # Every arrow is glued to real rectangles at both ends.
    for arrow in arrows:
        for side in ("startBinding", "endBinding"):
            target = arrow[side]["elementId"]
            assert target in by_id and by_id[target]["type"] == "rectangle"

    # Bound text/arrows are back-referenced from their rectangles, and all
    # referenced ids exist.
    for rect in rects:
        for ref in rect["boundElements"]:
            assert ref["id"] in by_id


def test_schema_to_excalidraw_relationship_matching_is_case_insensitive():
    import json

    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[Table("dbo", "Customer"), Table("dbo", "Order")],
        relationships=[Relationship(parent_table="CUSTOMER", child_table="order", label="CustomerID")],
    )
    scene = json.loads(diagram_view.schema_to_excalidraw(schema))
    arrows = [e for e in scene["elements"] if e["type"] == "arrow"]
    assert len(arrows) == 1


def test_schema_to_excalidraw_dark_mode():
    import json

    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[Table("dbo", "A"), Table("dbo", "B")],
        relationships=[Relationship(parent_table="A", child_table="B", label="X")],
    )
    # Excalidraw's dark theme inverts the canvas at render time, so a dark scene
    # keeps the normal colours and only flips the theme flag.
    scene = json.loads(diagram_view.schema_to_excalidraw(schema, dark=True))
    assert scene["appState"]["theme"] == "dark"
    assert all(e["strokeColor"] == "#1e1e1e" for e in scene["elements"])
    light = json.loads(diagram_view.schema_to_excalidraw(schema))
    assert light["appState"]["theme"] == "light"
    assert all(e["strokeColor"] == "#1e1e1e" for e in light["elements"])


def test_schema_to_excalidraw_spacing_grows_with_label_length():
    import json

    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    def gap(label):
        schema = Schema(
            tables=[Table("dbo", "A"), Table("dbo", "B")],
            relationships=[Relationship(parent_table="A", child_table="B", label=label)],
        )
        els = json.loads(diagram_view.schema_to_excalidraw(schema))["elements"]
        rects = {e["id"]: e for e in els if e["type"] == "rectangle"}
        a, b = rects["rect0"], rects["rect1"]
        return b["x"] - (a["x"] + a["width"])  # horizontal gap between the boxes

    # A long relationship label widens the gap so it doesn't overlap a box.
    assert gap("A_VERY_LONG_FOREIGN_KEY_COLUMN_NAME") > gap("X")


def test_schema_to_drawio_spacing_grows_with_label_length():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    def gap(label):
        schema = Schema(
            tables=[Table("dbo", "A"), Table("dbo", "B")],
            relationships=[Relationship(parent_table="A", child_table="B", label=label)],
        )
        root = ET.fromstring(diagram_view.schema_to_drawio(schema))
        geoms = {}
        for cell in root.findall(".//mxCell[@vertex='1']"):
            g = cell.find("mxGeometry")
            geoms[cell.attrib["id"]] = (float(g.attrib["x"]), float(g.attrib["width"]))
        # Two tables land side by side in the same grid row (ids "2" and "3").
        (ax, aw), (bx, _bw) = geoms["2"], geoms["3"]
        return bx - (ax + aw)  # horizontal gap between the boxes

    # A long relationship label widens the inter-box gap, same as Excalidraw.
    assert gap("A_VERY_LONG_FOREIGN_KEY_COLUMN_NAME") > gap("X")


def test_schema_to_drawio_relationship_matching_is_case_insensitive():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[Table("dbo", "Customer"), Table("dbo", "Order")],
        relationships=[Relationship(parent_table="CUSTOMER", child_table="order", label="CustomerID")],
    )
    drawio = diagram_view.schema_to_drawio(schema)
    root = ET.fromstring(drawio)
    vertices = {
        cell.attrib["id"]: cell.attrib.get("value", "")
        for cell in root.findall(".//mxCell[@vertex='1']")
    }
    edges = root.findall(".//mxCell[@edge='1']")
    assert len(edges) == 1
    source = edges[0].attrib.get("source")
    target = edges[0].attrib.get("target")
    assert source in vertices and "<b>Customer</b>" in vertices[source]
    assert target in vertices and "<b>Order</b>" in vertices[target]


def test_schema_to_drawio_qualified_names_avoid_ambiguous_table_matches():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[
            Table("dbo", "Customer"),
            Table("sales", "Customer"),
            Table("dbo", "Order"),
        ],
        relationships=[
            Relationship(parent_table="dbo.Customer", child_table="Order", label="CustomerID"),
            Relationship(parent_table="Customer", child_table="Order", label="AmbiguousCustomer"),
        ],
    )
    drawio = diagram_view.schema_to_drawio(schema)
    root = ET.fromstring(drawio)
    edge_values = [cell.attrib.get("value", "") for cell in root.findall(".//mxCell[@edge='1']")]
    assert "CustomerID" in edge_values
    assert "AmbiguousCustomer" not in edge_values


def test_schema_to_drawio_qualified_case_collision_is_ambiguous():
    import xsltomermaid.diagram_view as diagram_view
    from xsltomermaid.excel_to_mermaid import Relationship, Schema, Table

    schema = Schema(
        tables=[Table("dbo", "Customer"), Table("DBO", "customer"), Table("dbo", "Order")],
        relationships=[
            Relationship(parent_table="dbo.customer", child_table="Order", label="ShouldSkip")
        ],
    )
    drawio = diagram_view.schema_to_drawio(schema)
    root = ET.fromstring(drawio)
    edge_values = [cell.attrib.get("value", "") for cell in root.findall(".//mxCell[@edge='1']")]
    assert "ShouldSkip" not in edge_values


def _png_size(path: str) -> tuple[int, int]:
    """Return (width, height) read from a PNG header, or (0, 0) if invalid."""
    with open(path, "rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return (0, 0)
    width, height = struct.unpack(">II", header[16:24])
    return (width, height)


def _ensure_sample(path: str):
    from openpyxl import Workbook

    from xsltomermaid.excel_to_mermaid import EXPECTED_HEADERS

    wb = Workbook()
    ws = wb.active
    ws.append(EXPECTED_HEADERS)
    for row in ROWS:
        ws.append(row)
    wb.save(path)


def test_window_screenshot(tmp_path):
    # Reuse a single QApplication across tests.
    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    window.resize(1100, 760)
    assert window._options_bar.diagram_options().layout_direction == "LR"
    assert not window._export_btn.isHidden()
    assert window.export_formats() == ["drawio", "excalidraw", "pdf", "png", "svg"]
    # The brand's diagram themes and canvas colours are offered.
    bar = window._options_bar
    themes = {bar._theme.itemData(i) for i in range(bar._theme.count())}
    assert {"monadelphous", "monadelphous_dark"} <= themes
    assert bar._background.findData("#1c1d33") >= 0

    out = tmp_path / "window.png"
    window.capture(str(out))

    assert out.exists(), "screenshot file was not created"
    width, height = _png_size(str(out))
    assert width > 200 and height > 200, f"screenshot looks empty: {width}x{height}"

    # Sanity: the load actually populated the model.
    assert len(window._schema.tables) == 4
    # The Data view is filled when first opened, not on every load.
    assert window._table.model().rowCount() == 0
    window.show_details(window._table_stack)
    assert window._table.model().rowCount() == len(ROWS)
    assert window._table_model._rows[0][:4] == ["dbo", "Customer", "1", "CustomerID"]

    del app  # keep linters quiet; app is a singleton


def test_export_drawio_checks_schema_before_prompt(monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()

    info_calls = []

    def _info(*args, **kwargs):
        info_calls.append((args, kwargs))
        return app_module.QMessageBox.Ok

    def _unexpected_dialog(*args, **kwargs):
        raise AssertionError("File dialog should not be opened when schema is empty.")

    monkeypatch.setattr(app_module.QMessageBox, "information", _info)
    monkeypatch.setattr(app_module.QFileDialog, "getSaveFileName", _unexpected_dialog)
    window.set_export_format("drawio")
    window.export_diagram()
    assert info_calls, "Expected an informational prompt for empty schema."

    window._diagram_view.cleanup()
    del app


def test_large_export_warns_but_does_not_block(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Schema, Table

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()

    small = Schema(tables=[Table("dbo", "A"), Table("dbo", "B")], relationships=[])
    big = Schema(
        tables=[Table("dbo", f"T{i}") for i in range(app_module.EXPORT_WARN_TABLES + 1)],
        relationships=[],
    )

    asked = []

    def _question(*args, **kwargs):
        asked.append(args)
        return app_module.QMessageBox.No

    monkeypatch.setattr(app_module.QMessageBox, "question", _question)

    # Small export: no warning, proceeds.
    assert window._confirm_large_export("excalidraw", small) is True
    assert not asked

    # Large export: warns; declining stops it (but it's a choice, not a cap).
    assert window._confirm_large_export("excalidraw", big) is False
    assert asked, "expected a confirmation prompt for a large export"

    # Accepting the warning proceeds (no hard limit).
    monkeypatch.setattr(
        app_module.QMessageBox, "question", lambda *a, **k: app_module.QMessageBox.Yes
    )
    assert window._confirm_large_export("drawio", big) is True

    window._diagram_view.cleanup()
    del app


def test_export_rendered_format_requires_webengine(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._diagram_view.available = False
    window._render_selection()

    info_calls = []

    def _info(*args, **kwargs):
        info_calls.append((args, kwargs))
        return app_module.QMessageBox.Ok

    def _unexpected_dialog(*args, **kwargs):
        raise AssertionError("File dialog should not open when WebEngine is unavailable.")

    monkeypatch.setattr(app_module.QMessageBox, "information", _info)
    monkeypatch.setattr(app_module.QFileDialog, "getSaveFileName", _unexpected_dialog)
    window.set_export_format("pdf")
    window.export_diagram()
    assert info_calls, "Expected an informational prompt when WebEngine is unavailable."

    window._diagram_view.cleanup()
    del app


def test_diagram_screenshot(tmp_path):
    """Render the actual Mermaid ER diagram to PNG and SVG (needs WebEngine)."""
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")

    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))

    png = tmp_path / "diagram.png"
    window.capture_diagram(str(png))
    assert png.exists()
    width, height = _png_size(str(png))
    assert width > 100 and height > 100, f"diagram PNG looks empty: {width}x{height}"

    svg = tmp_path / "diagram.svg"
    window.capture_diagram(str(svg))
    text = svg.read_text(encoding="utf-8")
    assert text.lstrip().startswith("<svg")
    # The rendered diagram should mention the tables from the sample.
    assert "OrderLine" in text and "Customer" in text

    # Relationship-label boxes must carry an inline style fill. Mermaid fills
    # them with an hsl() CSS rule QtSvg can't parse (it falls back to dark and
    # the label reads as a dark redaction bar in PNG/PDF); the inline style set
    # in current_svg() overrides that. See current_svg().
    import re

    boxes = re.findall(r'<rect[^>]*class="background"[^>]*>', text)
    boxes = [b for b in boxes if "fill:" in b]
    assert boxes, "expected relationship-label boxes in the rendered SVG"
    assert all("style=" in b and "fill" in b for b in boxes), (
        "relationship-label boxes need an inline style fill so QtSvg doesn't "
        "render them as dark redaction bars"
    )

    # QtSvg ignores dominant-baseline:middle, so every centred text (table
    # cells, entity titles, edge labels) would ride above its intended y. It's
    # converted to an alphabetic baseline in current_svg(), so none should
    # remain in the export. See current_svg().
    assert "dominant-baseline: middle" not in text, (
        "centred text must drop dominant-baseline:middle so QtSvg positions it "
        "correctly"
    )
    assert re.search(r'class="label attribute-name"', text), (
        "expected entity (cell) labels in the rendered SVG"
    )
    assert re.search(r'class="edgeLabel"', text), (
        "expected relationship labels in the rendered SVG"
    )
    # QtSvg cannot lay out tspan y/dy offsets: current_svg() turns each label
    # line into its own <text>. Also check the QtSvg-safe inline colours/fonts.
    assert "text-outer-tspan" not in text, (
        "label lines must be flattened to <text> for QtSvg"
    )
    assert "font-family=" in text, "text needs an inline font for QtSvg"
    assert 'fill="hsl(' not in text and 'stroke="hsl(' not in text, (
        "hsl() colours must be resolved to rgb() for QtSvg"
    )

    window._diagram_view.cleanup()
    del app


def _trace_path(window, start, end, *, replace):
    """Drive the From/To pickers + replace toggle, then trace the path."""
    window._selector._path_from.setCurrentText(start)
    window._selector._path_to.setCurrentText(end)
    window._selector._path_replace.setChecked(replace)
    window._find_shortest_path()


def test_trace_path_from_pickers_adds_to_selection(tmp_path):
    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    # Customer is off the Order→OrderLine path, so it survives an additive trace.
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])

    _trace_path(window, "Order", "OrderLine", replace=False)

    selected = set(window._selector.selected_tables())
    assert {"Customer", "Order", "OrderLine"} <= selected

    window._diagram_view.cleanup()
    del app


def test_trace_path_replace_mode_discards_prior_selection(tmp_path):
    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])

    _trace_path(window, "Order", "OrderLine", replace=True)

    # Replace mode wipes the prior selection: only the path remains.
    assert set(window._selector.selected_tables()) == {"Order", "OrderLine"}

    window._diagram_view.cleanup()
    del app


def test_trace_path_undo_restores_prior_selection(tmp_path):
    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])

    _trace_path(window, "Order", "OrderLine", replace=False)
    assert window._selector._undo_btn.isVisibleTo(window._selector)

    window._selector.undo_last_change()
    assert set(window._selector.selected_tables()) == {"Customer"}
    assert not window._selector._undo_btn.isVisibleTo(window._selector)

    window._diagram_view.cleanup()
    del app


def test_trace_path_disconnected_keeps_selection_and_offers_no_undo(tmp_path):
    app = QApplication.instance() or QApplication([])

    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))

    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])

    # Same table both ends is rejected before any mutation or snapshot.
    _trace_path(window, "Customer", "Customer", replace=True)
    assert set(window._selector.selected_tables()) == {"Customer"}
    assert not window._selector._undo_btn.isVisibleTo(window._selector)

    window._diagram_view.cleanup()
    del app


def test_large_render_warning_asks_once_per_selection(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Column, Schema, Table

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    n = app_module.RENDER_WARN_LIMIT + 5  # over the warn threshold
    tables = [
        Table("dbo", f"T{i}", [Column("dbo", f"T{i}", 1, "Id", "int", is_primary_key=True)])
        for i in range(n)
    ]
    window._schema = Schema(tables=tables, relationships=[])
    window._selector.set_tables([t.name for t in tables])
    window._selector.check_all()
    # Don't actually render (keep the test fast/headless-safe).
    monkeypatch.setattr(window._diagram_view, "set_diagram", lambda *a, **k: None)

    calls = {"n": 0}

    def _q(*a, **k):
        calls["n"] += 1
        return app_module.QMessageBox.Yes

    monkeypatch.setattr(app_module.QMessageBox, "question", _q)

    window._render_selection()
    window._render_selection()  # same big selection → must not re-ask
    assert calls["n"] == 1

    # Changing the selection (still over the limit) asks again.
    window._selector.set_selected_tables([t.name for t in tables[:-1]])
    window._render_selection()
    assert calls["n"] == 2

    window._diagram_view.cleanup()
    del app


def test_empty_load_reports_no_table_data():
    from xsltomermaid.excel_to_mermaid import Schema

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    # A file that parsed but produced no tables (no row had TableName+ColumnName).
    window._apply_loaded("weird.xlsx", [{"Foo": "bar"}], Schema(tables=[], relationships=[]), "")
    assert "no table/column data" in window._status.text().lower()

    window._diagram_view.cleanup()
    del app


def _window_with_schema(tables, rels):
    """A MainWindow with an in-memory schema loaded (no file, no render)."""
    from xsltomermaid.excel_to_mermaid import Schema, Table

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._schema = Schema(tables=[Table("", n) for n in tables], relationships=rels)
    window._selector.set_tables(tables)
    return app, window


def _diamond():
    """A→B, A→C, B→D, C→D — two equally short A→D paths."""
    from xsltomermaid.excel_to_mermaid import Relationship

    return ["A", "B", "C", "D"], [
        Relationship("A", "B", "ab"),
        Relationship("A", "C", "ac"),
        Relationship("B", "D", "bd"),
        Relationship("C", "D", "cd"),
    ]


def _abcd_chain():
    from xsltomermaid.excel_to_mermaid import Relationship

    return ["A", "B", "C", "D", "E"], [
        Relationship("A", "B", "ab"),
        Relationship("B", "C", "bc"),
        Relationship("C", "D", "cd"),
    ]


def _set_direction(window, value):
    combo = window._selector._path_direction
    combo.setCurrentIndex(combo.findData(value))


def test_trace_path_via_stop_forces_route(monkeypatch):
    app, window = _window_with_schema(*_diamond())
    monkeypatch.setattr(window, "_render_selection", lambda: None)

    window._selector._path_from.setCurrentText("A")
    window._selector._path_to.setCurrentText("D")
    window._selector._path_via.setCurrentText("C")  # force the A-C-D branch
    window._selector._path_replace.setChecked(True)
    window._find_shortest_path()

    assert set(window._selector.selected_tables()) == {"A", "C", "D"}

    window._diagram_view.cleanup()
    del app


def test_trace_path_popup_lets_user_choose_between_ties(monkeypatch):
    app, window = _window_with_schema(*_diamond())
    monkeypatch.setattr(window, "_render_selection", lambda: None)

    window._selector._path_from.setCurrentText("A")
    window._selector._path_to.setCurrentText("D")
    window._selector._path_replace.setChecked(True)

    seen = {}

    def _fake_get_item(_parent, _title, _label, items, _index, _editable):
        seen["items"] = list(items)
        return (items[0], True)  # sorted → "A → B → D"

    monkeypatch.setattr(app_module.QInputDialog, "getItem", _fake_get_item)
    window._find_shortest_path()

    assert seen["items"] == ["A → B → D", "A → C → D"]
    assert set(window._selector.selected_tables()) == {"A", "B", "D"}

    window._diagram_view.cleanup()
    del app


def test_trace_path_no_directed_path_offers_direction_retry(monkeypatch):
    app, window = _window_with_schema(*_abcd_chain())
    monkeypatch.setattr(window, "_render_selection", lambda: None)

    window._selector._path_from.setCurrentText("A")
    window._selector._path_to.setCurrentText("D")
    _set_direction(window, "forward")  # child→parent: A can't reach D forwards
    window._selector._path_replace.setChecked(True)

    asked = {"count": 0}

    def _yes(*_args, **_kwargs):
        asked["count"] += 1
        return app_module.QMessageBox.Yes

    monkeypatch.setattr(app_module.QMessageBox, "question", _yes)
    window._find_shortest_path()

    # Retrying without the direction constraint finds the whole chain.
    assert asked["count"] == 1
    assert set(window._selector.selected_tables()) == {"A", "B", "C", "D"}

    window._diagram_view.cleanup()
    del app


def test_trace_path_no_path_reports_and_keeps_selection(monkeypatch):
    app, window = _window_with_schema(*_abcd_chain())  # E is isolated
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._selector.check_tables(["A"])

    window._selector._path_from.setCurrentText("A")
    window._selector._path_to.setCurrentText("E")
    window._selector._path_replace.setChecked(False)

    told = {"count": 0}
    monkeypatch.setattr(
        app_module.QMessageBox,
        "information",
        lambda *a, **k: told.__setitem__("count", told["count"] + 1),
    )
    window._find_shortest_path()

    assert told["count"] == 1
    assert set(window._selector.selected_tables()) == {"A"}  # untouched
    assert not window._selector._undo_btn.isVisibleTo(window._selector)  # no snapshot taken

    window._diagram_view.cleanup()
    del app


def _set_related_direction(window, value):
    combo = window._selector._related_direction
    combo.setCurrentIndex(combo.findData(value))


def _hub_schema(children=12):
    """One parent H referencing `children` child tables (a fan-out hub)."""
    from xsltomermaid.excel_to_mermaid import Relationship

    kids = [f"C{i}" for i in range(children)]
    rels = [Relationship("H", kid, "fk") for kid in kids]
    return ["H", *kids], rels


def test_add_related_direction_limits_neighbours(monkeypatch):
    app, window = _window_with_schema(*_diamond())
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._selector.clear_selection()
    window._selector.check_tables(["D"])

    # D references B and C (forward); nothing depends on D (reverse).
    _set_related_direction(window, "forward")
    window._add_related_tables()
    assert set(window._selector.selected_tables()) == {"D", "B", "C"}

    window._selector.clear_selection()
    window._selector.check_tables(["D"])
    _set_related_direction(window, "reverse")
    window._add_related_tables()
    assert set(window._selector.selected_tables()) == {"D"}  # nothing added

    window._diagram_view.cleanup()
    del app


def test_add_related_previews_and_can_be_declined(monkeypatch):
    tables, rels = _hub_schema(children=app_module.RELATED_WARN_COUNT + 2)
    app, window = _window_with_schema(tables, rels)
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._selector.clear_selection()
    window._selector.check_tables(["H"])
    _set_related_direction(window, "reverse")  # H's dependents = all children

    asked = {"count": 0}

    def _decline(*_args, **_kwargs):
        asked["count"] += 1
        return app_module.QMessageBox.No

    monkeypatch.setattr(app_module.QMessageBox, "question", _decline)
    window._add_related_tables()

    assert asked["count"] == 1  # a big batch prompted
    assert set(window._selector.selected_tables()) == {"H"}  # declined → unchanged
    assert not window._selector._undo_btn.isVisibleTo(window._selector)

    window._diagram_view.cleanup()
    del app


def test_add_related_accepts_and_is_undoable(monkeypatch):
    n_kids = app_module.RELATED_WARN_COUNT + 2
    tables, rels = _hub_schema(children=n_kids)
    app, window = _window_with_schema(tables, rels)
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._selector.clear_selection()
    window._selector.check_tables(["H"])
    _set_related_direction(window, "reverse")

    monkeypatch.setattr(
        app_module.QMessageBox, "question", lambda *a, **k: app_module.QMessageBox.Yes
    )
    window._add_related_tables()

    assert len(window._selector.selected_tables()) == n_kids + 1  # H + all children
    assert window._selector._undo_btn.isVisibleTo(window._selector)
    assert window._selector._undo_btn.text() == "&Undo add"

    window._selector.undo_last_change()
    assert set(window._selector.selected_tables()) == {"H"}
    assert not window._selector._undo_btn.isVisibleTo(window._selector)

    window._diagram_view.cleanup()
    del app


def test_module_import_sets_webengine_flags_for_cli_mode():
    """`--screenshot-diagram` should preconfigure WebEngine flags at import time."""
    cmd = [
        sys.executable,
        "-c",
        (
            "import os, sys; "
            "sys.argv=['main.py','sample.xlsx','--screenshot-diagram','diagram.png']; "
            "import xsltomermaid.main; "
            "print(os.environ.get('QT_QPA_PLATFORM','')); "
            "print(os.environ.get('QTWEBENGINE_DISABLE_SANDBOX','')); "
            "print(os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS','')); "
        ),
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "QT_QPA_PLATFORM" and not k.startswith("QTWEBENGINE_")
    }
    proc = subprocess.run(
        cmd,
        cwd=os.path.dirname(__file__),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line.strip() for line in proc.stdout.splitlines()]
    assert lines[:3] == [
        "offscreen",
        "1",
        "--no-sandbox --disable-gpu --in-process-gpu",
    ]


if __name__ == "__main__":
    from pathlib import Path

    with tempfile.TemporaryDirectory() as directory:
        test_window_screenshot(Path(directory))
        print("PASS  test_window_screenshot")
    with tempfile.TemporaryDirectory() as directory:
        test_diagram_screenshot(Path(directory))
        print("PASS  test_diagram_screenshot")


def test_help_menu_update_check_reports_both_outcomes(monkeypatch):
    from xsltomermaid.updates import Release

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    help_menu = next(
        a.menu() for a in window.menuBar().actions() if a.text() == "&Help"
    )
    labels = [a.text() for a in help_menu.actions()]
    assert labels == ["&Spreadsheet format", "&Keyboard shortcuts", "", "Check for &updates…", "&About"]

    shown: list[str] = []
    opened: list[str] = []
    monkeypatch.setattr(
        app_module.QMessageBox, "information", lambda *a: shown.append(a[1])
    )
    monkeypatch.setattr(
        app_module.QMessageBox, "exec", lambda box: shown.append(box.windowTitle())
    )
    monkeypatch.setattr(app_module.webbrowser, "open", opened.append)

    current = app_module.__version__
    window._on_update_found(Release(f"v{current}", f"v{current}", "https://x/same"))
    window._on_update_found(Release("v999.0.0", "v999.0.0", "https://x/new"))
    window._on_update_failed("Couldn't reach GitHub (offline).")
    assert shown == ["No updates available", "Update available", "Couldn't check for updates"]
    assert opened == []  # nothing opens unless the user clicks the button
    assert window._status.text() == "Couldn't check for updates."
    del app


# -- auto-render, stale state, undo for bulk clears --------------------------
def test_ticking_tables_auto_renders_once_after_a_pause(monkeypatch):
    from PySide6.QtTest import QTest

    app, window = _window_with_schema(*_diamond())
    calls = []
    monkeypatch.setattr(window, "_render_selection", lambda: calls.append(1))
    items = [window._selector._list.item(i) for i in range(3)]
    for item in items:  # three quick ticks…
        item.setCheckState(app_module.Qt.Checked)
    assert window._stale and calls == []
    _wait_for(lambda: bool(calls), 2000)  # …draw once, after the pause
    QTest.qWait(app_module.AUTO_RENDER_DELAY_MS + 100)
    assert calls == [1]
    window._diagram_view.cleanup()
    del app


def test_large_selection_goes_stale_instead_of_auto_rendering(monkeypatch):
    from PySide6.QtTest import QTest

    n = app_module.RENDER_WARN_LIMIT + 1
    tables, rels = _hub_schema(children=n)
    app, window = _window_with_schema(tables, rels)
    calls = []
    monkeypatch.setattr(window, "_render_selection", lambda: calls.append(1))
    window._selector._on_select_shown()  # ticks n + 1 tables
    QTest.qWait(app_module.AUTO_RENDER_DELAY_MS + 200)
    assert calls == []
    assert window._stale
    assert "Out of date" in window._render_status._text.text()
    window._diagram_view.cleanup()
    del app


def test_export_and_copy_refuse_a_stale_diagram_the_user_declined(monkeypatch):
    app, window = _window_with_schema(*_diamond())
    window._stale = True
    monkeypatch.setattr(window, "_render_selection", lambda: None)  # "declined"
    copied = []
    monkeypatch.setattr(
        app_module.QGuiApplication.clipboard(), "setText", lambda t: copied.append(t)
    )
    window.copy_mermaid()
    assert copied == []
    assert "doesn't match your ticks" in window._status.text()
    window._diagram_view.cleanup()
    del app


def test_clear_tables_is_undoable():
    app, window = _window_with_schema(*_diamond())
    window._selector.check_tables(["A", "B"])
    window._selector._on_clear()
    assert window._selector.selected_tables() == []
    assert window._selector._undo_btn.text() == "&Undo clear"
    assert window._selector._undo_btn.isVisibleTo(window._selector)
    window._selector.undo_last_change()
    assert set(window._selector.selected_tables()) == {"A", "B"}
    window._diagram_view.cleanup()
    del app


def test_column_bulk_none_is_undoable():
    from xsltomermaid.excel_to_mermaid import Column, Table

    app = QApplication.instance() or QApplication([])
    selector = app_module.ColumnSelector()
    selector.show_table(Table("dbo", "T", [
        Column("dbo", "T", 1, "Id", "int", is_primary_key=True),
        Column("dbo", "T", 2, "Name", "varchar"),
    ]))
    changes = []
    selector.changed.connect(lambda: changes.append(1))
    selector._bulk("none")
    assert selector.excluded_pairs() == {("t", "id"), ("t", "name")}
    # Always in place (so the buttons beside it don't move); says what it undoes.
    assert selector._undo_btn.text() == "Undo" and selector._undo_btn.isEnabled()
    assert selector._undo_btn.toolTip().endswith("before Tick None.")
    selector._undo_bulk()
    assert selector.excluded_pairs() == set()
    assert not selector._undo_btn.isEnabled()
    assert len(changes) == 2
    del app


def test_export_format_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv("XSLTOMERMAID_SETTINGS", str(tmp_path / "s.ini"))
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    assert window._export_kind == "png"  # default
    window.set_export_format("svg")
    assert window._export_btn.text() == "&Export SVG…"
    window._diagram_view.cleanup()
    again = app_module.MainWindow()
    assert again._export_kind == "svg"
    again._diagram_view.cleanup()
    del app


def test_preview_in_browser_works_offline(tmp_path, monkeypatch):
    app, window = _window_with_schema(*_diamond())
    window._mermaid_text = "erDiagram\n    A ||--o{ B : \"ab\"\n"
    opened = []
    monkeypatch.setattr(app_module.webbrowser, "open", opened.append)
    window.preview_browser()
    from pathlib import Path
    from urllib.parse import urlparse
    from urllib.request import url2pathname

    # url2pathname handles both file:///C:/… (Windows) and file:///tmp/… (CI).
    page = Path(url2pathname(urlparse(opened[0]).path))
    html_text = page.read_text(encoding="utf-8")
    assert '<script src="mermaid.min.js">' in html_text
    assert "cdn.jsdelivr" not in html_text
    assert (page.parent / "mermaid.min.js").stat().st_size > 100_000
    window._diagram_view.cleanup()
    del app


# -- session memory, recent files, ticked-only filter, empty state -----------
def _fresh_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XSLTOMERMAID_SETTINGS", str(tmp_path / "settings.ini"))


def test_diagram_options_survive_a_restart(tmp_path, monkeypatch):
    _fresh_settings(tmp_path, monkeypatch)
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    bar = window._options_bar
    bar._orientation.setCurrentIndex(1)  # Top → Bottom
    bar._keys_only.setChecked(True)
    bar._label_backgrounds.setChecked(False)
    bar._font.setValue(16)
    bar._more.setChecked(True)
    window.close()
    window._diagram_view.cleanup()

    again = app_module.MainWindow()
    bar = again._options_bar
    assert bar.diagram_options().layout_direction == "TB"
    assert bar.diagram_options().keys_only
    assert not bar.render_style().label_backgrounds
    assert bar.render_style().font_size == 16
    assert bar._more.isChecked() and bar._more_box.isVisibleTo(bar)
    again._diagram_view.cleanup()
    del app


def test_project_saves_and_restores_the_workbook_and_workspace(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    bar = window._options_bar

    window._selector.clear_selection()
    window._selector.check_tables(["Customer", "Order"])
    window._focus_table("Customer")
    window.show_details(window._columns)
    email = next(
        row for row in window._columns._rows() if row.text(0) == "Email"
    )
    email.setCheckState(0, app_module.Qt.Unchecked)
    bar._orientation.setCurrentIndex(bar._orientation.findData("TB"))
    bar._theme.setCurrentIndex(bar._theme.findData("monadelphous"))
    bar._background.setCurrentIndex(bar._background.findData("#ffffff"))
    bar._font.setValue(14)
    bar._show_comments.setChecked(False)
    moved = {"rel1": [15.0, 4.0, -2.0]}
    window._diagram_view.set_label_edits(moved)
    window._selector._filter.setText("cust")
    window._selector._run_search()
    window._selector._ticked_only.setChecked(True)
    app.processEvents()

    project_path = tmp_path / "workspace.xsmproj"
    assert window._write_project(str(project_path))
    assert window._project_path == str(project_path)
    assert window.windowTitle().startswith("workspace")

    # Reopen the same project without the workbook already loaded.
    window.close_file()
    assert window.open_project(str(project_path))
    assert _wait_for(lambda: window._project_path == str(project_path), 30000)

    assert set(window._selector.selected_tables()) == {"Customer", "Order"}
    assert ("customer", "email") in window._columns.excluded_pairs()
    assert window._columns.current_table() == "Customer"
    assert not window._tabs.isHidden() and window._tabs.currentWidget() is window._columns
    assert bar.render_style().theme == "monadelphous"
    assert bar.render_style().background == "#ffffff"
    assert bar.diagram_options().layout_direction == "TB"
    assert bar.render_style().font_size == 14
    assert not bar.diagram_options().show_comments
    assert window._diagram_view.label_edits() == moved
    assert window._selector._filter.text() == "cust"
    assert window._selector._ticked_only.isChecked()
    assert window._source_path == str(sample)
    assert window._project_path == str(project_path)

    window._diagram_view.cleanup()
    del app


def test_project_tracks_unsaved_changes_in_the_title(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    project_path = tmp_path / "workspace.xsmproj"

    assert window._write_project(str(project_path))
    assert not window._project_dirty
    assert "*" not in window.windowTitle()

    window._options_bar._font.setValue(15)
    assert window._project_dirty
    assert window.windowTitle().startswith("workspace*")

    assert window._write_project(str(project_path))
    assert not window._project_dirty and "*" not in window.windowTitle()

    window.close_file()
    window._diagram_view.cleanup()
    del app


def test_recent_files_are_remembered_newest_first(tmp_path, monkeypatch):
    _fresh_settings(tmp_path, monkeypatch)
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    _ensure_sample(str(a))
    _ensure_sample(str(b))
    window.load_file(str(a))
    window.load_file(str(b))
    window.load_file(str(a))
    assert window.recent_files() == [str(a), str(b)]
    window._rebuild_recent_menu()
    labels = [x.text() for x in window._recent_menu.actions() if x.text()]
    assert labels[:2] == ["&1  a.xlsx", "&2  b.xlsx"]

    # A vanished file is dropped from the list when picked.
    os.remove(b)
    monkeypatch.setattr(app_module.QMessageBox, "information", lambda *a, **k: None)
    window._open_recent(str(b))
    assert window.recent_files() == [str(a)]
    window._diagram_view.cleanup()
    del app


def test_start_screen_lists_recent_files_beside_the_drop_area(tmp_path, monkeypatch):
    """Before a file is loaded the top bar is split: the drop area, and the
    recent files (one click to open), which hide once a file is in."""
    from PySide6.QtCore import Qt

    _fresh_settings(tmp_path, monkeypatch)
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.resize(1200, 800)
    window.show()
    panel = window._recent_panel
    assert panel.files() == [] and panel._empty.isVisibleTo(panel)

    a, b = tmp_path / "one" / "a.xlsx", tmp_path / "two" / "a.xlsx"  # same name
    for path in (a, b):
        path.parent.mkdir()
        _ensure_sample(str(path))
        window._remember_recent(str(path))
    assert panel.files() == [str(b), str(a)]  # newest first, refreshed as remembered
    assert not panel._empty.isVisibleTo(panel)
    folders = [panel._tree.topLevelItem(i).text(1) for i in range(2)]
    assert folders == [str(b.parent), str(a.parent)]  # the folder tells them apart
    # Side by side, sharing the bar's width.
    assert abs(panel.width() - window._drop.width()) <= 2
    assert panel.geometry().top() == window._drop.geometry().top()

    opened = []
    monkeypatch.setattr(window, "load_file_async", opened.append)
    item = panel._tree.topLevelItem(1)
    panel._tree.itemClicked.emit(item, 0)  # a click
    panel._tree.setCurrentItem(panel._tree.topLevelItem(0))
    from PySide6.QtTest import QTest

    QTest.keyClick(panel._tree, Qt.Key_Return)  # or the keyboard
    assert opened == [str(a), str(b)]

    # A vanished file is dropped from the panel as well as the menu.
    os.remove(a)
    monkeypatch.setattr(app_module.QMessageBox, "information", lambda *x, **k: None)
    panel._tree.itemClicked.emit(panel._tree.topLevelItem(1), 0)
    assert panel.files() == [str(b)]

    monkeypatch.undo()  # load for real: the panel makes way for the file chip
    _fresh_settings(tmp_path, monkeypatch)
    window.load_file(str(b))
    assert not panel.isVisibleTo(window)
    window._clear_recent()
    assert panel.files() == []
    window._diagram_view.cleanup()
    del app


def _start_screen_state(window):
    """What a user sees of the window, for comparing against a fresh one."""
    sel = window._selector
    bar = window._options_bar
    return {
        "drop": (window._drop.text(), window._drop._compact),
        "recent shown": window._recent_panel.isVisibleTo(window),
        "onboarding shown": window._onboard.isVisibleTo(window),
        "status": window._status.text(),
        "tables listed": sel._list.count(),
        "list title": sel._title.text(),
        "list count": sel._count.text(),
        "draw button": sel._render_btn.text(),
        # Switched on or off, whether or not the diagram's strip is up.
        "chips shown": [
            not chip.isHidden()
            for chip in (bar._audit_chip, bar._system_chip, bar._keys_chip)
        ],
        "list ready": sel._filter.isEnabled(),
        "filter text": sel._filter.text(),
        "map drawn": window._map_view.schema_map() is not None,
        "on the map": window.map_visible(),
        "buttons": [b.isEnabled() for b in window._action_buttons],
        "menu items": [a.isEnabled() for a in window._schema_actions],
        "close enabled": window._close_action.isEnabled(),
        "back/forward": (window._back_action.isEnabled(), window._forward_action.isEnabled()),
        "mermaid": window._mermaid_view.toPlainText(),
        "sql": window._sql_tab.text(),
        "data view": window._table_stack.currentWidget() is window._table_empty,
        "data rows": window._table_model.rowCount(),
        "export enabled": window._export_btn.isEnabled(),
    }


def test_file_close_returns_to_the_start_screen(tmp_path, monkeypatch):
    """File → Close (Ctrl+W) puts the schema away: the window looks as it
    did when the app opened, and another file loads normally after it."""
    from PySide6.QtGui import QKeySequence

    _fresh_settings(tmp_path, monkeypatch)
    app = QApplication.instance() or QApplication([])
    fresh = app_module.MainWindow()
    fresh.resize(1200, 800)
    fresh.show()
    start = _start_screen_state(fresh)
    assert not start["close enabled"]  # nothing to close yet
    fresh._diagram_view.cleanup()

    window = app_module.MainWindow()
    window.resize(1200, 800)
    window.show()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    # Use the file a little: a table focused, the map, the Data view filled.
    window._focus_table("Customer")
    window.show_map(True)
    window._map_view.select(["Customer"])
    window.show_details(window._table_stack)
    # As a Dynamics export does: audit links hidden, with their chip showing.
    window._options_bar._hide_audit.setChecked(True)
    window._options_bar.set_audit_share(0.74)
    assert not window._options_bar._audit_chip.isHidden()
    assert window._selector._title.text() != "Tables"  # "Tables (n)"
    assert window._close_action.isEnabled()
    assert window._close_action.shortcut() == QKeySequence("Ctrl+W")
    assert window._close_action.text().replace("&", "") == "Close"

    window._close_action.trigger()
    assert window._schema is None
    assert _start_screen_state(window) == start
    assert window._recent_panel.files() == [str(sample)]  # and it's one click away

    window.load_file(str(sample))  # a file loads as usual after a close
    assert window._schema is not None and window._drop._compact
    assert window._mermaid_view.toPlainText()
    window._diagram_view.cleanup()
    del app


def test_a_file_with_no_tables_can_still_be_closed(tmp_path, monkeypatch):
    from openpyxl import Workbook

    _fresh_settings(tmp_path, monkeypatch)
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    empty = tmp_path / "empty.xlsx"
    book = Workbook()
    book.active.append(["TableName", "ColumnName"])  # headers, no rows
    book.save(empty)
    window.load_file(str(empty))
    assert window._schema is not None and window._close_action.isEnabled()
    window.close_file()
    assert window._schema is None and not window._close_action.isEnabled()
    window._diagram_view.cleanup()
    del app


def test_ticked_only_filter_shows_just_the_selection():
    app, window = _window_with_schema(*_diamond())
    sel = window._selector
    sel.set_ready(True)
    sel.check_tables(["B", "D"])
    sel._ticked_only.setChecked(True)
    shown = [i.text() for i in sel._items() if not i.isHidden()]
    assert shown == ["B", "D"]
    sel._filter.setText("d")  # combines with the text filter
    assert [i.text() for i in sel._items() if not i.isHidden()] == ["D"]
    window._diagram_view.cleanup()
    del app


def test_extracted_data_tab_explains_the_format_until_a_file_loads(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    assert window._table_stack.currentWidget() is window._table_empty
    assert "ForeignKeyReference" in window._table_empty.text()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    assert window._table_stack.currentWidget() is window._table
    window._diagram_view.cleanup()
    del app


def test_sql_tab_follows_the_diagram_and_its_options(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    sql = window._sql_tab.text()
    assert sql.startswith("SELECT TOP (100)") and "JOIN" in sql
    tabs = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert tabs == [
        "Tables", "Columns", "Links", "Mermaid", "SQL", "FetchXML", "Data"
    ]  # raw rows last

    window._sql_tab.root.setCurrentText("OrderLine")
    window._sql_tab.join.setCurrentIndex(window._sql_tab.join.findData("LEFT"))
    window._sql_tab.top.setValue(0)
    sql = window._sql_tab.text()
    assert sql.startswith("SELECT\n") and "FROM dbo.OrderLine" in sql and "LEFT JOIN" in sql
    window._sql_tab.quote_all.setChecked(True)  # every name bracketed
    assert "FROM [dbo].[OrderLine]" in window._sql_tab.text()
    window._sql_tab.quote_all.setChecked(False)

    copied = []
    monkeypatch.setattr(app_module.QGuiApplication.clipboard(), "setText", copied.append)
    window.copy_sql()
    assert copied == [sql]
    window._diagram_view.cleanup()
    del app


def test_fetchxml_tab_follows_the_diagram_and_its_options(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    xml = window._fetchxml_tab.text()
    assert xml.startswith('<fetch top="100">') and "<entity" in xml
    assert '<link-entity name="Order"' in xml

    window._fetchxml_tab.root.setCurrentText("OrderLine")
    window._fetchxml_tab.join.setCurrentIndex(window._fetchxml_tab.join.findData("LEFT"))
    window._fetchxml_tab.top.setValue(0)
    xml = window._fetchxml_tab.text()
    assert xml.startswith("<fetch>\n") and 'name="OrderLine"' in xml
    assert 'link-type="outer"' in xml
    window._fetchxml_tab.top.setValue(5000)
    assert window._fetchxml_tab.top.maximum() == 5000
    window._fetchxml_tab.active.setChecked(True)  # samples have no statecode
    assert "Active records only: no statecode column" in window._fetchxml_tab.text()

    copied = []
    monkeypatch.setattr(app_module.QGuiApplication.clipboard(), "setText", copied.append)
    window.copy_fetchxml()
    assert copied == [window._fetchxml_tab.text()]
    assert window._status.text() == "FetchXML query copied to clipboard."
    window._diagram_view.cleanup()
    del app


def _mnemonic(text: str) -> str | None:
    """The Alt+letter in a Qt label ("Ticked onl&y" → "y"); "&&" is a literal &."""
    i = 0
    while True:
        i = text.find("&", i)
        if i < 0 or i + 1 >= len(text):
            return None
        if text[i + 1] == "&":
            i += 2
            continue
        return text[i + 1].lower()


def test_alt_key_mnemonics_are_unique_on_every_tab(tmp_path):
    """Two controls on screen with the same Alt+letter make Qt cycle focus
    instead of activating either, so every visible letter must be unique."""
    from PySide6.QtWidgets import QAbstractButton, QLabel

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    window.show()
    window._options_bar._more.setChecked(True)
    window._selector._path_toggle.setChecked(True)
    window.set_details_visible(True)
    menu_letters = {_mnemonic(a.text()) for a in window.menuBar().actions()}

    for index in range(window._tabs.count() * 2):
        window.show_map(index >= window._tabs.count())  # with the diagram, then the map
        window._tabs.setCurrentIndex(index % window._tabs.count())
        app.processEvents()
        seen: dict[str, str] = {letter: "menu bar" for letter in menu_letters if letter}
        for widget in window.findChildren(QAbstractButton) + window.findChildren(QLabel):
            if not widget.isVisible():
                continue
            if isinstance(widget, QLabel) and widget.buddy() is None:
                continue  # a plain label's & is just text
            letter = _mnemonic(widget.text())
            if letter is None:
                continue
            tab = window._tabs.tabText(index % window._tabs.count())
            assert letter not in seen, (
                f"Alt+{letter.upper()} on the {tab!r} tab is used by both "
                f"{seen[letter]!r} and {widget.text()!r}"
            )
            seen[letter] = widget.text()

    for menu_action in window.menuBar().actions():
        letters = [_mnemonic(a.text()) for a in menu_action.menu().actions() if a.text()]
        letters = [x for x in letters if x]
        assert len(letters) == len(set(letters)), f"duplicate mnemonic in {menu_action.text()}"
    window._diagram_view.cleanup()
    del app


# -- export: own background, names, enablement --------------------------------
def test_export_style_relights_a_dark_view_for_paper():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    bar = window._options_bar
    bar._theme.setCurrentIndex(bar._theme.findData("dark"))
    bar._background.setCurrentIndex(bar._background.findData("#1c1d33"))

    def pick(key):
        next(a for a in window._export_bg_group.actions() if a.data() == key).trigger()

    assert window.export_background() == "white"  # the default
    style = window._export_style()
    assert (style.theme, style.background) == ("default", "#ffffff")
    pick("transparent")
    assert window._export_style().background == "transparent"
    pick("match")
    assert window._export_style() == bar.render_style()
    # A dark brand diagram is re-lit to its light brand theme for paper.
    bar._theme.setCurrentIndex(bar._theme.findData("monadelphous_dark"))
    pick("white")
    assert window._export_style().theme == "monadelphous"
    window._diagram_view.cleanup()
    del app


def test_export_is_disabled_until_tables_are_ticked(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    assert window._export_btn.isEnabled()
    window._selector._on_clear()
    window._render_selection()
    assert not window._export_btn.isEnabled()
    assert not window._preview_btn.isEnabled()
    assert "Tick some tables" in window._export_btn.toolTip()
    window._diagram_view.cleanup()
    del app


def test_save_dialog_defaults_to_the_spreadsheet_name_and_last_folder(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._loaded_name = "orders_schema.xlsx"
    asked = []
    out_dir = tmp_path / "exports"
    out_dir.mkdir()

    def fake_dialog(_parent, _title, default, _filter):
        asked.append(default)
        return str(out_dir / "picked.png"), ""

    monkeypatch.setattr(app_module.QFileDialog, "getSaveFileName", fake_dialog)
    window._save_path("t", ".png", "PNG (*.png)")
    window._save_path("t", ".svg", "SVG (*.svg)")
    assert asked[0] == "orders_schema.png"
    assert asked[1] == os.path.join(str(out_dir), "orders_schema.svg")
    window._diagram_view.cleanup()
    del app


def test_white_export_of_a_dark_diagram_uses_light_colours(tmp_path, monkeypatch):
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    bar = window._options_bar
    bar._theme.setCurrentIndex(bar._theme.findData("dark"))
    bar._background.setCurrentIndex(bar._background.findData("#1c1d33"))
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    out = tmp_path / "out.svg"
    monkeypatch.setattr(
        app_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), "")
    )
    window.set_export_format("svg")
    window.export_diagram()
    svg = out.read_text(encoding="utf-8").lower()
    assert "#eef1f5" in svg or "rgb(238, 241, 245)" in svg  # the app's light theme box fill
    assert "Show in folder" in window._status.text()
    assert bar.render_style().theme == "dark"  # the view itself is untouched
    window._diagram_view.cleanup()
    del app



def test_details_panel_starts_closed_and_opens_on_a_view():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show()
    assert not window._tabs.isVisible()  # closed by default: the canvas gets the width
    assert window._diagram_tab.isVisible()
    window.show_details(window._sql_tab)
    assert window._tabs.isVisible() and window._tabs.currentWidget() is window._sql_tab
    assert window._details_btn.isChecked() and window._details_action.isChecked()
    window._details_action.trigger()  # Ctrl+I closes it again
    assert not window._tabs.isVisible() and not window._details_btn.isChecked()
    window._diagram_view.cleanup()
    del app


def test_details_panel_state_is_remembered():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show_details(window._sql_tab)
    window.close()
    window._diagram_view.cleanup()
    again = app_module.MainWindow()
    again.show()
    assert again._tabs.isVisible() and again._tabs.currentWidget() is again._sql_tab
    again._diagram_view.cleanup()
    del app


# -- diagram ↔ list selection --------------------------------------------------
def test_entity_group_ids_parse_back_to_table_ids():
    from xsltomermaid.diagram_view import entity_id_from_group

    assert entity_id_from_group("erGraph1-entity-Customer-0") == "Customer"
    assert entity_id_from_group(
        "erGraph12-entity-msdyn_resourcerequirement-3"
    ) == "msdyn_resourcerequirement"
    assert entity_id_from_group("") is None
    assert entity_id_from_group("node-1") is None


def test_clicking_a_table_in_the_diagram_selects_it(tmp_path):
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    view = window._diagram_view
    assert _wait_for(lambda: view._shell_loaded, 20000)
    view.current_svg()  # wait for Mermaid to finish drawing

    def click(kind):
        view._view.page().runJavaScript(
            "var g=document.querySelector('#container g.node[id*=\"-entity-OrderLine-\"]');"
            f"g.dispatchEvent(new MouseEvent('{kind}', {{bubbles: true}}));"
        )

    click("click")
    assert _wait_for(lambda: window._selector._list.currentItem() is not None
                     and window._selector._list.currentItem().text() == "OrderLine", 5000)
    assert window._columns.current_table() == "OrderLine"
    assert not window._tabs.isVisible()  # single click doesn't open the panel
    click("dblclick")
    assert _wait_for(lambda: window._tabs.isVisible(), 5000)
    assert window._tabs.currentWidget() is window._columns
    assert window._relations.current_table() == "OrderLine"
    window._diagram_view.cleanup()
    del app


def test_highlighting_a_list_row_highlights_the_drawn_table(monkeypatch):
    app, window = _window_with_schema(*_diamond())
    window._entity_to_table = {"A": "A", "B": "B"}
    seen = []
    monkeypatch.setattr(window._diagram_view, "highlight_entity", seen.append)
    window._selector.set_ready(True)
    window._selector._list.setCurrentRow(1)  # "B"
    window._selector._list.setCurrentRow(3)  # "D", not drawn
    assert seen == ["B", ""]
    window._diagram_view.cleanup()
    del app



# -- the Details panel: Tables, Columns and Relationships ------------------------
def _audit_rows():
    from tests_rows import row  # noqa: F401  (placeholder, replaced below)


def _inspector_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    return app, window


def test_orientation_reaches_the_generated_mermaid(tmp_path):
    app, window = _inspector_window(tmp_path)
    bar = window._options_bar

    # Mermaid 12 needs a direction statement; the er.layoutDirection config
    # alone leaves every orientation drawn the same way.
    assert window._mermaid_text.splitlines()[1].strip() == "direction LR"
    bar._orientation.setCurrentIndex(bar._orientation.findData("RL"))
    assert window._mermaid_text.splitlines()[1].strip() == "direction RL"
    assert "direction RL" in window._mermaid_view.toPlainText()

    window._diagram_view.cleanup()
    del app


def test_relationship_label_backgrounds_can_be_turned_off():
    from xsltomermaid.excel_to_mermaid import Column, Relationship, Schema, Table

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    tables = [
        Table("dbo", "A", [
            Column("dbo", "A", 1, "id", "int", is_primary_key=True),
            Column("dbo", "A", 2, "b_id", "int",
                   foreign_key_reference="dbo.B.id"),
        ]),
        Table("dbo", "B", [
            Column("dbo", "B", 1, "id", "int", is_primary_key=True),
        ]),
    ]
    rels = [Relationship("B", "A", "b_id", ("b_id",), ("id",))]
    window._apply_loaded("x.xlsx", [], Schema(tables, rels), "")
    if not window._diagram_view.available:
        pytest.skip("PySide6 WebEngine not available")
    bar = window._options_bar

    def edge_backgrounds(svg):
        root = ET.fromstring(svg)
        found = []
        for group in root.iter():
            if group.tag.rsplit("}", 1)[-1] != "g":
                continue
            if "edgeLabel" not in (group.get("class") or "").split():
                continue
            found += [
                r for r in group.iter()
                if r.tag.rsplit("}", 1)[-1] == "rect"
                and "background" in (r.get("class") or "").split()
            ]
        return found

    svg = window._diagram_view.current_svg()
    assert edge_backgrounds(svg)  # on by default
    bar._label_backgrounds.setChecked(False)  # re-renders
    svg = window._diagram_view.current_svg()
    assert not edge_backgrounds(svg)
    assert 'class="edgeLabel"' in svg  # the label itself stays
    bar._label_backgrounds.setChecked(True)
    svg = window._diagram_view.current_svg()
    assert edge_backgrounds(svg)

    window._diagram_view.cleanup()
    del app


def test_table_view_shows_columns_and_both_directions_of_links(tmp_path):
    app, window = _inspector_window(tmp_path)
    window._selector.clear_selection()
    window._selector.check_tables(["Order"])
    window._render_selection()
    window._focus_table("Order")
    ins = window._relations
    assert ins.current_table() == "Order"
    assert window._columns._tree.topLevelItemCount() == 4
    groups = [ins._links.topLevelItem(i) for i in range(ins._links.topLevelItemCount())]
    assert [g.text(0) for g in groups] == [
        "Has foreign keys to (1 table)", "Targeted by foreign keys from (1 table)"]
    out_row, in_row = groups[0].child(0), groups[1].child(0)
    assert (out_row.text(0), out_row.text(1)) == ("Customer  ·  CustomerID", "Add")
    assert out_row.data(0, app_module.Qt.UserRole) == "Customer"
    assert (in_row.text(0), in_row.text(1)) == ("OrderLine  ·  OrderID", "Add")
    window._diagram_view.cleanup()
    del app


def test_table_view_counts_match_the_diagram_under_keys_only(tmp_path):
    app, window = _inspector_window(tmp_path)
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])
    window._render_selection()
    window._focus_table("Customer")
    cols = window._columns
    total = cols._tree.topLevelItemCount()
    assert cols._meta.text() == f"{total} of {total} columns drawn"
    window._options_bar._keys_only.setChecked(True)  # re-renders
    assert cols._meta.text() == (
        f"1 of {total} columns drawn · {total - 1} ticked but hidden by Keys only (greyed)"
    )
    # The key is drawn; the others stay ticked, but greyed with the reason.
    rows = cols._rows()
    assert rows[0].text(0) == "CustomerID" and not rows[0].toolTip(0)
    hidden = rows[1:]
    assert all(r.toolTip(0).startswith("Ticked, but Keys only") for r in hidden)
    assert all(r.checkState(0) == app_module.Qt.Checked for r in hidden)
    # The Tables view counts the drawn columns too.
    tables = window._tables_view._rows()
    assert [(r.text(0), r.text(1)) for r in tables] == [("Customer", f"1 of {total}")]
    assert "hidden by Keys only" in window._mermaid_text
    window._diagram_view.cleanup()
    del app


def test_table_view_add_ticks_the_table_and_can_be_undone(tmp_path, monkeypatch):
    app, window = _inspector_window(tmp_path)
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._selector.clear_selection()
    window._selector.check_tables(["Order"])
    window._focus_table("Order")
    window._relations.add_requested.emit(["Customer"])
    assert set(window._selector.selected_tables()) == {"Order", "Customer"}
    assert window._selector._undo_btn.text() == "&Undo add"
    window._selector.undo_last_change()
    assert window._selector.selected_tables() == ["Order"]
    window._diagram_view.cleanup()
    del app


def test_table_view_column_ticks_change_the_diagram_columns(tmp_path):
    app, window = _inspector_window(tmp_path)
    window._focus_table("Customer")
    item = next(r for r in window._columns._rows() if r.text(0) == "Email")
    item.setCheckState(0, app_module.Qt.Unchecked)
    assert ("customer", "email") in window._columns.excluded_pairs()
    window._diagram_view.cleanup()
    del app


def test_table_view_folds_audit_and_system_links_like_the_map():
    from xsltomermaid.excel_to_mermaid import Column, Relationship

    app, window = _window_with_schema(["systemuser", "a", "b"], [
        Relationship("systemuser", "a", "createdby", ("createdby",), ("systemuserid",)),
        Relationship("systemuser", "b", "modifiedby", ("modifiedby",), ("systemuserid",)),
        Relationship("systemuser", "b", "approver", ("approver",), ("systemuserid",)),
        # A system link: the map, diagram and counts hide it, so it folds too.
        Relationship("systemuser", "a", "organizationid", ("organizationid",), ("systemuserid",)),
    ])
    window._schema.tables[0].columns.append(Column("", "systemuser", 1, "systemuserid", "guid"))
    window._focus_table("systemuser")
    group = window._relations._links.topLevelItem(1)  # Targeted by foreign keys from
    assert group.text(0) == "Targeted by foreign keys from (1 table)"  # audit links apart
    assert group.child(0).text(0) == "b  ·  approver"
    assert window._relations._meta.text().endswith("3 audit and system links folded below")
    folded = group.child(1)
    # 3 audit links from 2 tables: a row per table.
    assert folded.text(0) == "Audit and system links (2 tables)" and not folded.isExpanded()
    window._diagram_view.cleanup()
    del app


def test_tables_view_lists_the_diagram_and_opens_a_tables_columns(tmp_path):
    app, window = _inspector_window(tmp_path)
    tabs = window._tabs
    columns, relations = tabs.indexOf(window._columns), tabs.indexOf(window._relations)
    window._focus_table("")
    # Nothing selected: Columns and Links stay open, and say how to pick a table.
    assert tabs.isTabEnabled(columns) and tabs.isTabEnabled(relations)
    assert window._columns._empty.isVisibleTo(window._columns)
    assert window._relations._empty.text().startswith("Select a table")
    window._selector.clear_selection()
    window._selector.check_tables(["Order", "Customer"])
    window._render_selection()
    view = window._tables_view
    rows = {r.text(0): r for r in view._rows()}
    assert set(rows) == {"Order", "Customer"} and rows["Order"].text(3) == "Columns ›"
    assert rows["Order"].text(2) == "↗1 ↙1"  # the table list's link counts
    assert [view._tree.headerItem().text(i) for i in range(4)] == [
        "Table", "Columns drawn", "Links", "Open"]
    view._tree.itemClicked.emit(rows["Order"], view._OPEN)  # the Columns action
    assert window._columns.current_table() == "Order"
    assert not tabs.isHidden() and tabs.currentWidget() is window._columns
    assert tabs.isTabEnabled(columns) and tabs.isTabEnabled(relations)
    assert window._selector._list.currentItem().text() == "Order"  # selected everywhere
    view._tree.setCurrentItem(rows["Customer"])  # a plain click selects it
    assert window._columns.current_table() == "Customer"
    window._focus_table("OrderLine")  # not drawn: no row highlighted
    assert view.current_table() == ""
    window._diagram_view.cleanup()
    del app


def test_relationships_view_adds_tables_linked_through_another(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Relationship
    from xsltomermaid.relationships_view import extended_relations

    tables, rels = _diamond()
    app, window = _window_with_schema(tables + ["E", "lonely"], rels + [Relationship("E", "D", "ed")])
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    assert {via: [t for t, _r in rows] for via, rows in extended_relations(rels, "A").items()} == {
        "B": ["D"], "C": ["D"],
    }
    view = window._relations
    window._focus_table("A")
    assert not view._extended.isChecked()  # immediate links only, by default
    groups = [view._links.topLevelItem(i).text(0) for i in range(view._links.topLevelItemCount())]
    assert groups == ["Has foreign keys to (0 tables)", "Targeted by foreign keys from (2 tables)"]
    view._extended.setChecked(True)
    extended = view._links.topLevelItem(2)
    assert extended.text(0) == "Through another table (1 table)"
    # "via" is for columns; tables in between are "through".
    assert [extended.child(i).text(0) for i in range(extended.childCount())] == [
        "through B (1)", "through C (1)"]
    assert view._meta.text().endswith("1 more through another table")
    row = extended.child(0).child(0)
    assert row.text(0) == "D  ·  bd" and row.text(1) == "Add"
    window._selector.clear_selection()
    view._links.itemClicked.emit(row, view._ADD_COL)  # adds D and the table between
    assert set(window._selector.selected_tables()) == {"B", "D"}
    window._focus_table("lonely")
    assert view._links.isHidden() and "has no relationships" in view._empty.text()
    assert window._tabs.isTabEnabled(window._tabs.indexOf(view))  # enabled, with the message
    window._diagram_view.cleanup()
    del app


def test_links_count_like_the_list_list_self_links_once_and_take_space_and_a_filter():
    from PySide6.QtGui import QKeyEvent

    from xsltomermaid.excel_to_mermaid import Relationship
    from xsltomermaid.schema_map import link_counts

    rels = [
        Relationship("account", "account", "parentaccountid", ("parentaccountid",), ("accountid",)),
        Relationship("account", "account", "masterid", ("masterid",), ("accountid",)),
        Relationship("contact", "account", "primarycontactid", ("primarycontactid",), ("contactid",)),
        Relationship("account", "contact", "parentcustomerid", ("parentcustomerid",), ("accountid",)),
        Relationship("account", "opportunity", "customerid", ("customerid",), ("accountid",)),
        Relationship("systemuser", "account", "createdby", ("createdby",), ("systemuserid",)),
    ]
    app, window = _window_with_schema(["account", "contact", "opportunity", "systemuser"], rels)
    added = []
    window._relations.add_requested.connect(added.append)
    window._focus_table("account")
    view = window._relations
    out, in_ = link_counts(window._schema)["account"]
    assert (out, in_) == (3, 2)
    # The same numbers as the table list, as foreign keys and as tables.
    assert view._meta.text() == (
        "↗ 3 foreign keys to 2 tables · ↙ 2 from 2 tables · 1 audit and system links folded below"
    )
    outgoing = view._links.topLevelItem(0)
    texts = [outgoing.child(i).text(0) for i in range(outgoing.childCount())]
    # One row per table, its keys inline; expanded, one per key (each tints its join).
    assert texts[0] == "account (itself)  ·  masterid, parentaccountid"
    itself = outgoing.child(0)
    assert [itself.child(i).text(0) for i in range(itself.childCount())] == [
        "masterid", "parentaccountid"]
    assert len(itself.data(0, view._ROLE_JOIN)) == 4  # both joins, both sides
    assert len(itself.child(0).data(0, view._ROLE_JOIN)) == 2
    incoming = view._links.topLevelItem(1)
    assert incoming.text(0) == "Targeted by foreign keys from (2 tables)"
    assert all("itself" not in incoming.child(i).text(0) for i in range(incoming.childCount()))
    # Space on the tree adds the current row's table (the tree used to swallow it).
    tree = view._links
    tree.setCurrentItem(incoming.child(0))
    tree.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, app_module.Qt.Key_Space, app_module.Qt.NoModifier, " "))
    assert added == [["contact"]]
    # The filter matches a table or a column, and opens folded groups with a match.
    view._filter.setText("createdby")
    shown = [r for r in _visible_rows(tree)]
    assert shown == ["systemuser  ·  createdby"]
    view._filter.setText("")
    window._diagram_view.cleanup()
    del app


def _visible_rows(tree):
    rows = []

    def walk(item):
        for i in range(item.childCount()):
            child = item.child(i)
            if child.isHidden():
                continue
            if child.childCount():
                walk(child)
            elif child.data(0, app_module.Qt.UserRole):
                rows.append(child.text(0))

    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        if not top.isHidden():
            walk(top)
    return rows


def test_a_move_and_back_is_not_a_dragged_order_and_types_give_names_room():
    from PySide6.QtGui import QKeyEvent

    from xsltomermaid.excel_to_mermaid import Column, Table

    app = QApplication.instance() or QApplication([])
    table = Table("dbo", "T", [
        Column("dbo", "T", 1, "preferredcontactmethodcode", "uniqueidentifier"),
        Column("dbo", "T", 2, "b", "int"),
    ])
    selector = app_module.ColumnSelector()
    selector.show_table(table)
    tree = selector._tree
    tree.setCurrentItem(tree.topLevelItem(0))
    for key in (app_module.Qt.Key_Down, app_module.Qt.Key_Up):
        tree.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, key, app_module.Qt.AltModifier))
    assert selector._sort.currentData() == "order" and selector._keys_first.isEnabled()
    # Type is capped; the full type is in its tooltip.
    fm = tree.fontMetrics()  # a fixed cap, whatever the type (fonts differ by platform)
    assert tree.columnWidth(selector._TYPE) == fm.horizontalAdvance("PK · decimal(18,2)") + 12
    assert tree.topLevelItem(0).toolTip(selector._TYPE) == "uniqueidentifier"
    selector._filter.setText("b")
    assert "Clear the filter" in selector._move_btns[0].toolTip()
    del app


def test_tables_view_shift_enter_opens_the_links(tmp_path):
    from PySide6.QtGui import QKeyEvent

    app, window = _inspector_window(tmp_path)
    window._selector.clear_selection()
    window._selector.check_tables(["Order"])
    window._render_selection()
    view = window._tables_view
    view._tree.setCurrentItem(view._rows()[0])
    asked = []
    view.relationships_requested.connect(asked.append)
    app_module.QApplication.sendEvent(
        view._tree, QKeyEvent(QKeyEvent.KeyPress, app_module.Qt.Key_Return, app_module.Qt.ShiftModifier)
    )
    assert asked == ["Order"]
    window._diagram_view.cleanup()
    del app


def test_back_and_forward_through_the_tables_shown(monkeypatch):
    from PySide6.QtGui import QKeyEvent

    app, window = _window_with_schema(*_diamond())
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    for name in ("A", "B", "D"):
        window._focus_table(name)
    back, forward = window._back_action, window._forward_action
    assert back.isEnabled() and not forward.isEnabled()
    assert back.toolTip() == "Back to B (Alt+Left)"
    # Beside the table name in Columns and Links, not in the tab bar.
    assert window._tabs.cornerWidget(app_module.Qt.TopRightCorner) is None
    from PySide6.QtWidgets import QToolButton
    buttons = window._relations.findChildren(QToolButton)
    assert any(b.defaultAction() is back for b in buttons)
    window._go_history(-1)
    assert window._columns.current_table() == "B" and forward.isEnabled()
    window._go_history(-1)
    assert window._columns.current_table() == "A" and not back.isEnabled()
    window._focus_table("C")  # a new path drops the forward steps
    assert not forward.isEnabled() and window._history == ["A", "C"]
    # In Links, Enter opens the table's columns and Shift+Enter its links,
    # as in the Tables view (the number pad's Enter too).
    window._focus_table("A")
    view = window._relations
    tree = view._links
    asked = []
    view.columns_requested.connect(lambda n: asked.append(("columns", n)))
    view.select_requested.connect(lambda n: asked.append(("links", n)))
    row = next(
        view._links.topLevelItem(g).child(i)
        for g in range(2) for i in range(view._links.topLevelItem(g).childCount())
        if view._links.topLevelItem(g).child(i).data(0, app_module.Qt.UserRole)
    )
    tree.setCurrentItem(row)
    name = row.data(0, app_module.Qt.UserRole)
    tree.itemActivated.emit(row, 0)  # opens B's columns, and shows B
    row = next(  # so pick a row in the new list
        view._links.topLevelItem(g).child(i)
        for g in range(2) for i in range(view._links.topLevelItem(g).childCount())
        if view._links.topLevelItem(g).child(i).data(0, app_module.Qt.UserRole)
    )
    tree.setCurrentItem(row)
    name2 = row.data(0, app_module.Qt.UserRole)
    tree.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, app_module.Qt.Key_Enter,
                                 app_module.Qt.ShiftModifier | app_module.Qt.KeypadModifier))
    assert asked == [("columns", name), ("links", name2)]
    window._diagram_view.cleanup()
    del app


def test_a_new_file_starts_a_new_history(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Schema, Table

    app, window = _window_with_schema(*_diamond())
    monkeypatch.setattr(window, "_render_selection", lambda: None)
    window._focus_table("A")
    window._focus_table("B")
    assert window._back_action.isEnabled()
    window._apply_loaded("other.xlsx", [], Schema([Table("", "X")], []), "")
    # Back pointed at the last file's tables, which this one doesn't have.
    assert window._history == [] and not window._back_action.isEnabled()
    window._diagram_view.cleanup()
    del app


def test_a_running_window_keeps_its_temp_folder_fresh():
    import os
    import time

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    view = window._diagram_view
    if view._workdir:  # (no folder without WebEngine)
        old = time.time() - 3 * 24 * 3600
        os.utime(view._workdir, (old, old))
        view._touch_workdir()  # the hourly timer
        assert time.time() - os.stat(view._workdir).st_mtime < 60
        assert view._keep_fresh.interval() == 3600 * 1000
    view.cleanup()
    del app


def test_details_opens_wider_than_its_minimum_and_says_open_like_more():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show()
    app.processEvents()
    assert window._details_btn.arrowType() == app_module.Qt.RightArrow  # closed, like More
    # Squeezed to its minimum: it takes room from the canvas (down to 420px),
    # but leaves a width the user chose alone. (A stand-in splitter: offscreen
    # fonts make the real one refuse any move.)
    from types import SimpleNamespace

    def widen(sizes):
        body = SimpleNamespace(sizes=lambda: list(sizes), setSizes=lambda new: sizes.__setitem__(slice(None), new))
        tabs = SimpleNamespace(minimumWidth=lambda: 300, isHidden=lambda: False)
        app_module.MainWindow._widen_details(SimpleNamespace(_body=body, _tabs=tabs))
        return sizes

    assert widen([250, 900, 300]) == [250, 840, 360]
    assert widen([250, 450, 300]) == [250, 420, 330]  # the canvas keeps 420
    assert widen([250, 700, 420]) == [250, 700, 420]  # the user's width
    window.set_details_visible(True)
    app.processEvents()
    assert window._details_btn.arrowType() == app_module.Qt.DownArrow
    labels = [a.text() for a in window.menuBar().actions()[1].menu().actions()]
    assert {"&Tables", "&Columns", "&Links", "&Mermaid", "&SQL", "Fetch&XML", "&Data"} <= set(labels)
    window._diagram_view.cleanup()
    del app


def test_columns_move_with_the_keyboard_and_hidden_ones_are_marked_beyond_colour(tmp_path):
    from PySide6.QtGui import QKeyEvent

    app, window = _inspector_window(tmp_path)
    window._selector.clear_selection()
    window._selector.check_tables(["Customer"])
    window._render_selection()
    window._focus_table("Customer")
    cols = window._columns
    tree = cols._tree
    first, second = tree.topLevelItem(0).text(0), tree.topLevelItem(1).text(0)
    tree.setCurrentItem(tree.topLevelItem(1))
    up, down = cols._move_btns
    assert up.isEnabled() and up.accessibleName() == "Move up: the selected column"
    tree.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, app_module.Qt.Key_Up, app_module.Qt.AltModifier))
    assert [tree.topLevelItem(i).text(0) for i in range(2)] == [second, first]
    assert tree.currentItem().text(0) == second and not up.isEnabled()  # at the top
    assert cols._sort.currentData() == "dragged"  # the same as a drag
    down.click()
    assert [tree.topLevelItem(i).text(0) for i in range(2)] == [first, second]
    cols._filter.setText("x")  # filtered: no moves (hidden rows would lose their place)
    assert not up.isEnabled() and not down.isEnabled()
    cols._filter.setText("")
    window._options_bar._keys_only.setChecked(True)
    hidden = [r for r in cols._rows() if r.toolTip(0).startswith("Ticked, but Keys only")]
    assert hidden and all(r.font(0).italic() for r in hidden)
    assert hidden[0].data(0, app_module.Qt.AccessibleTextRole).endswith(", hidden by Keys only")
    window._diagram_view.cleanup()
    del app


def test_a_narrow_canvas_wraps_the_options_and_scrolls_the_tabs():
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    # Wide enough for the bar's 1600 px below: once it re-lays out, the bar
    # takes the window's width, not the width it was resized to.
    window.resize(2000, 800)
    window.show()  # the bar measures its row only while it's shown
    app.processEvents()
    assert window._tabs.usesScrollButtons()  # every view reachable by mouse
    bar = window._options_bar
    bar.set_audit_share(0.74)
    bar._hide_audit.blockSignals(True)  # no redraw: just the chip
    bar._hide_audit.setChecked(True)
    bar._hide_audit.blockSignals(False)
    bar._sync_chips()
    bar.resize(1600, bar.height())
    bar._fit_labels()
    assert not bar._wrapped and bar._row1.indexOf(bar._keys_only) >= 0
    # The strip under a narrow diagram moves its chips to a line of their own.
    view = window._diagram_view
    view.resize(1600, view.height())
    view._fit_strip()
    assert view._chip_row.indexOf(bar._audit_chip) < 0
    view.resize(300, view.height())
    view._fit_strip()
    assert view._chip_row.indexOf(bar._audit_chip) >= 0
    assert bar._audit_chip.text() == "Audit links hidden (74%)  ✕"  # kept in full
    bar.resize(320, bar.height())
    bar._fit_labels()
    assert bar._wrapped and bar._wrap_row.indexOf(bar._keys_only) >= 0
    assert bar._row1.indexOf(bar._keys_only) < 0
    bar.resize(1600, bar.height())
    bar._fit_labels()
    assert not bar._wrapped and bar._row1.indexOf(bar._show_rel_labels) == (
        bar._row1.indexOf(bar._orientation) + 2
    )
    window._diagram_view.cleanup()
    del app


def test_big_folded_link_groups_are_built_when_opened():
    from xsltomermaid.excel_to_mermaid import Relationship

    kids = [f"t{i}" for i in range(80)]
    app, window = _window_with_schema(
        ["systemuser", *kids],
        [Relationship("systemuser", k, "createdby", ("createdby",), ("systemuserid",)) for k in kids],
    )
    window._focus_table("systemuser")
    view = window._relations
    folded = view._links.topLevelItem(1).child(0)
    assert folded.text(0) == "Audit and system links (80 tables)" and folded.childCount() == 0
    folded.setExpanded(True)
    assert folded.childCount() == 80 and folded.child(0).data(0, view._ROLE_TABLE) == "t0"
    window._diagram_view.cleanup()
    del app


def test_a_big_map_is_built_in_the_background_with_a_busy_state(monkeypatch):
    from xsltomermaid import map_view

    monkeypatch.setattr(map_view, "_BUILD_IN_BACKGROUND_FROM", 20)  # "big", but quick
    app, window = _big_window(n=40)
    window.show()
    mv = window._map_view
    window.show_map(True)  # starts the build; the window keeps responding
    assert mv.is_building() and mv._summary.text() == "Building the map…"
    assert mv._view.viewport().cursor().shape() == app_module.Qt.BusyCursor
    mv.wait_for_build()
    assert not mv.is_building() and "H" in mv._items
    assert mv._view.viewport().cursor().shape() != app_module.Qt.BusyCursor
    # A result for an older setting is dropped: the newest build wins.
    mv._hide.setChecked(False)  # rebuilds (in the background)
    stale = mv._generation
    mv._hide.setChecked(True)  # and again, before the first finished
    mv.wait_for_build()
    assert mv._generation == stale + 1 and not mv.is_building()
    # Asking for the map mid-build (the list's cluster sort) clears the busy state.
    mv._hide.setChecked(False)
    assert mv.ensure_map() is not None and not mv.is_building()
    mv.wait_for_build()
    window.close()  # waits for any worker
    window._diagram_view.cleanup()
    del app


# -- schema map integration -------------------------------------------------------
def _big_window(n=70):

    tables, rels = _hub_schema(children=n)
    app, window = _window_with_schema(tables, rels)
    window._map_view.set_schema(window._schema)
    return app, window


def test_map_selection_draws_as_the_diagram_and_is_undoable(monkeypatch):
    app, window = _big_window()
    window.show()
    window.show_map(True)
    assert window.map_visible() and window._map_view.schema_map() is not None
    window._selector.check_tables(["C1"])
    window._map_view.select(["H", "C3", "C4"])
    assert window._map_view.selected() == ["C3", "C4", "H"]
    rendered = []
    monkeypatch.setattr(window, "_render_selection", lambda: rendered.append(1))
    window._map_view._draw_btn.click()
    assert set(window._selector.selected_tables()) == {"H", "C3", "C4"}
    assert rendered and not window.map_visible()
    window._selector.undo_last_change()
    assert window._selector.selected_tables() == ["C1"]
    window._diagram_view.cleanup()
    del app


def test_map_words_say_tick_and_show_a_selection_the_filter_hides():
    app, window = _big_window()
    window.show()
    window.show_map(True)
    btn = window._map_view._draw_btn
    window._map_view.select(["C3", "C4"])
    window._map_view._on_selection_changed()
    assert btn.text() == "Draw 2 tables"
    window._selector.check_tables(["C1"])
    window._map_view.set_ticked(window._selector.selected_tables())
    assert btn.text() == "Draw 2 tables (replaces 1 ticked)"
    note = window._selector._mapsel_note
    assert note.isHidden()
    window._selector._filter.setText("C1")
    assert not note.isHidden() and "2 selected on the map, all hidden" in note.text()
    note.linkActivated.emit("show")
    assert window._selector._filter.text() == "" and note.isHidden()
    assert window._selector._select_shown_btn.text() == "Tick &shown"
    assert window._selector._render_btn.text() == "D&raw 1 table"  # names the commit
    window._selector.set_draw_pending(True)
    assert "background" in window._selector._render_btn.styleSheet()  # the lead action
    window._selector.set_draw_pending(False)
    assert window._selector._render_btn.styleSheet() == ""
    window._selector.clear_selection()
    assert window._selector._render_btn.text() == "D&raw ticked"
    window._diagram_view.cleanup()
    del app


def test_map_single_selection_focuses_the_table_and_filter_dims_others():
    app, window = _big_window()
    window.show()
    window.show_map(True)
    window._map_view.select(["C7"])
    window._map_view._on_selection_changed()  # as a user click would
    assert window._columns.current_table() == "C7"
    window._selector._filter.setText("C1")
    items = window._map_view._items
    assert items["C10"].opacity() == 1.0 and items["C8"].opacity() < 0.5
    assert items["C7"].opacity() == 1.0  # selected tables are never dimmed
    window._diagram_view.cleanup()
    del app


def test_map_selection_dims_all_but_its_direct_links():
    """Selecting a table keeps it and the tables linked straight to it at full
    strength, darkens the rest, and draws its links over the others."""
    app, window = _big_window()
    window.show()
    window.show_map(True)
    mv = window._map_view
    items = mv._items
    assert all(item.opacity() == 1.0 for item in items.values())
    assert mv._focus_edges is None

    mv.select(["C7"])
    mv._on_selection_changed()  # as a user click would
    assert items["C7"].opacity() == 1.0 and items["H"].opacity() == 1.0  # C7 -> H
    assert items["C8"].opacity() < 0.5  # linked only through H: not direct
    assert mv._focus_edges is not None and not mv._focus_edges.path().isEmpty()
    # The diagram's colours: the selection outlined in solid blue, its direct
    # links in dashed orange.
    from PySide6.QtCore import Qt

    from xsltomermaid.theme import _HIGHLIGHT

    highlight = _HIGHLIGHT[mv._surface()]
    assert items["C7"].pen().color().name() == highlight["select"]
    assert items["C7"].pen().style() == Qt.SolidLine
    assert items["H"].pen().color().name() == highlight["reference"]
    assert items["H"].pen().style() == Qt.DashLine
    assert items["C8"].pen().style() == Qt.NoPen

    mv.select(["H"])  # the hub links to every child
    mv._on_selection_changed()
    assert all(item.opacity() == 1.0 for item in items.values())

    mv.select([])
    mv._on_selection_changed()
    assert all(item.opacity() == 1.0 for item in items.values())
    assert mv._focus_edges is None
    window._diagram_view.cleanup()
    del app


def test_clearing_the_map_selection_clears_the_current_table():
    """Esc or a click on empty map clears the table shown in the list and the
    Details panel, as clearing the diagram's selection does."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    mv, view = window._map_view, window._map_view._view
    sel = window._selector

    def pick(name):
        mv.select([name])
        mv._on_selection_changed()  # as a user click would
        assert window._columns.current_table() == name
        assert sel._list.currentItem() is not None and sel._list.currentItem().text() == name

    def cleared():
        return window._columns.current_table() == "" and sel._list.currentItem() is None

    pick("C7")
    view.setFocus()
    QTest.keyClick(view, Qt.Key_Escape)
    assert mv.selected() == [] and cleared()

    pick("C7")
    empty = next(
        QPoint(x, y)
        for x in range(5, view.viewport().width(), 15)
        for y in range(5, view.viewport().height(), 15)
        if view.itemAt(QPoint(x, y)) is None
    )
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, empty)
    assert mv.selected() == [] and cleared()

    # A map rebuilt while the diagram is on screen leaves the current table alone.
    window.show_map(False)
    window._focus_table("C7")
    mv.set_schema(window._schema)
    assert window._columns.current_table() == "C7"
    window._diagram_view.cleanup()
    del app


def test_map_redraw_keeps_the_selection_and_its_dimming():
    """A theme switch redraws the map; the selection, and the dimming that
    goes with it, must survive, or the map and the list disagree."""
    app, window = _big_window()
    window.show()
    window.show_map(True)
    mv = window._map_view
    mv.select(["C7"])
    mv._on_selection_changed()
    mv.retheme()  # what a light/dark switch does to the map
    assert mv.selected() == ["C7"]
    assert mv._items["C8"].opacity() < 0.5 and mv._items["H"].opacity() == 1.0
    assert mv._focus_edges is not None
    window._diagram_view.cleanup()
    del app


def test_big_schema_opens_on_the_diagram_pointing_at_the_map(tmp_path):
    app, window = _big_window()
    window.show_map(True)  # left on the map from the last file
    window._apply_loaded(str(tmp_path / "big.xlsx"), [], window._schema, "")
    assert not window.map_visible()
    assert "Ctrl+M" in window._status.text()
    window._diagram_view.cleanup()
    del app


def test_medium_schema_opens_on_the_diagram_pointing_at_the_map(tmp_path):
    app, window = _big_window(n=40)  # over the auto-draw limit, under the warning one
    window._apply_loaded(str(tmp_path / "mid.xlsx"), [], window._schema, "")
    assert not window.map_visible()
    assert "open the Map (Ctrl+M)" in window._status.text()
    window.show_map(True)
    window._render_selection()
    assert "Pick a cluster on the map" in window._status.text()
    window._diagram_view.cleanup()
    del app


def test_the_map_saves_as_png_and_svg(tmp_path):
    from PySide6.QtGui import QImage

    app, window = _big_window()
    window.show()
    window.show_map(True)
    png, svg = tmp_path / "map.png", tmp_path / "map.svg"
    window._map_view.export_image(str(png))
    window._map_view.export_image(str(svg))
    image = QImage(str(png))
    assert max(image.width(), image.height()) == window._map_view.EXPORT_PNG_SIDE
    assert svg.read_text(encoding="utf-8").lstrip().startswith("<?xml")
    window._diagram_view.cleanup()
    del app


def test_a_big_draw_centres_on_the_busiest_table():
    from xsltomermaid.excel_to_mermaid import filter_schema

    app, window = _big_window(n=10)
    final = filter_schema(window._schema, [t.name for t in window._schema.tables])
    window._entity_to_table = app_module.mermaid_entity_ids(final)
    assert window._entity_to_table[window._hub_entity(final)] == "H"
    window._diagram_view.cleanup()
    del app


def test_fit_stays_readable_and_small_text_is_flagged():
    from xsltomermaid import diagram_view

    assert "Math.max(force ? 0.05 : 0.85, scale)" in diagram_view._shell_html()
    app = QApplication.instance() or QApplication([])
    view = diagram_view.DiagramView()
    if view._view is None:
        return  # no WebEngine
    view._shell_loaded = True
    view._fit_scale = 0.5  # the Fit button on a big diagram: 6px text
    view._sync_small_hint()
    assert view.effective_text_px() < view.SMALL_TEXT_PX and not view._small_hint.isHidden()
    view._fit_scale = 0.85  # the automatic floor: 10px text
    view._sync_small_hint()
    assert view._small_hint.isHidden()
    view.cleanup()
    del app


def test_map_export_sizes_labels_to_the_image_then_restores_them(tmp_path):
    from PySide6.QtWidgets import QGraphicsItem

    app, window = _big_window()
    window.show()
    window.show_map(True)
    labels = [label for label, _comm in window._map_view._labels]
    assert labels
    seen = {}
    real = window._map_view._write_image

    def spy(path, rect, background):
        seen["scale"] = labels[0].scale()
        seen["ignores"] = bool(labels[0].flags() & QGraphicsItem.ItemIgnoresTransformations)
        real(path, rect, background)

    window._map_view._write_image = spy
    window._map_view.export_image(str(tmp_path / "m.png"))
    assert seen["scale"] != 1.0 and not seen["ignores"]  # sized to the image
    assert labels[0].scale() == 1.0
    assert labels[0].flags() & QGraphicsItem.ItemIgnoresTransformations  # back on screen
    window._diagram_view.cleanup()
    del app


# -- smarter table list ---------------------------------------------------------
def _list_window():
    from xsltomermaid.excel_to_mermaid import Relationship

    tables = ["account", "msdyn_project", "msdyn_task", "hsl_booking", "lonely"]
    rels = [
        Relationship("msdyn_project", "msdyn_task", "project", ("project",), ("id",)),
        Relationship("account", "msdyn_project", "customer", ("customer",), ("id",)),
        Relationship("msdyn_project", "hsl_booking", "project", ("project",), ("id",)),
        Relationship("account", "lonely", "createdby", ("createdby",), ("id",)),  # audit
    ]
    app, window = _window_with_schema(tables, rels)
    window._selector.set_ready(True)
    from xsltomermaid.schema_map import link_counts
    window._selector.set_link_counts(link_counts(window._schema))
    return app, window


def _shown(sel):
    return [i.text() for i in sel._items() if not i.isHidden()]


def test_table_list_prefix_filter_and_hide_unconnected():
    app, window = _list_window()
    sel = window._selector
    prefixes = [sel._prefix.itemText(i) for i in range(sel._prefix.count())]
    assert prefixes == ["All prefixes (5)", "No prefix (2)", "msdyn_ (2)", "hsl_ (1)"]
    sel._prefix.setCurrentIndex(sel._prefix.findData("msdyn"))
    assert _shown(sel) == ["msdyn_project", "msdyn_task"]
    sel._prefix.setCurrentIndex(0)
    sel._hide_unconnected.setChecked(True)  # "lonely" has only an audit link
    assert "lonely" not in _shown(sel) and len(_shown(sel)) == 4
    window._diagram_view.cleanup()
    del app


def test_table_list_sorts_by_links_and_keeps_ticks():
    app, window = _list_window()
    sel = window._selector
    sel.check_tables(["hsl_booking"])
    sel._sort.setCurrentIndex(sel._sort.findData("links"))
    assert [i.text() for i in sel._items()][:2] == ["msdyn_project", "account"]
    assert sel.selected_tables() == ["hsl_booking"]
    item = next(i for i in sel._items() if i.text() == "msdyn_project")
    assert item.data(app_module._ROLE_LINKS) == (1, 2)
    sel.set_drawn(["msdyn_project"])
    assert item.data(app_module._ROLE_DRAWN) is True
    window._diagram_view.cleanup()
    del app


def test_setting_list_data_does_not_fire_selection_changes():
    """Link counts and drawn markers are data, not ticks: with ~1,800 rows,
    reacting to each one hung the load of a real Dynamics export."""
    app, window = _list_window()
    fired = []
    window._selector.selection_changed.connect(lambda: fired.append(1))
    from xsltomermaid.schema_map import link_counts
    window._selector.set_link_counts(link_counts(window._schema))
    window._selector.set_drawn(["account"])
    assert fired == []
    window._diagram_view.cleanup()
    del app


# -- finishing touches: hide audit links, arrow keys, sort by cluster -----------
def test_hide_audit_links_option_drops_them_from_diagram_and_sql(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Column, Relationship

    app, window = _window_with_schema(["systemuser", "task"], [
        Relationship("systemuser", "task", "createdby", ("createdby",), ("systemuserid",)),
        Relationship("systemuser", "task", "assignee", ("assignee",), ("systemuserid",)),
    ])
    for t, cols in (("systemuser", ["systemuserid"]), ("task", ["taskid", "createdby", "assignee"])):
        table = next(x for x in window._schema.tables if x.name == t)
        table.columns = [Column("", t, i, c, "guid") for i, c in enumerate(cols, 1)]
    window._selector.set_ready(True)
    window._selector.check_tables(["systemuser", "task"])
    window._render_selection()
    assert {r.label for r in window._drawio_schema.relationships} == {"createdby", "assignee"}
    window._options_bar._hide_audit.setChecked(True)  # re-renders via `changed`
    assert [r.label for r in window._drawio_schema.relationships] == ["assignee"]
    assert '"createdby"' not in window._mermaid_text
    assert "createdby]" not in window._sql_tab.text().split(";")[0].split("FROM")[1]
    window._diagram_view.cleanup()
    del app


def test_arrow_keys_move_between_tables_and_enter_opens_one(tmp_path):
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window.show()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    view = window._diagram_view
    assert _wait_for(lambda: view._shell_loaded, 20000)
    view.current_svg()

    def key(name):
        view._view.page().runJavaScript(
            f"document.dispatchEvent(new KeyboardEvent('keydown', {{key: '{name}'}}));"
        )

    current = lambda: (window._selector._list.currentItem().text()  # noqa: E731
                       if window._selector._list.currentItem() else "")
    key("ArrowRight")  # nothing selected: the first table
    assert _wait_for(lambda: current() != "", 5000)
    first = current()
    key("ArrowRight")  # Left → Right layout: the next table along
    assert _wait_for(lambda: current() not in ("", first), 5000)
    key("Enter")
    assert _wait_for(lambda: window._tabs.isVisible(), 5000)
    assert window._tabs.currentWidget() is window._columns
    assert window._columns.current_table() == current()
    window._diagram_view.cleanup()
    del app


def test_table_list_sorts_by_cluster():
    app, window = _list_window()
    sel = window._selector
    sel.cluster_provider = lambda: {
        "msdyn_project": (0, "msdyn_project"), "msdyn_task": (0, "msdyn_project"),
        "account": (1, "account"), "hsl_booking": (0, "msdyn_project"),
    }
    sel._sort.setCurrentIndex(sel._sort.findData("cluster"))
    order = [i.text() for i in sel._items()]
    assert order == ["msdyn_project", "hsl_booking", "msdyn_task", "account", "lonely"]
    assert "cluster: msdyn_project" in next(i for i in sel._items() if i.text() == "msdyn_task").toolTip()
    window._diagram_view.cleanup()
    del app


def test_headless_capture_of_a_big_schema_includes_the_map(tmp_path):
    app, window = _big_window()
    window._apply_loaded(str(tmp_path / "big.xlsx"), [], window._schema, "")
    window.show_map(True)
    assert window.map_visible() and window._map_view.schema_map() is None  # never shown
    window.capture(str(tmp_path / "w.png"))
    assert window._map_view.schema_map() is not None
    assert len(window._map_view._items) > 50
    window._diagram_view.cleanup()
    del app


# -- critique run 3 fixes ----------------------------------------------------------
def _audit_heavy_window(tmp_path):
    """A schema where audit links dominate, like a Dynamics export."""
    from xsltomermaid.excel_to_mermaid import Column, Relationship, Schema, Table

    names = ["systemuser"] + [f"t{i}" for i in range(70)]
    tables = [Table("dbo", n, [Column("dbo", n, 1, f"{n}id", "guid", is_primary_key=True)]
                    + [Column("dbo", n, j + 2, f"c{j}", "int") for j in range(60)]
                    + [Column("dbo", n, 70, "createdby", "guid", foreign_key_reference="dbo.systemuser.systemuserid")])
              for n in names]
    rels = [Relationship("systemuser", f"t{i}", "createdby", ("createdby",), ("systemuserid",)) for i in range(70)]
    rels += [Relationship(f"t{i}", f"t{i+1}", "parent", ("parent",), (f"t{i}id",)) for i in range(0, 69, 2)]
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._apply_loaded(str(tmp_path / "dyn.xlsx"), [], Schema(tables, rels), "")
    return app, window


def test_audit_links_are_hidden_automatically_when_they_dominate(tmp_path):
    app, window = _audit_heavy_window(tmp_path)
    assert window._audit_share > 0.3
    assert window._options_bar.hide_audit_links()
    assert window._map_view._hide.isChecked()  # one setting, both checkboxes
    window._options_bar._hide_audit.setChecked(False)
    assert not window._map_view._hide.isChecked()
    window._diagram_view.cleanup()
    del app


def test_drawing_wide_tables_turns_keys_only_on_with_an_undo(tmp_path):
    app, window = _audit_heavy_window(tmp_path)
    window._draw_from_map(["t0", "t1", "t2"])
    assert window._options_bar._keys_only.isChecked()
    assert "Show all columns" in window._status.text()
    assert "createdby" not in window._mermaid_text  # audit FK column dropped too
    assert window._selector._undo_btn.text() == "&Undo draw"
    window._on_status_link("undo-keys")
    assert not window._options_bar._keys_only.isChecked()
    window._diagram_view.cleanup()
    del app


def test_state_chips_and_undo_draw_restores_keys_only(tmp_path):
    app, window = _audit_heavy_window(tmp_path)
    bar = window._options_bar
    assert not bar._audit_chip.isHidden()
    assert bar._audit_chip.text().startswith("Audit links hidden (")
    assert bar._keys_chip.isHidden()
    window._draw_from_map(["t0", "t1", "t2"])
    assert bar.keys_only_auto() and not bar._keys_chip.isHidden()
    assert "audit and system links hidden" not in window._status.text()
    window._selector.undo_last_change()  # Undo draw
    assert not bar._keys_only.isChecked() and bar._keys_chip.isHidden()
    window._draw_from_map(["t0", "t1", "t2"])
    bar._keys_chip.click()
    assert not bar._keys_only.isChecked()
    bar._keys_only.setChecked(True)  # the user's own choice: no chip, kept on undo
    assert bar._keys_chip.isHidden()
    window._selector.undo_last_change()
    assert bar._keys_only.isChecked()
    bar._audit_chip.click()
    assert not bar.hide_audit_links() and bar._audit_chip.isHidden()
    assert not window._map_view._hide.isChecked()
    window._diagram_view.cleanup()
    del app


def test_polish_contrast_names_and_zoom_shortcut(tmp_path):
    from PySide6.QtGui import QKeySequence, QPalette

    app = QApplication.instance() or QApplication([])
    app_module.apply_system_palette(app)
    assert app.palette().color(QPalette.Highlight).name() == app_module._ACCENT_FILL
    window = app_module.MainWindow()
    assert window._table.accessibleName() == "Extracted data"
    window.set_export_format("png")
    assert window._export_btn.text() == "&Export PNG…"
    assert window._export_btn.accessibleName() == "Export PNG…"
    zoom_in = next(a for a in window.menuBar().actions()[1].menu().actions()
                   if a.text() == "Zoom &in")
    assert QKeySequence("Ctrl+=") in zoom_in.shortcuts()
    border = app_module._control_border_hex(window)
    assert border in window._map_btn.styleSheet()
    window._diagram_view.cleanup()
    del app


def test_export_caption_says_what_the_file_will_be_and_saved_note_stays(tmp_path):
    app, window = _inspector_window(tmp_path)
    window.set_export_format("png")
    caption = window._export_caption
    assert caption.text().startswith("PNG · ")
    assert "white page" in caption.text() or "transparent" in caption.text() or "as on screen" in caption.text()
    window._options_bar._keys_only.setChecked(True)
    assert caption.text().endswith("Keys only")
    window.set_export_format("drawio")
    assert caption.text().startswith("Draw.io · ") and "shapes" in caption.text()
    saved = tmp_path / "x.png"
    window._report_saved(str(saved))
    window._status.setText("something else")
    assert not window._saved_note.isHidden() and "x.png" in window._saved_note.text()
    window._apply_loaded(str(tmp_path / "s.xlsx"), [], window._schema, "")
    assert window._saved_note.isHidden()
    window._diagram_view.cleanup()
    del app


def test_switching_light_to_dark_rethemes_table_view_map_and_shell(tmp_path):
    from PySide6.QtGui import QPalette

    from xsltomermaid import diagram_view, theme

    app = QApplication.instance() or QApplication([])
    app.setPalette(theme._light_palette(app))
    window = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    _ensure_sample(str(sample))
    window.load_file(str(sample))
    window._focus_table("Customer")
    window.show_map(True)
    light_meta = window._relations._meta.styleSheet()
    app.setPalette(theme._dark_palette())
    app.processEvents()  # the palette change reaches the window…
    app.processEvents()  # …which rethemes once its children have it too
    assert window._relations._meta.styleSheet() != light_meta
    base = window.palette().color(QPalette.Base)
    assert window._map_view._view.backgroundBrush().color() == base
    shell = diagram_view._shell_html(base.name(), True)
    assert "color-scheme: dark" in shell and base.name() in shell and "__" not in shell
    window._diagram_view.cleanup()
    del app


def test_load_errors_are_explained_in_plain_language():
    import zipfile

    from xsltomermaid.services import describe_load_error

    assert "open in Excel" in describe_load_error(PermissionError("denied"))
    assert "older .xls" in describe_load_error(zipfile.BadZipFile("bad"))
    assert "moved" in describe_load_error(FileNotFoundError("x"))
    assert describe_load_error(ValueError("no header")) == "no header"


def test_clicking_a_table_with_underscores_opens_it():
    """Mermaid 12 keeps underscores in its group ids (entity-hsl_dayrule-…);
    clicks must map those back to the table, not look for a stripped id."""
    from xsltomermaid.diagram_view import entity_id_from_group
    from xsltomermaid.excel_to_mermaid import Relationship

    app, window = _window_with_schema(
        ["hsl_dayrule", "hsl_dayrulegroup"],
        [Relationship("hsl_dayrulegroup", "hsl_dayrule", "grp", ("grp",), ("id",))],
    )
    window._selector.set_ready(True)
    window._selector.check_tables(["hsl_dayrule", "hsl_dayrulegroup"])
    window._render_selection()
    if not window._diagram_view.available:
        pytest.skip("PySide6 WebEngine not available")
    svg = window._diagram_view.current_svg()
    assert svg
    # Use the id Mermaid really drew, rather than a hand-written one.
    match = re.search(r'id="([^"]*entity-hsl_dayrule-\d+)"', svg)
    assert match, "drawn table group not found"
    entity = entity_id_from_group(match.group(1))
    assert entity == "hsl_dayrule"
    window._on_entity_clicked(entity, False)
    assert window._columns.current_table() == "hsl_dayrule"
    assert not window._columns._empty.isVisibleTo(window._columns)
    assert window._selector._list.currentItem().text() == "hsl_dayrule"
    window._diagram_view.cleanup()
    del app


def test_map_scrolls_sideways_instead_of_zooming_out():
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    view = window._map_view._view
    view.scale(4, 4)  # zoomed in, so there's room to scroll
    view.user_zoomed = True  # as a wheel zoom does, so a resize won't re-fit
    app.processEvents()
    bar = view.horizontalScrollBar()
    bar.setValue((bar.minimum() + bar.maximum()) // 2)

    def wheel(dx, dy, mods=app_module.Qt.NoModifier):
        centre = QPointF(view.viewport().rect().center())
        event = QWheelEvent(centre, view.viewport().mapToGlobal(centre), QPoint(0, 0),
                            QPoint(dx, dy), app_module.Qt.NoButton, mods,
                            app_module.Qt.NoScrollPhase, False)
        view.wheelEvent(event)

    zoom, start = view.transform().m11(), bar.value()
    wheel(-120, 0)  # tilt wheel / trackpad: right
    assert bar.value() > start and view.transform().m11() == zoom
    moved = bar.value()
    wheel(0, 120, app_module.Qt.ShiftModifier)  # Shift+wheel up: left
    assert bar.value() < moved and view.transform().m11() == zoom
    vbar = view.verticalScrollBar()
    vbar.setValue((vbar.minimum() + vbar.maximum()) // 2)
    top = vbar.value()
    wheel(0, -120, app_module.Qt.ControlModifier)  # Ctrl+wheel down: down
    assert vbar.value() > top and view.transform().m11() == zoom
    wheel(0, 240, app_module.Qt.ControlModifier)  # Ctrl+wheel up: back up past it
    assert vbar.value() < top and view.transform().m11() == zoom
    wheel(0, 120)  # the plain wheel still zooms
    assert view.transform().m11() > zoom
    window._diagram_view.cleanup()
    del app


def test_picking_a_connected_table_marks_it_orange_in_the_diagram(monkeypatch):
    from xsltomermaid.diagram_view import _shell_html
    from xsltomermaid.excel_to_mermaid import Relationship

    assert "g.xref" in _shell_html() and "window.markReference" in _shell_html()
    app, window = _window_with_schema(
        ["hsl_dayrule", "hsl_dayrulegroup", "lonely_table"],
        [Relationship("hsl_dayrulegroup", "hsl_dayrule", "grp", ("grp",), ("id",)),
         Relationship("lonely_table", "hsl_dayrule", "lt", ("lt",), ("id",))],
    )
    window._selector.set_ready(True)
    window._selector.check_tables(["hsl_dayrule", "hsl_dayrulegroup"])
    window._render_selection()
    marked = []
    monkeypatch.setattr(window._diagram_view, "mark_reference", marked.append)
    window._focus_table("hsl_dayrule")
    tree = window._relations._links
    rows = {tree.topLevelItem(0).child(i).data(0, window._relations._ROLE_TABLE):
            tree.topLevelItem(0).child(i) for i in range(tree.topLevelItem(0).childCount())}
    tree.setCurrentItem(rows["hsl_dayrulegroup"])
    assert marked[-1] == "hsl_dayrulegroup"  # the drawn entity id: orange
    tree.setCurrentItem(rows["lonely_table"])
    assert marked[-1] == ""  # not drawn: nothing to mark
    window._focus_table("hsl_dayrulegroup")
    assert marked[-1] == ""  # a new table clears the mark
    window._diagram_view.cleanup()
    del app


def test_rows_are_tinted_for_a_column_a_reference_and_a_clicked_row(monkeypatch):
    from xsltomermaid.diagram_view import _shell_html
    from xsltomermaid.excel_to_mermaid import Column, Relationship, Schema, Table

    assert "window.markRows" in _shell_html() and "g.xrow" in _shell_html()
    tables = [
        Table("dbo", "hsl_dayrule", [Column("dbo", "hsl_dayrule", 1, "hsl_dayruleid", "guid", is_primary_key=True),
                                     Column("dbo", "hsl_dayrule", 2, "grp id", "guid",
                                            foreign_key_reference="dbo.hsl_dayrulegroup.hsl_dayrulegroupid")]),
        Table("dbo", "hsl_dayrulegroup", [Column("dbo", "hsl_dayrulegroup", 1, "hsl_dayrulegroupid", "guid",
                                                 is_primary_key=True)]),
    ]
    rels = [Relationship("hsl_dayrulegroup", "hsl_dayrule", "grp id", ("grp id",), ("hsl_dayrulegroupid",))]
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._apply_loaded("x.xlsx", [], Schema(tables, rels), "")
    marks = []
    monkeypatch.setattr(window._diagram_view, "mark_rows", lambda kind, rows: marks.append((kind, rows)))
    window._focus_table("hsl_dayrule")
    window._columns.select_column("grp id")
    assert ("xrow", [("hsl_dayrule", "grp_id")]) in marks[-2:]  # drawn name, entity id
    tree = window._relations._links
    tree.setCurrentItem(tree.topLevelItem(0).child(0))  # Has foreign keys to: the first parent
    assert marks[-1] == ("xjoin", [("hsl_dayrule", "grp_id"), ("hsl_dayrulegroup", "hsl_dayrulegroupid")])
    # As the page reports it: the group id, then the row's drawn name.
    window._diagram_view._on_bridge(
        "click", "erGraph1-entity-hsl_dayrulegroup-1|hsl_dayrulegroupid"
    )
    assert window._columns.current_table() == "hsl_dayrulegroup"
    assert window._columns._tree.currentItem().text(0) == "hsl_dayrulegroupid"
    window._focus_table("hsl_dayrule")
    assert ("xrow", []) in marks[-3:] and ("xjoin", []) in marks[-3:]  # a new table clears both
    window._diagram_view.cleanup()
    del app


def test_clicking_a_foreign_key_row_glows_the_table_it_points_to(monkeypatch):
    from xsltomermaid.excel_to_mermaid import Column, Relationship, Schema, Table

    tables = [
        Table("dbo", "Order", [Column("dbo", "Order", 1, "OrderID", "int", is_primary_key=True),
                               Column("dbo", "Order", 2, "CustomerID", "int",
                                      foreign_key_reference="dbo.Customer.CustomerID"),
                               Column("dbo", "Order", 3, "Total", "int")]),
        Table("dbo", "Customer", [Column("dbo", "Customer", 1, "CustomerID", "int",
                                         is_primary_key=True)]),
        Table("dbo", "Product", [Column("dbo", "Product", 1, "ProductID", "int",
                                        is_primary_key=True)]),
    ]
    rels = [Relationship("Customer", "Order", "CustomerID", ("CustomerID",), ("CustomerID",))]
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._apply_loaded("x.xlsx", [], Schema(tables, rels), "")
    window._entity_to_table = {"Order": "Order", "Customer": "Customer"}  # Product isn't drawn
    glow, rows = [], []
    monkeypatch.setattr(window._diagram_view, "mark_reference", glow.append)
    monkeypatch.setattr(window._diagram_view, "mark_rows", lambda kind, r: rows.append((kind, r)))
    window._focus_table("Order")
    # The FK row clicked in the diagram, as the page reports it.
    window._on_row_clicked("Order", "CustomerID")
    assert glow[-1] == "Customer"  # the table it points to, in orange
    assert rows[-1] == ("xjoin", [("Order", "CustomerID"), ("Customer", "CustomerID")])
    window._on_row_clicked("Order", "Total")  # not a key: the glow goes
    assert glow[-1] == "" and rows[-1] == ("xjoin", [])
    window._diagram_view.cleanup()
    del app


def test_highlights_differ_by_line_style_and_follow_the_page_brightness():
    from xsltomermaid import theme
    from xsltomermaid.diagram_view import _shell_html

    light, dark = _shell_html("#ffffff", False), _shell_html("#1e1f22", True)
    for colours in theme._HIGHLIGHT.values():
        for colour in colours.values():
            assert colour in light
    assert "stroke-dasharray" in light  # reference/join: dashed, selection: solid
    assert 'class="darkpage"' in dark and 'class="darkpage"' not in light
    assert "classList.toggle('darkpage'" in light  # re-marked on every render
    assert '<html lang="en"' in light


def test_diagram_theme_follows_a_live_switch_until_the_user_picks_one(monkeypatch):
    from xsltomermaid import theme
    from xsltomermaid.diagram_view import RenderStyle, _mermaid_config

    light = _mermaid_config(RenderStyle(theme="default"))
    assert light["theme"] == "base" and light["themeVariables"]["primaryColor"] == "#eef1f5"
    assert light["themeVariables"]["fontSize"] == "12px"
    dark = _mermaid_config(RenderStyle(theme="dark"))
    assert dark["theme"] == "dark" and dark["themeVariables"]["fontSize"] == "12px"
    assert "Segoe UI" in dark["themeVariables"]["fontFamily"]
    # Off: let relationship lines show through their labels.
    bare = _mermaid_config(RenderStyle(theme="dark", label_backgrounds=False))
    assert bare["themeVariables"]["edgeLabelBackground"] == "transparent"
    # Monadelphous themes use Mermaid's base theme with the brand palette.
    brand = _mermaid_config(RenderStyle(theme="monadelphous"))
    assert brand["theme"] == "base"
    assert brand["themeVariables"]["primaryBorderColor"] == "#e31937"
    assert brand["themeVariables"]["primaryTextColor"] == "#1c1d33"
    assert "divider" in brand["themeCSS"]
    brand_dark = _mermaid_config(RenderStyle(theme="monadelphous_dark"))
    assert brand_dark["theme"] == "base"
    assert brand_dark["themeVariables"]["background"] == "#1c1d33"
    assert brand_dark["themeVariables"]["primaryColor"] == "#efe5e0"
    assert brand_dark["themeVariables"]["primaryTextColor"] == "#1c1d33"
    assert brand_dark["themeVariables"]["primaryBorderColor"] == "#e31937"
    # Table text is dark on beige; relationship labels stay light on the canvas.
    assert "#eaeaea" in brand_dark["themeCSS"]

    app = QApplication.instance() or QApplication([])
    app.setPalette(theme._light_palette(app))
    window = app_module.MainWindow()
    bar = window._options_bar
    assert bar.render_style().theme == "monadelphous"  # branded by default
    assert bar.background_value() == "#ffffff"
    monkeypatch.setattr(app_module, "system_is_dark", lambda _app: True)
    redraws = []
    bar.changed.connect(lambda: redraws.append(1))
    window.retheme()
    assert (
        bar.render_style().theme == "monadelphous_dark"
        and bar.background_value() == "#1c1d33"
    )
    assert redraws  # redrawn in the new colours
    bar._theme.setCurrentIndex(3)  # the user picks Forest: it stays
    monkeypatch.setattr(app_module, "system_is_dark", lambda _app: False)
    window.retheme()
    assert bar.render_style().theme == "forest" and not bar.follows_system()
    window._diagram_view.cleanup()
    del app


def test_rail_grow_section_legend_undo_menu_and_help(tmp_path, monkeypatch):
    app, window = _inspector_window(tmp_path)
    sel = window._selector
    # Add related lives in the Grow selection disclosure, with the path tracer.
    assert sel._path_toggle.text() == "Grow selection"
    assert sel._related_btn.parent() is sel._path_box
    assert not sel._legend.isHidden() and "↗ foreign keys to" in sel._legend.text()
    # Ctrl+Z (Diagram › Undo) undoes the last change to the ticks.
    before = sel.selected_tables()
    sel.snapshot_for_undo("clear")
    sel.clear_selection()
    window._sync_undo_action()
    assert window._undo_action.text() == "&Undo clear" and window._undo_action.isEnabled()
    assert window._undo_action.shortcut().toString() == "Ctrl+Z"
    window._undo_action.trigger()
    assert sel.selected_tables() == before
    # Help: the format and the shortcuts, in one place each.
    shown = []
    monkeypatch.setattr(app_module.QMessageBox, "information",
                        lambda _parent, title, text: shown.append((title, text)))
    app_module.show_format_help(window)
    app_module.show_shortcuts_help(window)
    assert shown[0][0] == "Spreadsheet format" and "ForeignKeyReference" in shown[0][1]
    assert shown[1][0] == "Keyboard shortcuts" and "Ctrl+Z" in shown[1][1]
    window._diagram_view.cleanup()
    del app


def test_a_map_draw_arrives_on_the_busiest_table(monkeypatch):
    app, window = _big_window(n=10)
    window.show()
    window.show_map(True)
    monkeypatch.setattr(window._diagram_view, "set_diagram", lambda *a, **k: None)
    window._draw_from_map(["H", "C3", "C4"])
    assert window._focus_after_render == "H"  # the hub of the drawn tables
    window._diagram_view.render_finished.emit(True)
    assert window._columns.current_table() == "H"
    assert window._selector._list.currentItem().text() == "H"  # list scrolled to it
    assert window._focus_after_render == ""  # once only
    window._diagram_view.cleanup()
    del app


def test_relationship_labels_can_be_moved_rotated_kept_and_reset(tmp_path, monkeypatch):
    from xsltomermaid.diagram_view import _shell_html

    page = _shell_html()
    for name in ("window.setLabelEdits", "xlabelhandle", "window.clearLabelSelection",
                 "window.uprightAngle", "upright(e.a)"):  # text never upside down
        assert name in page
    app, window = _inspector_window(tmp_path)
    view = window._diagram_view
    calls = []
    monkeypatch.setattr(view, "set_diagram", lambda *a, **k: calls.append(a))
    window._render_selection()
    keys = calls[-1][3]  # each label named by its relationship, in drawn order
    assert keys and all(k.count("|") == 2 for k in keys)
    changed = []
    view.labels_changed.connect(lambda: changed.append(1))
    view._on_bridge("label", '["%s", 90, 28, 19]' % keys[0])
    assert view._label_edits == {keys[0]: [90.0, 28.0, 19.0]} and view.has_label_edits()
    view._on_bridge("label", '["%s", 0, 0, 0]' % keys[0])  # double-click reset
    assert not view.has_label_edits()
    view._on_bridge("label", '["%s", -30, 0, 0]' % keys[0])
    window._reset_labels_action.trigger()
    assert not view.has_label_edits() and len(changed) == 4
    view._on_bridge("label", "not json")  # ignored
    window._diagram_view.cleanup()
    del app


def test_map_names_tables_once_zoomed_in_and_selected_ones_always(tmp_path):
    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    mv = window._map_view
    view = mv._view
    app.processEvents()

    def named():
        return {n for n, (label, _node, _r) in mv._node_labels.items() if label.isVisible()}

    assert len(mv._node_labels) == len(mv._items)
    assert named() == set()  # the whole-map view: cluster names only
    mv.select(["C7"])
    mv._on_selection_changed(emit=False)
    assert named() == {"C7"}  # a selected table is named at any zoom
    view.scale(3, 3)  # past TABLE_LABEL_ZOOM (2.5x the fit)
    view.user_zoomed = True
    mv._declutter_labels()
    assert view.zoom_level() >= mv.TABLE_LABEL_ZOOM
    assert "C7" in named() and len(named()) > 1
    mv.export_image(str(tmp_path / "m.png"))  # names are for the screen
    assert "C7" in named()  # and come back after the export
    window._diagram_view.cleanup()
    del app


def _highlighted(grammar, text):
    """Colour `text` with `grammar`; return ({run text: colour}, palette colours, edit)."""
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QPlainTextEdit

    from xsltomermaid.highlight import _COLOURS, RuleHighlighter

    edit = QPlainTextEdit()
    edit.highlighter = RuleHighlighter(edit.document(), edit, grammar)
    edit.setPlainText(text)
    edit.highlighter.rehighlight()
    dark = edit.palette().color(QPalette.Base).lightness() < 128
    return _runs(edit), _COLOURS["dark" if dark else "light"], edit


def _runs(edit):
    found = {}
    block = edit.document().begin()
    while block.isValid():
        for r in block.layout().formats():
            found[block.text()[r.start:r.start + r.length]] = r.format.foreground().color().name()
        block = block.next()
    return found


def test_sql_and_mermaid_text_is_coloured_by_token():
    from xsltomermaid.highlight import MERMAID, SQL

    app = QApplication.instance() or QApplication([])
    sql, c, _ = _highlighted(SQL, "SELECT TOP (100)\n    [o].[Name] -- note\n"
                                  "FROM [dbo].[Order] AS [o]\n/* a\nb */")
    assert sql["SELECT"] == c["keyword"] and sql["100"] == c["number"]
    assert sql["[Name]"] == c["name"] and sql["-- note"] == c["comment"]
    assert sql["b */"] == c["comment"]  # a block comment over two lines
    mmd, c, _ = _highlighted(MERMAID,
                             'erDiagram\n    A ||--o{ B : "fk"\n    A {\n        int id PK\n    }')
    assert mmd["erDiagram"] == c["keyword"] and mmd["||--o{"] == c["keyword"]
    assert mmd['"fk"'] == c["string"] and mmd["PK"] == c["keyword"] and mmd["A"] == c["name"]
    del app


def test_xml_text_is_coloured_by_token():
    from xsltomermaid.highlight import XML

    app = QApplication.instance() or QApplication([])
    xml, c, _ = _highlighted(
        XML,
        '<fetch top="100">\n'
        '  <entity name="account">\n'
        '    <link-entity name="contact" link-type="outer" />\n'
        "    <!-- a note over\n    two lines -->\n"
        "  </entity>\n"
        "</fetch>",
    )
    assert xml["fetch"] == c["keyword"] and xml["link-entity"] == c["keyword"]
    assert xml["top"] == c["name"] and xml["name"] == c["name"]
    assert xml['"100"'] == c["string"] and xml['"outer"'] == c["string"]
    assert xml["<"] == c["punct"] and xml["/>"] == c["punct"]
    assert xml["<!-- a note over"] == c["comment"]
    assert xml["    two lines -->"] == c["comment"]  # runs over two lines
    del app


def test_comment_markers_inside_strings_names_and_comments_are_inert():
    from xsltomermaid.highlight import SQL

    app = QApplication.instance() or QApplication([])
    sql, c, _ = _highlighted(SQL, "SELECT 'a--b', [x/*y] FROM t -- see /* below\n"
                                  "WHERE [Path] LIKE '/*%'\nORDER BY 1")
    assert sql["'a--b'"] == c["string"] and sql["[x/*y]"] == c["name"]
    assert sql["FROM"] == c["keyword"]  # not swallowed by a comment from the string
    assert sql["-- see /* below"] == c["comment"]
    assert sql["'/*%'"] == c["string"]
    assert sql["ORDER"] == c["keyword"]  # no block comment opened on the line above
    del app


def test_grammar_regions_honour_opener_length_and_tokens_are_checked():
    import pytest

    from xsltomermaid.highlight import Grammar

    app = QApplication.instance() or QApplication([])
    pascal = Grammar.compile([(r"\bend\b", "keyword")], [(r"\{", r"\}", "comment")])
    runs, c, _ = _highlighted(pascal, "{} end {a\nb} end")
    assert runs["{}"] == c["comment"] and runs["b}"] == c["comment"]
    assert runs["end"] == c["keyword"]  # both closed, so the keywords show
    with pytest.raises(ValueError, match="variable"):
        Grammar.compile([(r"@\w+", "variable")])
    del app


def test_crossing_the_size_limit_by_an_edit_redoes_every_block():
    from PySide6.QtGui import QTextCursor

    from xsltomermaid.highlight import SQL

    app = QApplication.instance() or QApplication([])
    runs, c, edit = _highlighted(SQL, "SELECT 1\nx")
    assert runs["SELECT"] == c["keyword"]
    edit.highlighter.MAX_CHARS = 30
    cursor = QTextCursor(edit.document())
    cursor.movePosition(QTextCursor.End)
    cursor.insertText("y" * 40)  # an edit to the last line only
    app.processEvents()
    assert _runs(edit) == {}  # over the limit: the first line went plain too
    cursor.movePosition(QTextCursor.End)
    cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, 40)
    cursor.removeSelectedText()
    app.processEvents()
    assert _runs(edit)["SELECT"] == c["keyword"]  # back under: coloured again
    del app


def test_search_finds_tables_by_fuzzy_name_or_column_best_first():
    from xsltomermaid.excel_to_mermaid import Column, Schema, Table
    from xsltomermaid.search import fuzzy_score, match_table

    assert fuzzy_score("acount", "account") is not None  # a missing letter
    assert fuzzy_score("bkhdr", "msdyn_bookingheader") is not None  # letters in order
    assert fuzzy_score("zq", "account") is None
    assert fuzzy_score("acc", "account") > fuzzy_score("acc", "msdyn_account")  # prefix wins
    # A full name typed out: the exact table first, then longer names that
    # start with it, then ones containing it, and long fuzzy runs last.
    term = "msdyn_transactioncategory"
    ranked = sorted(
        [
            "msdyn_orderlinetransactioncategory",
            "invoicedetail",
            "msdyn_transactioncategoryclassification",
            "msdyn_transactioncategory",
            "msdyn_transactioncategorypricelevel",
        ],
        key=lambda n: -(fuzzy_score(term, n) or 0),
    )
    assert ranked == [
        "msdyn_transactioncategory",
        "msdyn_transactioncategorypricelevel",
        "msdyn_transactioncategoryclassification",
        "msdyn_orderlinetransactioncategory",
        "invoicedetail",
    ]
    assert fuzzy_score("account", "msdyn_account") > fuzzy_score("account", "msdyn_xaccount")
    hit = match_table(["parentcustomerid"], "contact", ["contactid", "parentcustomerid"])
    assert hit.column == "parentcustomerid"
    assert match_table(["id"], "contact", ["contactid"]) is None  # short words: names only

    tables = [
        Table("dbo", "account", [Column("dbo", "account", 1, "accountid", "guid")]),
        Table("dbo", "contact", [Column("dbo", "contact", 1, "parentcustomerid", "guid")]),
        Table("dbo", "msdyn_accountkpi", [Column("dbo", "msdyn_accountkpi", 1, "x", "int")]),
        Table("dbo", "lead", [Column("dbo", "lead", 1, "subject", "nvarchar")]),
    ]
    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._apply_loaded("x.xlsx", [], Schema(tables, []), "")
    sel = window._selector
    seen = []
    sel.matches_changed.connect(seen.append)
    sel._filter.setText("acount")  # a typo still finds both, best first
    shown = [i.text() for i in sel._items() if not i.isHidden()]
    assert shown == ["account", "msdyn_accountkpi"]
    assert seen[-1] == {"account", "msdyn_accountkpi"}  # the map highlights these
    sel._filter.setText("parentcustomer")  # by column
    rows = [i for i in sel._items() if not i.isHidden()]
    assert [r.text() for r in rows] == ["contact"]
    assert rows[0].data(app_module.Qt.UserRole + 5) == "parentcustomerid"  # the hint
    sel._sort.setCurrentIndex(sel._sort.findData("links"))  # re-sorting keeps the filter
    assert [i.text() for i in sel._items() if not i.isHidden()] == ["contact"]
    sel._filter.setText("")
    assert seen[-1] is None and all(not i.isHidden() for i in sel._items())
    window._diagram_view.cleanup()
    del app


def test_dynamics_system_columns_are_hidden_from_diagram_table_view_and_sql():
    from xsltomermaid.excel_to_mermaid import (
        Column, DiagramOptions, Relationship, Schema, Table, drawn_columns,
        generate_mermaid, system_columns,
    )

    def col(n, name, **kw):
        return Column("dbo", "account", n, name, "nvarchar", **kw)

    account = Table("dbo", "account", [
        col(1, "accountid", is_primary_key=True),
        col(2, "name"),
        col(3, "createdby", foreign_key_reference="dbo.systemuser.systemuserid"),
        col(4, "createdbyname"),  # display copy of a lookup
        col(5, "createdbyyominame"),
        col(6, "revenue"),
        col(7, "revenue_base"),  # currency copy
        col(8, "importsequencenumber"),  # bookkeeping
        col(9, "statecode"),
        col(10, "statecodename"),  # choice label copy
    ])
    user = Table("dbo", "systemuser", [Column("dbo", "systemuser", 1, "systemuserid", "guid",
                                              is_primary_key=True)])
    schema = Schema([account, user], [Relationship("systemuser", "account", "createdby",
                                                   ("createdby",), ("systemuserid",))])
    assert system_columns(account) == {
        "createdbyname", "createdbyyominame", "revenue_base", "importsequencenumber",
        "statecodename",
    }
    opts = DiagramOptions(hide_system=True)
    drawn = drawn_columns(account, opts)
    assert [c.name for c in drawn.columns] == ["accountid", "name", "createdby", "revenue", "statecode"]
    assert drawn.hidden == drawn.system == 5
    assert 'more columns "+5 system columns hidden"' in generate_mermaid(schema, opts)

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    window._apply_loaded("x.xlsx", [], schema, "")
    bar = window._options_bar
    assert bar.hide_system_columns()  # a third of the columns: switched on
    assert bar._system_chip.text().startswith("System columns hidden (")
    window._selector.check_tables(["account", "systemuser"])
    window._render_selection()
    assert "importsequencenumber" not in window._mermaid_text
    assert "acc.importsequencenumber" not in window._sql_tab.text()
    assert "acc.revenue" in window._sql_tab.text()
    window._focus_table("account")
    cols = window._columns
    assert cols._meta.text().endswith("5 ticked but hidden by Hide system columns (greyed)")
    greyed = [r.text(0) for r in cols._rows() if r.toolTip(0).startswith("A Dynamics system column")]
    assert greyed == ["createdbyname", "createdbyyominame", "revenue_base",
                      "importsequencenumber", "statecodename"]
    bar._system_chip.click()  # show them again
    assert not bar.hide_system_columns()
    assert "importsequencenumber" in window._mermaid_text
    window._diagram_view.cleanup()
    del app


def test_temp_folders_are_removed_on_close_and_stale_ones_swept(tmp_path, monkeypatch):
    import os
    import time

    from xsltomermaid import diagram_view

    app = QApplication.instance() or QApplication([])
    window = app_module.MainWindow()
    workdir = window._diagram_view._workdir
    if workdir:
        assert os.path.isdir(workdir)
    window._preview_dir = tmp_path / "xsltomermaid_preview_x"
    window._preview_dir.mkdir()
    window.close()  # closeEvent
    assert workdir is None or not os.path.exists(workdir)
    assert not (tmp_path / "xsltomermaid_preview_x").exists()

    # Leftovers from a crash: old ones go, recent ones (another copy) stay.
    monkeypatch.setattr(diagram_view.tempfile, "gettempdir", lambda: str(tmp_path))
    old, new, other = (tmp_path / n for n in ("xsltomermaid_old", "xsltomermaid_new", "keepme_old"))
    for folder in (old, new, other):
        folder.mkdir()
    long_ago = time.time() - diagram_view.STALE_TEMP_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert diagram_view.sweep_stale_temp_dirs() == 1
    assert not old.exists() and new.exists() and other.exists()
    del app


def test_list_clusters_reuse_the_map_and_follow_its_audit_setting(monkeypatch):
    from xsltomermaid import map_view as map_module

    app, window = _big_window()
    window._apply_loaded("big.xlsx", [], window._schema, "")  # as a real load wires it
    builds = []
    real = map_module.build_map
    monkeypatch.setattr(map_module, "build_map", lambda *a, **k: builds.append(1) or real(*a, **k))
    sel = window._selector
    sel.set_ready(True)
    sel._sort.setCurrentIndex(sel._sort.findData("cluster"))  # list first
    assert len(builds) == 1 and sel._clusters
    window.show()
    window.show_map(True)  # the map draws the clustering already computed
    assert len(builds) == 1 and window._map_view._drawn
    window._map_view._hide.setChecked(False)  # a new clustering for both
    assert len(builds) == 2 and sel._clusters is not None
    window._diagram_view.cleanup()
    del app


def test_sorting_the_list_never_fires_tick_changes():
    """Re-sorting writes data to every row; if that reached itemChanged, each
    row re-ran the selection path over every row (85 s on 1,772 tables)."""
    app, window = _big_window()
    sel = window._selector
    sel.set_ready(True)
    edits = []
    sel.selection_changed.connect(lambda: edits.append(1))
    counts = {name: (i % 3, i % 2) for i, name in enumerate(i.text() for i in sel._items())}
    sel.set_link_counts(counts)  # resorts
    for mode in ("links", "cluster", "name"):
        sel._sort.setCurrentIndex(sel._sort.findData(mode))
    sel._filter.setText("C1")  # a search resorts too
    assert edits == []
    window._diagram_view.cleanup()
    del app


def test_map_table_names_follow_a_scroll():
    """Names are placed only for tables on screen; scrolling must place them
    again, or tables scrolled into view stay unnamed."""
    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    mv = window._map_view
    view = mv._view
    view.scale(6, 6)  # well past TABLE_LABEL_ZOOM
    view.user_zoomed = True
    app.processEvents()
    mv._declutter_labels()

    def named():
        return {n for n, (label, _node, _r) in mv._node_labels.items() if label.isVisible()}

    before = named()
    bar = view.horizontalScrollBar()
    bar.setValue(bar.maximum() if bar.value() < bar.maximum() // 2 else bar.minimum())
    assert mv._label_timer.isActive()  # a scroll schedules a new placement
    mv._label_timer.stop()
    mv._label_timer.timeout.emit()  # as the timer would
    after = named()
    assert after and after != before  # the names moved with the view
    # Every name is for a table at least partly on screen, and is itself on screen.
    from PySide6.QtCore import QRectF

    from xsltomermaid.schema_map import node_radius

    screen = QRectF(view.viewport().rect())
    transform = view.viewportTransform()
    for name in after:
        label, node, _r = mv._node_labels[name]
        r = node_radius(node.degree)
        dot = transform.mapRect(QRectF(node.x - r, node.y - r, 2 * r, 2 * r))
        assert dot.intersects(screen)
        assert screen.contains(label.deviceTransform(transform).mapRect(label.boundingRect()))
    window._diagram_view.cleanup()
    del app


def test_map_names_tables_whose_dots_reach_past_the_edge():
    """Zoomed in, dots grow past the view's edges. A table whose dot is only
    partly on screen is still named, and its name is wholly on screen: beside
    the dot when there's room, else on the dot itself."""
    from PySide6.QtCore import QRectF

    from xsltomermaid.schema_map import node_radius

    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    mv = window._map_view
    view = mv._view
    app.processEvents()
    hub = mv.schema_map().nodes["H"]
    radius = node_radius(hub.degree)
    label = mv._node_labels["H"][0]

    def named_on_screen():
        mv._declutter_labels()
        screen = QRectF(view.viewport().rect())
        shown = label.deviceTransform(view.viewportTransform()).mapRect(label.boundingRect())
        return label.isVisible() and screen.contains(shown)

    view.scale(8, 8)
    view.user_zoomed = True
    # Room to scroll past the map's edge, as a big map gives in the middle.
    mv._scene.setSceneRect(mv._scene.itemsBoundingRect().adjusted(-5000, -5000, 5000, 5000))
    # The hub's centre half a radius past the right edge, its dot still reaching in.
    half_width = view.viewport().width() / 2 / view.transform().m11()
    view.centerOn(hub.x - half_width - radius / 2, hub.y)
    centre = view.mapFromScene(hub.x, hub.y)
    assert centre.x() > view.viewport().width()  # the centre is off screen
    assert named_on_screen()

    # So close that the dot is bigger than the view: the name goes on the dot.
    longest = max(view.viewport().width(), view.viewport().height())
    factor = 1.5 * longest / radius / view.transform().m11()
    view.scale(factor, factor)
    view.centerOn(hub.x, hub.y)
    assert radius * view.transform().m11() > longest
    assert named_on_screen()
    window._diagram_view.cleanup()
    del app


def test_picking_a_table_in_the_list_selects_it_on_the_map():
    app, window = _big_window()
    window.resize(1200, 800)
    window.show()
    window.show_map(True)
    sel, mv = window._selector, window._map_view
    view = mv._view
    view.scale(6, 6)
    view.user_zoomed = True
    row = next(i for i in sel._items() if i.text() == "C40")
    sel._list.setCurrentItem(row)  # as a click in the list does
    assert mv.selected() == ["C40"]
    centre = view.mapToScene(view.viewport().rect().center())
    node = mv.schema_map().nodes["C40"]
    assert abs(centre.x() - node.x) < 5 and abs(centre.y() - node.y) < 5  # in view
    lonely = next((i for i in sel._items() if i.text() not in mv.schema_map().nodes), None)
    if lonely is not None:  # a table with no links isn't drawn: say so
        sel._list.setCurrentItem(lonely)
        assert "isn't on the map" in window._status.text()
    window.show_map(False)
    sel._list.setCurrentItem(next(i for i in sel._items() if i.text() == "C41"))
    assert mv.selected() == ["C40"]  # the map is left alone while hidden
    window._diagram_view.cleanup()
    del app


def test_view_switch_and_wording(tmp_path):
    app, window = _audit_heavy_window(tmp_path)
    window.show()
    assert not window.map_visible() and window._diagram_view_btn.isChecked()  # the default
    window._map_btn.click()
    assert window.map_visible() and window._map_btn.isChecked()
    assert not window._options_bar._orientation.isVisible()  # diagram-only, hidden on the map
    window._diagram_view_btn.click()
    assert not window.map_visible() and window._options_bar._orientation.isVisible()
    assert window._selector._title.text() == "Tables (71)"
    assert window._selector._count.text().endswith("ticked for the diagram")
    window._map_view.select(["t3", "t4"])
    window._map_view.selection_changed.emit(["t3", "t4"])
    marked = [i.text() for i in window._selector._items() if i.data(app_module._ROLE_MAPSEL)]
    assert marked == ["t3", "t4"]
    window._diagram_view.cleanup()
    del app


def test_map_cluster_click_keyboard_and_light_colours(tmp_path):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    app, window = _audit_heavy_window(tmp_path)
    window.show()
    window.show_map(True)
    mv = window._map_view
    m = mv.schema_map()
    biggest = m.communities[0]
    mv.select_cluster(0)
    assert mv.selected() == sorted(biggest.members)
    mv._view.setFocus()
    mv._on_key(QKeyEvent(QEvent.KeyPress, app_module.Qt.Key_Right, app_module.Qt.NoModifier))
    assert mv._current in m.nodes
    opened = []
    mv.table_activated.connect(lambda n, d: opened.append((n, d)))
    mv._on_key(QKeyEvent(QEvent.KeyPress, app_module.Qt.Key_Return, app_module.Qt.NoModifier))
    assert opened == [(mv._current, True)]
    colour = mv._unconnected.styleSheet()
    assert "#000000" not in colour  # the muted label kept its tone
    window._diagram_view.cleanup()
    del app


def test_cluster_sort_adds_a_header_per_cluster():
    app, window = _list_window()
    sel = window._selector
    sel.cluster_provider = lambda: {
        "msdyn_project": (0, "msdyn_project"), "msdyn_task": (0, "msdyn_project"),
        "account": (1, "account"), "hsl_booking": (0, "msdyn_project"),
    }
    sel._sort.setCurrentIndex(sel._sort.findData("cluster"))
    headers = [(i.text(), i.data(app_module._ROLE_GROUP)) for i in sel._items() if i.data(app_module._ROLE_GROUP)]
    assert headers == [("msdyn_project", "msdyn_project · 3 tables"),
                       ("account", "account · 1 tables"), ("lonely", "Unconnected · 1 tables")]
    sel._sort.setCurrentIndex(sel._sort.findData("name"))
    assert not any(i.data(app_module._ROLE_GROUP) for i in sel._items())
    window._diagram_view.cleanup()
    del app


def test_zoom_readout_includes_the_fit_scale():
    import xsltomermaid.diagram_view as diagram_view

    if not diagram_view.WEBENGINE_AVAILABLE:
        pytest.skip("PySide6 WebEngine not available")
    app = QApplication.instance() or QApplication([])
    view = diagram_view.DiagramView()
    view._on_fit_scale(0.55)
    assert view._zoom_label.text() == "55%"
    view.cleanup()
    del app


def test_saving_a_table_list_reports_write_errors(tmp_path, monkeypatch):
    app, window = _list_window()
    window._loaded_name = "x.xlsx"
    monkeypatch.setattr(app_module.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "missing" / "list.toml"), ""))
    warned = []
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *a, **k: warned.append(a[1]))
    window.save_table_selection_toml()
    assert warned == ["Couldn't save the table list"]
    window._diagram_view.cleanup()
    del app


def test_a_saved_table_list_brings_back_columns_order_and_labels(tmp_path, monkeypatch):
    app, window = _inspector_window(tmp_path)
    monkeypatch.setattr(window, "_report_saved", lambda path: None)
    window._selector.clear_selection()
    window._selector.check_tables(["Customer", "Order"])
    window._render_selection()
    window._focus_table("Customer")
    cols = window._columns
    next(r for r in cols._rows() if r.text(0) == "Email").setCheckState(0, app_module.Qt.Unchecked)
    cols._tree.setCurrentItem(cols._tree.topLevelItem(1))
    cols._move(-1)  # Customer gets its own order
    order = [r.text(0) for r in cols._rows()]
    cols._keys_first.setChecked(False)  # on by default, so save the change
    window._diagram_view._on_bridge("label", '["Customer|Order|0", 90, 28, 19]')
    path = tmp_path / "list.toml"
    monkeypatch.setattr(app_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    window.save_table_selection_toml()
    text = path.read_text(encoding="utf-8")
    assert 'hidden_columns = [["customer", "email"]]' in text and "label_layout" in text
    window._diagram_view.cleanup()

    again = app_module.MainWindow()
    sample = tmp_path / "s.xlsx"
    again.load_file(str(sample))
    monkeypatch.setattr(app_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    again.load_table_selection_toml()
    assert set(again._selector.selected_tables()) == {"Customer", "Order"}
    assert ("customer", "email") in again._columns.excluded_pairs()
    assert "Email" not in again._mermaid_text.split("Order {")[0]  # left out of the diagram
    again._focus_table("Customer")
    assert [r.text(0) for r in again._columns._rows()] == order  # the dragged order
    assert again._columns._sort.currentData() == "dragged"
    assert not again._columns._keys_first.isChecked()
    assert again._diagram_view.label_edits() == {"Customer|Order|0": [90.0, 28.0, 19.0]}
    again._diagram_view.cleanup()
    del app


def test_cluster_header_rows_are_double_height_and_sorting_keeps_the_open_table():
    app, window = _list_window()
    sel = window._selector
    sel.cluster_provider = lambda: {"msdyn_project": (0, "msdyn_project"), "msdyn_task": (0, "msdyn_project")}
    window._focus_table("msdyn_task")
    assert window._columns.current_table() == "msdyn_task"
    sel._sort.setCurrentIndex(sel._sort.findData("cluster"))
    assert window._columns.current_table() == "msdyn_task"  # not emptied by the re-sort
    rows = list(sel._items())
    header_row = sel._list.row(next(i for i in rows if i.data(app_module._ROLE_GROUP)))
    plain_row = sel._list.row(next(i for i in rows if not i.data(app_module._ROLE_GROUP)))
    assert sel._list.sizeHintForRow(header_row) >= 2 * sel._list.sizeHintForRow(plain_row) - 1
    window._diagram_view.cleanup()
    del app


def test_export_tables_writes_the_ticked_columns(tmp_path, monkeypatch):
    import json

    from xsltomermaid import schema_export_dialog

    app = QApplication.instance() or QApplication([])
    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))
    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._selector.clear_selection()
    window._selector.check_tables(["Customer", "Order"])

    out = tmp_path / "tables.json"
    seen = {}

    def fake_exec(dialog):
        dialog._format_group.buttons()[1].setChecked(True)  # JSON
        seen["summary"] = dialog._summary.text()
        dialog.accept()
        return 1

    monkeypatch.setattr(schema_export_dialog.TableExportDialog, "exec", fake_exec)
    monkeypatch.setattr(
        app_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), "")
    )
    window.export_tables()

    data = json.loads(out.read_text(encoding="utf-8"))
    assert {t["name"] for t in data["tables"]} == {"Customer", "Order"}
    assert data["relationships"][0]["childTable"] == "Order"
    assert "Exports" in seen["summary"]
    del app


def test_export_single_table_greys_out_moot_options(tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from xsltomermaid import schema_export_dialog
    from xsltomermaid.config import app_settings

    app = QApplication.instance() or QApplication([])
    sample = tmp_path / "sample.xlsx"
    _ensure_sample(str(sample))
    window = app_module.MainWindow()
    window.load_file(str(sample))
    window._selector.clear_selection()  # right-click works on unticked tables too
    app_settings().setValue("table_export/sheet_per_table", True)

    out = tmp_path / "order.xlsx"
    seen = {}

    def fake_exec(dialog):
        dialog._format_group.buttons()[2].setChecked(True)  # Excel
        seen["title"] = dialog.windowTitle()
        seen["summary"] = dialog._summary.text()
        seen["enabled"] = {
            name: getattr(dialog, name).isEnabled()
            for name in ("_sheets", "_summary_sheet", "_relationships", "_hide_system",
                         "_every_column")
        }
        dialog.accept()
        return 1

    monkeypatch.setattr(schema_export_dialog.TableExportDialog, "exec", fake_exec)
    monkeypatch.setattr(
        app_module.QFileDialog, "getSaveFileName",
        lambda _parent, _title, default, _filter: (seen.setdefault("default", default)
                                                  and str(out), ""),
    )
    window._selector.export_requested.emit("Order")

    assert seen["title"] == "Export table Order"
    assert seen["summary"].startswith("Exports Order (4 columns)")
    assert seen["default"].endswith("sample_Order.xlsx")
    assert not any(seen["enabled"].values())  # one sheet, no self-links, …
    wb = load_workbook(out)
    assert wb.sheetnames == ["Columns"]
    assert wb["Columns"].max_row == 5
    # The forced one-sheet layout isn't remembered over the user's choice.
    assert app_settings().value("table_export/sheet_per_table") in (True, "true")

    # The bottom Export menu offers the same exporter.
    labels = [a.text() for a in window._export_btn.menu().actions()]
    assert "Export &tables and columns (CSV, JSON, Excel)…" in labels
    del app


def test_keys_are_listed_first_by_default():
    from xsltomermaid.excel_to_mermaid import Column, Table

    app = QApplication.instance() or QApplication([])
    table = Table("dbo", "T", [
        Column("dbo", "T", 1, "name", "varchar"),
        Column("dbo", "T", 2, "ParentId", "int", foreign_key_reference="dbo.P.Id"),
        Column("dbo", "T", 3, "Id", "int", is_primary_key=True),
    ])
    selector = app_module.ColumnSelector()
    selector.show_table(table)
    assert selector._keys_first.isChecked()
    assert [c.name for c in selector.ordered_columns(table)] == ["Id", "ParentId", "name"]
    assert [r.text(0) for r in selector._rows()] == ["Id", "ParentId", "name"]
    del app
