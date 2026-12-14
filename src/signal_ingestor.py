"""Ingest RSS signals and select only verified, pending CSV accounts."""

from __future__ import annotations

import csv
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import feedparser

from src.config import MAX_ACCOUNTS_PER_RUN, MIN_ACCOUNTS_PER_RUN, TARGET_ACCOUNTS_CSV
from src.state_manager import StateManager, normalize_domain

RSS_FEEDS = (
    "https://news.google.com/rss/search?q=(lowongan+finance+OR+lowongan+accounting+OR+finance+manager)+Indonesia&hl=id&gl=ID&ceid=ID:id",
    "https://news.google.com/rss/search?q=(ekspansi+bisnis+OR+buka+cabang+OR+investasi)+perusahaan+Indonesia&hl=id&gl=ID&ceid=ID:id",
)


@dataclass(frozen=True)
class AccountCandidate:
    company_name: str
    domain: str
    industry_hint: str
    buying_signal: str


def _normalized_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    value = re.sub(r"\b(pt|persero|tbk|indonesia|indonesian)\b", " ", value)
    return " ".join(re.findall(r"[a-z0-9]+", value))


def _matches_company(company_name: str, text: str) -> bool:
    name = _normalized_name(company_name)
    haystack = _normalized_name(text)
    # Match the full normalized trading name (including spacing variations).
    # Short legal-name leftovers are ignored to avoid generic false positives.
    if not name or len(name.replace(" ", "")) < 5:
        return False
    return name in haystack


class SignalIngestor:
    """Select 3-5 unprocessed accounts using RSS signals and a verified seed queue."""

    def __init__(
        self,
        state_manager: StateManager,
        *,
        csv_path: Path | str = TARGET_ACCOUNTS_CSV,
        feed_urls: Iterable[str] = RSS_FEEDS,
        rss_parse: Callable[[str], Any] | None = None,
        min_accounts: int = MIN_ACCOUNTS_PER_RUN,
        max_accounts: int = MAX_ACCOUNTS_PER_RUN,
    ) -> None:
        self.state_manager = state_manager
        self.csv_path = Path(csv_path)
        self.feed_urls = tuple(feed_urls)
        self.rss_parse = rss_parse or feedparser.parse
        self.min_accounts = max(0, min_accounts)
        self.max_accounts = max(0, max_accounts)

    def _read_accounts(self) -> list[dict[str, str]]:
        with self.csv_path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = {"company_name", "domain", "industry_hint", "signal_source", "status"}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError(f"Kolom CSV wajib: {', '.join(sorted(required))}")
            accounts = []
            for row in reader:
                domain = normalize_domain(row.get("domain", ""))
                if not domain or not row.get("company_name", "").strip():
                    continue
                row["domain"] = domain
                accounts.append(row)
            return accounts

    def _rss_hits(self, accounts: list[dict[str, str]]) -> dict[str, str]:
        hits: dict[str, str] = {}
        for feed_url in self.feed_urls:
            try:
                parsed = self.rss_parse(feed_url)
            except Exception:
                continue
            for entry in getattr(parsed, "entries", []) or []:
                title = str(entry.get("title", "")).strip()
                summary = str(entry.get("summary", "")).strip()
                text = f"{title} {summary}"
                if not title:
                    continue
                for account in accounts:
                    domain = account["domain"]
                    if domain not in hits and _matches_company(account["company_name"], text):
                        hits[domain] = title
        return hits

    def get_candidates(self) -> list[AccountCandidate]:
        accounts = [row for row in self._read_accounts() if row["status"].strip().upper() == "PENDING"]
        hits = self._rss_hits(accounts)
        eligible = [row for row in accounts if not self.state_manager.is_domain_processed(row["domain"])]
        by_domain = {row["domain"]: row for row in eligible}
        selected: list[AccountCandidate] = []
        selected_domains: set[str] = set()

        for domain, title in hits.items():
            row = by_domain.get(domain)
            if row is None:
                continue
            selected.append(AccountCandidate(row["company_name"].strip(), domain, row["industry_hint"].strip(), title))
            selected_domains.add(domain)
            if len(selected) >= self.max_accounts:
                return selected

        target_count = min(self.max_accounts, max(self.min_accounts, len(selected)))
        for row in eligible:
            if len(selected) >= target_count:
                break
            if row["domain"] in selected_domains:
                continue
            signal = row.get("signal_source", "").strip() or "Seed Queue"
            selected.append(AccountCandidate(row["company_name"].strip(), row["domain"], row["industry_hint"].strip(), signal))
            selected_domains.add(row["domain"])
        return selected[: self.max_accounts]

    def update_account_status(self, domain: str, status: str) -> bool:
        """Atomically update the matching verified domain row; return whether found."""
        normalized = normalize_domain(domain)
        resolved_status = status.strip().upper()
        if resolved_status not in {"PROCESSED", "DISQUALIFIED", "PENDING"}:
            raise ValueError("Status hanya boleh PROCESSED, DISQUALIFIED, atau PENDING.")
        rows = self._read_accounts()
        found = False
        for row in rows:
            if row["domain"] == normalized:
                row["status"] = resolved_status
                found = True
        if not found:
            return False
        fieldnames = ["company_name", "domain", "industry_hint", "signal_source", "status"]
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f"{self.csv_path.name}.", suffix=".tmp", dir=self.csv_path.parent)
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.csv_path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
        return True
