"""Source connectors. Each returns a Polars DataFrame plus metadata used for incremental loads.

Connectors are read-only by construction: the SQL connector only runs the fixed, parameterised
query declared in the pipeline spec; it never accepts user-supplied SQL.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import polars as pl
from sqlalchemy import create_engine, text

from ontelys.core.config import get_settings


@dataclass
class Extract:
    frame: pl.DataFrame
    content_hash: str
    new_watermark: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _hash_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _resolve(location: str) -> Path:
    p = Path(location)
    return p if p.is_absolute() else get_settings().data_dir / p


def _apply_watermark(
    df: pl.DataFrame, column: str | None, since: str | None
) -> tuple[pl.DataFrame, str | None]:
    if not column or column not in df.columns or df.is_empty():
        return df, None
    col = pl.col(column).cast(pl.Utf8)
    if since:
        df = df.filter(col > since)
    new = df.select(col.max()).item() if not df.is_empty() else since
    return df, new


class CsvConnector:
    def __init__(self, location: str, watermark_column: str | None = None):
        self.location, self.watermark_column = location, watermark_column

    def extract(self, since: str | None = None) -> Extract:
        path = _resolve(self.location)
        raw = path.read_bytes()
        # Read everything as text: typing is the validator's job, so bad values are reported
        # as rejections instead of crashing the reader.
        df = pl.read_csv(raw, infer_schema=False, null_values=[""])
        df, wm = _apply_watermark(df, self.watermark_column, since)
        return Extract(df, _hash_bytes(raw), wm, {"path": str(path.name), "bytes": len(raw)})


class JsonConnector:
    def __init__(self, location: str, record_path: str | None = None, watermark_column: str | None = None):
        self.location, self.record_path, self.watermark_column = location, record_path, watermark_column

    def extract(self, since: str | None = None) -> Extract:
        path = _resolve(self.location)
        raw = path.read_bytes()
        payload = json.loads(raw)
        records = payload[self.record_path] if self.record_path else payload
        df = _records_to_frame(records)
        df, wm = _apply_watermark(df, self.watermark_column, since)
        return Extract(df, _hash_bytes(raw), wm, {"path": str(path.name), "bytes": len(raw)})


def _records_to_frame(records: list[dict]) -> pl.DataFrame:
    if not records:
        return pl.DataFrame()
    cols = list(dict.fromkeys(k for r in records for k in r))
    return pl.DataFrame(
        {c: [None if r.get(c) is None else str(r.get(c)) for r in records] for c in cols},
        schema={c: pl.Utf8 for c in cols},
    )


class RestConnector:
    """Paginated REST API connector (``?since=<watermark>&page=<n>``, response ``{items, next_page}``).

    ``internal://disruptions-feed`` resolves to the bundled mock external feed so the demo works
    offline; any http(s) URL is fetched with httpx (timeouts, max pages, response size cap).
    """

    MAX_PAGES = 50
    MAX_BYTES = 5_000_000

    def __init__(
        self, location: str, watermark_column: str | None = None, transport: httpx.BaseTransport | None = None
    ):
        self.location, self.watermark_column, self.transport = location, watermark_column, transport

    def _get(self, client: httpx.Client, page: int, since: str | None) -> dict:
        if self.location.startswith("internal://"):
            from ontelys.pipelines.mock_feed import fetch_page

            return fetch_page(self.location.removeprefix("internal://"), page=page, since=since)
        r = client.get(self.location, params={"page": page, **({"since": since} if since else {})})
        r.raise_for_status()
        if len(r.content) > self.MAX_BYTES:
            raise ValueError("REST response exceeds size limit")
        return r.json()

    def extract(self, since: str | None = None) -> Extract:
        items: list[dict] = []
        with httpx.Client(timeout=10.0, transport=self.transport) as client:
            page: int | None = 1
            while page and page <= self.MAX_PAGES:
                body = self._get(client, page, since)
                items.extend(body.get("items", []))
                page = body.get("next_page")
        raw = json.dumps(items, sort_keys=True).encode()
        df = _records_to_frame(items)
        df, wm = _apply_watermark(df, self.watermark_column, since)
        return Extract(df, _hash_bytes(raw), wm, {"endpoint": self.location, "items": len(items)})


class SqlConnector:
    """Reads from an external SQL database with a fixed query and a bound watermark parameter."""

    def __init__(self, location: str, query: str, watermark_column: str | None = None):
        self.location, self.query, self.watermark_column = location, query, watermark_column

    def _url(self) -> str:
        if "://" in self.location:
            return self.location
        return f"sqlite:///{_resolve(self.location).as_posix()}"

    def extract(self, since: str | None = None) -> Extract:
        engine = create_engine(self._url())
        q = self.query
        params: dict[str, Any] = {}
        if self.watermark_column and since:
            q = f"SELECT * FROM ({self.query}) AS src WHERE {self.watermark_column} > :since"  # noqa: S608 - column is from static spec
            params["since"] = since
        with engine.connect() as conn:
            res = conn.execute(text(q), params)
            cols = list(res.keys())
            rows = res.fetchall()
        engine.dispose()
        df = pl.DataFrame(
            {c: [None if r[i] is None else str(r[i]) for r in rows] for i, c in enumerate(cols)},
            schema={c: pl.Utf8 for c in cols},
        )
        h = hashlib.sha256()
        for r in rows[:: max(1, len(rows) // 2000)]:
            h.update(repr(r).encode())
        h.update(str(len(rows)).encode())
        wm = None
        if self.watermark_column and not df.is_empty():
            wm = df.select(pl.col(self.watermark_column).max()).item()
        return Extract(df, h.hexdigest(), wm or since, {"source_rows": len(rows)})


def build_connector(kind: str, location: str, **kw):
    match kind:
        case "csv":
            return CsvConnector(location, kw.get("watermark_column"))
        case "json":
            return JsonConnector(location, kw.get("record_path"), kw.get("watermark_column"))
        case "rest":
            return RestConnector(location, kw.get("watermark_column"), kw.get("transport"))
        case "sql":
            return SqlConnector(location, kw["query"], kw.get("watermark_column"))
    raise ValueError(f"unknown connector kind {kind!r}")
