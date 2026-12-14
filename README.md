# FakturFlow: Automated Buying-Signal & AI Account Research GTM Pipeline

End-to-end automated Go-to-Market (GTM) Engineering pipeline for **FakturFlow** (B2B FinTech Spend Management & Automated Invoicing), built on a 100% free-tier stack.

## Architecture Overview

1. **Hybrid Signal Ingestion** (`src/signal_ingestor.py`): Pulls hiring/expansion signals via RSS (`feedparser`) and falls back to `data/target_accounts.csv`.
2. **Website Content Extraction** (`src/web_scraper.py`): Fetches clean Markdown via Jina Reader API with rate limiting.
3. **AI Account Research & ICP Scoring** (`src/ai_researcher.py`): Analyzes extracted content using Google Gemini (`gemini-3.5-flash-lite`) with Pydantic structured JSON output.
4. **Hybrid Contact Enrichment** (`src/contact_enricher.py`): Enriches Tier 1 accounts via Apollo.io API (with strict credit limits) and falls back to `Faker` (`id_ID`) for Tier 2 or when credits are exhausted.
5. **Idempotent HubSpot CRM Sync** (`src/hubspot_sync.py`): Deduplicates by domain and upserts Companies, Contacts, and Deals (Tier 1) via HubSpot API v3/v4.
6. **Real-Time Alerting & State Persistence** (`src/notifier.py`, `src/state_manager.py`): Sends Discord rich embed alerts for Tier 1 prospects and persists state in SQLite (`data/fakturflow_state.db`).

## Setup

1. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your API keys.
3. Run the pipeline:
   ```bash
   python -m src.main
   ```
4. Run tests:
   ```bash
   pytest
   ```

See [docs/fakturflow_gtm_pipeline_blueprint.md](docs/fakturflow_gtm_pipeline_blueprint.md) for the full architectural blueprint.
