"""Write a Dataverse FetchXML query that joins the diagram's tables on their foreign keys.

Pure Python (no Qt), like :mod:`sql_query`. The input is the schema the
diagram shows: the selected tables, with the columns chosen in the Columns tab
in their chosen order, and the relationships between those tables.

FetchXML links tables with ``<link-entity>`` nested inside the entity or
link-entity it joins to, so a chain of foreign keys becomes nested elements.
"""

from __future__ import annotations

from collections import deque
from xml.sax.saxutils import escape

from .excel_to_mermaid import Relationship, Schema, Table
from .sql_query import unique_alias

JOIN_TYPES = ("INNER", "LEFT")
MAX_TOP = 5000
_LINK_TYPES = {"INNER": "inner", "LEFT": "outer"}


def _attr(value: object) -> str:
    """A double-quoted XML attribute value."""
    return '"' + escape(str(value), {'"': "&quot;"}) + '"'


def _comment(text: str) -> str:
    """An XML comment that stays valid even if ``text`` contains '-' runs."""
    text = str(text).replace("--", "- -")
    if text.endswith("-"):
        text += " "
    return f"<!-- {text} -->"


def _aliases(tables: list[Table]) -> dict[str, str]:
    """One unique alias per table (``c``, ``o``, ``ol``; ``o2`` on a clash)."""
    taken: set[str] = set()
    return {table.name.lower(): unique_alias(table.name, taken) for table in tables}


def _link_columns(rel: Relationship, linked: str) -> tuple[str, str] | None:
    """The ``(from, to)`` columns for a link to ``linked``.

    In FetchXML ``from`` is the column in the linked element and ``to`` the
    column in the containing element. None when the sheet doesn't say which
    columns the foreign key uses, or the two sides disagree on how many.
    """
    if not rel.child_columns or len(rel.child_columns) != len(rel.parent_columns):
        return None
    if linked == rel.child_table.lower():
        return rel.child_columns[0], rel.parent_columns[0]
    return rel.parent_columns[0], rel.child_columns[0]


