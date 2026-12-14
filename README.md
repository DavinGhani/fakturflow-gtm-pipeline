<div align="center">

# ⚡ FakturFlow GTM Pipeline
### Automated Buying-Signal Detection & AI Account Research Engine

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Google Gemini](https://img.shields.io/badge/Gemini_3.5_Flash--Lite-Structured_Output-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![HubSpot CRM](https://img.shields.io/badge/HubSpot_CRM-REST_API_v3%2Fv4-FF7A59?style=for-the-badge&logo=hubspot&logoColor=white)](https://developers.hubspot.com/)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-CI%2FCD_Orchestration-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)](https://github.com/features/actions)
[![Tests](https://img.shields.io/badge/Pytest-30_Passed-22C55E?style=for-the-badge&logo=pytest&logoColor=white)](#production-engineering-guardrails)

An end-to-end **Go-to-Market (GTM) Engineering pipeline** that automates B2B account discovery, website intelligence extraction, Ideal Customer Profile (ICP) scoring, CRM synchronization, and real-time sales alerting on a **$0/month (100% free-tier) infrastructure stack**.

</div>

---

> [!NOTE]
> **Business Context & Portfolio Continuity:** **FakturFlow** is a simulated B2B FinTech SaaS (*Spend Management, Automated Invoicing, & Vendor/Tax Reconciliation*) serving mid-market Indonesian companies (30–250 employees) with high invoice volume—including digital agencies, logistics/3PL operators, contractors/EPC firms, and distributors. This repository is the programmatic engineering evolution of my manual outbound SDR simulation ([`b2b-sdr-outbound-hubspot-simulation`](https://github.com/DavinGhani/b2b-sdr-outbound-hubspot-simulation)), translating manual qualification and outreach playbooks into deterministic Python code.

---

## 🏗️ End-to-End Architecture & Data Flow

GitHub natively renders the Mermaid architecture diagram below to illustrate signal ingestion, AI qualification, conditional tier routing, and fail-safe enrichment:

```mermaid
flowchart TD
    subgraph S1["1. Hybrid Signal Ingestion & Deduplication"]
        direction TB
        A1["📰 Google News RSS<br/><i>Finance & Expansion Signals</i>"] --> B1{"Match Verified Domain &<br/>Check SQLite State"}
        A2["📄 data/target_accounts.csv<br/><i>Curated B2B Queue Fallback</i>"] --> B1
        B1 -- "Already Processed" --> SKIP["⏭️ Skip Account"]
        B1 -- "New Candidate (3–5/run)" --> C1["🌐 Jina Reader API<br/><i>r.jina.ai (&le; 4,000 chars | 3.5s delay)</i>"]
    end

    subgraph S2["2. AI Account Research & ICP Scoring"]
        direction TB
        C1 --> D1["🧠 Google Gemini API<br/><i>gemini-3.5-flash-lite + Pydantic JSON</i>"]
        D1 --> E1{"Calibrated ICP Score"}
        E1 -- "Score &lt; 50<br/>(DISQUALIFIED)" --> DQ["🚫 Log to SQLite & CSV<br/><i>Excluded from CRM</i>"]
        E1 -- "Score 50–74<br/>(TIER 2: Moderate Fit)" --> ENRICH_T2["🎭 Local Faker (id_ID)<br/><i>Synthetic Decision Maker</i>"]
        E1 -- "Score 75–100<br/>(TIER 1: High Intent)" --> ENRICH_T1{"🔍 Apollo.io API<br/><i>Cap: 3 credits/run</i>"}
    end

    subgraph S3["3. Fail-Safe Contact Enrichment"]
        direction TB
        ENRICH_T1 -- "200 OK + Valid Email" --> CONTACT["✅ Enriched Contact<br/><i>Source: Apollo_API</i>"]
        ENRICH_T1 -- "403 / 429 / Cap Reached" --> ENRICH_T2
        ENRICH_T2 --> CONTACT_SYN["🛡️ Enriched Contact<br/><i>Source: Synthetic_Fallback</i>"]
    end

    subgraph S4["4. Idempotent HubSpot CRM Sync & Alerting"]
        direction TB
        CONTACT --> HS_BASE["🏢 Upsert Company & Contact<br/><i>REST API v3 + v4 Association</i>"]
        CONTACT_SYN --> HS_BASE
        HS_BASE -- "Tier 2" --> STATE["💾 Persist State to SQLite & CSV<br/><i>GitHub Actions Auto-Commit</i>"]
        HS_BASE -- "Tier 1 Only" --> DEAL["💰 Idempotent Deal Upsert<br/><i>[FakturFlow] - Company ($2,400)</i>"]
        DEAL -- "New Deal Created" --> DISCORD["🔔 Discord Webhook<br/><i>Rich Embed Sales Alert</i>"]
        DEAL --> STATE
        DISCORD --> STATE
    end

    style S1 fill:#0f172a,stroke:#334155,color:#f8fafc
    style S2 fill:#111827,stroke:#374151,color:#f8fafc
    style S3 fill:#0f172a,stroke:#334155,color:#f8fafc
    style S4 fill:#111827,stroke:#374151,color:#f8fafc
    style DEAL fill:#14532d,stroke:#22c55e,color:#f0fdf4
    style DISCORD fill:#312e81,stroke:#6366f1,color:#eef2ff
    style DQ fill:#450a0a,stroke:#ef4444,color:#fef2f2
```

---

## 🛠️ Tech Stack & Architecture Matrix

| Pipeline Layer | Tool / Service | Engineering Role & Guardrails |
| :--- | :--- | :--- |
| **Signal Ingestion** | `feedparser` + CSV Queue | Matches Google News RSS signals strictly against verified domains in `target_accounts.csv`, backfilling remaining daily quota (`3–5 accounts/run`). |
| **Web Extraction** | Jina Reader API (`r.jina.ai`) | Converts target homepages into clean Markdown (`<= 4,000 chars`) with a mandatory `3.5s` cooldown in a `finally` block to respect the 20 RPM limit. |
| **AI Research Engine** | `google-genai` (`gemini-3.5-flash-lite`) | Extracts industry, business summary, finance pain points, ICP score (`0–100`), and a tailored 2-sentence icebreaker enforced via **Pydantic** schemas. |
| **Contact Enrichment** | Apollo.io API + `Faker (id_ID)` | Attempts decision-maker lookup for `Tier 1` accounts (capped at `3 credits/run`) with automatic failover to localized synthetic records when restricted. |
| **CRM Destination** | HubSpot CRM Free (REST API v3/v4) | Performs idempotent `Search -> PATCH/POST` upserts for Companies, Contacts, and `$2,400` `Tier 1` Deals with programmatic v4 associations. |
| **Sales Alerting** | Discord Webhook | Dispatches structured Rich Embed notifications to `#fakturflow-alerts` exclusively when a net-new `Tier 1` Deal is created. |
| **State & CI/CD** | SQLite (`sqlite3`) + GitHub Actions | Tracks `processed_domains` and `pipeline_runs` locally, running daily at `09:00 WIB` with automated Git commits to persist state across runs. |

---

## 📸 Proof of Execution & Visual Walkthrough

### 1. Automated CI/CD Execution & Selective Tiering (`GitHub Actions`)
Scheduled daily via CRON (`09:00 WIB`) and triggerable on demand via `workflow_dispatch`. In **Run #6** below, the pipeline evaluated three accounts from the queue, accurately separating high-volume logistics enterprises (`PT SAP Express Tbk` and `PT Lion Express`, **Score 90 / Tier 1**) from a smaller boutique agency (`PT Rajawali Cakra Digdaya`, **Score 65 / Tier 2**, routed to CRM without creating a Deal or triggering a Discord alert), before committing the updated state back to the repository.

![GitHub Actions Workflow Run](assets/github-actions.png)

### 2. CRM Account Segmentation (`HubSpot Companies`)
Processed prospects are upserted into HubSpot with custom properties (`icp_score`, `icp_tier`, `buying_signal`, `ai_research_summary`) and mapped to standard HubSpot industry enums (`Logistics and Supply Chain`, `Marketing and Advertising`), clearly separating **Tier 1 - High Intent** from **Tier 2 - Moderate Fit**.

![HubSpot Companies Segmentation](assets/hubspot-companies.png)

### 3. Qualified Deal Pipeline (`HubSpot Deals`)
Only **Tier 1** accounts (`icp_score >= 75`) generate a `$2,400` Deal in the `Qualified To Buy` stage, keeping the active sales pipeline clean of lower-fit accounts and duplicate records.

![HubSpot Qualified Deals Pipeline](assets/hubspot-deals.png)

### 4. AI Account Research & Personalized Outreach (`HubSpot Properties`)
Using **PT Toffee International (`toffeedev.com`)** as an example, Gemini extracts the company's operational context, hypothesizes a finance workflow bottleneck, and drafts a two-sentence outbound icebreaker referencing verifiable facts from their website (*700+ clients* and multi-channel agency operations), while transparently tagging the contact attribution (`Synthetic_Fallback`).

| Company Custom Properties (`ai_research_summary`) | Contact Custom Properties (`ai_icebreaker`) |
| :---: | :---: |
| ![HubSpot Company AI Properties](assets/hubspot-company-ai.png) | ![HubSpot Contact AI Properties](assets/hubspot-contact-ai.png) |

### 5. Real-Time Sales Alerting (`Discord Webhook`)
Whenever a new **Tier 1** Deal is created, the pipeline dispatches a structured Rich Embed to `#fakturflow-alerts` containing the company profile, ICP score, finance pain point, personalized icebreaker, and decision-maker contact details.

![Discord Rich Embed Alert](assets/discord-alert.png)

---

## 🛡️ Production Engineering Guardrails

Rather than relying on fragile no-code connectors, this pipeline enforces explicit reliability and cost-control patterns in Python:

* **Deterministic LLM Outputs (`Pydantic`):** Gemini responses are constrained via `response_schema=AccountResearchResult` and a `@model_validator` that enforces strict alignment between `is_b2b_fit`, `icp_score`, and `icp_tier`.
* **Multi-Object CRM Idempotency:** Before creating any record in HubSpot, `HubSpotSync` queries the Search API (`domain` for Companies, `email` for Contacts, canonical deal name `[FakturFlow] - <Company>` for Deals) and maintains an in-memory session ID cache to prevent duplicate creation even when HubSpot's search index experiences brief propagation lag.
* **Rate-Limit & Transient Error Resilience:** Enforces mandatory cooldowns in `finally` blocks (`3.5s` for Jina Reader's 20 RPM limit; `5.0s` for Gemini's free tier), applies exponential backoff retries for transient `503`/`429` Gemini API spikes, isolates exceptions per account so a single failed scrape does not abort the batch, and persists partial progress.
* **Strict CRM Schema Protection:** Payloads are validated against an allowlist of standard HubSpot fields plus 5 pre-defined custom properties, preventing `400 Bad Request` schema rejections.
* **Automated Test Coverage:** Verified with **30 unit tests (`pytest`)** covering Pydantic schema validators, domain normalization, SQLite idempotency, Apollo-to-Faker failover, HubSpot upsert caching, Discord payload formatting, and RSS/CSV signal ingestion.

---

## ⚖️ Honest Architectural Trade-offs & Free-Tier Constraints

> [!IMPORTANT]
> To operate at **$0/month** without paid SaaS subscriptions, the system incorporates deliberate engineering trade-offs rather than hiding free-tier limitations:

1. **Apollo.io Free Tier (`403`) $\rightarrow$ `Synthetic_Fallback`:** Apollo's REST API endpoints (`/mixed_people/api_search` and `/people/match`) return `403 API_INACCESSIBLE` on free-tier API keys. `ContactEnricher` retains the full production Apollo integration (capped at 3 credits/run) so it activates immediately if a paid API key is supplied, while gracefully failing over to `Faker("id_ID")` to generate localized Indonesian decision-maker records (`nama.depan@companydomain`) and explicitly recording `Enrichment source: Synthetic_Fallback` in HubSpot.
2. **Hybrid RSS + Curated Seed Queue:** Public Google News RSS feeds yield low daily match volume for niche Indonesian B2B finance hiring signals and only expose news/job-board URLs rather than company domains. `SignalIngestor` matches RSS headlines strictly against verified domains in `data/target_accounts.csv` and backfills remaining daily quota (`3–5 accounts/run`) from `PENDING` rows so Jina Reader never scrapes third-party job portals.
3. **Programmatic Routing Instead of HubSpot Workflows:** HubSpot's free tier excludes UI-based automation workflows. All lead scoring, tier routing, Deal creation, and v4 object associations are executed programmatically via Python REST calls.

---

## 📂 Repository Structure

```text
fakturflow-gtm-pipeline/
├── .github/workflows/
│   └── gtm_pipeline.yml          # Daily CRON + manual workflow & automated state commit
├── assets/                       # Execution screenshots referenced in README
├── data/
│   ├── target_accounts.csv       # 50 Indonesian B2B target accounts (PENDING / PROCESSED / DISQUALIFIED)
│   └── fakturflow_state.db       # SQLite state database (processed_domains & pipeline_runs)
├── src/
│   ├── config.py                 # Environment configuration, rate limits, & ICP thresholds
│   ├── state_manager.py          # SQLite persistence & domain normalization
│   ├── signal_ingestor.py        # RSS signal matcher & atomic CSV queue manager
│   ├── web_scraper.py            # Jina Reader API client with rate-limiting & text trimming
│   ├── ai_researcher.py          # Google Gemini client + Pydantic structured output & retries
│   ├── contact_enricher.py       # Apollo.io API client with automatic Faker (id_ID) failover
│   ├── hubspot_sync.py           # Idempotent HubSpot CRM v3/v4 sync & associations
│   ├── notifier.py               # Discord Webhook Rich Embed sender
│   └── main.py                   # End-to-end batch orchestrator
├── tests/                        # 30 pytest unit tests + live integration harness
├── .env.example                  # Environment variable template
├── .gitignore
├── requirements.txt
└── README.md
```

---

## 🚀 Local Setup & Quickstart

### 1. Prerequisites
* Python **3.11+**
* Free accounts & API keys for **Google AI Studio** (`GEMINI_API_KEY`), **HubSpot CRM** (`HUBSPOT_ACCESS_TOKEN`), and a **Discord Channel Webhook** (`DISCORD_WEBHOOK_URL`). Optional: `APOLLO_API_KEY`.

### 2. HubSpot Custom Properties Setup
Create the following 5 custom properties in your HubSpot portal (**Settings** $\rightarrow$ **Properties**) before running the pipeline:

| Object | Internal Name | Label | Field Type |
| :--- | :--- | :--- | :--- |
| **Company** | `icp_score` | ICP Score | Number |
| **Company** | `icp_tier` | ICP Tier | Single-line text |
| **Company** | `buying_signal` | Buying Signal | Single-line text |
| **Company** | `ai_research_summary` | AI Research Summary | Multi-line text |
| **Contact** | `ai_icebreaker` | AI Personalized Icebreaker | Multi-line text |

### 3. Installation & Execution

```bash
# 1. Clone the repository
git clone https://github.com/DavinGhani/fakturflow-gtm-pipeline.git
cd fakturflow-gtm-pipeline

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env
# Edit .env with your API keys and webhook URL

# 5. Run the unit test suite (30 tests)
pytest -v

# 6. Run one pipeline batch (processes 3–5 accounts)
python -m src.main
```

### 4. GitHub Actions Automation
To run automatically in GitHub Actions:
1. Add `GEMINI_API_KEY`, `APOLLO_API_KEY`, `HUBSPOT_ACCESS_TOKEN`, and `DISCORD_WEBHOOK_URL` under **Settings** $\rightarrow$ **Secrets and variables** $\rightarrow$ **Actions**.
2. Enable **Read and write permissions** under **Settings** $\rightarrow$ **Actions** $\rightarrow$ **General** $\rightarrow$ **Workflow permissions** so the workflow can commit updated SQLite and CSV state files after each run.
