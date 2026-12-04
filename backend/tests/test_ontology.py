"""Ontology: typed objects, links, traversal, impact propagation and search."""

import pytest

from ontelys.core.analytics import q
from ontelys.ontology import service as onto
from ontelys.ontology.schema import type_of


def _a_supplier():
    return q("SELECT supplier_id AS id FROM supplier_products ORDER BY supplier_id LIMIT 1").iloc[0]["id"]


def test_type_resolution():
    assert type_of("SUP-001") == "Supplier"
    assert type_of("WH-ROT") == "Warehouse"
    assert type_of("PRD-0001") == "Product"


def test_entity_properties_links_metrics(world):
    sid = _a_supplier()
    t, props = onto.get_properties(sid)
    assert t == "Supplier" and props["id"] == sid
    links = {lk["link"]: lk for lk in onto.get_links(sid)}
    assert "supplies" in links and links["supplies"]["count"] > 0
    m = onto.get_metrics(sid)
    assert 0 <= m["on_time_rate"] <= 1


def test_unknown_entity_raises(world):
    with pytest.raises(onto.EntityNotFound):
        onto.get_properties("SUP-998")


def test_graph_contains_typed_relationships(world):
    g = onto.graph()
    sid = _a_supplier()
    rels = {d["rel"] for _, _, d in g.out_edges(sid, data=True)}
    assert "supplies" in rels
    assert g.number_of_nodes() > 50


def test_shortest_path_connects_supplier_to_customer(world):
    sid = _a_supplier()
    cid = q("SELECT id FROM customers ORDER BY id LIMIT 1").iloc[0]["id"]
    path = onto.shortest_path(sid, cid)
    assert path[0]["id"] == sid and path[-1]["id"] == cid
    assert all("via" in step for step in path[1:])


def test_neighbourhood_respects_depth(world):
    sid = _a_supplier()
    d1 = onto.neighborhood(sid, depth=1)
    d2 = onto.neighborhood(sid, depth=2)
    assert max(n["hop"] for n in d1["nodes"]) == 1
    assert len(d2["nodes"]) >= len(d1["nodes"])


def test_supplier_impact_is_consistent(world):
    sid = _a_supplier()
    short = onto.supplier_impact(sid, outage_days=7)
    long = onto.supplier_impact(sid, outage_days=42)
    assert long["revenue_at_risk"] >= short["revenue_at_risk"] >= 0
    assert abs(sum(w["revenue_at_risk"] for w in long["warehouses"]) - long["revenue_at_risk"]) < 1.0


def test_search_finds_by_id_and_name(world):
    sid = _a_supplier()
    assert any(h["id"] == sid for h in onto.search(sid))
    name = q("SELECT name FROM suppliers WHERE id = :i", i=sid).iloc[0]["name"]
    assert any(h["id"] == sid for h in onto.search(name.split()[0]))