def generate_fetchxml(
    schema: Schema,
    root: str | None = None,
    join: str = "INNER",
    top: int = 0,
    active_only: bool = False,
    full_schema: Schema | None = None,
) -> str:
    """A ``<fetch>`` over ``schema.tables``, linked along ``schema.relationships``.

    ``root`` is the entity the query starts from (default: the first table);
    links follow a breadth-first walk of the foreign keys out from it, nested
    under the table they attach to. ``join`` is ``"INNER"`` (``link-type``
    ``inner``) or ``"LEFT"`` (``outer``). ``top`` is ``fetch/@top`` (0 leaves it
    off; FetchXML caps it at 5,000).

    Each table's columns become ``<attribute>`` elements, in the Columns tab's
    order. FetchXML returns every attribute when none are listed, so a table
    left with no columns is noted in a comment.

    ``active_only`` adds ``statecode = 0`` as a filter on every entity that has
    one. ``full_schema`` (the whole sheet) is where columns are looked up, as
    ``schema`` may have had some left out.

    Anything FetchXML can't express cleanly is written as an XML comment
    rather than silently dropped: unknown join columns, extra columns of a
    composite key (FetchXML links one column pair), a self-reference, a second
    foreign key between joined tables, and tables with no path to the root.
    """
    tables = list(schema.tables)
    if not tables:
        return "<!-- No tables selected. -->\n"
    join = join.upper()
    if join not in JOIN_TYPES:
        raise ValueError(f"join must be one of {JOIN_TYPES}, not {join!r}")
    try:
        top = int(top)
    except (TypeError, ValueError):
        raise ValueError(f"top must be an integer between 0 and {MAX_TOP}") from None
    if top < 0 or top > MAX_TOP:
        raise ValueError(f"top must be between 0 and {MAX_TOP}, not {top!r}")

    link_type = _LINK_TYPES[join]
    by_name = {t.name.lower(): t for t in tables}
    root_table = by_name.get((root or "").lower(), tables[0])
    root_key = root_table.name.lower()
    aliases = _aliases(tables)
    full = {t.name.lower(): t for t in (full_schema.tables if full_schema else tables)}

    # Breadth-first from the root. Each relationship that first reaches a table
    # becomes a link-entity nested under the table it was reached from.
    children: dict[str, list[tuple[Relationship, str]]] = {}
    seen = {root_key}
    used: set[int] = set()
    queue = deque([root_key])
    while queue:
        current = queue.popleft()
        for i, rel in enumerate(schema.relationships):
            parent, child = rel.parent_table.lower(), rel.child_table.lower()
            if parent == child or current not in (parent, child):
                continue
            other = child if current == parent else parent
            if other in seen or other not in by_name:
                continue
            seen.add(other)
            used.add(i)
            children.setdefault(current, []).append((rel, other))
            queue.append(other)

    notes: list[str] = []
    no_state: list[str] = []  # tables with no statecode column
    no_attrs: list[str] = []  # tables with no columns selected

    def render_children(key: str, indent: str) -> list[str]:
        table = by_name[key]
        out: list[str] = []
        if table.columns:
            for column in table.columns:
                out.append(f"{indent}<attribute name={_attr(column.name)} />")
        else:
            no_attrs.append(table.name)
        if active_only:
            columns = full.get(key, table).columns
            state = next(
                (c.name for c in columns if c.name.lower() == "statecode"), None
            )
            if state:
                out.append(f"{indent}<filter>")
                out.append(
                    f"{indent}  <condition attribute={_attr(state)} "
                    'operator="eq" value="0" />'
                )
                out.append(f"{indent}</filter>")
            else:
                no_state.append(table.name)
        for rel, other_key in children.get(key, []):
            out.extend(render_link(rel, key, other_key, indent))
        return out

    def render_link(
        rel: Relationship, parent_key: str, other_key: str, indent: str
    ) -> list[str]:
        other = by_name[other_key]
        attrs = [f"name={_attr(other.plain_name)}"]
        columns = _link_columns(rel, other_key)
        composite = (
            len(rel.child_columns) > 1
            and len(rel.child_columns) == len(rel.parent_columns)
        )
        if columns is not None:
            from_col, to_col = columns
            attrs.append(f"from={_attr(from_col)}")
            attrs.append(f"to={_attr(to_col)}")
        attrs.append(f'link-type="{link_type}"')
        attrs.append(f"alias={_attr(aliases[other_key])}")

        out: list[str] = []
        if columns is None:
            out.append(
                f"{indent}"
                + _comment(
                    f"TODO: join columns unknown for {other.name}."
                    f"{rel.label or '?'} → {by_name[parent_key].name}"
                )
            )
        elif composite:
            from_col, to_col = columns
            out.append(
                f"{indent}"
                + _comment(
                    f"Composite foreign key {rel.child_table}("
                    f"{', '.join(rel.child_columns)}) → {rel.parent_table}("
                    f"{', '.join(rel.parent_columns)}): FetchXML link-entity matches "
                    f"only one column pair; this links {other.name}.{from_col} to "
                    f"{by_name[parent_key].name}.{to_col}. Add filters for the other "
                    "columns if needed."
                )
            )

        inner = render_children(other_key, indent + "  ")
        opening = f"{indent}<link-entity {' '.join(attrs)}"
        if inner:
            out.append(opening + ">")
            out.extend(inner)
            out.append(f"{indent}</link-entity>")
        else:
            out.append(opening + " />")
        return out

    top_attr = f" top={_attr(top)}" if top else ""
    lines = [f"<fetch{top_attr}>"]
    entity_attrs = f"name={_attr(root_table.plain_name)}"
    body = render_children(root_key, "    ")
    if body:
        lines.append(f"  <entity {entity_attrs}>")
        lines.extend(body)
        lines.append("  </entity>")
    else:
        lines.append(f"  <entity {entity_attrs} />")
    lines.append("</fetch>")

    if no_state:
        notes.append(
            f"Active records only: no statecode column in {', '.join(no_state)}."
        )
    if no_attrs:
        if len(no_attrs) == len(seen):
            notes.append(
                "No columns were chosen in the Columns tab: FetchXML returns "
                "every attribute when none are listed."
            )
        else:
            for name in no_attrs:
                notes.append(
                    f"No attributes chosen for {name} in the Columns tab: FetchXML "
                    "returns all of its attributes when none are listed."
                )

    # Everything that didn't become a link-entity, said out loud.
    for i, rel in enumerate(schema.relationships):
        if i in used:
            continue
        parent, child = rel.parent_table.lower(), rel.child_table.lower()
        if parent not in by_name or child not in by_name:
            continue
        if parent == child:
            notes.append(
                f"{rel.child_table} references itself through {rel.label or '?'}; "
                "add a second <link-entity> for the table under an alias if you need that."
            )
        elif rel.child_columns and len(rel.child_columns) == len(rel.parent_columns):
            pairs = ", ".join(
                f"{aliases[child]}.{c} = {aliases[parent]}.{p}"
                for c, p in zip(rel.child_columns, rel.parent_columns)
            )
            notes.append(f"Also related: {pairs}  ({rel.child_table}.{rel.label})")
        else:
            notes.append(
                f"Also related: {rel.child_table}.{rel.label or '?'} → {rel.parent_table} "
                "(join columns unknown)"
            )
    missing = [t.name for t in tables if t.name.lower() not in seen]
    if missing:
        notes.append(
            "Not joined (no foreign-key path to "
            f"{root_table.name}): {', '.join(missing)}. Use “Grow selection” in the "
            "table list (Add related tables, or trace a path) to bring in the tables "
            "that connect them."
        )

    text = "\n".join(lines) + "\n"
    if notes:
        text += "\n" + "\n".join(_comment(note) for note in notes) + "\n"
    return text
