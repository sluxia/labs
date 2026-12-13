"""Per-portal ingestion health tracking, anomaly detection, and alert formatting."""

from __future__ import annotations

import datetime
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class PortalRunResult:
    source: str
    market: str
    domain: str
    status: str  # HEALTHY | DEGRADED | FAILED
    fetched: int
    latency_ms: int
    http_status: int | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "market": self.market,
            "domain": self.domain,
            "status": self.status,
            "fetched": self.fetched,
            "latency_ms": self.latency_ms,
            "http_status": self.http_status,
            "error": self.error,
        }


def init_health_table(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS connector_health (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_at TEXT NOT NULL,
            source TEXT NOT NULL,
            market TEXT NOT NULL,
            domain TEXT NOT NULL,
            status TEXT NOT NULL,
            fetched INTEGER NOT NULL,
            latency_ms INTEGER NOT NULL,
            http_status INTEGER,
            error TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_connector_health_source ON connector_health(source, run_at DESC)")
    conn.commit()
    return conn


def record_portal_health(results: list[PortalRunResult], db_path: Path) -> None:
    """Persist per-portal execution results in SQLite for trend and outage detection."""
    conn = init_health_table(db_path)
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        conn.executemany(
            """
            INSERT INTO connector_health (
                run_at, source, market, domain, status, fetched, latency_ms, http_status, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    run_at,
                    r.source,
                    r.market,
                    r.domain,
                    r.status,
                    r.fetched,
                    r.latency_ms,
                    r.http_status,
                    r.error,
                )
                for r in results
            ],
        )
        conn.commit()
    finally:
        conn.close()


def summarize_health(results: list[PortalRunResult]) -> dict[str, Any]:
    """Compute per-market resilience summary and list degraded/failed portals for alerting."""
    by_market: dict[str, dict[str, int]] = {}
    flagged: list[dict[str, Any]] = []

    for r in results:
        bucket = by_market.setdefault(
            r.market,
            {"total_portals": 0, "healthy": 0, "degraded": 0, "failed": 0, "tenders": 0},
        )
        bucket["total_portals"] += 1
        bucket["tenders"] += r.fetched
        if r.status == "HEALTHY":
            bucket["healthy"] += 1
        elif r.status == "DEGRADED":
            bucket["degraded"] += 1
            flagged.append(r.to_dict())
        else:
            bucket["failed"] += 1
            flagged.append(r.to_dict())

    return {
        "total_portals": len(results),
        "healthy_portals": sum(1 for r in results if r.status == "HEALTHY"),
        "degraded_portals": sum(1 for r in results if r.status == "DEGRADED"),
        "failed_portals": sum(1 for r in results if r.status == "FAILED"),
        "by_market": by_market,
        "flagged": flagged,
    }
