"""Klien Apollo.io API dengan fallback otomatis ke Python Faker (locale id_ID)."""

from __future__ import annotations

import logging
import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

import requests
from faker import Faker

from src.config import APOLLO_API_KEY, MAX_APOLLO_CREDITS_PER_RUN
from src.state_manager import normalize_domain

logger = logging.getLogger(__name__)

APOLLO_API_BASE = "https://api.apollo.io/api/v1"
APOLLO_TIMEOUT_SECONDS = 30
APOLLO_FAILOVER_STATUSES = {403, 422, 429}
ENRICHMENT_SOURCE_APOLLO = "Apollo_API"
ENRICHMENT_SOURCE_SYNTHETIC = "Synthetic_Fallback"

# Jabatan decision maker yang dicari di Apollo dan dipakai ulang oleh fallback Faker.
DECISION_MAKER_TITLES = (
    "Finance Manager",
    "Head of Finance",
    "Accounting Manager",
    "Founder",
    "CEO",
)
SYNTHETIC_FINANCE_TITLES = (
    "Finance Manager",
    "Head of Finance",
    "Accounting Manager",
    "Founder/CEO",
)
_TITLE_PRIORITY = tuple(title.lower() for title in DECISION_MAKER_TITLES)


class ApolloAPIError(Exception):
    """Apollo menolak permintaan atau tidak mengembalikan data yang bisa dipakai."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Apollo API error ({status_code}): {detail}")


@dataclass(frozen=True)
class EnrichedContact:
    """Kontak decision maker hasil Apollo atau fallback sintetis."""

    first_name: str
    last_name: str
    job_title: str
    email: str
    enrichment_source: str
    apollo_credits_used: int


def build_company_email(first_name: str, domain: str) -> str:
    """Bangun email `nama.depan@domain` dari nama depan dan domain perusahaan."""
    given_name = first_name.strip().split()[0] if first_name.strip() else ""
    normalized = unicodedata.normalize("NFKD", given_name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    local_part = re.sub(r"[^a-z0-9]", "", ascii_name.lower()) or "finance"
    return f"{local_part}@{normalize_domain(domain)}"


def _is_usable_email(email: str) -> bool:
    """Tolak email kosong, placeholder Apollo, atau format yang tidak valid."""
    candidate = email.strip().lower()
    if "@" not in candidate:
        return False
    local_part, _, email_domain = candidate.partition("@")
    if not local_part or not email_domain or "." not in email_domain:
        return False
    if "not_unlocked" in candidate or email_domain == "domain.com":
        return False
    return True


def _title_rank(title: str) -> int:
    lowered = title.lower()
    for index, needle in enumerate(_TITLE_PRIORITY):
        if needle in lowered:
            return index
    return len(_TITLE_PRIORITY)


def _select_decision_maker(people: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Pilih orang dengan jabatan keuangan/founder yang paling sesuai."""
    if not people:
        return None
    return min(
        enumerate(people),
        key=lambda item: (_title_rank(str(item[1].get("title") or "")), item[0]),
    )[1]


