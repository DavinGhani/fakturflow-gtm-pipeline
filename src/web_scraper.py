"""Klien Jina Reader API dengan rate-limiting dan pemangkasan teks Markdown."""

from __future__ import annotations

import re
import time
from typing import Optional

import requests

from src.config import (
    JINA_MAX_CHARS,
    JINA_RATE_LIMIT_SECONDS,
    JINA_READER_BASE_URL,
    JINA_TIMEOUT_SECONDS,
)
from src.state_manager import normalize_domain


class WebScraperError(Exception):
    """Error saat mengekstrak konten situs web melalui Jina Reader API."""


def _clean_markdown_text(raw_text: str, max_chars: int) -> str:
    """Rapikan spasi berlebih dan pangkas teks maksimal sepanjang max_chars."""
    normalized = re.sub(r"\n{3,}", "\n\n", raw_text).strip()
    return normalized[:max_chars].strip()


class WebScraper:
    """Klien ekstraksi konten website menggunakan Jina Reader API."""

    def __init__(
        self,
        *,
        base_url: str = JINA_READER_BASE_URL,
        max_chars: int = JINA_MAX_CHARS,
        rate_limit_seconds: float = JINA_RATE_LIMIT_SECONDS,
        timeout_seconds: int = JINA_TIMEOUT_SECONDS,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.base_url = base_url
        self.max_chars = max_chars
        self.rate_limit_seconds = rate_limit_seconds
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()

    def scrape_domain(self, domain: str) -> str:
        """Ambil teks Markdown bersih dari domain target melalui Jina Reader API.

        Mengembalikan maksimal `self.max_chars` karakter pertama dan selalu
        menerapkan jeda `time.sleep(self.rate_limit_seconds)` setelah permintaan
        untuk mematuhi batas 20 RPM free-tier Jina Reader.
        """
        clean_domain = normalize_domain(domain)
        if not clean_domain:
            raise ValueError("Domain target tidak valid atau kosong.")

        target_url = f"{self.base_url}{clean_domain}"
        headers = {
            "Accept": "text/markdown, text/plain;q=0.9, */*;q=0.8",
            "User-Agent": "FakturFlow-GTM-Pipeline/1.0",
        }

        try:
            response = self.session.get(
                target_url,
                headers=headers,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            content = _clean_markdown_text(response.text, self.max_chars)
            if not content:
                raise WebScraperError(
                    f"Jina Reader mengembalikan konten kosong untuk domain '{clean_domain}'."
                )
            return content
        except requests.RequestException as exc:
            raise WebScraperError(
                f"Gagal mengambil konten '{clean_domain}' via Jina Reader: {exc}"
            ) from exc
        finally:
            if self.rate_limit_seconds > 0:
                time.sleep(self.rate_limit_seconds)


def extract_website_markdown(domain: str) -> str:
    """Helper tingkat modul untuk mengekstrak konten website domain target."""
    scraper = WebScraper()
    return scraper.scrape_domain(domain)
