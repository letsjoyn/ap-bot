"""
Unit Tests for Section 22-A Prohibited Property Checking (Pilot Non-Dummy Policy).
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.db.models import ProhibitedProperty, create_tables
from backend.app.db.seed_prohibited import seed_prohibited_properties
from backend.app.engine.prohibited_land import check_prohibited_land


def test_no_dummy_prohibited_parcels_seeded():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_tables(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        inserted = seed_prohibited_properties(session)
        assert inserted == 0
        assert session.query(ProhibitedProperty).count() == 0

        res = check_prohibited_land(session, "102/1", village="MANGALAGIRI")
        assert res.is_prohibited is False
        assert res.status == "CARD_PRIMME_VERIFICATION_REQUIRED"
        assert "https://registration.ap.gov.in" in res.statutory_directive
    finally:
        session.close()


def test_admin_registered_prohibited_parcel_still_flags():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_tables(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        session.add(
            ProhibitedProperty(
                district="GUNTUR",
                mandal="MANGALAGIRI",
                village="MANGALAGIRI",
                survey_number="777/1",
                prohibition_category="22-A(1)(a)",
                prohibition_reason="ASSIGNED_LAND",
                notified_authority="District Collector, Guntur",
                remarks="Admin-notified assigned land parcel",
            )
        )
        session.commit()

        res = check_prohibited_land(session, "777/1", village="MANGALAGIRI")
        assert res.is_prohibited is True
        assert res.status == "MANDATORY_REFUSAL"
        assert res.category == "22-A(1)(a)"
    finally:
        session.close()
