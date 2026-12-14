"""Integrasi Google Gemini API dengan skema validasi Pydantic Structured Output."""

from __future__ import annotations

import time
import re
import logging
from enum import Enum
from typing import Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, model_validator

from src.config import (
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GEMINI_RATE_LIMIT_SECONDS,
    TIER_1_MIN_SCORE,
    TIER_2_MIN_SCORE,
)

logger = logging.getLogger(__name__)
GEMINI_RETRYABLE_STATUS_CODES = {429, 503}
GEMINI_MAX_ATTEMPTS = 3
GEMINI_RETRY_BACKOFF_SECONDS = (5, 10)


def _http_status_code(error: Exception) -> Optional[int]:
    """Extract an HTTP status from google-genai errors across SDK versions."""
    for value in (
        getattr(error, "status_code", None),
        getattr(error, "code", None),
        getattr(getattr(error, "response", None), "status_code", None),
    ):
        try:
            if value is not None:
                return int(value)
        except (TypeError, ValueError):
            continue
    match = re.search(r"\b(429|503)\b", str(error))
    return int(match.group(1)) if match else None


class ICPTier(str, Enum):
    """Klasifikasi kelayakan prospek berdasarkan skor ICP."""

    TIER_1 = "TIER_1"
    TIER_2 = "TIER_2"
    DISQUALIFIED = "DISQUALIFIED"


class AccountResearchResult(BaseModel):
    """Skema Structured Output hasil riset akun AI sesuai blueprint FakturFlow."""

    is_b2b_fit: bool = Field(
        description="True jika perusahaan beroperasi di segmen B2B dan relevan dengan pengelolaan faktur/pengeluaran."
    )
    detected_industry: str = Field(
        description="Industri utama perusahaan yang terdeteksi dari konten situs web."
    )
    icp_score: int = Field(
        ge=0,
        le=100,
        description="Skor kelayakan Ideal Customer Profile (0-100) untuk FakturFlow.",
    )
    icp_tier: ICPTier = Field(
        description="Tier kelayakan: TIER_1 (75-100), TIER_2 (50-74), atau DISQUALIFIED (<50)."
    )
    business_summary: str = Field(
        description="Ringkasan model bisnis perusahaan maksimal 2 kalimat."
    )
    finance_pain_point: str = Field(
        description="Dugaan hambatan penagihan klien, persetujuan pengeluaran, atau rekonsiliasi faktur vendor spesifik berdasarkan model bisnis."
    )
    ai_icebreaker: str = Field(
        description="2 kalimat pembuka cold email yang personal dan merujuk langsung pada fakta spesifik dari situs web perusahaan."
    )

    @model_validator(mode="after")
    def enforce_tier_consistency(self) -> "AccountResearchResult":
        """Pastikan nilai icp_tier konsisten dengan is_b2b_fit dan batas skor ICP."""
        if not self.is_b2b_fit or self.icp_score < TIER_2_MIN_SCORE:
            self.icp_tier = ICPTier.DISQUALIFIED
        elif self.icp_score >= TIER_1_MIN_SCORE:
            self.icp_tier = ICPTier.TIER_1
        else:
            self.icp_tier = ICPTier.TIER_2
        return self


class AIResearcherError(Exception):
    """Error saat menjalankan riset akun menggunakan Google Gemini API."""


