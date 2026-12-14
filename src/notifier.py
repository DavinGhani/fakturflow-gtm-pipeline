"""Pengirim Rich Embed alert ke Discord Webhook untuk prospek Tier 1."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import requests

from src.config import DISCORD_WEBHOOK_URL
from src.hubspot_sync import is_tier_1

DISCORD_TIMEOUT_SECONDS = 30
DISCORD_EMBED_COLOR = 0x1F8B4C
DISCORD_FIELD_LIMIT = 1024


class NotifierError(Exception):
    """Pengiriman webhook Discord gagal."""


def _field(name: str, value: Any, *, inline: bool = False) -> dict[str, Any]:
    text = "" if value is None else str(value).strip()
    if not text:
        text = "-"
    if len(text) > DISCORD_FIELD_LIMIT:
        text = text[: DISCORD_FIELD_LIMIT - 1].rstrip() + "…"
    return {"name": name, "value": text, "inline": inline}


def build_tier1_embed(
    *,
    company_name: str,
    domain: str,
    icp_score: int,
    buying_signal: str,
    finance_pain_point: str,
    ai_icebreaker: str,
    contact_name: str,
    contact_email: str,
    job_title: str,
    enrichment_source: str,
) -> dict[str, Any]:
    """Bangun payload embed Discord untuk satu prospek TIER_1 yang punya Deal."""
    contact_value = contact_name.strip()
    if job_title.strip():
        contact_value = f"{contact_value} ({job_title.strip()})"
    if contact_email.strip():
        contact_value = f"{contact_value} — {contact_email.strip()}"

    return {
        "title": f"FakturFlow TIER 1 — {company_name.strip()}",
        "description": "Prospek TIER 1 berhasil dibuatkan Deal di HubSpot.",
        "color": DISCORD_EMBED_COLOR,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "fields": [
            _field("Nama Perusahaan", company_name, inline=True),
            _field("Domain", domain, inline=True),
            _field("ICP Score", icp_score, inline=True),
            _field("Buying Signal", buying_signal),
            _field("Finance Pain Point", finance_pain_point),
            _field("AI Icebreaker", ai_icebreaker),
            _field("Contact", contact_value),
            _field("Enrichment Source", enrichment_source, inline=True),
        ],
        "footer": {"text": "FakturFlow GTM Pipeline"},
    }


class DiscordNotifier:
    """Mengirim rich embed hanya untuk prospek TIER_1 yang Deal-nya baru dibuat."""

    def __init__(
        self,
        *,
        webhook_url: Optional[str] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.webhook_url = (webhook_url if webhook_url is not None else DISCORD_WEBHOOK_URL).strip()
        self.session = session or requests.Session()

    def notify_tier1_deal(
        self,
        *,
        icp_tier: Any,
        deal_created: bool,
        deal_id: Optional[str],
        company_name: str,
        domain: str,
        icp_score: int,
        buying_signal: str,
        finance_pain_point: str,
        ai_icebreaker: str,
        contact_name: str,
        contact_email: str,
        job_title: str,
        enrichment_source: str,
    ) -> bool:
        """Kirim embed bila prospek TIER_1 baru saja mendapat Deal. Selain itu, tidak mengirim."""
        if not is_tier_1(icp_tier) or not deal_created or not deal_id:
            return False
        if not self.webhook_url:
            raise NotifierError(
                "DISCORD_WEBHOOK_URL belum dikonfigurasi. Tambahkan ke file .env atau environment."
            )

        embed = build_tier1_embed(
            company_name=company_name,
            domain=domain,
            icp_score=icp_score,
            buying_signal=buying_signal,
            finance_pain_point=finance_pain_point,
            ai_icebreaker=ai_icebreaker,
            contact_name=contact_name,
            contact_email=contact_email,
            job_title=job_title,
            enrichment_source=enrichment_source,
        )
        response = self.session.post(
            self.webhook_url,
            json={"embeds": [embed]},
            timeout=DISCORD_TIMEOUT_SECONDS,
        )
        if response.status_code not in (200, 204):
            detail = (response.text or "").strip().replace("\n", " ")[:400]
            raise NotifierError(f"Discord webhook gagal ({response.status_code}): {detail}")
        return True
