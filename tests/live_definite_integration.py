"""Tes integrasi live untuk satu akun: definite.co.id -> HubSpot + Discord.

Tidak dikumpulkan pytest. Jalankan dari root repositori:

    python tests/live_definite_integration.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai_researcher import AIResearcher, ICPTier
from src.contact_enricher import ContactEnricher
from src.hubspot_sync import HubSpotSync, is_tier_1
from src.notifier import DiscordNotifier
from src.web_scraper import WebScraper

COMPANY_NAME = "PT Definite Maji Arsana"
DOMAIN = "definite.co.id"
BUYING_SIGNAL = "Seed Queue"
INDUSTRY_HINT = "Digital Agency"


def _resolve_pipeline(client: HubSpotSync) -> None:
    """Pakai pipeline/stage dari env bila ada di portal; jika tidak, pakai default portal."""
    pipelines = client.get_deal_pipelines()
    if not pipelines:
        raise RuntimeError("Portal HubSpot tidak mengembalikan pipeline deal.")

    pipeline = next((item for item in pipelines if item.get("id") == client.pipeline_id), None)
    if pipeline is None:
        pipeline = next((item for item in pipelines if item.get("id") == "default"), None) or pipelines[0]

    stages = pipeline.get("stages") or []
    stage = next((item for item in stages if item.get("id") == client.deal_stage_id), None)
    if stage is None:
        stage = next(
            (
                item
                for item in stages
                if "qualified" in str(item.get("id") or "")
                or "appointment" in str(item.get("label") or "").lower()
            ),
            None,
        )
    if stage is None and stages:
        stage = stages[0]
    if stage is None:
        raise RuntimeError(f"Pipeline '{pipeline.get('id')}' tidak memiliki stage.")

    client.pipeline_id = str(pipeline["id"])
    client.deal_stage_id = str(stage["id"])
    print(f"Pipeline deal: {client.pipeline_id} / stage: {client.deal_stage_id}")


def main() -> int:
    print(f"1/6 Mengekstrak situs {DOMAIN} via Jina Reader...")
    markdown = WebScraper().scrape_domain(DOMAIN)
    print(f"    Konten terambil: {len(markdown)} karakter.")

    print("2/6 Menilai ICP dengan Gemini...")
    research = AIResearcher().research_account(
        company_name=COMPANY_NAME,
        domain=DOMAIN,
        website_markdown=markdown,
        buying_signal=BUYING_SIGNAL,
        industry_hint=INDUSTRY_HINT,
    )
    print(
        f"    icp_tier={research.icp_tier.value} icp_score={research.icp_score} "
        f"industry={research.detected_industry}"
    )
    if research.icp_tier == ICPTier.DISQUALIFIED:
        print("Akun diskualifikasi. CRM dan Discord tidak disentuh.")
        return 1

    print("3/6 Enrichment kontak (Apollo, fallback Faker)...")
    contact = ContactEnricher().enrich_contact(
        domain=DOMAIN,
        icp_tier=research.icp_tier,
        company_name=COMPANY_NAME,
    )
    print(
        f"    {contact.first_name} {contact.last_name} <{contact.email}> "
        f"| {contact.job_title} | {contact.enrichment_source} "
        f"| kredit={contact.apollo_credits_used}"
    )

    print("4/6 Menyiapkan properti custom dan pipeline HubSpot...")
    client = HubSpotSync()
    created_properties = client.ensure_custom_properties()
    if created_properties:
        print("    Properti baru: " + ", ".join(created_properties))
    else:
        print("    Lima properti custom sudah ada.")
    _resolve_pipeline(client)

    sync_kwargs = {
        "company_name": COMPANY_NAME,
        "domain": DOMAIN,
        "industry": research.detected_industry or INDUSTRY_HINT,
        "icp_score": research.icp_score,
        "icp_tier": research.icp_tier,
        "buying_signal": BUYING_SIGNAL,
        "business_summary": research.business_summary,
        "finance_pain_point": research.finance_pain_point,
        "enrichment_source": contact.enrichment_source,
        "contact_first_name": contact.first_name,
        "contact_last_name": contact.last_name,
        "contact_job_title": contact.job_title,
        "contact_email": contact.email,
        "ai_icebreaker": research.ai_icebreaker,
    }

    print("5/6 Upsert Company, Contact, dan Deal...")
    first = client.sync_account(**sync_kwargs)
    second = client.sync_account(**sync_kwargs)
    if second.company_id != first.company_id or second.contact_id != first.contact_id:
        raise RuntimeError("Upsert kedua menghasilkan ID company/contact yang berbeda.")
    if second.company_created or second.contact_created:
        raise RuntimeError("Upsert kedua membuat objek baru, bukan PATCH.")
    if is_tier_1(research.icp_tier):
        if not first.deal_id or second.deal_id != first.deal_id or second.deal_created:
            raise RuntimeError("Deal TIER_1 tidak idempoten.")
    elif first.deal_id or second.deal_id:
        raise RuntimeError("Akun non-TIER_1 tidak boleh mendapat Deal.")

    company = client.get_object_properties(
        "companies",
        first.company_id,
        [
            "name",
            "domain",
            "industry",
            "icp_score",
            "icp_tier",
            "buying_signal",
            "ai_research_summary",
        ],
    )
    stored_contact = client.get_object_properties(
        "contacts",
        first.contact_id,
        ["email", "firstname", "lastname", "jobtitle", "ai_icebreaker"],
    )
    if company.get("domain") != DOMAIN:
        raise RuntimeError(f"Domain tersimpan tidak sesuai: {company.get('domain')!r}")
    if not str(company.get("ai_research_summary", "")).endswith(
        f"Enrichment source: {contact.enrichment_source}"
    ):
        raise RuntimeError("ai_research_summary tidak diakhiri enrichment_source.")
    if stored_contact.get("email", "").lower() != contact.email.lower():
        raise RuntimeError(f"Email kontak tersimpan tidak sesuai: {stored_contact.get('email')!r}")

    print(f"    Company {first.company_id} (created={first.company_created})")
    print(f"    Contact {first.contact_id} (created={first.contact_created})")
    print(f"    Deal {first.deal_id} (created={first.deal_created})")
    print(f"    Sync kedua idempoten: company={second.company_id} deal_created={second.deal_created}")

    print("6/6 Notifikasi Discord...")
    alert_sent = False
    if is_tier_1(research.icp_tier) and first.deal_id:
        # Embed hanya dikirim untuk TIER_1 yang punya Deal.
        # deal_created pada panggilan pertama menentukan apakah Deal baru;
        # bila Deal sudah ada dari run sebelumnya, satu embed verifikasi tetap dikirim.
        alert_sent = DiscordNotifier().notify_tier1_deal(
            icp_tier=research.icp_tier,
            deal_created=True,
            deal_id=first.deal_id,
            company_name=COMPANY_NAME,
            domain=DOMAIN,
            icp_score=research.icp_score,
            buying_signal=BUYING_SIGNAL,
            finance_pain_point=research.finance_pain_point,
            ai_icebreaker=research.ai_icebreaker,
            contact_name=f"{contact.first_name} {contact.last_name}",
            contact_email=contact.email,
            job_title=contact.job_title,
            enrichment_source=contact.enrichment_source,
        )
        reason = "Deal baru" if first.deal_created else "Deal sudah ada (verifikasi idempoten)"
        print(f"    Discord terkirim ({reason}): {alert_sent}")
    else:
        print("    Discord dilewati karena prospek bukan TIER_1 atau Deal tidak dibuat.")

    if is_tier_1(research.icp_tier) and not alert_sent:
        raise RuntimeError("Notifikasi Discord untuk prospek TIER_1 tidak terkirim.")

    print("Integrasi live definite.co.id selesai.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Integrasi live gagal: {exc}")
        raise SystemExit(1) from exc
