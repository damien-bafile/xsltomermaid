"""Project files: a workbook link plus the app's per-project state.

A project is a small JSON document. It deliberately stores a *reference* to
the source workbook rather than a copy of the spreadsheet, plus the same
selection/column/label/query state as a ``.toml`` preset and the diagram/session
options needed to recreate the work.

Keep this module UI-free so the format can be unit-tested and, later, read by
other tools.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from . import __version__
from .selection_preset import Preset

PROJECT_FORMAT = "xsltomermaid-project"
PROJECT_VERSION = 1
PROJECT_EXTENSION = ".xsmproj"


class ProjectError(ValueError):
    """A project file is malformed or was written by a newer app."""


@dataclass
class Project:
    """The portable part of a project (no Qt widgets)."""

    source_path: str = ""
    source_relative: str = ""
    source_fingerprint: dict = field(default_factory=dict)
    preset: Preset = field(default_factory=Preset)
    options: dict = field(default_factory=dict)
    view: dict = field(default_factory=dict)
    app_version: str = ""


def file_fingerprint(path: str) -> dict:
    """Cheap identity for a workbook: size + nanosecond mtime.

    This is only a hint (to warn when the source changed); it is not a
    checksum and must never be used for security decisions.
    """
    stat = os.stat(path)
    fingerprint = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return fingerprint


def _project_relative(source: str, project_path: str) -> str:
    """A relative source path when both live on the same drive."""
    if not source or not project_path:
        return ""
    try:
        relative = os.path.relpath(
            os.path.abspath(source), os.path.dirname(os.path.abspath(project_path))
        )
    except ValueError:  # different Windows drives
        return ""
    # Forward slashes keep the relative link meaningful if the project moves
    # between Windows and another OS; absolute paths remain platform-specific.
    return relative.replace("\\", "/")


def resolve_source(project: Project, project_path: str) -> str:
    """The workbook a project points at, or "" if it cannot be found.

    Relative first (so a moved project folder keeps working), then the stored
    absolute path.
    """
    candidates: list[str] = []
    if project.source_relative:
        candidates.append(
            os.path.normpath(
                os.path.join(os.path.dirname(os.path.abspath(project_path)),
                             project.source_relative)
            )
        )
    if project.source_path:
        candidates.append(os.path.abspath(project.source_path))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return ""


def _normalise_tables(names) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for raw in names:
        if not isinstance(raw, str):
            raise ProjectError("'selected_tables' must be a list of strings.")
        name = raw.strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        unique.append(name)
    return unique


def preset_to_dict(preset: Preset) -> dict:
    """Convert a Preset to the JSON shape used by project files."""
    hidden = None
    if preset.hidden_columns is not None:
        hidden = sorted([table, column] for table, column in preset.hidden_columns)
    custom = None
    if preset.column_order is not None:
        custom = {table: list(columns) for table, columns in preset.column_order.items()}
    return {
        "filename": preset.filename,
        "selected_tables": list(preset.selected_tables),
        "hidden_columns": hidden,
        "column_order": custom,
        "column_sort": preset.column_sort,
        "keys_first": preset.keys_first,
        "label_layout": (
            {key: list(value) for key, value in preset.label_layout.items()}
            if preset.label_layout is not None
            else None
        ),
        "query": preset.query,
    }


def preset_from_dict(raw) -> Preset:
    """Validate and convert the JSON preset block."""
    if raw is None:
        return Preset()
    if not isinstance(raw, dict):
        raise ProjectError("'preset' must be an object.")

    filename = raw.get("filename", "")
    selected = raw.get("selected_tables", [])
    if not isinstance(filename, str):
        raise ProjectError("'preset.filename' must be a string.")
    if not isinstance(selected, list):
        raise ProjectError("'preset.selected_tables' must be a list of strings.")
    preset = Preset(filename.strip(), _normalise_tables(selected))

    hidden = raw.get("hidden_columns")
    if hidden is not None:
        if not isinstance(hidden, list) or not all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(value, str) for value in pair)
            for pair in hidden
        ):
            raise ProjectError(
                "'preset.hidden_columns' must be [table, column] pairs."
            )
        preset.hidden_columns = {
            (table.lower(), column.lower()) for table, column in hidden
        }

    custom = raw.get("column_order")
    if custom is not None:
        if not isinstance(custom, dict) or not all(
            isinstance(table, str)
            and isinstance(columns, list)
            and all(isinstance(column, str) for column in columns)
            for table, columns in custom.items()
        ):
            raise ProjectError(
                "'preset.column_order' must map tables to lists of columns."
            )
        preset.column_order = {
            table.lower(): [column.lower() for column in columns]
            for table, columns in custom.items()
        }

    sort = raw.get("column_sort")
    if sort is not None:
        if sort not in ("order", "name", "name_desc", "type"):
            raise ProjectError(
                "'preset.column_sort' must be order, name, name_desc or type."
            )
        preset.column_sort = sort

    keys_first = raw.get("keys_first")
    if keys_first is not None:
        if not isinstance(keys_first, bool):
            raise ProjectError("'preset.keys_first' must be true or false.")
        preset.keys_first = keys_first

    labels = raw.get("label_layout")
    if labels is not None:
        if not isinstance(labels, dict) or not all(
            isinstance(key, str)
            and isinstance(value, list)
            and len(value) == 3
            and all(
                isinstance(number, (int, float)) and not isinstance(number, bool)
                for number in value
            )
            for key, value in labels.items()
        ):
            raise ProjectError(
                "'preset.label_layout' must map labels to [angle, dx, dy]."
            )
        preset.label_layout = {
            key: [float(number) for number in value]
            for key, value in labels.items()
        }

    query = raw.get("query")
    if query is not None and not isinstance(query, dict):
        raise ProjectError("'preset.query' must be an object.")
    preset.query = query
    return preset


def project_to_dict(project: Project, project_path: str) -> dict:
    """The JSON-ready document for ``project`` saved at ``project_path``."""
    source = os.path.abspath(project.source_path) if project.source_path else ""
    relative = _project_relative(source, project_path)
    fingerprint = project.source_fingerprint
    if source and os.path.isfile(source):
        fingerprint = file_fingerprint(source)
    return {
        "format": PROJECT_FORMAT,
        "version": PROJECT_VERSION,
        "app_version": __version__,
        "source": {
            "path": source,
            "relative": relative,
            "name": os.path.basename(source) if source else "",
            "fingerprint": fingerprint or {},
        },
        "preset": preset_to_dict(project.preset),
        "options": project.options,
        "view": project.view,
    }


def dump_project(project: Project, path: str) -> None:
    """Write a project atomically (temp file in the same folder, then replace)."""
    document = project_to_dict(project, path)
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent and not os.path.isdir(parent):
        raise OSError(f"The folder does not exist: {parent}")
    temporary = target + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, target)
    finally:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass


def load_project(path: str) -> Project:
    """Read and validate a project file."""
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, UnicodeDecodeError) as exc:
        raise ProjectError(f"Could not read the project: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProjectError("This is not a valid xsltomermaid project file.") from exc

    if not isinstance(document, dict):
        raise ProjectError("This is not a valid xsltomermaid project file.")
    if document.get("format") != PROJECT_FORMAT:
        raise ProjectError("This is not an xsltomermaid project file.")
    version = document.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ProjectError("The project format version is missing or invalid.")
    if version > PROJECT_VERSION:
        raise ProjectError(
            "This project was saved by a newer version of xsltomermaid. "
            "Update the app before opening it."
        )

    source = document.get("source", {})
    if not isinstance(source, dict):
        raise ProjectError("'source' must be an object.")
    source_path = source.get("path", "")
    source_relative = source.get("relative", "")
    if not isinstance(source_path, str) or not isinstance(source_relative, str):
        raise ProjectError("'source.path' and 'source.relative' must be strings.")
    fingerprint = source.get("fingerprint", {})
    if not isinstance(fingerprint, dict):
        raise ProjectError("'source.fingerprint' must be an object.")

    options = document.get("options", {})
    view = document.get("view", {})
    if not isinstance(options, dict):
        raise ProjectError("'options' must be an object.")
    if not isinstance(view, dict):
        raise ProjectError("'view' must be an object.")

    return Project(
        source_path=source_path,
        source_relative=source_relative,
        source_fingerprint=fingerprint,
        preset=preset_from_dict(document.get("preset")),
        options=options,
        view=view,
        app_version=str(document.get("app_version", "")),
    )
