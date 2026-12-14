"""Unit test validasi output JSON Gemini & logika pembagian Tier."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from src.ai_researcher import AIResearcher, AIResearcherError, AccountResearchResult, ICPTier


def test_account_research_tier_1_assignment() -> None:
    result = AccountResearchResult(
        is_b2b_fit=True,
        detected_industry="Digital Agency",
        icp_score=85,
        icp_tier=ICPTier.TIER_2,  # Sengaja dibuat tidak konsisten untuk menguji validator
        business_summary="Perusahaan agensi digital B2B di Jakarta.",
        finance_pain_point="Rekonsiliasi faktur vendor dan tagihan termin proyek klien masih manual.",
        ai_icebreaker="Melihat fokus Definite melayani klien korporasi besar di Jakarta, volume penagihan proyek tentu tinggi. Apakah tim finance masih merekonsiliasi faktur vendor secara manual?",
    )
    assert result.icp_tier == ICPTier.TIER_1


def test_account_research_tier_2_assignment() -> None:
    result = AccountResearchResult(
        is_b2b_fit=True,
        detected_industry="IT Consulting",
        icp_score=60,
        icp_tier=ICPTier.TIER_1,
        business_summary="Konsultan teknologi untuk segmen menengah.",
        finance_pain_point="Persetujuan pengeluaran tim proyek membutuhkan kontrol terpusat.",
        ai_icebreaker="Layanan konsultasi teknologi Anda berkembang pesat di pasar B2B. Bagaimana tim keuangan mengelola approval spend proyek saat ini?",
    )
    assert result.icp_tier == ICPTier.TIER_2


def test_account_research_disqualified_when_not_b2b_fit() -> None:
    result = AccountResearchResult(
        is_b2b_fit=False,
        detected_industry="Retail B2C",
        icp_score=82,
        icp_tier=ICPTier.TIER_1,
        business_summary="Toko ritel langsung ke konsumen.",
        finance_pain_point="Tidak relevan dengan alur B2B invoicing.",
        ai_icebreaker="Bisnis ritel Anda memiliki jangkauan luas. Kami membantu perusahaan B2B mengotomatisasi faktur.",
    )
    assert result.icp_tier == ICPTier.DISQUALIFIED


def test_account_research_score_out_of_bounds_raises() -> None:
    with pytest.raises(ValidationError):
        AccountResearchResult(
            is_b2b_fit=True,
            detected_industry="Logistics",
            icp_score=101,
            icp_tier=ICPTier.TIER_1,
            business_summary="Ringkasan.",
            finance_pain_point="Hambatan.",
            ai_icebreaker="Pembuka.",
        )


def test_ai_researcher_parses_structured_json_and_sleeps() -> None:
    sample_json = """
    {
      "is_b2b_fit": true,
      "detected_industry": "Digital Agency",
      "icp_score": 82,
      "icp_tier": "TIER_1",
      "business_summary": "Agensi digital berbasis di Jakarta yang menangani proyek transformasi digital perusahaan.",
      "finance_pain_point": "Banyaknya termin invoice klien korporasi dan tagihan vendor kreatif menyulitkan rekonsiliasi.",
      "ai_icebreaker": "Menarik melihat portofolio proyek digital Definite untuk berbagai merek di Indonesia. Bagaimana tim finance Anda mengelola penagihan termin klien dan faktur vendor secara efisien?"
    }
    """
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(text=sample_json)

    researcher = AIResearcher(api_key="dummy-key", rate_limit_seconds=5.0, client=mock_client)
    with patch("src.ai_researcher.time.sleep") as mock_sleep:
        result = researcher.research_account(
            company_name="PT Definite Maji Arsana",
            domain="definite.co.id",
            website_markdown="# Definite\nDigital Agency based in Jakarta.",
            buying_signal="Seed Queue",
            industry_hint="Digital Agency",
        )

    assert result.icp_tier == ICPTier.TIER_1
    assert result.icp_score == 82
    mock_client.models.generate_content.assert_called_once()
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.5-flash-lite"
    assert call_kwargs["config"].response_mime_type == "application/json"
    assert call_kwargs["config"].response_schema is AccountResearchResult
    mock_sleep.assert_called_once_with(5.0)


@pytest.mark.parametrize("status", [429, 503])
def test_ai_researcher_retries_temporary_statuses_with_bounded_backoff(status: int) -> None:
    sample_json = '{"is_b2b_fit":true,"detected_industry":"Logistics","icp_score":80,"icp_tier":"TIER_1","business_summary":"Perusahaan B2B.","finance_pain_point":"Rekonsiliasi faktur.","ai_icebreaker":"Kami melihat layanan logistik Anda. Bagaimana tim finance mengelola faktur?"}'

    class TemporaryGeminiError(Exception):
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code
            super().__init__(f"{status_code} temporary error")

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        TemporaryGeminiError(status),
        TemporaryGeminiError(503 if status == 429 else 429),
        SimpleNamespace(text=sample_json),
    ]
    researcher = AIResearcher(api_key="dummy-key", rate_limit_seconds=0, client=mock_client)

    with patch("src.ai_researcher.time.sleep") as mock_sleep:
        result = researcher.research_account(
            company_name="PT Contoh",
            domain="contoh.co.id",
            website_markdown="Perusahaan logistik B2B.",
        )

    assert result.icp_tier == ICPTier.TIER_1
    assert mock_client.models.generate_content.call_count == 3
    assert [call.args[0] for call in mock_sleep.call_args_list] == [5, 10]


def test_ai_researcher_stops_after_three_temporary_failures() -> None:
    class TemporaryGeminiError(Exception):
        status_code = 503

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = TemporaryGeminiError("UNAVAILABLE")
    researcher = AIResearcher(api_key="dummy-key", rate_limit_seconds=0, client=mock_client)

    with patch("src.ai_researcher.time.sleep") as mock_sleep:
        with pytest.raises(AIResearcherError, match="Gagal menganalisis domain"):
            researcher.research_account(
                company_name="PT Contoh",
                domain="contoh.co.id",
                website_markdown="Perusahaan logistik B2B.",
            )

    assert mock_client.models.generate_content.call_count == 3
    assert [call.args[0] for call in mock_sleep.call_args_list] == [5, 10]
