"""Klien HubSpot CRM API v3/v4 untuk idempotent search, upsert, dan associations."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

import requests

from src.config import (
    HUBSPOT_ACCESS_TOKEN,
    HUBSPOT_DEAL_STAGE_ID,
    HUBSPOT_PIPELINE_ID,
    TIER_1_DEAL_AMOUNT,
)
from src.state_manager import normalize_domain

logger = logging.getLogger(__name__)

HUBSPOT_API_BASE = "https://api.hubapi.com"
HUBSPOT_TIMEOUT_SECONDS = 30

COMPANY_PROPERTY_NAMES = (
    "name",
    "domain",
    "industry",
    "icp_score",
    "icp_tier",
    "buying_signal",
    "ai_research_summary",
)
CONTACT_PROPERTY_NAMES = (
    "email",
    "firstname",
    "lastname",
    "jobtitle",
    "ai_icebreaker",
)

# Properti `industry` HubSpot adalah enum. Nilai bebas dari Gemini dipetakan ke opsi resmi.
_INDUSTRY_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("agency", "MARKETING_AND_ADVERTISING"),
    ("advertising", "MARKETING_AND_ADVERTISING"),
    ("marketing", "MARKETING_AND_ADVERTISING"),
    ("digital", "MARKETING_AND_ADVERTISING"),
    ("logistik", "LOGISTICS_AND_SUPPLY_CHAIN"),
    ("logistic", "LOGISTICS_AND_SUPPLY_CHAIN"),
    ("freight", "LOGISTICS_AND_SUPPLY_CHAIN"),
    ("ekspedisi", "PACKAGE_FREIGHT_DELIVERY"),
    ("konstruksi", "CONSTRUCTION"),
    ("construction", "CONSTRUCTION"),
    ("kontraktor", "CONSTRUCTION"),
    ("manufaktur", "MECHANICAL_OR_INDUSTRIAL_ENGINEERING"),
    ("manufactur", "MECHANICAL_OR_INDUSTRIAL_ENGINEERING"),
    ("software", "COMPUTER_SOFTWARE"),
    ("teknologi", "INFORMATION_TECHNOLOGY_AND_SERVICES"),
    ("technology", "INFORMATION_TECHNOLOGY_AND_SERVICES"),
    ("distributor", "WHOLESALE"),
    ("distribusi", "WHOLESALE"),
    ("konsultan", "MANAGEMENT_CONSULTING"),
    ("consulting", "MANAGEMENT_CONSULTING"),
)

_TIER_LABELS = {
    "TIER_1": "Tier 1 - High Intent",
    "TIER_2": "Tier 2 - Moderate Fit",
    "DISQUALIFIED": "Disqualified",
}

# Type ID HUBSPOT_DEFINED. Urutan pertama adalah asosiasi primary; berikutnya unlabeled.
_ASSOCIATION_TYPE_IDS = {
    ("contacts", "companies"): (1, 279),
    ("deals", "companies"): (5,),
    ("deals", "contacts"): (3,),
}

CUSTOM_PROPERTY_SPECS: tuple[tuple[str, dict[str, str]], ...] = (
    (
        "companies",
        {
            "name": "icp_score",
            "label": "ICP Score",
            "type": "number",
            "fieldType": "number",
            "groupName": "companyinformation",
            "description": "Skor kelayakan prospek FakturFlow dari AI (0-100).",
        },
    ),
    (
        "companies",
        {
            "name": "icp_tier",
            "label": "ICP Tier",
            "type": "string",
            "fieldType": "text",
            "groupName": "companyinformation",
            "description": "Klasifikasi tier: Tier 1 - High Intent atau Tier 2 - Moderate Fit.",
        },
    ),
    (
        "companies",
        {
            "name": "buying_signal",
            "label": "Buying Signal",
            "type": "string",
            "fieldType": "text",
            "groupName": "companyinformation",
            "description": "Sumber pemicu prospek, misalnya Job Signal atau Seed Queue.",
        },
    ),
    (
        "companies",
        {
            "name": "ai_research_summary",
            "label": "AI Research Summary",
            "type": "string",
            "fieldType": "textarea",
            "groupName": "companyinformation",
            "description": "Ringkasan model bisnis, pain point keuangan, dan sumber enrichment.",
        },
    ),
    (
        "contacts",
        {
            "name": "ai_icebreaker",
            "label": "AI Personalized Icebreaker",
            "type": "string",
            "fieldType": "textarea",
            "groupName": "contactinformation",
            "description": "Draf kalimat pembuka outbound email berbasis riset website.",
        },
    ),
)


class HubSpotSyncError(Exception):
    """Permintaan ke HubSpot CRM gagal atau responsnya tidak bisa dipakai."""


@dataclass(frozen=True)
class CrmSyncResult:
    """Hasil upsert Company, Contact, dan Deal (Deal hanya untuk TIER_1)."""

    company_id: str
    contact_id: str
    deal_id: Optional[str]
    company_created: bool
    contact_created: bool
    deal_created: bool


def format_icp_tier_label(icp_tier: Any) -> str:
    """Ubah kode tier internal menjadi label yang disimpan di properti HubSpot."""
    raw = icp_tier.value if hasattr(icp_tier, "value") else str(icp_tier)
    return _TIER_LABELS.get(raw.strip(), raw.strip())


def is_tier_1(icp_tier: Any) -> bool:
    raw = icp_tier.value if hasattr(icp_tier, "value") else str(icp_tier)
    normalized = raw.strip()
    return normalized in {"TIER_1", _TIER_LABELS["TIER_1"]}


def fakturflow_deal_name(company_name: str) -> str:
    """Nama Deal kanonik agar pencarian anti-duplikat tetap stabil."""
    return f"[FakturFlow] - {company_name.strip()}"


def map_industry(industry: str) -> Optional[str]:
    """Petakan industri bebas ke enum HubSpot. Nilai yang tidak dikenal dihilangkan."""
    cleaned = industry.strip()
    if not cleaned:
        return None
    if cleaned.upper() == cleaned and "_" in cleaned and " " not in cleaned:
        return cleaned
    lowered = cleaned.lower()
    for keyword, enum_value in _INDUSTRY_KEYWORDS:
        if keyword in lowered:
            return enum_value
    return None


def build_ai_research_summary(
    business_summary: str,
    finance_pain_point: str,
    enrichment_source: str,
) -> str:
    """Gabungkan ringkasan riset dan akhiri dengan sumber enrichment."""
    parts = [business_summary.strip()]
    pain = finance_pain_point.strip()
    if pain:
        parts.append(f"Pain point: {pain}")
    parts.append(f"Enrichment source: {enrichment_source.strip()}")
    return "\n\n".join(part for part in parts if part)


def build_company_properties(
    *,
    company_name: str,
    domain: str,
    industry: str,
    icp_score: int,
    icp_tier: Any,
    buying_signal: str,
    business_summary: str,
    finance_pain_point: str,
    enrichment_source: str,
) -> dict[str, str]:
    """Bangun payload Company: name, domain, industry, dan 4 custom properties."""
    properties: dict[str, str] = {
        "name": company_name.strip(),
        "domain": normalize_domain(domain),
        "icp_score": str(int(icp_score)),
        "icp_tier": format_icp_tier_label(icp_tier),
        "buying_signal": buying_signal.strip(),
        "ai_research_summary": build_ai_research_summary(
            business_summary,
            finance_pain_point,
            enrichment_source,
        ),
    }
    mapped_industry = map_industry(industry)
    if mapped_industry:
        properties["industry"] = mapped_industry
    unexpected = set(properties) - set(COMPANY_PROPERTY_NAMES)
    if unexpected:
        raise ValueError(f"Properti company di luar daftar resmi: {sorted(unexpected)}")
    return properties


def build_contact_properties(
    *,
    email: str,
    first_name: str,
    last_name: str,
    job_title: str,
    ai_icebreaker: str,
) -> dict[str, str]:
    """Bangun payload Contact. Email ikut dikirim karena menjadi kunci upsert."""
    return {
        "email": email.strip().lower(),
        "firstname": first_name.strip(),
        "lastname": last_name.strip(),
        "jobtitle": job_title.strip(),
        "ai_icebreaker": ai_icebreaker.strip(),
    }


def build_deal_properties(
    *,
    company_name: str,
    pipeline_id: str,
    stage_id: str,
    amount: str = TIER_1_DEAL_AMOUNT,
) -> dict[str, str]:
    return {
        "dealname": fakturflow_deal_name(company_name),
        "pipeline": pipeline_id,
        "dealstage": stage_id,
        "amount": str(amount),
    }


class HubSpotSync:
    """Upsert idempoten Company, Contact, dan Deal ke HubSpot CRM."""

    def __init__(
        self,
        *,
        access_token: Optional[str] = None,
        pipeline_id: Optional[str] = None,
        deal_stage_id: Optional[str] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.access_token = (access_token if access_token is not None else HUBSPOT_ACCESS_TOKEN).strip()
        if not self.access_token:
            raise ValueError(
                "HUBSPOT_ACCESS_TOKEN belum dikonfigurasi. Tambahkan ke file .env atau environment."
            )
        self.pipeline_id = (pipeline_id or HUBSPOT_PIPELINE_ID).strip() or "default"
        self.deal_stage_id = (deal_stage_id or HUBSPOT_DEAL_STAGE_ID).strip() or "qualifiedtobuy"
        self.session = session or requests.Session()
        # Search CRM baru terindeks beberapa detik setelah create. Cache ini menjaga
        # upsert kedua pada run yang sama tidak membuat objek duplikat.
        # Keep cache on the reusable HTTP session so short-lived HubSpotSync
        # wrappers also survive delayed CRM search indexing.
        self._known_ids = getattr(self.session, "_fakturflow_known_ids", None)
        if self._known_ids is None:
            self._known_ids = {}
            setattr(self.session, "_fakturflow_known_ids", self._known_ids)

    def sync_account(
        self,
        *,
        company_name: str,
        domain: str,
        industry: str,
        icp_score: int,
        icp_tier: Any,
        buying_signal: str,
        business_summary: str,
        finance_pain_point: str,
        enrichment_source: str,
        contact_first_name: str,
        contact_last_name: str,
        contact_job_title: str,
        contact_email: str,
        ai_icebreaker: str,
    ) -> CrmSyncResult:
        """Cari lalu buat atau perbarui Company dan Contact. Deal hanya untuk TIER_1."""
        clean_domain = normalize_domain(domain)
        if not clean_domain:
            raise ValueError("Domain perusahaan tidak valid atau kosong.")
        if not company_name.strip():
            raise ValueError("Nama perusahaan tidak boleh kosong.")
        if not contact_email.strip():
            raise ValueError("Email kontak tidak boleh kosong.")

        company_properties = build_company_properties(
            company_name=company_name,
            domain=clean_domain,
            industry=industry,
            icp_score=icp_score,
            icp_tier=icp_tier,
            buying_signal=buying_signal,
            business_summary=business_summary,
            finance_pain_point=finance_pain_point,
            enrichment_source=enrichment_source,
        )
        contact_properties = build_contact_properties(
            email=contact_email,
            first_name=contact_first_name,
            last_name=contact_last_name,
            job_title=contact_job_title,
            ai_icebreaker=ai_icebreaker,
        )

        company_id, company_created = self._upsert_by_property(
            object_type="companies",
            search_property="domain",
            search_value=clean_domain,
            properties=company_properties,
        )
        contact_id, contact_created = self._upsert_by_property(
            object_type="contacts",
            search_property="email",
            search_value=contact_properties["email"],
            properties=contact_properties,
        )
        self._associate("contacts", contact_id, "companies", company_id)

        deal_id: Optional[str] = None
        deal_created = False
        if is_tier_1(icp_tier):
            deal_name = fakturflow_deal_name(company_name)
            existing_deal_id = self._search_object("deals", "dealname", deal_name)
            if existing_deal_id:
                deal_id = existing_deal_id
                self._remember("deals", "dealname", deal_name, deal_id)
                logger.info("Deal '%s' sudah ada (%s). Pembuatan baru dilewati.", deal_name, deal_id)
            else:
                deal_id, deal_created = self._create_object(
                    "deals",
                    build_deal_properties(
                        company_name=company_name,
                        pipeline_id=self.pipeline_id,
                        stage_id=self.deal_stage_id,
                    ),
                )
                self._remember("deals", "dealname", deal_name, deal_id)
            self._associate("deals", deal_id, "companies", company_id)
            self._associate("deals", deal_id, "contacts", contact_id)

        return CrmSyncResult(
            company_id=company_id,
            contact_id=contact_id,
            deal_id=deal_id,
            company_created=company_created,
            contact_created=contact_created,
            deal_created=deal_created,
        )

    def ensure_custom_properties(self) -> list[str]:
        """Buat 5 custom properties resmi bila belum ada. Kembalikan nama yang baru dibuat."""
        created: list[str] = []
        for object_type, spec in CUSTOM_PROPERTY_SPECS:
            property_name = spec["name"]
            existing = self.session.get(
                f"{HUBSPOT_API_BASE}/crm/v3/properties/{object_type}/{property_name}",
                headers=self._headers(),
                timeout=HUBSPOT_TIMEOUT_SECONDS,
            )
            if existing.status_code == 200:
                continue
            if existing.status_code != 404:
                self._raise_for_status(existing, f"cek properti {object_type}.{property_name}")
            response = self.session.post(
                f"{HUBSPOT_API_BASE}/crm/v3/properties/{object_type}",
                headers=self._headers(),
                json=spec,
                timeout=HUBSPOT_TIMEOUT_SECONDS,
            )
            if response.status_code == 409:
                continue
            self._raise_for_status(response, f"buat properti {object_type}.{property_name}")
            created.append(f"{object_type}.{property_name}")
        return created

    def get_deal_pipelines(self) -> list[dict[str, Any]]:
        """Ambil pipeline deal portal untuk memilih stage yang benar-benar ada."""
        response = self.session.get(
            f"{HUBSPOT_API_BASE}/crm/v3/pipelines/deals",
            headers=self._headers(),
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        self._raise_for_status(response, "list deal pipelines")
        results = response.json().get("results") or []
        return [item for item in results if isinstance(item, dict)]

    def get_object_properties(
        self,
        object_type: str,
        object_id: str,
        properties: list[str],
    ) -> dict[str, str]:
        """Baca ulang properti objek untuk verifikasi hasil upsert."""
        response = self.session.get(
            f"{HUBSPOT_API_BASE}/crm/v3/objects/{object_type}/{object_id}",
            headers=self._headers(),
            params={"properties": ",".join(properties)},
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        self._raise_for_status(response, f"baca {object_type} {object_id}")
        raw = response.json().get("properties") or {}
        return {key: "" if value is None else str(value) for key, value in raw.items()}

    def _remember(self, object_type: str, property_name: str, value: str, object_id: str) -> None:
        self._known_ids[(object_type, property_name, value)] = object_id

    def _upsert_by_property(
        self,
        *,
        object_type: str,
        search_property: str,
        search_value: str,
        properties: dict[str, str],
    ) -> tuple[str, bool]:
        existing_id = self._search_object(object_type, search_property, search_value)
        if existing_id:
            # Cached IDs cover the short window before HubSpot Search indexes a
            # newly created object. PATCHing them keeps repeat syncs idempotent
            # while still applying the latest research/contact properties.
            self._update_object(object_type, existing_id, properties)
            self._remember(object_type, search_property, search_value, existing_id)
            return existing_id, False
        object_id, created = self._create_object(object_type, properties)
        self._remember(object_type, search_property, search_value, object_id)
        return object_id, created

    def _search_object(self, object_type: str, property_name: str, value: str) -> Optional[str]:
        cached_id = self._known_ids.get((object_type, property_name, value))
        response = self.session.post(
            f"{HUBSPOT_API_BASE}/crm/v3/objects/{object_type}/search",
            headers=self._headers(),
            json={
                "filterGroups": [
                    {
                        "filters": [
                            {
                                "propertyName": property_name,
                                "operator": "EQ",
                                "value": value,
                            }
                        ]
                    }
                ],
                "limit": 1,
            },
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        self._raise_for_status(response, f"search {object_type}")
        results = response.json().get("results") or []
        if not results:
            return cached_id
        return str(results[0]["id"])

    def _create_object(self, object_type: str, properties: dict[str, str]) -> tuple[str, bool]:
        response = self.session.post(
            f"{HUBSPOT_API_BASE}/crm/v3/objects/{object_type}",
            headers=self._headers(),
            json={"properties": properties},
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        self._raise_for_status(response, f"create {object_type}")
        object_id = response.json().get("id")
        if not object_id:
            raise HubSpotSyncError(f"HubSpot create {object_type} tidak mengembalikan id.")
        return str(object_id), True

    def _update_object(self, object_type: str, object_id: str, properties: dict[str, str]) -> None:
        response = self.session.patch(
            f"{HUBSPOT_API_BASE}/crm/v3/objects/{object_type}/{object_id}",
            headers=self._headers(),
            json={"properties": properties},
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        self._raise_for_status(response, f"update {object_type} {object_id}")

    def _associate(self, from_type: str, from_id: str, to_type: str, to_id: str) -> None:
        labeled_url = (
            f"{HUBSPOT_API_BASE}/crm/v4/objects/{from_type}/{from_id}/associations/{to_type}/{to_id}"
        )
        type_ids = _ASSOCIATION_TYPE_IDS[(from_type, to_type)]
        last_response: Optional[requests.Response] = None
        for type_id in type_ids:
            response = self.session.put(
                labeled_url,
                headers=self._headers(),
                json=[
                    {
                        "associationCategory": "HUBSPOT_DEFINED",
                        "associationTypeId": type_id,
                    }
                ],
                timeout=HUBSPOT_TIMEOUT_SECONDS,
            )
            if response.status_code < 400:
                return
            last_response = response
            if response.status_code != 400:
                break

        default_url = (
            f"{HUBSPOT_API_BASE}/crm/v4/objects/{from_type}/{from_id}"
            f"/associations/default/{to_type}/{to_id}"
        )
        response = self.session.put(
            default_url,
            headers=self._headers(),
            timeout=HUBSPOT_TIMEOUT_SECONDS,
        )
        if response.status_code < 400:
            return
        self._raise_for_status(last_response or response, f"associate {from_type} {from_id} -> {to_type} {to_id}")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _raise_for_status(response: requests.Response, action: str) -> None:
        if response.status_code >= 400:
            detail = (response.text or "").strip().replace("\n", " ")[:500]
            raise HubSpotSyncError(f"HubSpot {action} gagal ({response.status_code}): {detail}")
