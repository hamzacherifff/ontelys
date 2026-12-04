"""Mock external REST feed (SYNTHETIC). Also exposed over HTTP at ``/api/mock/feeds/{name}``."""

from __future__ import annotations

import json

from ontelys.core.config import get_settings

FEEDS = {"disruptions-feed": "external/disruptions.json"}
PAGE_SIZE = 10


def fetch_page(name: str, page: int = 1, since: str | None = None) -> dict:
    if name not in FEEDS:
        raise KeyError(name)
    items = json.loads((get_settings().data_dir / FEEDS[name]).read_text())
    if since:
        items = [i for i in items if i.get("start_date", "") > since]
    lo = (page - 1) * PAGE_SIZE
    chunk = items[lo: lo + PAGE_SIZE]
    return {"items": chunk, "next_page": page + 1 if lo + PAGE_SIZE < len(items) else None,
            "synthetic": True}
