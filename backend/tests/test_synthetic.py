"""Synthetic generator: reproducibility, injected defects and evaluation-only ground truth."""

import hashlib
import json

from ontelys.data.synthetic import generate


def _digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.suffix in {".csv", ".json"} and p.name != "MANIFEST.json":
            h.update(p.relative_to(folder).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def test_same_seed_same_world(world, tmp_path):
    generate(tmp_path / "a", scale="small", seed=42)
    assert _digest(tmp_path / "a") == _digest(world["root"] / "raw")


def test_different_seed_different_world(tmp_path):
    generate(tmp_path / "a", scale="small", seed=1)
    generate(tmp_path / "b", scale="small", seed=2)
    assert _digest(tmp_path / "a") != _digest(tmp_path / "b")


def test_dataset_is_labelled_synthetic_and_has_ground_truth(world):
    raw = world["root"] / "raw"
    manifest = json.loads((raw / "MANIFEST.json").read_text())
    assert "synthetic" in json.dumps(manifest).lower()
    for f in ("cost_anomalies.json", "inventory_anomalies.json", "supplier_latent.json"):
        assert (raw / "_ground_truth" / f).exists()


def test_raw_purchase_orders_contain_injected_defects(world):
    text = (world["root"] / "raw" / "erp" / "purchase_orders.csv").read_text()
    assert "SUP-999" in text  # orphan foreign key
    assert ",-" in text  # negative quantity
