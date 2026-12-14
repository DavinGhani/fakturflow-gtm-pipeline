"""Unit tests for RSS matching, verified domains, quotas, and CSV state updates."""

import csv
from pathlib import Path
from types import SimpleNamespace

from src.signal_ingestor import SignalIngestor
from src.state_manager import StateManager


def _write_accounts(path: Path, count: int = 6) -> list[dict[str, str]]:
    rows = [
        {
            "company_name": f"PT Perusahaan {index}",
            "domain": f"perusahaan{index}.co.id",
            "industry_hint": "Logistics",
            "signal_source": "Seed Queue",
            "status": "PENDING",
        }
        for index in range(1, count + 1)
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return rows


def _feed_parser(entries):
    return lambda _url: SimpleNamespace(entries=entries)


def test_rss_signal_matches_verified_company_and_uses_title(tmp_path: Path) -> None:
    csv_path = tmp_path / "accounts.csv"
    rows = _write_accounts(csv_path)
    state = StateManager(tmp_path / "state.db")
    ingestor = SignalIngestor(
        state,
        csv_path=csv_path,
        feed_urls=["feed"],
        rss_parse=_feed_parser(
            [
                {
                    "title": "PT Perusahaan 2 membuka lowongan Finance Manager",
                    "summary": "https://portal-loker.example/job/123",
                },
                {"title": "Berita perusahaan lain", "summary": "portal-loker.example"},
            ]
        ),
    )

    candidates = ingestor.get_candidates()

    assert candidates[0].company_name == rows[1]["company_name"]
    assert candidates[0].domain == "perusahaan2.co.id"
    assert candidates[0].buying_signal == "PT Perusahaan 2 membuka lowongan Finance Manager"
    assert all(candidate.domain.endswith(".co.id") for candidate in candidates)
    assert all("portal-loker" not in candidate.domain for candidate in candidates)


def test_processed_domain_is_deduplicated_and_pending_queue_fills_minimum(tmp_path: Path) -> None:
    csv_path = tmp_path / "accounts.csv"
    _write_accounts(csv_path)
    state = StateManager(tmp_path / "state.db")
    state.record_processed_domain("perusahaan1.co.id", "TIER_2")
    ingestor = SignalIngestor(
        state,
        csv_path=csv_path,
        feed_urls=["feed"],
        rss_parse=_feed_parser(
            [{"title": "PT Perusahaan 1 membuka kantor baru", "summary": "ekspansi"}]
        ),
        min_accounts=3,
        max_accounts=5,
    )

    candidates = ingestor.get_candidates()

    assert len(candidates) == 3
    assert "perusahaan1.co.id" not in {candidate.domain for candidate in candidates}
    assert [candidate.domain for candidate in candidates] == [
        "perusahaan2.co.id",
        "perusahaan3.co.id",
        "perusahaan4.co.id",
    ]
    assert candidates[0].buying_signal == "Seed Queue"


def test_rss_candidates_are_prioritized_and_respect_maximum(tmp_path: Path) -> None:
    csv_path = tmp_path / "accounts.csv"
    _write_accounts(csv_path, count=7)
    state = StateManager(tmp_path / "state.db")
    entries = [
        {"title": f"PT Perusahaan {index} ekspansi bisnis", "summary": "Indonesia"}
        for index in range(1, 7)
    ]
    ingestor = SignalIngestor(
        state,
        csv_path=csv_path,
        feed_urls=["feed"],
        rss_parse=_feed_parser(entries),
        min_accounts=3,
        max_accounts=5,
    )

    candidates = ingestor.get_candidates()

    assert len(candidates) == 5
    assert [candidate.domain for candidate in candidates] == [
        f"perusahaan{index}.co.id" for index in range(1, 6)
    ]
    assert all("ekspansi bisnis" in candidate.buying_signal for candidate in candidates)


def test_csv_status_update_is_domain_scoped_and_validated(tmp_path: Path) -> None:
    csv_path = tmp_path / "accounts.csv"
    _write_accounts(csv_path, count=3)
    ingestor = SignalIngestor(
        StateManager(tmp_path / "state.db"), csv_path=csv_path, feed_urls=[],
    )

    assert ingestor.update_account_status("https://www.perusahaan2.co.id/path", "DISQUALIFIED")
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["status"] for row in rows] == ["PENDING", "DISQUALIFIED", "PENDING"]
    assert ingestor.update_account_status("unknown.example", "PROCESSED") is False

    try:
        ingestor.update_account_status("perusahaan1.co.id", "BROKEN")
    except ValueError:
        pass
    else:
        raise AssertionError("Status di luar allowlist harus ditolak.")
