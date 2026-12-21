"""Tests for the FetchXML generator (no Qt needed)."""

import xml.etree.ElementTree as ET

import pytest

from xsltomermaid.excel_to_mermaid import (
    Column,
    Relationship,
    Schema,
    Table,
    build_schema,
    filter_columns,
)
from xsltomermaid.fetchxml_query import MAX_TOP, generate_fetchxml

from test_excel_to_mermaid import COMPOSITE_ROWS, SAMPLE_ROWS


def test_simple_query_joins_through_link_entity():
    xml = generate_fetchxml(build_schema(SAMPLE_ROWS), top=100)
    root = ET.fromstring(xml)
    assert root.tag == "fetch" and root.attrib == {"top": "100"}
    entity = root.find("entity")
    assert entity.attrib == {"name": "Customer"}
    assert [a.attrib["name"] for a in entity.findall("attribute")] == [
        "CustomerID",
        "Name",
    ]
    link = entity.find("link-entity")
    assert link.attrib == {
        "name": "Order",
        "from": "CustomerID",
        "to": "CustomerID",
        "link-type": "inner",
        "alias": "o",
    }
    assert [a.attrib["name"] for a in link.findall("attribute")] == [
        "OrderID",
        "CustomerID",
        "Total",
    ]
    assert xml.startswith('<fetch top="100">\n  <entity name="Customer">\n')


def _dynamics_schema():
    """account <- contact (via parentcustomerid); only account has statecode."""
    return Schema(
        tables=[
            Table("dbo", "account", [
                Column("dbo", "account", 1, "accountid", "guid", is_primary_key=True),
                Column("dbo", "account", 2, "name", "nvarchar"),
                Column("dbo", "account", 3, "statecode", "int"),
            ]),
            Table("dbo", "contact", [
                Column("dbo", "contact", 1, "contactid", "guid", is_primary_key=True),
                Column("dbo", "contact", 2, "parentcustomerid", "guid",
                       foreign_key_reference="dbo.account.accountid"),
            ]),
            Table("dbo", "note", [
                Column("dbo", "note", 1, "regarding", "guid",
                       foreign_key_reference="dbo.account.accountid"),
            ]),
        ],
        relationships=[
            Relationship("account", "contact", "parentcustomerid",
                         ("parentcustomerid",), ("accountid",)),
            Relationship("account", "note", "regarding", ("regarding",), ("accountid",)),
        ],
    )


def test_link_from_and_to_follow_the_foreign_key_direction():
    schema = _dynamics_schema()
    account = ET.fromstring(generate_fetchxml(schema, root="account")).find("entity")
    contact_link = account.find("link-entity")
    # Linked table is the child: its FK is from, the containing table's key is to.
    assert contact_link.attrib["name"] == "contact"
    assert contact_link.attrib["from"] == "parentcustomerid"
    assert contact_link.attrib["to"] == "accountid"

    contact = ET.fromstring(generate_fetchxml(schema, root="contact")).find("entity")
    account_link = contact.find("link-entity")
    # Linked table is the parent: its key is from, the containing table's FK is to.
    assert account_link.attrib["name"] == "account"
    assert account_link.attrib["from"] == "accountid"
    assert account_link.attrib["to"] == "parentcustomerid"


def test_links_are_nested_under_the_table_they_attach_to():
    schema = Schema(
        tables=[
            Table("", "A", [Column("", "A", 1, "ID", "int", is_primary_key=True)]),
            Table("", "B", [
                Column("", "B", 1, "ID", "int", is_primary_key=True),
                Column("", "B", 2, "AID", "int", foreign_key_reference="A.ID"),
            ]),
            Table("", "C", [
                Column("", "C", 1, "ID", "int", is_primary_key=True),
                Column("", "C", 2, "BID", "int", foreign_key_reference="B.ID"),
            ]),
        ],
        relationships=[
            Relationship("A", "B", "AID", ("AID",), ("ID",)),
            Relationship("B", "C", "BID", ("BID",), ("ID",)),
        ],
    )
    root = ET.fromstring(generate_fetchxml(schema, root="A", join="LEFT"))
    entity = root.find("entity")
    b = entity.find("link-entity")
    assert b.attrib["name"] == "B" and b.attrib["link-type"] == "outer"
    assert (b.attrib["from"], b.attrib["to"], b.attrib["alias"]) == ("AID", "ID", "b")
    c = b.find("link-entity")
    assert c.attrib["name"] == "C" and c.attrib["link-type"] == "outer"
    assert (c.attrib["from"], c.attrib["to"], c.attrib["alias"]) == ("BID", "ID", "c")
    assert entity.findall("link-entity") == [b]  # C is nested, not a sibling


def test_active_filter_and_notes_per_table():
    schema = _dynamics_schema()
    plain = generate_fetchxml(schema)
    assert "<filter>" not in plain  # off by default
    assert "top=" not in plain

    xml = generate_fetchxml(schema, active_only=True, top=25)
    root = ET.fromstring(xml)
    assert root.attrib["top"] == "25"
    entity = root.find("entity")
    condition = entity.find("filter/condition")
    assert condition.attrib == {
        "attribute": "statecode",
        "operator": "eq",
        "value": "0",
    }
    # Only the table that has statecode gets the filter...
    assert all(link.find("filter") is None for link in entity.findall("link-entity"))
    # ...and the rest are named in a comment.
    assert "Active records only: no statecode column in contact, note." in xml


