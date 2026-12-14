"""Unit test pengecekan anti-duplikasi domain dan pencatatan run di SQLite."""

from pathlib import Path

from src.state_manager import StateManager, normalize_domain


def test_normalize_domain() -> None:
    assert normalize_domain("https://www.Definite.co.id/about?ref=1") == "definite.co.id"
    assert normalize_domain("http://redcomm.co.id/") == "redcomm.co.id"
    assert normalize_domain("  www.wahana.com ") == "wahana.com"


def test_sqlite_idempotency_and_pipeline_runs(tmp_path: Path) -> None:
    db_file = tmp_path / "test_state.db"
    manager = StateManager(db_path=db_file)

    assert not manager.is_domain_processed("definite.co.id")

    run_id = manager.start_pipeline_run(notes="unit test")
    manager.record_processed_domain(
        "https://www.definite.co.id/",
        "TIER_1",
        company_name="PT Definite Maji Arsana",
        buying_signal="Seed Queue",
        icp_score=84,
        apollo_credits_used=1,
    )

    assert manager.is_domain_processed("definite.co.id")
    assert manager.is_domain_processed("WWW.DEFINITE.CO.ID")

    # Upsert ulang pada domain yang sama tidak menggandakan baris dan memperbarui skor
    manager.record_processed_domain(
        "definite.co.id",
        "TIER_1",
        icp_score=88,
        apollo_credits_used=1,
        hubspot_company_id="comp-123",
    )
    record = manager.get_processed_domain("definite.co.id")
    assert record is not None
    assert record["icp_score"] == 88
    assert record["company_name"] == "PT Definite Maji Arsana"
    assert record["hubspot_company_id"] == "comp-123"
    assert manager.get_total_apollo_credits_used() == 1

    manager.finish_pipeline_run(
        run_id,
        accounts_processed=1,
        tier_1_count=1,
        tier_2_count=0,
        disqualified_count=0,
        apollo_credits_used=1,
    )