SYSTEM_INSTRUCTION = """Anda adalah GTM Research Analyst untuk FakturFlow, platform SaaS B2B FinTech di Indonesia (Spend Management, Automated Invoicing, & Vendor/Tax Invoice Reconciliation).

Ideal Customer Profile (ICP) FakturFlow:
- Perusahaan B2B skala menengah di Indonesia (sekitar 30-250 karyawan).
- Sektor prioritas: Agensi kreatif/digital, distributor & logistik (3PL, freight forwarding, ekspedisi), kontraktor/konstruksi/EPC, dan manufaktur ringan dengan volume transaksi faktur klien & vendor tinggi.
- Tidak cocok (Disqualified): B2C murni, instansi pemerintah, UMKM mikro tanpa kompleksitas B2B, atau konten web tidak relevan/tidak dapat dianalisis.

Aturan penilaian icp_score (0-100) — gunakan bukti eksplisit dalam teks situs, jangan menyimpulkan skala hanya dari industri atau nama perusahaan:
- 75-100 (TIER_1): Hanya untuk perusahaan B2B Indonesia di sektor prioritas (agensi digital, logistik/3PL, kontraktor/EPC, distributor, atau manufaktur ringan) yang situsnya secara eksplisit membuktikan skala menengah/besar atau kompleksitas operasional tinggi. Bukti dapat berupa klien korporat ternama, jaringan cabang/agen/armada yang luas, proyek multi-vendor atau proyek berskala besar, banyak lokasi/tim, atau volume transaksi faktur yang tinggi. Sebutkan bukti spesifik yang mendasari skor; jangan memberi skor 85 secara default kepada semua agensi atau perusahaan B2B.
- 85-100: Gunakan hanya bila beberapa bukti skala/kompleksitas kuat terlihat, misalnya jaringan nasional ditambah armada/tim besar atau banyak proyek korporat.
- 75-84: Gunakan bila ada setidaknya satu bukti eksplisit dan meyakinkan tentang skala menengah serta kompleksitas faktur/vendor, tetapi bukti skala besar tidak lengkap.
- 50-74 (TIER_2): Perusahaan B2B valid di sektor relevan atau pendukung, tetapi situs menunjukkan tim boutique/kecil, layanan/proyek yang terbatas, atau tidak memberi bukti eksplisit mengenai skala dan kompleksitas faktur/vendor. Bila skala tidak diketahui, jangan menganggapnya besar; gunakan rentang ini.
- 0-49 (DISQUALIFIED): Bisnis B2C murni (ritel konsumen, F&B/restoran, fashion ritel), UMKM mikro, instansi pemerintah/non-profit, atau konten situs tidak relevan/tidak cukup untuk membuktikan kecocokan B2B.
- Jangan mengubah skor menjadi TIER_1 hanya karena perusahaan beroperasi di sektor prioritas. Kecocokan sektor tanpa bukti skala/kompleksitas yang eksplisit tetap TIER_2.

Instruksi penulisan:
- Tulis `business_summary`, `finance_pain_point`, dan `ai_icebreaker` dalam Bahasa Indonesia profesional yang ringkas.
- `business_summary` maksimal 2 kalimat.
- `ai_icebreaker` tepat 2 kalimat pembuka cold email yang mengutip fakta spesifik (layanan, proyek, klien, atau fokus bisnis) yang benar-benar ada di teks situs web."""


class AIResearcher:
    """Klien Google Gemini API untuk riset akun B2B dan ICP scoring."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = GEMINI_MODEL,
        rate_limit_seconds: float = GEMINI_RATE_LIMIT_SECONDS,
        client: Optional[genai.Client] = None,
    ) -> None:
        resolved_key = (api_key if api_key is not None else GEMINI_API_KEY).strip()
        if client is None and not resolved_key:
            raise ValueError(
                "GEMINI_API_KEY belum dikonfigurasi. Tambahkan ke file .env atau environment."
            )
        self.model = model
        self.rate_limit_seconds = rate_limit_seconds
        self.client = client or genai.Client(api_key=resolved_key)

    def research_account(
        self,
        *,
        company_name: str,
        domain: str,
        website_markdown: str,
        buying_signal: str = "Seed Queue",
        industry_hint: str = "",
    ) -> AccountResearchResult:
        """Analisis konten situs web dan sinyal beli menjadi AccountResearchResult tervalidasi."""
        if not website_markdown.strip():
            raise ValueError("website_markdown tidak boleh kosong.")

        prompt = (
            f"Perusahaan: {company_name}\n"
            f"Domain: {domain}\n"
            f"Sinyal Beli: {buying_signal}\n"
            f"Petunjuk Industri: {industry_hint or 'Tidak tersedia'}\n\n"
            f"Konten Situs Web (Markdown):\n{website_markdown}"
        )

        try:
            for attempt in range(1, GEMINI_MAX_ATTEMPTS + 1):
                try:
                    response = self.client.models.generate_content(
                        model=self.model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=SYSTEM_INSTRUCTION,
                            response_mime_type="application/json",
                            response_schema=AccountResearchResult,
                        ),
                    )
                    raw_output = response.text
                    if not raw_output:
                        raise AIResearcherError(
                            f"Gemini tidak mengembalikan output teks untuk domain '{domain}'."
                        )
                    return AccountResearchResult.model_validate_json(raw_output)
                except AIResearcherError:
                    raise
                except Exception as exc:
                    status_code = _http_status_code(exc)
                    if status_code in GEMINI_RETRYABLE_STATUS_CODES and attempt < GEMINI_MAX_ATTEMPTS:
                        delay = GEMINI_RETRY_BACKOFF_SECONDS[attempt - 1]
                        logger.warning(
                            "Gemini mengembalikan HTTP %s untuk %s; percobaan %s/%s dalam %ss.",
                            status_code,
                            domain,
                            attempt + 1,
                            GEMINI_MAX_ATTEMPTS,
                            delay,
                        )
                        time.sleep(delay)
                        continue
                    raise AIResearcherError(
                        f"Gagal menganalisis domain '{domain}' dengan Gemini ({self.model}): {exc}"
                    ) from exc
            raise AIResearcherError(f"Gemini gagal menganalisis domain '{domain}' setelah retry.")
        finally:
            if self.rate_limit_seconds > 0:
                time.sleep(self.rate_limit_seconds)
