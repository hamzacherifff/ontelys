"""HTTP API: availability, validation, authorisation, approvals, rate limiting and error hygiene."""

import pytest

from ontelys.core.security import RateLimiter

GETS = [
    "/api/health",
    "/api/health/ready",
    "/api/overview",
    "/api/sources",
    "/api/pipelines",
    "/api/pipelines/runs",
    "/api/quality",
    "/api/lineage",
    "/api/ontology/types",
    "/api/ontology/search?q=SUP",
    "/api/ontology/objects/Supplier",
    "/api/ontology/graph",
    "/api/ontology/critical",
    "/api/system",
    "/api/audit",
    "/api/ml/models",
    "/api/ml/models/demand_forecast",
    "/api/ml/models/shipment_delay",
    "/api/ml/models/anomaly",
    "/api/ml/models/supplier_risk",
    "/api/ml/forecast/summary",
    "/api/ml/shipments",
    "/api/ml/anomalies?detector=cost",
    "/api/risk/suppliers",
    "/api/risk/inventory",
    "/api/optimize/runs",
    "/api/simulate/runs",
    "/api/assistant/status",
    "/api/decisions",
    "/api/mock/feeds/disruptions-feed",
]


@pytest.mark.parametrize("path", GETS)
def test_get_endpoints(client, path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.text[:300])


def test_security_headers(client):
    r = client.get("/api/overview")
    for h in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "X-Request-ID"):
        assert h in r.headers


def test_entity_endpoints(client):
    sup = client.get("/api/ontology/objects/Supplier").json()["rows"][0]["id"]
    assert client.get(f"/api/ontology/entities/{sup}").status_code == 200
    assert client.get(f"/api/ontology/entities/{sup}/graph?depth=2").status_code == 200
    assert client.get(f"/api/ontology/impact/{sup}?days=14").status_code == 200
    assert client.get("/api/ontology/entities/SUP-998").status_code == 404


def test_validation_errors_are_422(client):
    assert client.get("/api/ontology/search").status_code == 422
    assert client.get("/api/ontology/search?q=" + "x" * 200).status_code == 422
    assert client.get("/api/pipelines/runs?limit=100000").status_code == 422
    r = client.post("/api/simulate", json={"n_runs": 10})
    assert r.status_code == 422
    r = client.post(
        "/api/optimize/redistribution", json={"scenario": {"failed_suppliers": ["'; DROP TABLE x"]}}
    )
    assert r.status_code == 422
    assert client.post("/api/assistant/ask", json={"question": ""}).status_code == 422


def test_writes_require_operator(client, op_headers):
    assert client.post("/api/pipelines/run", json={"pipeline": "suppliers"}).status_code == 401
    bad = {"Authorization": "Bearer wrong"}
    assert client.post("/api/pipelines/run", json={"pipeline": "suppliers"}, headers=bad).status_code == 401
    assert client.post("/api/ml/train", json={}).status_code == 401
    assert client.post("/api/decisions", json={"title": "x" * 10, "kind": "other"}).status_code == 401
    r = client.post("/api/pipelines/run", json={"pipeline": "suppliers"}, headers=op_headers)
    assert r.status_code == 200 and r.json()["results"][0]["pipeline"] == "suppliers"
    assert client.post("/api/pipelines/run", json={"pipeline": "nope"}, headers=op_headers).status_code == 404


def test_writes_disabled_without_configured_token(client, monkeypatch):
    from ontelys.core.config import get_settings

    monkeypatch.setattr(get_settings(), "operator_token", None)
    r = client.post(
        "/api/pipelines/run", json={"pipeline": "suppliers"}, headers={"Authorization": "Bearer x"}
    )
    assert r.status_code == 403


