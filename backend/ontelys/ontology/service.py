"""Ontology services: entity resolution, links, metrics, timeline, graph analytics, impact."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

from ontelys.core.analytics import as_of, data_version, q
from ontelys.ontology.schema import OBJECT_TYPES, type_of


class EntityNotFound(KeyError):
    pass


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    df = df.replace({np.nan: None})
    out = []
    for r in df.to_dict(orient="records"):
        out.append({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()})
    return out


def get_properties(entity_id: str) -> tuple[str, dict[str, Any]]:
    t = type_of(entity_id)
    if t is None:
        raise EntityNotFound(entity_id)
    ot = OBJECT_TYPES[t]
    cols = ", ".join(["id", *[p for p in ot.properties if p != "id"]])
    df = q(f"SELECT {cols} FROM {ot.table} WHERE id = :id", id=entity_id)  # noqa: S608 - identifiers from registry
    if df.empty:
        raise EntityNotFound(entity_id)
    return t, _records(df)[0]


# --------------------------------------------------------------------------- links

LINK_SQL: dict[tuple[str, str], str] = {
    ("Supplier", "supplies"): "SELECT p.id, p.name, sp.unit_price, sp.is_primary FROM supplier_products sp "
    "JOIN products p ON p.id = sp.product_id WHERE sp.supplier_id = :id",
    (
        "Supplier",
        "fulfills",
    ): "SELECT id, product_id, warehouse_id, quantity, status, order_date FROM purchase_orders "
    "WHERE supplier_id = :id ORDER BY order_date DESC LIMIT 50",
    (
        "Supplier",
        "ships_to",
    ): "SELECT w.id, w.name, COUNT(*) AS shipments, SUM(s.quantity) AS units FROM shipments s "
    "JOIN warehouses w ON w.id = s.destination_id WHERE s.origin_id = :id "
    "GROUP BY w.id, w.name ORDER BY units DESC",
    (
        "Supplier",
        "affected_by",
    ): "SELECT d.id, d.kind, d.severity, d.start_date, d.end_date FROM disruptions d "
    "WHERE d.affected_entity_id = :id OR (d.affected_entity_id IS NULL AND d.region = "
    "(SELECT region FROM suppliers WHERE id = :id)) ORDER BY d.start_date DESC",
    (
        "Warehouse",
        "stocks",
    ): "SELECT p.id, p.name, i.on_hand, i.safety_stock, i.reorder_point FROM inventory i "
    "JOIN products p ON p.id = i.product_id WHERE i.warehouse_id = :id ORDER BY p.id",
    (
        "Warehouse",
        "receives",
    ): "SELECT id, origin_id, product_id, quantity, status, planned_arrival FROM shipments "
    "WHERE destination_id = :id AND status != 'delivered' ORDER BY planned_arrival",
    (
        "Warehouse",
        "serves",
    ): "SELECT id, name, segment, service_level_target FROM customers WHERE home_warehouse_id = :id",
    (
        "Warehouse",
        "sourced_from",
    ): "SELECT su.id, su.name, COUNT(*) AS shipments FROM shipments s JOIN suppliers su "
    "ON su.id = s.origin_id WHERE s.destination_id = :id GROUP BY su.id, su.name "
    "ORDER BY shipments DESC",
    ("Product", "supplied_by"): "SELECT s.id, s.name, sp.unit_price, sp.is_primary FROM supplier_products sp "
    "JOIN suppliers s ON s.id = sp.supplier_id WHERE sp.product_id = :id",
    (
        "Product",
        "stocked_at",
    ): "SELECT w.id, w.name, i.on_hand, i.safety_stock FROM inventory i JOIN warehouses w "
    "ON w.id = i.warehouse_id WHERE i.product_id = :id",
    (
        "Product",
        "ordered_by",
    ): "SELECT c.id, c.name, SUM(o.quantity) AS units, SUM(o.revenue) AS revenue FROM "
    "customer_orders o JOIN customers c ON c.id = o.customer_id WHERE o.product_id = :id "
    "GROUP BY c.id, c.name ORDER BY revenue DESC LIMIT 50",
    (
        "Customer",
        "served_by",
    ): "SELECT w.id, w.name FROM customers c JOIN warehouses w ON w.id = c.home_warehouse_id "
    "WHERE c.id = :id",
    ("Customer", "orders"): "SELECT p.id, p.name, SUM(o.quantity) AS units, SUM(o.revenue) AS revenue FROM "
    "customer_orders o JOIN products p ON p.id = o.product_id WHERE o.customer_id = :id "
    "GROUP BY p.id, p.name ORDER BY revenue DESC",
    ("PurchaseOrder", "placed_with"): "SELECT s.id, s.name FROM purchase_orders po JOIN suppliers s ON "
    "s.id = po.supplier_id WHERE po.id = :id",
    (
        "PurchaseOrder",
        "ships_as",
    ): "SELECT id, status, planned_arrival, actual_arrival, delay_days FROM shipments "
    "WHERE purchase_order_id = :id",
    ("PurchaseOrder", "for_product"): "SELECT p.id, p.name FROM purchase_orders po JOIN products p ON "
    "p.id = po.product_id WHERE po.id = :id",
    ("PurchaseOrder", "to_warehouse"): "SELECT w.id, w.name FROM purchase_orders po JOIN warehouses w ON "
    "w.id = po.warehouse_id WHERE po.id = :id",
    (
        "Shipment",
        "for_order",
    ): "SELECT po.id, po.status, po.quantity FROM shipments s JOIN purchase_orders po ON "
    "po.id = s.purchase_order_id WHERE s.id = :id",
    (
        "Shipment",
        "delivers_to",
    ): "SELECT w.id, w.name FROM shipments s JOIN warehouses w ON w.id = s.destination_id WHERE s.id = :id",
    (
        "Shipment",
        "from_supplier",
    ): "SELECT su.id, su.name FROM shipments s JOIN suppliers su ON su.id = s.origin_id WHERE s.id = :id",
    ("Shipment", "carries"): "SELECT p.id, p.name FROM shipments s JOIN products p ON p.id = s.product_id "
    "WHERE s.id = :id",
    ("Disruption", "affects"): "SELECT s.id, s.name FROM disruptions d JOIN suppliers s ON (s.id = "
    "d.affected_entity_id OR (d.affected_entity_id IS NULL AND s.region = d.region)) "
    "WHERE d.id = :id",
}


def get_links(entity_id: str) -> list[dict[str, Any]]:
    t, _ = get_properties(entity_id)
    out = []
    for lt in OBJECT_TYPES[t].links:
        rows = _records(q(LINK_SQL[(t, lt.name)], id=entity_id))
        out.append(
            {
                "link": lt.name,
                "target_type": lt.target,
                "description": lt.description,
                "count": len(rows),
                "items": rows[:50],
            }
        )
    return out


# --------------------------------------------------------------------------- metrics & events


def get_metrics(entity_id: str) -> dict[str, Any]:
    t, props = get_properties(entity_id)
    ref = as_of().date().isoformat()  # string comparison against serialised props
    m: dict[str, Any] = {}
    if t == "Supplier":
        d = q(
            "SELECT COUNT(*) n, AVG(CASE WHEN delay_days <= 1 THEN 1.0 ELSE 0.0 END) on_time, AVG(delay_days) d "
            "FROM shipments WHERE origin_id = :id AND status = 'delivered'",
            id=entity_id,
        ).iloc[0]
        m["delivered_shipments"] = int(d["n"])
        m["on_time_rate"] = None if d["on_time"] is None else round(float(d["on_time"]), 4)
        m["avg_delay_days"] = None if d["d"] is None else round(float(d["d"]), 2)
        m["spend_90d"] = float(
            q(
                "SELECT COALESCE(SUM(quantity * unit_price), 0) v FROM purchase_orders WHERE "
                "supplier_id = :id AND order_date > :d",
                id=entity_id,
                d=(as_of() - pd.Timedelta(days=90)).date(),
            ).iloc[0]["v"]
        )
        m["open_po_value"] = float(
            q(
                "SELECT COALESCE(SUM(quantity * unit_price), 0) v FROM purchase_orders WHERE "
                "supplier_id = :id AND status IN ('open', 'shipped')",
                id=entity_id,
            ).iloc[0]["v"]
        )
        r = q(
            "SELECT score, band FROM supplier_risk_scores WHERE supplier_id = :id ORDER BY id DESC LIMIT 1",
            id=entity_id,
        )
        m["risk_score"] = None if r.empty else float(r.iloc[0]["score"])
        m["risk_band"] = None if r.empty else r.iloc[0]["band"]
    elif t == "Warehouse":
        d = q(
            "SELECT SUM(on_hand) u, SUM(CASE WHEN on_hand < safety_stock THEN 1 ELSE 0 END) b FROM inventory "
            "WHERE warehouse_id = :id",
            id=entity_id,
        ).iloc[0]
        m["units_on_hand"] = float(d["u"] or 0)
        m["utilization"] = round(m["units_on_hand"] / props["capacity_units"], 4)
        m["skus_below_safety"] = int(d["b"] or 0)
        m["inbound_units"] = float(
            q(
                "SELECT COALESCE(SUM(quantity), 0) v FROM shipments WHERE destination_id = :id "
                "AND status != 'delivered'",
                id=entity_id,
            ).iloc[0]["v"]
        )
        m["cost_30d"] = float(
            q(
                "SELECT COALESCE(SUM(amount), 0) v FROM operational_costs WHERE warehouse_id = :id "
                "AND date > :d",
                id=entity_id,
                d=(as_of() - pd.Timedelta(days=30)).date(),
            ).iloc[0]["v"]
        )
    elif t == "Product":
        since = (as_of() - pd.Timedelta(days=28)).date()
        dem = float(
            q(
                "SELECT COALESCE(SUM(units), 0) v FROM demand_daily WHERE product_id = :id AND date > :d",
                id=entity_id,
                d=since,
            ).iloc[0]["v"]
        )
        inv = float(
            q("SELECT COALESCE(SUM(on_hand), 0) v FROM inventory WHERE product_id = :id", id=entity_id).iloc[
                0
            ]["v"]
        )
        m.update(
            demand_28d=dem,
            units_on_hand=inv,
            days_of_cover=round(inv / (dem / 28), 1) if dem else None,
            n_suppliers=int(
                q("SELECT COUNT(*) v FROM supplier_products WHERE product_id = :id", id=entity_id).iloc[0][
                    "v"
                ]
            ),
        )
    elif t == "Customer":
        d = q(
            "SELECT COALESCE(SUM(revenue), 0) r, COUNT(*) n FROM customer_orders WHERE customer_id = :id",
            id=entity_id,
        ).iloc[0]
        m.update(revenue_12w=float(d["r"]), orders_12w=int(d["n"]))
    elif t == "PurchaseOrder":
        m["value"] = round(props["quantity"] * (props["unit_price"] or 0), 2)
    elif t == "Shipment":
        p = q(
            "SELECT value, extra FROM predictions WHERE model_name = 'shipment_delay' AND entity_id = :id "
            "ORDER BY id DESC LIMIT 1",
            id=entity_id,
        )
        m["delay_risk"] = None if p.empty else round(float(p.iloc[0]["value"]), 4)
    elif t == "Disruption":
        m["active"] = props["start_date"] <= ref <= props["end_date"]
    return m


def get_events(entity_id: str, limit: int = 40) -> list[dict[str, Any]]:
    """Historical events relevant to an entity, newest first."""
    t, _ = get_properties(entity_id)
    ev: list[dict[str, Any]] = []
    if t in ("Supplier", "Warehouse", "Product"):
        col = {"Supplier": "origin_id", "Warehouse": "destination_id", "Product": "product_id"}[t]
        sh = q(
            f"SELECT id, planned_arrival, actual_arrival, delay_days, status FROM shipments WHERE {col} = :id "  # noqa: S608
            "AND delay_days > 3 ORDER BY planned_arrival DESC LIMIT 15",
            id=entity_id,
        )
        for r in _records(sh):
            ev.append(
                dict(
                    date=r["actual_arrival"] or r["planned_arrival"],
                    type="late_shipment",
                    ref=r["id"],
                    text=f"Shipment {r['id']} arrived {r['delay_days']:.1f} days late",
                )
            )
    if t == "Supplier":
        for r in _records(q(LINK_SQL[("Supplier", "affected_by")], id=entity_id)):
            ev.append(
                dict(
                    date=r["start_date"],
                    type="disruption",
                    ref=r["id"],
                    text=f"{r['kind'].replace('_', ' ')} (severity {r['severity']:.2f})",
                )
            )
    for r in _records(
        q(
            "SELECT detector, date, score FROM anomalies WHERE entity_id = :id OR entity_id LIKE :p "
            "ORDER BY score DESC LIMIT 10",
            id=entity_id,
            p=f"{entity_id}|%",
        )
    ):
        ev.append(
            dict(
                date=r["date"],
                type="anomaly",
                ref=r["detector"],
                text=f"{r['detector']} anomaly (score {r['score']:.2f})",
            )
        )
    for r in _records(
        q(
            "SELECT id, title, status, created_at FROM decisions WHERE CAST(payload AS TEXT) LIKE :p "
            "ORDER BY id DESC LIMIT 10",
            p=f"%{entity_id}%",
        )
    ):
        ev.append(
            dict(
                date=str(r["created_at"])[:10],
                type="decision",
                ref=f"decision:{r['id']}",
                text=f"{r['title']} [{r['status']}]",
            )
        )
    ev.sort(key=lambda e: e["date"] or "", reverse=True)
    return ev[:limit]


def search(query: str, limit: int = 20) -> list[dict[str, Any]]:
    like = f"%{query.strip()[:64]}%"
    out = []
    for t in ("Supplier", "Warehouse", "Product", "Customer", "Disruption"):
        ot = OBJECT_TYPES[t]
        df = q(
            f"SELECT id, {ot.title_field} AS title FROM {ot.table} WHERE LOWER(id) LIKE LOWER(:q) "  # noqa: S608
            f"OR LOWER({ot.title_field}) LIKE LOWER(:q) LIMIT :n",
            q=like,
            n=limit,
        )
        out += [{"id": r["id"], "type": t, "title": r["title"]} for r in _records(df)]
    for t, table in (("PurchaseOrder", "purchase_orders"), ("Shipment", "shipments")):
        df = q(f"SELECT id FROM {table} WHERE id LIKE :q LIMIT 5", q=like.upper())  # noqa: S608
        out += [{"id": r["id"], "type": t, "title": r["id"]} for r in _records(df)]
    return out[:limit]


# --------------------------------------------------------------------------- graph


_graph_lock = threading.Lock()
_graph_cache: dict[str, Any] = {"version": None, "graph": None}


def build_graph() -> nx.DiGraph:
    """Operational knowledge graph.

    Nodes: suppliers, warehouses, products, customers, active disruptions, and *open* purchase orders
    and in-flight shipments. Historical POs/shipments are aggregated into weighted edges so the graph
    stays small enough to analyse and render (~1k nodes) while remaining fully backed by data.
    """
    g = nx.DiGraph()
    for t in ("Supplier", "Warehouse", "Product", "Customer"):
        ot = OBJECT_TYPES[t]
        for r in _records(q(f"SELECT id, {ot.title_field} AS title FROM {ot.table}")):  # noqa: S608
            g.add_node(r["id"], type=t, label=r["title"])
    ref = as_of().date()
    for r in _records(
        q(
            "SELECT id, kind, region, affected_entity_id, severity FROM disruptions "
            "WHERE start_date <= :r AND end_date >= :r",
            r=ref,
        )
    ):
        g.add_node(r["id"], type="Disruption", label=r["kind"], severity=r["severity"])
        targets = (
            [r["affected_entity_id"]]
            if r["affected_entity_id"]
            else [
                s for s, d in g.nodes(data=True) if d.get("type") == "Supplier" and _region(s) == r["region"]
            ]
        )
        for s in targets:
            g.add_edge(r["id"], s, rel="affects", weight=r["severity"])
    # supply share per (product, warehouse) from 12 months of purchase volume
    vol = q(
        "SELECT supplier_id, product_id, warehouse_id, SUM(quantity) AS units FROM purchase_orders "
        "GROUP BY supplier_id, product_id, warehouse_id"
    )
    tot_p = vol.groupby("product_id")["units"].transform("sum")
    vol["share"] = vol["units"] / tot_p
    for (s, p), grp in vol.groupby(["supplier_id", "product_id"]):
        g.add_edge(s, p, rel="supplies", weight=float(grp["share"].sum()), units=float(grp["units"].sum()))
    for (s, w), grp in vol.groupby(["supplier_id", "warehouse_id"]):
        g.add_edge(s, w, rel="ships_to", weight=float(grp["units"].sum()))
    for r in _records(q("SELECT warehouse_id, product_id, on_hand, safety_stock FROM inventory")):
        g.add_edge(
            r["warehouse_id"],
            r["product_id"],
            rel="stocks",
            weight=r["on_hand"],
            below_safety=r["on_hand"] < r["safety_stock"],
        )
    for r in _records(
        q(
            "SELECT customer_id, product_id, SUM(revenue) AS revenue FROM customer_orders "
            "GROUP BY customer_id, product_id"
        )
    ):
        g.add_edge(r["product_id"], r["customer_id"], rel="ordered_by", weight=r["revenue"])
    for r in _records(q("SELECT id, home_warehouse_id FROM customers")):
        g.add_edge(r["home_warehouse_id"], r["id"], rel="serves", weight=1.0)
    for r in _records(
        q(
            "SELECT s.id, s.purchase_order_id, s.origin_id, s.destination_id, s.product_id, s.status "
            "FROM shipments s WHERE s.status != 'delivered'"
        )
    ):
        g.add_node(r["id"], type="Shipment", label=r["id"], status=r["status"])
        if r["purchase_order_id"]:
            g.add_node(r["purchase_order_id"], type="PurchaseOrder", label=r["purchase_order_id"])
            g.add_edge(r["origin_id"], r["purchase_order_id"], rel="fulfills", weight=1.0)
            g.add_edge(r["purchase_order_id"], r["id"], rel="ships_as", weight=1.0)
        g.add_edge(r["id"], r["destination_id"], rel="delivers_to", weight=1.0)
    return g


_region_cache: dict[str, str] = {}


def _region(entity_id: str) -> str | None:
    if not _region_cache:
        for r in _records(q("SELECT id, region FROM suppliers")):
            _region_cache[r["id"]] = r["region"]
    return _region_cache.get(entity_id)


def graph() -> nx.DiGraph:
    v = data_version()
    with _graph_lock:
        if _graph_cache["version"] != v:
            _region_cache.clear()
            _graph_cache.update(version=v, graph=build_graph())
        return _graph_cache["graph"]


def neighborhood(entity_id: str, depth: int = 1, max_nodes: int = 150) -> dict[str, Any]:
    g = graph()
    if entity_id not in g:
        raise EntityNotFound(entity_id)
    ug = g.to_undirected(as_view=True)
    lengths = nx.single_source_shortest_path_length(ug, entity_id, cutoff=max(1, min(depth, 3)))
    nodes = sorted(lengths, key=lambda n: (lengths[n], n))[:max_nodes]
    sub = g.subgraph(nodes)
    return _serialize(sub, focus=entity_id, hops=lengths)


def overview_graph(max_nodes: int = 400) -> dict[str, Any]:
    """Core network (suppliers, warehouses, products, customers, active disruptions)."""
    g = graph()
    keep = [
        n for n, d in g.nodes(data=True) if d["type"] in ("Supplier", "Warehouse", "Product", "Disruption")
    ]
    keep += [n for n, d in g.nodes(data=True) if d["type"] == "Customer"][: max(0, max_nodes - len(keep))]
    return _serialize(g.subgraph(keep))


def _serialize(sub: nx.DiGraph, focus: str | None = None, hops: dict | None = None) -> dict[str, Any]:
    deg = dict(sub.degree())
    return {
        "nodes": [
            {
                "id": n,
                "type": d["type"],
                "label": d.get("label", n),
                "degree": deg.get(n, 0),
                **({"hop": hops[n]} if hops else {}),
                **({"focus": True} if n == focus else {}),
            }
            for n, d in sub.nodes(data=True)
        ],
        "edges": [
            {"source": u, "target": v, "rel": d["rel"], "weight": round(float(d.get("weight", 1.0)), 4)}
            for u, v, d in sub.edges(data=True)
        ],
    }


def shortest_path(a: str, b: str) -> list[dict[str, Any]]:
    g = graph()
    for x in (a, b):
        if x not in g:
            raise EntityNotFound(x)
    try:
        path = nx.shortest_path(g.to_undirected(as_view=True), a, b)
    except nx.NetworkXNoPath:
        return []
    out = []
    for i, n in enumerate(path):
        step = {"id": n, "type": g.nodes[n]["type"], "label": g.nodes[n].get("label")}
        if i:
            prev = path[i - 1]
            e = g.get_edge_data(prev, n) or g.get_edge_data(n, prev)
            step["via"] = e["rel"]
        out.append(step)
    return out


def critical_nodes(top: int = 15) -> list[dict[str, Any]]:
    """Dependency analysis: betweenness centrality on the supply network (who sits on many paths)."""
    g = graph()
    core = g.subgraph(
        [n for n, d in g.nodes(data=True) if d["type"] in ("Supplier", "Warehouse", "Product", "Customer")]
    )
    bc = nx.betweenness_centrality(core.to_undirected(), k=min(200, len(core)), seed=7)
    ranked = sorted(bc.items(), key=lambda x: -x[1])[:top]
    return [
        {
            "id": n,
            "type": g.nodes[n]["type"],
            "label": g.nodes[n].get("label"),
            "betweenness": round(v, 5),
            "degree": core.degree(n),
        }
        for n, v in ranked
    ]


# --------------------------------------------------------------------------- impact propagation


def supplier_impact(supplier_id: str, outage_days: int = 21) -> dict[str, Any]:
    """Deterministic first-order impact of a supplier outage.

    For each (warehouse, product) the supplier serves, the share of supply it provides is taken
    from 12 months of PO volume. Units at risk = share x daily demand x max(0, outage - days of cover
    from stock on hand). Revenue at risk = units at risk x unit price. Customers inherit exposure in
    proportion to their recent purchases. The Monte Carlo simulator gives the stochastic version.
    """
    get_properties(supplier_id)
    vol = q(
        "SELECT supplier_id, product_id, warehouse_id, SUM(quantity) AS units FROM purchase_orders "
        "GROUP BY supplier_id, product_id, warehouse_id"
    )
    vol["share"] = vol["units"] / vol.groupby(["product_id", "warehouse_id"])["units"].transform("sum")
    mine = vol[vol["supplier_id"] == supplier_id]
    if mine.empty:
        return {
            "supplier_id": supplier_id,
            "outage_days": outage_days,
            "revenue_at_risk": 0.0,
            "items": [],
            "customers": [],
            "warehouses": [],
            "products": [],
        }
    since = (as_of() - pd.Timedelta(days=28)).date()
    dem = q(
        "SELECT warehouse_id, product_id, SUM(units) / 28.0 AS daily FROM demand_daily WHERE date > :d "
        "GROUP BY warehouse_id, product_id",
        d=since,
    )
    inv = q("SELECT warehouse_id, product_id, on_hand FROM inventory")
    prod = q("SELECT id AS product_id, unit_price, name FROM products")
    alt = q("SELECT product_id, COUNT(*) AS n_suppliers FROM supplier_products GROUP BY product_id")
    df = (
        mine.merge(dem, on=["warehouse_id", "product_id"], how="left")
        .merge(inv, on=["warehouse_id", "product_id"], how="left")
        .merge(prod, on="product_id")
        .merge(alt, on="product_id")
    )
    df["daily"] = df["daily"].fillna(0)
    df["on_hand"] = df["on_hand"].fillna(0)
    df["days_of_cover"] = np.where(df["daily"] > 0, df["on_hand"] / df["daily"].clip(lower=1e-9), np.inf)
    df["exposed_days"] = (outage_days - df["days_of_cover"]).clip(lower=0)
    df["units_at_risk"] = df["share"] * df["daily"] * df["exposed_days"]
    df["revenue_at_risk"] = df["units_at_risk"] * df["unit_price"]
    df = df.sort_values("revenue_at_risk", ascending=False)

    cust = q(
        "SELECT customer_id, warehouse_id, product_id, SUM(revenue) AS revenue FROM customer_orders "
        "GROUP BY customer_id, warehouse_id, product_id"
    )
    cust["cshare"] = cust["revenue"] / cust.groupby(["warehouse_id", "product_id"])["revenue"].transform(
        "sum"
    )
    c = cust.merge(df[["warehouse_id", "product_id", "revenue_at_risk"]], on=["warehouse_id", "product_id"])
    c["exposure"] = c["cshare"] * c["revenue_at_risk"]
    cust_tot = c.groupby("customer_id")["exposure"].sum().sort_values(ascending=False)

    items = _records(
        df[
            [
                "warehouse_id",
                "product_id",
                "name",
                "share",
                "daily",
                "on_hand",
                "days_of_cover",
                "units_at_risk",
                "revenue_at_risk",
                "n_suppliers",
            ]
        ]
        .replace({np.inf: None})
        .round(3)
    )
    return {
        "supplier_id": supplier_id,
        "outage_days": outage_days,
        "method": "first-order deterministic propagation (share x demand x uncovered days)",
        "revenue_at_risk": round(float(df["revenue_at_risk"].sum()), 2),
        "units_at_risk": round(float(df["units_at_risk"].sum()), 1),
        "single_sourced_products": sorted(df.loc[df["n_suppliers"] == 1, "product_id"].unique().tolist()),
        "items": items,
        "warehouses": _records(
            df.groupby("warehouse_id")["revenue_at_risk"]
            .sum()
            .round(2)
            .reset_index()
            .sort_values("revenue_at_risk", ascending=False)
        ),
        "customers": [
            {"customer_id": k, "exposure": round(float(v), 2)} for k, v in cust_tot.items() if v > 0
        ][:25],
        "products": sorted(df["product_id"].unique().tolist()),
    }


def type_counts() -> dict[str, int]:
    out = {}
    for t, ot in OBJECT_TYPES.items():
        out[t] = int(q(f"SELECT COUNT(*) AS n FROM {ot.table}").iloc[0]["n"])  # noqa: S608
    return out


def dependency_summary() -> dict[str, Any]:
    """Concentration: products with a single supplier, suppliers whose loss hits many SKUs."""
    sp = q("SELECT supplier_id, product_id FROM supplier_products")
    n_sup = sp.groupby("product_id").size()
    single = n_sup[n_sup == 1].index.tolist()
    by_sup: dict[str, int] = defaultdict(int)
    for _, r in sp[sp["product_id"].isin(single)].iterrows():
        by_sup[r["supplier_id"]] += 1
    return {
        "single_sourced_products": single,
        "suppliers_with_sole_source_products": dict(sorted(by_sup.items(), key=lambda x: -x[1])),
    }
