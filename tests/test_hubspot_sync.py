"""Unit test idempotent upsert Company, Contact, dan Deal ke HubSpot."""

from typing import Any
from unittest.mock import MagicMock

from src.hubspot_sync import (
    COMPANY_PROPERTY_NAMES,
    HubSpotSync,
    build_ai_research_summary,
    build_company_properties,
    fakturflow_deal_name,
)


def _json_response(status_code: int, payload: dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = str(payload)
    return response


class RecordingHubSpot:
    """Session palsu yang menyimpan company, contact, dan deal seperti CRM mini."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.companies_by_domain: dict[str, str] = {}
        self.contacts_by_email: dict[str, str] = {}
        self.deals_by_name: dict[str, str] = {}
        self.company_payloads: dict[str, dict[str, str]] = {}
        self._seq = 1

    def _new_id(self) -> str:
        value = str(self._seq)
        self._seq += 1
        return value

    def post(self, url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> MagicMock:
        self.calls.append(("POST", url, json))
        if url.endswith("/companies/search"):
            domain = json["filterGroups"][0]["filters"][0]["value"]
            company_id = self.companies_by_domain.get(domain)
            results = [{"id": company_id}] if company_id else []
            return _json_response(200, {"results": results})
        if url.endswith("/contacts/search"):
            email = json["filterGroups"][0]["filters"][0]["value"]
            contact_id = self.contacts_by_email.get(email)
            results = [{"id": contact_id}] if contact_id else []
            return _json_response(200, {"results": results})
        if url.endswith("/deals/search"):
            deal_name = json["filterGroups"][0]["filters"][0]["value"]
            deal_id = self.deals_by_name.get(deal_name)
            results = [{"id": deal_id}] if deal_id else []
            return _json_response(200, {"results": results})
        if url.endswith("/companies"):
            properties = json["properties"]
            company_id = self._new_id()
            self.companies_by_domain[properties["domain"]] = company_id
            self.company_payloads[company_id] = properties
            return _json_response(201, {"id": company_id, "properties": properties})
        if url.endswith("/contacts"):
            properties = json["properties"]
            contact_id = self._new_id()
            self.contacts_by_email[properties["email"]] = contact_id
            return _json_response(201, {"id": contact_id, "properties": properties})
        if url.endswith("/deals"):
            properties = json["properties"]
            deal_id = self._new_id()
            self.deals_by_name[properties["dealname"]] = deal_id
            return _json_response(201, {"id": deal_id, "properties": properties})
        raise AssertionError(f"POST tidak dikenal: {url}")

    def patch(self, url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> MagicMock:
        self.calls.append(("PATCH", url, json))
        object_id = url.rstrip("/").split("/")[-1]
        if "/companies/" in url:
            self.company_payloads[object_id] = json["properties"]
        return _json_response(200, {"id": object_id, "properties": json["properties"]})

    def put(self, url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> MagicMock:
        self.calls.append(("PUT", url, json))
        return _json_response(200, {"status": "COMPLETE"})


def _sync(session: RecordingHubSpot, **overrides: Any):
    payload = {
        "company_name": "PT Definite Maji Arsana",
        "domain": "https://www.definite.co.id/",
        "industry": "Digital Agency",
        "icp_score": 86,
        "icp_tier": "TIER_1",
        "buying_signal": "Seed Queue",
        "business_summary": "Agensi digital B2B di Jakarta.",
        "finance_pain_point": "Rekonsiliasi faktur vendor masih manual.",
        "enrichment_source": "Synthetic_Fallback",
        "contact_first_name": "Budi",
        "contact_last_name": "Wijaya",
        "contact_job_title": "Finance Manager",
        "contact_email": "Budi@Definite.co.id",
        "ai_icebreaker": "Portofolio klien korporat Definite menunjukkan volume penagihan yang tinggi.",
    }
    payload.update(overrides)
    client = HubSpotSync(
        access_token="pat-test",
        pipeline_id="default",
        deal_stage_id="qualifiedtobuy",
        session=session,  # type: ignore[arg-type]
    )
    return client.sync_account(**payload)


def _posts(session: RecordingHubSpot, suffix: str) -> list[tuple[str, str, Any]]:
    return [call for call in session.calls if call[0] == "POST" and call[1].endswith(suffix)]


def test_company_properties_only_include_standard_and_official_custom_fields() -> None:
    properties = build_company_properties(
        company_name="PT Definite Maji Arsana",
        domain="definite.co.id",
        industry="Digital Agency",
        icp_score=86,
        icp_tier="TIER_1",
        buying_signal="Seed Queue",
        business_summary="Agensi digital B2B di Jakarta.",
        finance_pain_point="Rekonsiliasi faktur vendor masih manual.",
        enrichment_source="Apollo_API",
    )

    assert set(properties) <= set(COMPANY_PROPERTY_NAMES)
    assert properties["industry"] == "MARKETING_AND_ADVERTISING"
    assert properties["icp_tier"] == "Tier 1 - High Intent"
    assert properties["icp_score"] == "86"
    assert properties["ai_research_summary"].endswith("Enrichment source: Apollo_API")
    assert "Pain point: Rekonsiliasi faktur vendor masih manual." in properties["ai_research_summary"]


def test_unknown_industry_is_omitted_instead_of_sent_as_free_text() -> None:
    properties = build_company_properties(
        company_name="Kebun Contoh",
        domain="contoh.co.id",
        industry="Kebun Teh Rakyat",
        icp_score=60,
        icp_tier="TIER_2",
        buying_signal="Seed Queue",
        business_summary="Ringkasan.",
        finance_pain_point="Pain.",
        enrichment_source="Synthetic_Fallback",
    )
    assert "industry" not in properties


def test_tier_1_creates_company_contact_deal_then_second_sync_is_idempotent() -> None:
    session = RecordingHubSpot()
    first = _sync(session)
    second = _sync(session, icp_score=90, enrichment_source="Apollo_API")

    assert first.company_created is True
    assert first.contact_created is True
    assert first.deal_created is True
    assert first.deal_id is not None
    assert second.company_id == first.company_id
    assert second.contact_id == first.contact_id
    assert second.deal_id == first.deal_id
    assert second.company_created is False
    assert second.contact_created is False
    assert second.deal_created is False

    assert len(_posts(session, "/companies")) == 1
    assert len(_posts(session, "/contacts")) == 1
    assert len(_posts(session, "/deals")) == 1
    assert len(_posts(session, "/companies/search")) == 2
    assert len(_posts(session, "/deals/search")) == 2

    company_create = _posts(session, "/companies")[0][2]["properties"]
    assert company_create["domain"] == "definite.co.id"
    assert company_create["name"] == "PT Definite Maji Arsana"
    assert set(company_create) <= set(COMPANY_PROPERTY_NAMES)

    deal_create = _posts(session, "/deals")[0][2]["properties"]
    assert deal_create["dealname"] == fakturflow_deal_name("PT Definite Maji Arsana")
    assert deal_create["pipeline"] == "default"
    assert deal_create["dealstage"] == "qualifiedtobuy"
    assert deal_create["amount"] == "2400"

    contact_create = _posts(session, "/contacts")[0][2]["properties"]
    assert contact_create["email"] == "budi@definite.co.id"
    assert contact_create["firstname"] == "Budi"
    assert contact_create["jobtitle"] == "Finance Manager"
    assert "ai_icebreaker" in contact_create

    association_urls = [call[1] for call in session.calls if call[0] == "PUT"]
    assert any(
        f"/contacts/{first.contact_id}/associations/companies/{first.company_id}" in url
        for url in association_urls
    )
    assert any(
        f"/deals/{first.deal_id}/associations/companies/{first.company_id}" in url
        for url in association_urls
    )
    assert any(
        f"/deals/{first.deal_id}/associations/contacts/{first.contact_id}" in url
        for url in association_urls
    )
    assert session.company_payloads[first.company_id]["icp_score"] == "90"
    assert session.company_payloads[first.company_id]["ai_research_summary"].endswith(
        "Enrichment source: Apollo_API"
    )


def test_second_sync_stays_idempotent_when_search_index_is_still_empty() -> None:
    """HubSpot Search bisa belum melihat objek yang baru dibuat. Cache run mencegah duplikat."""

    class LaggingSearch(RecordingHubSpot):
        def post(self, url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> MagicMock:
            if url.endswith("/search"):
                self.calls.append(("POST", url, json))
                return _json_response(200, {"results": []})
            return super().post(url, headers=headers, json=json, timeout=timeout)

    session = LaggingSearch()
    first = _sync(session)
    second = _sync(session)

    assert second.company_id == first.company_id
    assert second.contact_id == first.contact_id
    assert second.deal_id == first.deal_id
    assert second.company_created is False
    assert second.deal_created is False
    assert len(_posts(session, "/companies")) == 1
    assert len(_posts(session, "/contacts")) == 1
    assert len(_posts(session, "/deals")) == 1


def test_tier_2_upserts_company_and_contact_without_creating_a_deal() -> None:
    session = RecordingHubSpot()
    result = _sync(session, icp_tier="TIER_2", icp_score=62)

    assert result.company_id
    assert result.contact_id
    assert result.deal_id is None
    assert result.deal_created is False
    assert _posts(session, "/deals/search") == []
    assert _posts(session, "/deals") == []
    association_urls = [call[1] for call in session.calls if call[0] == "PUT"]
    assert len(association_urls) == 1
    assert "/contacts/" in association_urls[0]


def test_research_summary_ends_with_enrichment_source() -> None:
    summary = build_ai_research_summary(
        "Ringkasan bisnis.",
        "Pain point penagihan.",
        "Synthetic_Fallback",
    )
    assert summary.endswith("Enrichment source: Synthetic_Fallback")