def test_filters_use_columns_left_out_in_the_columns_tab():
    full = _dynamics_schema()
    trimmed = filter_columns(full, {("account", "statecode")})
    xml = generate_fetchxml(trimmed, active_only=True, full_schema=full)
    root = ET.fromstring(xml)
    entity = root.find("entity")
    assert entity.find("filter/condition").attrib["attribute"] == "statecode"
    assert "statecode" not in [a.attrib["name"] for a in entity.findall("attribute")]


def test_composite_key_links_the_first_pair_and_says_so():
    xml = generate_fetchxml(build_schema(COMPOSITE_ROWS), root="OrderLine", join="LEFT")
    assert "Composite foreign key Shipment(OrderID, LineNo) → OrderLine(OrderID, LineNo)" in xml
    assert "FetchXML link-entity matches only one column pair" in xml
    assert "this links Shipment.OrderID to OrderLine.OrderID" in xml
    root = ET.fromstring(xml)
    entity = root.find("entity")
    shipment = next(
        link for link in entity.findall("link-entity") if link.attrib["name"] == "Shipment"
    )
    assert shipment.attrib["from"] == "OrderID"
    assert shipment.attrib["to"] == "OrderID"
    # The second composite FK to the same table is noted, not joined.
    assert "Also related: s.ReturnOrderID = ol.OrderID" in xml


def test_unconnected_tables_and_unknown_columns_are_commented():
    schema = Schema(
        tables=[
            Table("", "A", [Column("", "A", 1, "Id", "int")]),
            Table("", "B", [Column("", "B", 1, "AId", "int")]),
            Table("", "Z", [Column("", "Z", 1, "Id", "int")]),
        ],
        relationships=[Relationship("A", "B", "AId")],  # columns unknown
    )
    xml = generate_fetchxml(schema)
    assert "<!-- TODO: join columns unknown for B.AId → A -->" in xml
    assert "<!-- Not joined (no foreign-key path to A): Z." in xml
    root = ET.fromstring(xml)
    link = root.find("entity/link-entity")
    assert link.attrib["name"] == "B"
    assert "from" not in link.attrib and "to" not in link.attrib


def test_self_reference_and_extra_relationship_are_noted():
    self_schema = Schema(
        tables=[Table("", "Emp", [Column("", "Emp", 1, "Id", "int")])],
        relationships=[Relationship("Emp", "Emp", "ManagerId", ("ManagerId",), ("Id",))],
    )
    self_xml = generate_fetchxml(self_schema)
    assert "Emp references itself through ManagerId" in self_xml
    assert ET.fromstring(self_xml).find("entity/link-entity") is None

    extra = Schema(
        tables=[
            Table("", "A", [
                Column("", "A", 1, "ID", "int"),
                Column("", "A", 2, "OtherID", "int"),
            ]),
            Table("", "B", [
                Column("", "B", 1, "AID", "int"),
                Column("", "B", 2, "OtherAID", "int"),
            ]),
        ],
        relationships=[
            Relationship("A", "B", "AID", ("AID",), ("ID",)),
            Relationship("A", "B", "OtherAID", ("OtherAID",), ("OtherID",)),
        ],
    )
    extra_xml = generate_fetchxml(extra)
    assert "Also related: b.OtherAID = a.OtherID  (B.OtherAID)" in extra_xml
    assert len(ET.fromstring(extra_xml).find("entity").findall("link-entity")) == 1


def test_excluded_columns_are_left_out_of_attributes():
    schema = filter_columns(build_schema(SAMPLE_ROWS), {("customer", "name")})
    root = ET.fromstring(generate_fetchxml(schema))
    names = [a.attrib["name"] for a in root.find("entity").findall("attribute")]
    assert names == ["CustomerID"]


def test_tables_with_no_columns_are_noted():
    full = build_schema(SAMPLE_ROWS)
    trimmed = filter_columns(full, {("customer", "customerid"), ("customer", "name")})
    xml = generate_fetchxml(trimmed, full_schema=full)
    assert (
        "No attributes chosen for Customer in the Columns tab: FetchXML returns all"
        in xml
    )
    root = ET.fromstring(generate_fetchxml(Schema(tables=[Table("", "T", [])])))
    assert root.find("entity").attrib == {"name": "T"}
    assert "No columns were chosen in the Columns tab" in generate_fetchxml(
        Schema(tables=[Table("", "T", [])])
    )


def test_xml_escaping_and_comments_stay_parseable():
    schema = Schema(
        tables=[
            Table("odd]schema", 'A&B<"1"', [
                Column("odd]schema", 'A&B<"1"', 1, 'c<&"1"', "int"),
            ]),
            Table("", "Z--z", [Column("", "Z--z", 1, "id", "int")]),
        ],
    )
    xml = generate_fetchxml(schema)
    assert "&amp;" in xml and "&lt;" in xml and "&quot;" in xml
    assert "<!--" in xml and "- -" in xml  # runs of '-' are split inside comments
    root = ET.fromstring(xml)
    entity = root.find("entity")
    assert entity.attrib["name"] == 'A&B<"1"'
    assert entity.find("attribute").attrib["name"] == 'c<&"1"'


def test_rejects_unknown_join_and_bad_top_and_handles_no_tables():
    schema = build_schema(SAMPLE_ROWS)
    with pytest.raises(ValueError):
        generate_fetchxml(schema, join="CROSS")
    with pytest.raises(ValueError):
        generate_fetchxml(schema, top=MAX_TOP + 1)
    with pytest.raises(ValueError):
        generate_fetchxml(schema, top=-1)
    assert generate_fetchxml(Schema()) == "<!-- No tables selected. -->\n"
    assert ET.fromstring(generate_fetchxml(schema, top=MAX_TOP)).attrib["top"] == "5000"