def test_decision_lifecycle_and_audit(client, op_headers):
    body = {
        "title": "Transfer stock to cover shortage",
        "kind": "inventory_transfer",
        "payload": {"transfers": []},
        "evidence": ["simulation_run:1"],
    }
    d = client.post("/api/decisions", json=body, headers=op_headers).json()
    assert d["status"] == "pending"
    assert client.post(f"/api/decisions/{d['id']}/approve", json={"note": "ok"}).status_code == 401
    r = client.post(f"/api/decisions/{d['id']}/approve", json={"note": "ok"}, headers=op_headers)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    again = client.post(f"/api/decisions/{d['id']}/reject", json={}, headers=op_headers)
    assert again.status_code == 409
    actions = [a["action"] for a in client.get("/api/audit").json()]
    assert "decision.approved" in actions or any("approve" in a for a in actions)


def test_analysis_endpoints_cache_identical_requests(client):
    a = client.post("/api/optimize/redistribution", json={"horizon_days": 10}).json()
    b = client.post("/api/optimize/redistribution", json={"horizon_days": 10}).json()
    assert b["cached"] and a["run_id"] == b["run_id"]
    s = client.post("/api/simulate", json={"n_runs": 50, "seed": 1, "mitigate": False}).json()
    assert client.get(f"/api/simulate/runs/{s['run_id']}").status_code == 200


def test_assistant_endpoint_viewer_cannot_propose(client):
    r = client.post(
        "/api/assistant/ask", json={"question": "Which suppliers are most likely to cause delays?"}
    )
    assert r.status_code == 200
    j = r.json()
    assert j["role"] == "viewer" and j["grounding"]["grounded"]
    assert all(c["permission"] != "propose" for c in j["tool_calls"])


def test_rate_limiter_window():
    rl = RateLimiter()
    assert all(rl.check("k", 3) for _ in range(3))
    assert not rl.check("k", 3)
    assert rl.check("other", 3)


def test_global_rate_limit_returns_429(client, monkeypatch):
    from ontelys.core.config import get_settings
    from ontelys.core.security import limiter

    limiter.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 3)
    codes = [client.get("/api/sources").status_code for _ in range(5)]
    limiter.reset()
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_forwarded_for_ignored_unless_trusted(client, monkeypatch):
    from ontelys.core.config import get_settings
    from ontelys.core.security import limiter

    limiter.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 2)
    codes = [
        client.get("/api/sources", headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(4)
    ]
    limiter.reset()
    assert 429 in codes, "spoofed X-Forwarded-For must not bypass the limiter by default"


def test_trusted_proxy_uses_the_address_the_proxy_appended(client, monkeypatch):
    from ontelys.core.config import get_settings
    from ontelys.core.security import limiter

    limiter.reset()
    monkeypatch.setattr(get_settings(), "trust_proxy_headers", True)
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 2)
    # Same real client (appended by the proxy), different spoofed left-most values: still limited.
    spoofed = [
        client.get("/api/sources", headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.7"}).status_code
        for i in range(4)
    ]
    limiter.reset()
    # Distinct real clients each get their own budget.
    distinct = [
        client.get("/api/sources", headers={"X-Forwarded-For": f"198.51.100.{i}"}).status_code
        for i in range(4)
    ]
    limiter.reset()
    assert 429 in spoofed, "left-most X-Forwarded-For values are client-controlled"
    assert distinct == [200, 200, 200, 200]


def test_unhandled_errors_do_not_leak_details(client, monkeypatch):
    from ontelys.api import routes_data

    def boom(*_a, **_k):
        raise RuntimeError("secret internal path C:/very/secret")

    monkeypatch.setattr(routes_data, "lineage", boom, raising=False)
    from fastapi.testclient import TestClient

    from ontelys.main import create_app

    app = create_app()

    @app.get("/api/_boom")
    def _b():
        raise RuntimeError("secret internal path C:/very/secret")

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/_boom")
    assert r.status_code == 500 and "secret" not in r.text


def test_simulation_run_cap_is_enforced(client, monkeypatch):
    from ontelys.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_simulation_runs", 100)
    r = client.post("/api/simulate", json={"n_runs": 200, "horizon_days": 7, "mitigate": False})
    assert r.status_code == 422 and "at most 100" in r.json()["detail"]
    assert client.get("/api/system").json()["max_simulation_runs"] == 100
