"""Manajemen environment variables, konstanta ICP, dan batas kuota pipeline."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)

DATA_DIR = BASE_DIR / "data"
TARGET_ACCOUNTS_CSV = DATA_DIR / "target_accounts.csv"
STATE_DB_PATH = DATA_DIR / "fakturflow_state.db"


def _get_int_env(name: str, default: int) -> int:
    """Ambil nilai integer dari environment variable dengan fallback default."""
    raw_value = os.getenv(name, "").strip()
    if not raw_value:
        return default
    try:
        return int(raw_value)
    except ValueError as exc:
        raise ValueError(
            f"Environment variable '{name}' harus berupa angka bulat, ditemukan: {raw_value!r}"
        ) from exc


# API Keys & Webhooks
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
APOLLO_API_KEY = os.getenv("APOLLO_API_KEY", "").strip()
HUBSPOT_ACCESS_TOKEN = os.getenv("HUBSPOT_ACCESS_TOKEN", "").strip()
HUBSPOT_PIPELINE_ID = os.getenv("HUBSPOT_PIPELINE_ID", "default").strip() or "default"
HUBSPOT_DEAL_STAGE_ID = (
    os.getenv("HUBSPOT_DEAL_STAGE_ID", "qualifiedtobuy").strip() or "qualifiedtobuy"
)
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

# Execution & Quota Limits
MAX_ACCOUNTS_PER_RUN = _get_int_env("MAX_ACCOUNTS_PER_RUN", 5)
MIN_ACCOUNTS_PER_RUN = _get_int_env("MIN_ACCOUNTS_PER_RUN", 3)
MAX_APOLLO_CREDITS_PER_RUN = _get_int_env("MAX_APOLLO_CREDITS_PER_RUN", 3)

# Web Extraction (Jina Reader API)
JINA_READER_BASE_URL = "https://r.jina.ai/https://"
JINA_RATE_LIMIT_SECONDS = 3.5
JINA_MAX_CHARS = 4000
JINA_TIMEOUT_SECONDS = 30

# AI Research Engine (Google Gemini API)
# gemini-2.5-flash-lite sudah tidak tersedia untuk pengguna baru (404 NOT_FOUND); diganti ke gemini-3.5-flash-lite
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_RATE_LIMIT_SECONDS = 5.0

# ICP Scoring & HubSpot Routing Thresholds
TIER_1_MIN_SCORE = 75
TIER_2_MIN_SCORE = 50
TIER_1_DEAL_AMOUNT = "2400"
