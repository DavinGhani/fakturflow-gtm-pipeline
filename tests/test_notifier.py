"""Unit test rich embed Discord khusus prospek TIER_1 yang mendapat Deal."""

from unittest.mock import MagicMock

import pytest

from src.notifier import DiscordNotifier, NotifierError


def _response(status_code: int, text: str = "") -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.text = text
    return response


def _notify(session: MagicMock, **overrides: object) -> bool:
    payload = {
        "icp_tier": "TIER_1",
        "deal_created": True,
        "deal_id": "deal-77",
        "company_name": "PT Definite Maji Arsana",
        "domain": "definite.co.id",
        "icp_score": 86,
        "buying_signal": "Seed Queue",
        "finance_pain_point": "Rekonsiliasi faktur vendor masih manual.",
        "ai_icebreaker": "Melihat portofolio klien korporat Definite, volume invoice proyek terlihat tinggi.",
        "contact_name": "Budi Wijaya",
        "contact_email": "budi@definite.co.id",
        "job_title": "Finance Manager",
        "enrichment_source": "Synthetic_Fallback",
    }
    payload.update(overrides)
    notifier = DiscordNotifier(webhook_url="https://discord.example/webhook", session=session)
    return notifier.notify_tier1_deal(**payload)  # type: ignore[arg-type]


def test_tier_1_new_deal_posts_rich_embed_with_required_fields() -> None:
    session = MagicMock()
    session.post.return_value = _response(204)

    sent = _notify(session)

    assert sent is True
    session.post.assert_called_once()
    embed = session.post.call_args.kwargs["json"]["embeds"][0]
    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Nama Perusahaan"] == "PT Definite Maji Arsana"
    assert fields["Domain"] == "definite.co.id"
    assert fields["ICP Score"] == "86"
    assert fields["Buying Signal"] == "Seed Queue"
    assert fields["Finance Pain Point"] == "Rekonsiliasi faktur vendor masih manual."
    assert "portofolio klien korporat" in fields["AI Icebreaker"]
    assert "Budi Wijaya (Finance Manager) — budi@definite.co.id" == fields["Contact"]
    assert fields["Enrichment Source"] == "Synthetic_Fallback"


@pytest.mark.parametrize(
    "overrides",
    [
        {"icp_tier": "TIER_2"},
        {"deal_created": False},
        {"deal_id": None},
        {"icp_tier": "DISQUALIFIED", "deal_created": True},
    ],
)
def test_notifier_skips_when_prospect_is_not_a_new_tier_1_deal(overrides: dict[str, object]) -> None:
    session = MagicMock()
    sent = _notify(session, **overrides)

    assert sent is False
    session.post.assert_not_called()


def test_discord_error_status_raises() -> None:
    session = MagicMock()
    session.post.return_value = _response(400, "invalid embed")

    with pytest.raises(NotifierError):
        _notify(session)