def _people_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("people", "contacts"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _extract_email(person: dict[str, Any], domain: str) -> str:
    """Ambil email nyata, utamakan alamat pada domain perusahaan target."""
    candidates: list[str] = []
    primary = person.get("email")
    if isinstance(primary, str):
        candidates.append(primary)
    for key in ("personal_emails", "emails"):
        extra = person.get(key)
        if not isinstance(extra, list):
            continue
        for item in extra:
            if isinstance(item, str):
                candidates.append(item)
            elif isinstance(item, dict) and isinstance(item.get("email"), str):
                candidates.append(item["email"])

    usable = [candidate.strip() for candidate in candidates if _is_usable_email(candidate)]
    target_domain = normalize_domain(domain)
    for email in usable:
        if email.lower().endswith(f"@{target_domain}"):
            return email
    return usable[0] if usable else ""


def _tier_value(icp_tier: Any) -> str:
    if hasattr(icp_tier, "value"):
        return str(icp_tier.value)
    return str(icp_tier)


class ContactEnricher:
    """Mencari decision maker Tier 1 via Apollo, lalu jatuh ke Faker bila gagal."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        max_credits_per_run: int = MAX_APOLLO_CREDITS_PER_RUN,
        credits_used_this_run: int = 0,
        session: Optional[requests.Session] = None,
        faker: Optional[Faker] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else APOLLO_API_KEY).strip()
        self.max_credits_per_run = max_credits_per_run
        self.credits_used_this_run = credits_used_this_run
        self.session = session or requests.Session()
        self._faker = faker or Faker("id_ID")
        self._rng = rng or random.Random()

    def enrich_contact(
        self,
        *,
        domain: str,
        icp_tier: Any,
        company_name: str = "",
    ) -> EnrichedContact:
        """Kembalikan kontak Apollo atau kontak sintetis yang selalu valid."""
        clean_domain = normalize_domain(domain)
        if not clean_domain:
            raise ValueError("Domain target tidak valid atau kosong.")

        credits_spent = 0
        tier = _tier_value(icp_tier)
        if self._should_call_apollo(tier):
            contact, credits_spent = self._enrich_via_apollo(clean_domain, company_name)
            if contact is not None:
                return contact

        synthetic = self._synthetic_contact(clean_domain)
        return EnrichedContact(
            first_name=synthetic.first_name,
            last_name=synthetic.last_name,
            job_title=synthetic.job_title,
            email=synthetic.email,
            enrichment_source=ENRICHMENT_SOURCE_SYNTHETIC,
            apollo_credits_used=credits_spent,
        )

    def _should_call_apollo(self, icp_tier: str) -> bool:
        if icp_tier != "TIER_1":
            return False
        if self.credits_used_this_run >= self.max_credits_per_run:
            logger.info(
                "Kuota Apollo run ini sudah %s/%s. Beralih ke fallback sintetis.",
                self.credits_used_this_run,
                self.max_credits_per_run,
            )
            return False
        if not self.api_key:
            logger.warning("APOLLO_API_KEY kosong. Beralih ke fallback sintetis.")
            return False
        return True

    def _enrich_via_apollo(
        self,
        domain: str,
        company_name: str,
    ) -> tuple[Optional[EnrichedContact], int]:
        """Cari orang (0 kredit) lalu reveal email (1 kredit). Gagal aman ke None."""
        try:
            people = self._search_people(domain)
        except (ApolloAPIError, requests.RequestException) as exc:
            logger.warning("Apollo people search gagal untuk %s: %s", domain, exc)
            return None, 0

        person = _select_decision_maker(people)
        if person is None:
            logger.info("Apollo tidak menemukan decision maker untuk %s.", domain)
            return None, 0

        person_id = str(person.get("id") or person.get("person_id") or "").strip()
        if not person_id:
            logger.info("Hasil Apollo untuk %s tidak memiliki person id.", domain)
            return None, 0

        try:
            revealed = self._reveal_person(person_id, person, domain, company_name)
        except (ApolloAPIError, requests.RequestException) as exc:
            logger.warning("Apollo email reveal gagal untuk %s: %s", domain, exc)
            return None, 0

        self.credits_used_this_run += 1
        email = _extract_email(revealed, domain)
        if not email:
            logger.info("Apollo tidak mengembalikan email untuk %s. Beralih ke fallback.", domain)
            return None, 1

        first_name = str(revealed.get("first_name") or person.get("first_name") or "").strip() or "Tim"
        last_name = str(revealed.get("last_name") or person.get("last_name") or "").strip() or "Keuangan"
        job_title = str(revealed.get("title") or person.get("title") or "").strip() or "Finance Manager"
        return (
            EnrichedContact(
                first_name=first_name,
                last_name=last_name,
                job_title=job_title,
                email=email,
                enrichment_source=ENRICHMENT_SOURCE_APOLLO,
                apollo_credits_used=1,
            ),
            1,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Cache-Control": "no-cache",
            "Accept": "application/json",
            "x-api-key": self.api_key,
        }

    def _search_people(self, domain: str) -> list[dict[str, Any]]:
        response = self.session.post(
            f"{APOLLO_API_BASE}/mixed_people/api_search",
            headers=self._headers(),
            params={
                "person_titles[]": list(DECISION_MAKER_TITLES),
                "include_similar_titles": "false",
                "q_organization_domains_list[]": [domain],
                "page": 1,
                "per_page": 5,
            },
            timeout=APOLLO_TIMEOUT_SECONDS,
        )
        payload = self._payload_or_raise(response, "people search")
        return _people_from_payload(payload)

    def _reveal_person(
        self,
        person_id: str,
        person: dict[str, Any],
        domain: str,
        company_name: str,
    ) -> dict[str, Any]:
        params: dict[str, str] = {
            "id": person_id,
            "domain": domain,
            "reveal_personal_emails": "false",
            "reveal_phone_number": "false",
        }
        first_name = str(person.get("first_name") or "").strip()
        last_name = str(person.get("last_name") or "").strip()
        if first_name:
            params["first_name"] = first_name
        if last_name:
            params["last_name"] = last_name
        if company_name.strip():
            params["organization_name"] = company_name.strip()

        response = self.session.post(
            f"{APOLLO_API_BASE}/people/match",
            headers=self._headers(),
            params=params,
            timeout=APOLLO_TIMEOUT_SECONDS,
        )
        payload = self._payload_or_raise(response, "people match")
        revealed = payload.get("person")
        if isinstance(revealed, dict):
            return revealed
        return payload

    def _payload_or_raise(self, response: requests.Response, action: str) -> dict[str, Any]:
        if response.status_code in APOLLO_FAILOVER_STATUSES or response.status_code >= 400:
            detail = (response.text or "").strip().replace("\n", " ")[:400]
            raise ApolloAPIError(response.status_code, detail or f"{action} ditolak")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ApolloAPIError(response.status_code, f"{action} tidak mengembalikan JSON valid.") from exc
        if not isinstance(payload, dict):
            raise ApolloAPIError(response.status_code, f"{action} mengembalikan JSON non-objek.")
        return payload

    def _synthetic_contact(self, domain: str) -> EnrichedContact:
        first_name = str(self._faker.first_name()).strip() or "Budi"
        last_name = str(self._faker.last_name()).strip() or "Santoso"
        return EnrichedContact(
            first_name=first_name,
            last_name=last_name,
            job_title=self._rng.choice(SYNTHETIC_FINANCE_TITLES),
            email=build_company_email(first_name, domain),
            enrichment_source=ENRICHMENT_SOURCE_SYNTHETIC,
            apollo_credits_used=0,
        )
