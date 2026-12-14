"""Operasi SQLite untuk deduplikasi domain, pencatatan kredit Apollo, dan log audit run."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

from src.config import STATE_DB_PATH


def normalize_domain(domain: str) -> str:
    """Normalisasi domain menjadi bentuk kanonik huruf kecil tanpa skema atau path."""
    cleaned = domain.strip().lower()
    if not cleaned:
        return ""
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        cleaned = parsed.netloc or parsed.path
    cleaned = cleaned.split("/")[0].split("?")[0].split("#")[0]
    if cleaned.startswith("www."):
        cleaned = cleaned[4:]
    return cleaned.strip(".")


def _utc_now_iso() -> str:
    """Kembalikan timestamp UTC saat ini dalam format ISO-8601."""
    return datetime.now(timezone.utc).isoformat()


class StateManager:
    """Pengelola state persisten berbasis SQLite untuk FakturFlow GTM Pipeline."""

    def __init__(self, db_path: Path | str = STATE_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        """Buat tabel processed_domains dan pipeline_runs jika belum tersedia."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_domains (
                    domain TEXT PRIMARY KEY,
                    company_name TEXT,
                    buying_signal TEXT,
                    detected_industry TEXT,
                    icp_score INTEGER,
                    icp_tier TEXT NOT NULL,
                    business_summary TEXT,
                    finance_pain_point TEXT,
                    ai_icebreaker TEXT,
                    enrichment_source TEXT,
                    apollo_credits_used INTEGER NOT NULL DEFAULT 0,
                    hubspot_company_id TEXT,
                    hubspot_contact_id TEXT,
                    hubspot_deal_id TEXT,
                    status TEXT NOT NULL DEFAULT 'PROCESSED',
                    processed_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_started_at TEXT NOT NULL,
                    run_finished_at TEXT,
                    accounts_processed INTEGER NOT NULL DEFAULT 0,
                    tier_1_count INTEGER NOT NULL DEFAULT 0,
                    tier_2_count INTEGER NOT NULL DEFAULT 0,
                    disqualified_count INTEGER NOT NULL DEFAULT 0,
                    apollo_credits_used INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'RUNNING',
                    notes TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_processed_domains_tier
                ON processed_domains (icp_tier)
                """
            )
            conn.commit()

    def is_domain_processed(self, domain: str) -> bool:
        """Periksa apakah domain sudah pernah diproses sebelumnya."""
        normalized = normalize_domain(domain)
        if not normalized:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_domains WHERE domain = ? LIMIT 1",
                (normalized,),
            ).fetchone()
        return row is not None

    def get_processed_domain(self, domain: str) -> Optional[dict[str, Any]]:
        """Ambil detail record domain yang sudah diproses."""
        normalized = normalize_domain(domain)
        if not normalized:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM processed_domains WHERE domain = ?",
                (normalized,),
            ).fetchone()
        return dict(row) if row else None

    def record_processed_domain(
        self,
        domain: str,
        icp_tier: str,
        *,
        company_name: Optional[str] = None,
        buying_signal: Optional[str] = None,
        detected_industry: Optional[str] = None,
        icp_score: Optional[int] = None,
        business_summary: Optional[str] = None,
        finance_pain_point: Optional[str] = None,
        ai_icebreaker: Optional[str] = None,
        enrichment_source: Optional[str] = None,
        apollo_credits_used: int = 0,
        hubspot_company_id: Optional[str] = None,
        hubspot_contact_id: Optional[str] = None,
        hubspot_deal_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        """Simpan atau perbarui status domain pada tabel processed_domains secara idempoten."""
        normalized = normalize_domain(domain)
        if not normalized:
            raise ValueError("Domain tidak boleh kosong.")

        resolved_status = status or (
            "DISQUALIFIED" if icp_tier == "DISQUALIFIED" else "PROCESSED"
        )
        processed_at = _utc_now_iso()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO processed_domains (
                    domain,
                    company_name,
                    buying_signal,
                    detected_industry,
                    icp_score,
                    icp_tier,
                    business_summary,
                    finance_pain_point,
                    ai_icebreaker,
                    enrichment_source,
                    apollo_credits_used,
                    hubspot_company_id,
                    hubspot_contact_id,
                    hubspot_deal_id,
                    status,
                    processed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                    company_name = COALESCE(excluded.company_name, processed_domains.company_name),
                    buying_signal = COALESCE(excluded.buying_signal, processed_domains.buying_signal),
                    detected_industry = COALESCE(excluded.detected_industry, processed_domains.detected_industry),
                    icp_score = COALESCE(excluded.icp_score, processed_domains.icp_score),
                    icp_tier = excluded.icp_tier,
                    business_summary = COALESCE(excluded.business_summary, processed_domains.business_summary),
                    finance_pain_point = COALESCE(excluded.finance_pain_point, processed_domains.finance_pain_point),
                    ai_icebreaker = COALESCE(excluded.ai_icebreaker, processed_domains.ai_icebreaker),
                    enrichment_source = COALESCE(excluded.enrichment_source, processed_domains.enrichment_source),
                    apollo_credits_used = excluded.apollo_credits_used,
                    hubspot_company_id = COALESCE(excluded.hubspot_company_id, processed_domains.hubspot_company_id),
                    hubspot_contact_id = COALESCE(excluded.hubspot_contact_id, processed_domains.hubspot_contact_id),
                    hubspot_deal_id = COALESCE(excluded.hubspot_deal_id, processed_domains.hubspot_deal_id),
                    status = excluded.status,
                    processed_at = excluded.processed_at
                """,
                (
                    normalized,
                    company_name,
                    buying_signal,
                    detected_industry,
                    icp_score,
                    icp_tier,
                    business_summary,
                    finance_pain_point,
                    ai_icebreaker,
                    enrichment_source,
                    apollo_credits_used,
                    hubspot_company_id,
                    hubspot_contact_id,
                    hubspot_deal_id,
                    resolved_status,
                    processed_at,
                ),
            )
            conn.commit()

    def start_pipeline_run(self, notes: Optional[str] = None) -> int:
        """Catat dimulainya eksekusi pipeline baru dan kembalikan ID run."""
        started_at = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO pipeline_runs (run_started_at, status, notes)
                VALUES (?, 'RUNNING', ?)
                """,
                (started_at, notes),
            )
            conn.commit()
            if cursor.lastrowid is None:
                raise RuntimeError("Gagal membuat record pipeline_runs.")
            return int(cursor.lastrowid)

    def finish_pipeline_run(
        self,
        run_id: int,
        *,
        accounts_processed: int,
        tier_1_count: int,
        tier_2_count: int,
        disqualified_count: int,
        apollo_credits_used: int,
        status: str = "COMPLETED",
        notes: Optional[str] = None,
    ) -> None:
        """Perbarui metrik akhir eksekusi pada tabel pipeline_runs."""
        finished_at = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pipeline_runs
                SET run_finished_at = ?,
                    accounts_processed = ?,
                    tier_1_count = ?,
                    tier_2_count = ?,
                    disqualified_count = ?,
                    apollo_credits_used = ?,
                    status = ?,
                    notes = COALESCE(?, notes)
                WHERE id = ?
                """,
                (
                    finished_at,
                    accounts_processed,
                    tier_1_count,
                    tier_2_count,
                    disqualified_count,
                    apollo_credits_used,
                    status,
                    notes,
                    run_id,
                ),
            )
            conn.commit()

    def get_total_apollo_credits_used(self) -> int:
        """Hitung total kredit Apollo yang tercatat di database."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(apollo_credits_used), 0) AS total FROM processed_domains"
            ).fetchone()
        return int(row["total"]) if row else 0
