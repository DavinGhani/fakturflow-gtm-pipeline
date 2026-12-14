"""Unit test Apollo enrichment dan fallback Faker untuk decision maker."""

import random
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.contact_enricher import (
    ENRICHMENT_SOURCE_APOLLO,
    ENRICHMENT_SOURCE_SYNTHETIC,
    SYNTHETIC_FINANCE_TITLES,
    ContactEnricher,
)


class _StubFaker:
    def first_name(self) -> str:
        return "Budi"

    def last_name(self) -> str:
        return "Wijaya"


def _response(status_code: int, payload: dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = str(payload)
    return response


def _enricher(session: MagicMock, **kwargs: Any) -> ContactEnricher:
    return ContactEnricher(
        api_key="apollo-test-key",
        max_credits_per_run=3,
        session=session,
        faker=_StubFaker(),  # type: ignore[arg-type]
        rng=random.Random(0),
        **kwargs,
    )


def test_tier_2_skips_apollo_and_uses_indonesian_synthetic_email() -> None:
    session = MagicMock()
    contact = _enricher(session).enrich_contact(
        domain="https://www.definite.co.id/about",
        icp_tier="TIER_2",
        company_name="PT Definite Maji Arsana",
    )

    session.post.assert_not_called()
    assert contact.enrichment_source == ENRICHMENT_SOURCE_SYNTHETIC
    assert contact.first_name == "Budi"
    assert contact.last_name == "Wijaya"
    assert contact.job_title in SYNTHETIC_FINANCE_TITLES
    assert contact.email == "budi@definite.co.id"
    assert contact.apollo_credits_used == 0


def test_tier_1_apollo_search_and_reveal_returns_real_email() -> None:
    session = MagicMock()
    session.post.side_effect = [
        _response(
            200,
            {
                "people": [
                    {
                        "id": "person-1",
                        "first_name": "Siti",
                        "last_name": "Rahmawati",
                        "title": "Office Manager",
                    },
                    {
                        "id": "person-2",
                        "first_name": "Andi",
                        "last_name": "Pratama",
                        "title": "Finance Manager",
                    },
                ]
            },
        ),
        _response(
            200,
            {
                "person": {
                    "id": "person-2",
                    "first_name": "Andi",
                    "last_name": "Pratama",
                    "title": "Finance Manager",
                    "email": "andi@definite.co.id",
                }
            },
        ),
    ]
    enricher = _enricher(session)
    contact = enricher.enrich_contact(domain="definite.co.id", icp_tier="TIER_1")

    assert contact.enrichment_source == ENRICHMENT_SOURCE_APOLLO
    assert contact.email == "andi@definite.co.id"
    assert contact.first_name == "Andi"
    assert contact.job_title == "Finance Manager"
    assert contact.apollo_credits_used == 1
    assert enricher.credits_used_this_run == 1
    assert session.post.call_count == 2
    search_url = session.post.call_args_list[0].args[0]
    reveal_url = session.post.call_args_list[1].args[0]
    assert search_url.endswith("/mixed_people/api_search")
    assert reveal_url.endswith("/people/match")
    assert session.post.call_args_list[1].kwargs["params"]["id"] == "person-2"


@pytest.mark.parametrize("status_code", [403, 422, 429])
def test_apollo_error_status_falls_back_without_spending_credit(status_code: int) -> None:
    session = MagicMock()
    session.post.return_value = _response(status_code, {"error": "blocked"})
    enricher = _enricher(session)

    contact = enricher.enrich_contact(domain="definite.co.id", icp_tier="TIER_1")

    assert contact.enrichment_source == ENRICHMENT_SOURCE_SYNTHETIC
    assert contact.email == "budi@definite.co.id"
    assert contact.apollo_credits_used == 0
    assert enricher.credits_used_this_run == 0
    session.post.assert_called_once()


def test_apollo_reveal_without_email_falls_back_and_counts_credit() -> None:
    session = MagicMock()
    session.post.side_effect = [
        _response(200, {"people": [{"id": "person-9", "first_name": "Andi", "title": "CEO"}]}),
        _response(200, {"person": {"id": "person-9", "email": "email_not_unlocked@domain.com"}}),
    ]
    enricher = _enricher(session)
    contact = enricher.enrich_contact(domain="definite.co.id", icp_tier="TIER_1")

    assert contact.enrichment_source == ENRICHMENT_SOURCE_SYNTHETIC
    assert contact.email == "budi@definite.co.id"
    assert contact.apollo_credits_used == 1
    assert enricher.credits_used_this_run == 1


def test_tier_1_does_not_call_apollo_after_credit_cap() -> None:
    session = MagicMock()
    enricher = _enricher(session, credits_used_this_run=3)
    contact = enricher.enrich_contact(domain="definite.co.id", icp_tier="TIER_1")

    session.post.assert_not_called()
    assert contact.enrichment_source == ENRICHMENT_SOURCE_SYNTHETIC
    assert enricher.credits_used_this_run == 3
