"""Run the FakturFlow GTM pipeline from signal ingestion through CRM alerting."""

from __future__ import annotations

import logging

from src.ai_researcher import AIResearcher, ICPTier
from src.contact_enricher import ContactEnricher
from src.hubspot_sync import HubSpotSync
from src.notifier import DiscordNotifier
from src.signal_ingestor import SignalIngestor
from src.state_manager import StateManager
from src.web_scraper import WebScraper

logger = logging.getLogger("fakturflow")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state_manager = StateManager()
    run_id = state_manager.start_pipeline_run(notes="FakturFlow scheduled/manual batch")
    accounts_processed = tier_1_count = tier_2_count = disqualified_count = apollo_credits = 0
    failures: list[str] = []
    status = "COMPLETED"
    try:
        ingestor = SignalIngestor(state_manager)
        candidates = ingestor.get_candidates()
        logger.info("Run %s: %s kandidat dipilih.", run_id, len(candidates))
        if not candidates:
            logger.info("Tidak ada akun PENDING yang belum diproses.")
            return 0

        scraper = WebScraper()
        researcher = AIResearcher()
        enricher = ContactEnricher()
        hubspot = HubSpotSync()
        notifier = DiscordNotifier()

        for candidate in candidates:
            logger.info("Memproses %s (%s), sinyal: %s", candidate.company_name, candidate.domain, candidate.buying_signal)
            try:
                markdown = scraper.scrape_domain(candidate.domain)
                research = researcher.research_account(
                    company_name=candidate.company_name,
                    domain=candidate.domain,
                    website_markdown=markdown,
                    buying_signal=candidate.buying_signal,
                    industry_hint=candidate.industry_hint,
                )

                if research.icp_tier == ICPTier.DISQUALIFIED:
                    state_manager.record_processed_domain(
                        candidate.domain,
                        research.icp_tier.value,
                        company_name=candidate.company_name,
                        buying_signal=candidate.buying_signal,
                        detected_industry=research.detected_industry,
                        icp_score=research.icp_score,
                        business_summary=research.business_summary,
                        finance_pain_point=research.finance_pain_point,
                        ai_icebreaker=research.ai_icebreaker,
                        status="DISQUALIFIED",
                    )
                    ingestor.update_account_status(candidate.domain, "DISQUALIFIED")
                    disqualified_count += 1
                    accounts_processed += 1
                    logger.info("%s didiskualifikasi (skor %s).", candidate.domain, research.icp_score)
                    continue

                contact = enricher.enrich_contact(
                    domain=candidate.domain,
                    icp_tier=research.icp_tier,
                    company_name=candidate.company_name,
                )
                apollo_credits += contact.apollo_credits_used
                crm = hubspot.sync_account(
                    company_name=candidate.company_name,
                    domain=candidate.domain,
                    industry=research.detected_industry or candidate.industry_hint,
                    icp_score=research.icp_score,
                    icp_tier=research.icp_tier,
                    buying_signal=candidate.buying_signal,
                    business_summary=research.business_summary,
                    finance_pain_point=research.finance_pain_point,
                    enrichment_source=contact.enrichment_source,
                    contact_first_name=contact.first_name,
                    contact_last_name=contact.last_name,
                    contact_job_title=contact.job_title,
                    contact_email=contact.email,
                    ai_icebreaker=research.ai_icebreaker,
                )
                alert_sent = notifier.notify_tier1_deal(
                    icp_tier=research.icp_tier,
                    deal_created=crm.deal_created,
                    deal_id=crm.deal_id,
                    company_name=candidate.company_name,
                    domain=candidate.domain,
                    icp_score=research.icp_score,
                    buying_signal=candidate.buying_signal,
                    finance_pain_point=research.finance_pain_point,
                    ai_icebreaker=research.ai_icebreaker,
                    contact_name=f"{contact.first_name} {contact.last_name}",
                    contact_email=contact.email,
                    job_title=contact.job_title,
                    enrichment_source=contact.enrichment_source,
                )
                if alert_sent:
                    logger.info("Notifikasi Discord terkirim untuk %s.", candidate.domain)
                state_manager.record_processed_domain(
                    candidate.domain,
                    research.icp_tier.value,
                    company_name=candidate.company_name,
                    buying_signal=candidate.buying_signal,
                    detected_industry=research.detected_industry,
                    icp_score=research.icp_score,
                    business_summary=research.business_summary,
                    finance_pain_point=research.finance_pain_point,
                    ai_icebreaker=research.ai_icebreaker,
                    enrichment_source=contact.enrichment_source,
                    apollo_credits_used=contact.apollo_credits_used,
                    hubspot_company_id=crm.company_id,
                    hubspot_contact_id=crm.contact_id,
                    hubspot_deal_id=crm.deal_id,
                    status="PROCESSED",
                )
                ingestor.update_account_status(candidate.domain, "PROCESSED")
                accounts_processed += 1
                if research.icp_tier == ICPTier.TIER_1:
                    tier_1_count += 1
                else:
                    tier_2_count += 1
                logger.info(
                    "Sukses %s: %s skor=%s company=%s contact=%s deal=%s enrichment=%s",
                    candidate.domain,
                    research.icp_tier.value,
                    research.icp_score,
                    crm.company_id,
                    crm.contact_id,
                    crm.deal_id or "-",
                    contact.enrichment_source,
                )
            except Exception as exc:  # isolate network/service failures to this account
                failures.append(f"{candidate.domain}: {exc}")
                logger.exception("Gagal memproses %s; lanjut ke kandidat berikutnya.", candidate.domain)

        if failures:
            status = "PARTIAL" if accounts_processed else "FAILED"
        # Partial runs have already persisted successful account state. Return
        # success so CI reaches its commit/push step; only a fully failed run
        # should mark the job as failed.
        return 1 if status == "FAILED" else 0
    except Exception as exc:
        status = "FAILED"
        failures.append(str(exc))
        logger.exception("Pipeline run %s gagal sebelum seluruh kandidat selesai.", run_id)
        return 1
    finally:
        notes = "; ".join(failures)[:2000] if failures else None
        state_manager.finish_pipeline_run(
            run_id,
            accounts_processed=accounts_processed,
            tier_1_count=tier_1_count,
            tier_2_count=tier_2_count,
            disqualified_count=disqualified_count,
            apollo_credits_used=apollo_credits,
            status=status,
            notes=notes,
        )
        logger.info(
            "Ringkasan run %s: status=%s processed=%s tier1=%s tier2=%s disqualified=%s apollo_credits=%s failures=%s",
            run_id,
            status,
            accounts_processed,
            tier_1_count,
            tier_2_count,
            disqualified_count,
            apollo_credits,
            len(failures),
        )


if __name__ == "__main__":
    raise SystemExit(main())
