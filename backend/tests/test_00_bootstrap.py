def test_world_bootstraps(world):
    assert all(r["status"] == "success" for r in world["ingest"]), world["ingest"]
    assert set(world["trained"]) == {"demand_forecast", "shipment_delay", "anomaly", "supplier_risk"}
    print(f"bootstrap {world['seconds']:.1f}s")
