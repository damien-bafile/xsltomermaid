"""Tests for the .xsmproj project format (no Qt)."""

from __future__ import annotations

import json

import pytest

from xsltomermaid.project import (
    Project,
    ProjectError,
    dump_project,
    load_project,
    resolve_source,
)
from xsltomermaid.selection_preset import Preset


def _project(source) -> Project:
    return Project(
        source_path=str(source),
        preset=Preset(
            "schema.xlsx",
            ["Order", "Customer"],
            hidden_columns={("customer", "email")},
            column_order={"customer": ["customerid", "name"]},
            column_sort="name",
            keys_first=False,
            label_layout={"rel1": [15, 4, -2]},
            query={"design": {"tables": []}, "positions": {}, "expanded": []},
        ),
        options={
            "orientation": "TB",
            "theme": "monadelphous",
            "background": "#ffffff",
            "font": 14,
        },
        view={"canvas": "diagram", "details_open": True, "details_tab": "Columns"},
    )


def test_project_round_trip(tmp_path):
    source = tmp_path / "schema.xlsx"
    source.write_bytes(b"not really an xlsx, just a fingerprint target")
    project_path = tmp_path / "workspace.xsmproj"

    dump_project(_project(source), str(project_path))
    loaded = load_project(str(project_path))

    assert loaded.source_path == str(source)
    assert loaded.source_relative == "schema.xlsx"
    assert loaded.source_fingerprint["size"] == source.stat().st_size
    assert loaded.preset.filename == "schema.xlsx"
    assert loaded.preset.selected_tables == ["Order", "Customer"]
    assert loaded.preset.hidden_columns == {("customer", "email")}
    assert loaded.preset.column_order == {"customer": ["customerid", "name"]}
    assert loaded.preset.column_sort == "name"
    assert loaded.preset.keys_first is False
    assert loaded.preset.label_layout == {"rel1": [15.0, 4.0, -2.0]}
    assert loaded.preset.query == {"design": {"tables": []}, "positions": {}, "expanded": []}
    assert loaded.options["theme"] == "monadelphous"
    assert loaded.view["details_tab"] == "Columns"
    assert resolve_source(loaded, str(project_path)) == str(source)


def test_project_uses_a_relative_source_after_the_folder_moves(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    source = old / "schema.xlsx"
    source.write_bytes(b"x")
    project_path = old / "workspace.xsmproj"
    dump_project(_project(source), str(project_path))

    moved = tmp_path / "moved"
    moved.mkdir()
    (moved / "schema.xlsx").write_bytes(b"x")
    loaded = load_project(str(project_path))
    loaded.source_path = str(tmp_path / "vanished" / "schema.xlsx")
    assert resolve_source(loaded, str(moved / "workspace.xsmproj")) == str(
        moved / "schema.xlsx"
    )


def test_project_without_source_resolves_to_empty(tmp_path):
    project = _project(tmp_path / "missing.xlsx")
    project.source_relative = ""
    assert resolve_source(project, str(tmp_path / "workspace.xsmproj")) == ""


def test_project_rejects_other_or_newer_files(tmp_path):
    path = tmp_path / "bad.xsmproj"
    path.write_text(json.dumps({"format": "something-else"}), encoding="utf-8")
    with pytest.raises(ProjectError):
        load_project(str(path))

    path.write_text(
        json.dumps({"format": "xsltomermaid-project", "version": 99}),
        encoding="utf-8",
    )
    with pytest.raises(ProjectError, match="newer version"):
        load_project(str(path))

    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProjectError, match="not a valid"):
        load_project(str(path))


def test_project_rejects_bad_preset_values(tmp_path):
    path = tmp_path / "bad.xsmproj"
    path.write_text(
        json.dumps(
            {
                "format": "xsltomermaid-project",
                "version": 1,
                "source": {"path": "", "relative": "", "fingerprint": {}},
                "preset": {"selected_tables": "not a list"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ProjectError, match="selected_tables"):
        load_project(str(path))
