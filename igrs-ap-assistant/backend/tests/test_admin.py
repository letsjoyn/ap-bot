"""
Unit Tests for Phase 7: Admin Government Order (G.O.) Rate Management & Ingestion.
"""
from datetime import date
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.main import app
from backend.app.db.models import Base, create_tables, DutyRate
from backend.app.db.seed import seed_all
from backend.app.db.seed_prohibited import seed_prohibited_properties
from backend.app.core.config import SEEDS_DIR
from sqlalchemy.pool import StaticPool
from backend.app.api.calculator import get_session
from backend.app.api import admin as admin_api
from backend.app.core import auth as auth_module
from backend.app.core.auth import create_access_token


def _admin_headers() -> dict:
    token, _ = create_access_token("pilot_admin", "ADMIN")
    return {"Authorization": f"Bearer {token}"}


def _officer_headers() -> dict:
    token, _ = create_access_token("pilot_officer", "OFFICER")
    return {"Authorization": f"Bearer {token}"}

# Test DB setup with StaticPool so all connections share the same in-memory database
test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSession = sessionmaker(bind=test_engine)
create_tables(test_engine)
init_sess = TestingSession()
seed_all(init_sess, SEEDS_DIR)
seed_prohibited_properties(init_sess)
init_sess.close()


def override_get_session():
    sess = TestingSession()
    try:
        yield sess
    finally:
        sess.close()


app.dependency_overrides[get_session] = override_get_session
client = TestClient(app)


def test_admin_list_rates():
    res = client.get("/api/admin/rates?instrument_code=01_01", headers=_admin_headers())
    assert res.status_code == 200
    data = res.json()
    assert len(data) > 0
    assert data[0]["instrument_code"] == "01_01"


def test_admin_add_new_rate_schedule():
    # Publish new G.O. for deed 01_01 starting 2027-01-01
    payload = {
        "instrument_code": "01_01",
        "article_ref": "Article 47-A",
        "area_type": "MUNICIPAL_CORP",
        "property_subtype": "ALL",
        "calc_basis": "MAX_MV_CONSID",
        "stamp_duty_type": "PERCENT",
        "stamp_duty_value": 4.5000,
        "transfer_duty_type": "PERCENT",
        "transfer_duty_value": 1.5000,
        "reg_fee_type": "PERCENT",
        "reg_fee_value": 1.0000,
        "effective_from": "2027-01-01",
        "effective_to": "9999-12-31",
        "gov_order_ref": "G.O.Ms.No. 888 Rev dt. 15.12.2026",
        "source_citation": "G.O.Ms.No. 888",
    }
    res = client.post("/api/admin/rates", json=payload, headers=_admin_headers())
    assert res.status_code == 200
    res_data = res.json()
    assert res_data["status"] == "PENDING_REVIEW"
    assert res_data["sunsetting_count"] == 0

    approval = client.post(
        f"/api/admin/rates/{res_data['rate_id']}/approve",
        json={
            "reviewed_by": "Test reviewer",
            "source_document": "test official G.O. PDF",
            "page_reference": "page 1",
        },
        headers=_admin_headers(),
    )
    assert approval.status_code == 200
    assert approval.json()["status"] == "APPROVED"


def test_admin_bulk_rate_approval_requires_configured_token(monkeypatch):
    monkeypatch.setenv("ADMIN_API_TOKEN", "")
    monkeypatch.setattr(admin_api, "ADMIN_API_TOKEN", "")
    monkeypatch.setattr(auth_module, "ADMIN_API_TOKEN", "")
    response = client.post(
        "/api/admin/rates/bulk-approval-preview",
        json={"rate_ids": [1]},
    )
    assert response.status_code == 503


def test_admin_bulk_rate_approval_preview_and_atomic_approval(monkeypatch):
    monkeypatch.setenv("ADMIN_API_TOKEN", "review-token-for-test")
    monkeypatch.setattr(admin_api, "ADMIN_API_TOKEN", "review-token-for-test")
    monkeypatch.setattr(auth_module, "ADMIN_API_TOKEN", "review-token-for-test")
    session = TestingSession()
    rate = DutyRate(
        instrument_code="BULK_TEST_DEED",
        article_ref="Article 99",
        area_type="ALL",
        property_subtype="ALL",
        calc_basis="MARKET_VALUE",
        stamp_duty_type="PERCENT",
        stamp_duty_value=Decimal("2"),
        transfer_duty_pct=Decimal("0"),
        reg_fee_type="PERCENT",
        reg_fee_value=Decimal("0.5"),
        effective_from=date(2027, 1, 1),
        effective_to=date(2027, 12, 31),
        authority_citation="Test official order citation",
        verification_status="PENDING_REVIEW",
    )
    session.add(rate)
    session.commit()
    session.refresh(rate)
    rate_id = rate.id
    session.close()

    headers = {"x-admin-token": "review-token-for-test"}
    preview = client.post(
        "/api/admin/rates/bulk-approval-preview",
        json={"rate_ids": [rate_id]},
        headers=headers,
    )
    assert preview.status_code == 200
    preview_row = preview.json()["rows"][0]
    assert preview_row["blockers"] == []

    approval = client.post(
        "/api/admin/rates/bulk-approve",
        json={
            "reviewed_by": "Authorized test reviewer",
            "attestation": (
                "I reviewed every listed rate against its cited authoritative source and approve its rate, dates, scope, calculation basis, and caps."
            ),
            "items": [{
                "rate_id": rate_id,
                "source_document": "Test official order.pdf",
                "page_reference": "page 2, item 3",
                "reviewed_fingerprint": preview_row["reviewed_fingerprint"],
            }],
        },
        headers=headers,
    )
    assert approval.status_code == 200
    assert approval.json()["approved_count"] == 1

    check = TestingSession()
    approved = check.query(DutyRate).filter(DutyRate.id == rate_id).one()
    assert approved.verification_status == "VERIFIED"
    assert "Authorized test reviewer" in approved.notes
    check.delete(approved)
    check.commit()
    check.close()


def test_admin_bulk_rate_approval_rejects_incomplete_candidate(monkeypatch):
    monkeypatch.setenv("ADMIN_API_TOKEN", "review-token-for-test")
    monkeypatch.setattr(admin_api, "ADMIN_API_TOKEN", "review-token-for-test")
    monkeypatch.setattr(auth_module, "ADMIN_API_TOKEN", "review-token-for-test")
    session = TestingSession()
    rate = DutyRate(
        instrument_code="BULK_BLOCKED_TEST",
        article_ref="Article 99",
        area_type="ALL",
        property_subtype="ALL",
        calc_basis="UNSPECIFIED",
        stamp_duty_type="PERCENT",
        stamp_duty_value=Decimal("2"),
        transfer_duty_pct=Decimal("0"),
        reg_fee_type="PERCENT",
        reg_fee_value=Decimal("0.5"),
        effective_from=date(2027, 1, 1),
        effective_to=date(2027, 12, 31),
        authority_citation="Test candidate citation",
        verification_status="PENDING_REVIEW",
    )
    session.add(rate)
    session.commit()
    session.refresh(rate)
    rate_id = rate.id
    session.close()

    headers = {"x-admin-token": "review-token-for-test"}
    preview = client.post(
        "/api/admin/rates/bulk-approval-preview",
        json={"rate_ids": [rate_id]},
        headers=headers,
    )
    assert preview.status_code == 200
    row = preview.json()["rows"][0]
    assert "missing or unsupported calculation basis" in row["blockers"]

    approval = client.post(
        "/api/admin/rates/bulk-approve",
        json={
            "reviewed_by": "Authorized test reviewer",
            "attestation": (
                "I reviewed every listed rate against its cited authoritative source and approve its rate, dates, scope, calculation basis, and caps."
            ),
            "items": [{
                "rate_id": rate_id,
                "source_document": "Test official order.pdf",
                "page_reference": "page 2, item 3",
                "reviewed_fingerprint": row["reviewed_fingerprint"],
            }],
        },
        headers=headers,
    )
    assert approval.status_code == 409
    check = TestingSession()
    blocked = check.query(DutyRate).filter(DutyRate.id == rate_id).one()
    assert blocked.verification_status == "PENDING_REVIEW"
    check.delete(blocked)
    check.commit()
    check.close()


def test_admin_add_prohibited_survey():
    payload = {
        "district": "KRISHNA",
        "mandal": "VIJAYAWADA",
        "village": "KANURU",
        "survey_number": "777/2",
        "subdivision": "2",
        "prohibition_category": "22-A(1)(a)",
        "prohibition_reason": "ASSIGNED_LAND",
        "notified_authority": "Revenue Divisional Officer",
        "remarks": "Assigned land",
    }
    res = client.post("/api/admin/prohibited", json=payload, headers=_admin_headers())
    assert res.status_code == 200
    assert res.json()["status"] == "REGISTERED"

    # Verify check endpoint flags it immediately
    chk = client.post("/api/check-prohibited", json={"survey_number": "777/2", "village": "KANURU"})
    assert chk.status_code == 200
    assert chk.json()["is_prohibited"] is True


def test_admin_get_audit_logs():
    res = client.get("/api/admin/audit-logs", headers=_admin_headers())
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_system_status_endpoint():
    res = client.get("/api/system-status")
    assert res.status_code == 200
    status = res.json()
    assert status["verified_rates"] > 0
    assert status["chroma_vectors"] >= 0
    assert status["total_rates"] == status["verified_rates"] + status["pending_review_rates"]
    # Seeded dataset surfaces the 2 provisional G.O.Ms.No. 478 PENDING_REVIEW rows cleanly
    assert status["pending_review_rates"] == 2
    assert status["pending_review_codes"] == [
        "04_02_AGRI_INTESTATE_GT_10L",
        "04_02_AGRI_INTESTATE_LE_10L",
    ]
    assert status["status"] == "LOCAL_DEMO"
    assert status["production_ready"] is False
    assert "unverified" in status["data_notice"]

    # When only VERIFIED rows exist, status accurately promotes to OPERATIONAL / production_ready=True
    clean_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    CleanSession = sessionmaker(bind=clean_engine)
    create_tables(clean_engine)
    s = CleanSession()
    seed_all(s, SEEDS_DIR)
    s.query(DutyRate).filter(DutyRate.verification_status != "VERIFIED").delete(synchronize_session=False)
    s.commit()
    s.close()

    def override_clean():
        sess = CleanSession()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_session] = override_clean
    try:
        clean_res = client.get("/api/system-status")
        assert clean_res.status_code == 200
        clean_status = clean_res.json()
        assert clean_status["pending_review_rates"] == 0
        assert clean_status["pending_review_codes"] == []
        assert clean_status["status"] == "OPERATIONAL"
        assert clean_status["production_ready"] is True
        assert "VERIFIED" in clean_status["data_notice"]
    finally:
        app.dependency_overrides[get_session] = override_get_session


def test_pilot_auth_login_and_admin_rbac(monkeypatch):
    monkeypatch.setenv("PILOT_OFFICER_USERNAME", "officer_demo")
    monkeypatch.setenv("PILOT_OFFICER_PASSWORD", "officer_pass_test")
    monkeypatch.setenv("PILOT_ADMIN_USERNAME", "admin_demo")
    monkeypatch.setenv("PILOT_ADMIN_PASSWORD", "admin_pass_test")

    # Unauthenticated admin access -> 401
    unauth = client.get("/api/admin/rates")
    assert unauth.status_code == 401

    # Officer login -> OFFICER role, 403 on /api/admin/*
    off_login = client.post(
        "/api/auth/login",
        json={"username": "officer_demo", "password": "officer_pass_test"},
    )
    assert off_login.status_code == 200
    off_data = off_login.json()
    assert off_data["role"] == "OFFICER"

    off_headers = {"Authorization": f"Bearer {off_data['access_token']}"}
    me_off = client.get("/api/auth/me", headers=off_headers)
    assert me_off.status_code == 200
    assert me_off.json() == {"username": "officer_demo", "role": "OFFICER"}

    forbidden = client.get("/api/admin/rates", headers=off_headers)
    assert forbidden.status_code == 403

    # Admin login -> ADMIN role, 200 on /api/admin/*
    adm_login = client.post(
        "/api/auth/login",
        json={"username": "admin_demo", "password": "admin_pass_test"},
    )
    assert adm_login.status_code == 200
    adm_data = adm_login.json()
    assert adm_data["role"] == "ADMIN"

    adm_headers = {"Authorization": f"Bearer {adm_data['access_token']}"}
    ok_rates = client.get("/api/admin/rates?verification_status=PENDING_REVIEW", headers=adm_headers)
    assert ok_rates.status_code == 200
    assert len(ok_rates.json()) == 2


def test_admin_approve_go478_logs_audit_and_updates_system_status():
    isolated_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    IsolatedSession = sessionmaker(bind=isolated_engine)
    create_tables(isolated_engine)
    s = IsolatedSession()
    seed_all(s, SEEDS_DIR)
    s.close()

    def override_isolated():
        sess = IsolatedSession()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_session] = override_isolated
    try:
        pending_res = client.get(
            "/api/admin/rates?verification_status=PENDING_REVIEW",
            headers=_admin_headers(),
        )
        assert pending_res.status_code == 200
        pending = pending_res.json()
        assert len(pending) == 2
        target_id = pending[0]["id"]
        assert "05.12.2025" in pending[0]["authority_citation"]
        assert "S1/P/5860/2021" in (pending[0]["notes"] or "")

        approve_res = client.post(
            f"/api/admin/rates/{target_id}/approve",
            json={
                "reviewed_by": "pilot_admin",
                "source_document": "G.O.Ms.No. 478, Revenue (Registration-I) Dept., dt. 05.12.2025",
                "page_reference": "Pilot Admin Console",
            },
            headers=_admin_headers(),
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "APPROVED"

        sys_res = client.get("/api/system-status")
        assert sys_res.status_code == 200
        assert sys_res.json()["pending_review_rates"] == 1

        audit_res = client.get("/api/admin/governance-audit", headers=_admin_headers())
        assert audit_res.status_code == 200
        logs = audit_res.json()
        assert len(logs) >= 1
        assert logs[0]["action"] == "APPROVE_RATE"
        assert logs[0]["reviewed_by"] == "pilot_admin"
        assert logs[0]["target_id"] == target_id
    finally:
        app.dependency_overrides[get_session] = override_get_session


def test_pilot_feedback_recording_and_admin_listing():
    fb_res = client.post(
        "/api/feedback",
        json={
            "query": "Sale deed of Rs.50 lakh in a municipality",
            "response": "Total statutory payable is Rs. 3,75,500.00",
            "rating": "DOWN",
            "correction_note": "Verify G.O. citation formatting",
        },
        headers=_officer_headers(),
    )
    assert fb_res.status_code == 200
    fb_data = fb_res.json()
    assert fb_data["status"] == "RECORDED"
    assert fb_data["user_role"] == "OFFICER"
    assert fb_data["rating"] == "DOWN"

    # Officer cannot read admin feedback list
    assert client.get("/api/admin/feedback", headers=_officer_headers()).status_code == 403

    # Admin can read recorded feedback
    adm_fb = client.get("/api/admin/feedback", headers=_admin_headers())
    assert adm_fb.status_code == 200
    rows = adm_fb.json()
    assert any(r["id"] == fb_data["feedback_id"] and r["correction_note"] == "Verify G.O. citation formatting" for r in rows)


def test_admin_draft_fixed_rate_and_maker_checker_audit_log():
    isolated_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    IsolatedSession = sessionmaker(bind=isolated_engine)
    create_tables(isolated_engine)
    s = IsolatedSession()
    seed_all(s, SEEDS_DIR)
    s.close()

    def override_isolated():
        sess = IsolatedSession()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_session] = override_isolated
    try:
        # Fixed SD Rs. 1,000 and RF Rs. 1,000 (> 15 cap allowed for FIXED type)
        draft = client.post(
            "/api/admin/rates",
            json={
                "instrument_code": "04_02_AGRI_INTESTATE_GT_10L",
                "article_ref": "Article 40",
                "area_type": "ALL",
                "property_subtype": "ALL",
                "calc_basis": "MARKET_VALUE",
                "stamp_duty_type": "FIXED",
                "stamp_duty_value": 1000,
                "transfer_duty_value": 0,
                "reg_fee_type": "FIXED",
                "reg_fee_value": 1000,
                "effective_from": "2027-01-01",
                "gov_order_ref": "G.O.Ms.No. 999 dt. 01.01.2027",
                "source_citation": "G.O.Ms.No. 999, Revenue (Regn-I), dt. 01.01.2027",
                "notes": "Pilot Maker test draft",
            },
            headers=_admin_headers(),
        )
        assert draft.status_code == 200
        draft_data = draft.json()
        assert draft_data["status"] == "PENDING_REVIEW"

        audit_res = client.get("/api/admin/governance-audit", headers=_admin_headers())
        assert audit_res.status_code == 200
        logs = audit_res.json()
        assert any(
            l["action"] == "CREATE_DRAFT_RATE"
            and l["target_id"] == draft_data["rate_id"]
            and l["reviewed_by"] == "pilot_admin"
            for l in logs
        )
    finally:
        app.dependency_overrides[get_session] = override_get_session


def test_admin_reject_draft_rate_and_rbac():
    isolated_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    IsolatedSession = sessionmaker(bind=isolated_engine)
    create_tables(isolated_engine)
    s = IsolatedSession()
    seed_all(s, SEEDS_DIR)
    verified_id = s.query(DutyRate).filter(DutyRate.verification_status == "VERIFIED").first().id
    s.close()

    def override_isolated():
        sess = IsolatedSession()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_session] = override_isolated
    try:
        draft = client.post(
            "/api/admin/rates",
            json={
                "instrument_code": "01_01",
                "article_ref": "Article 47-A",
                "area_type": "ALL",
                "property_subtype": "ALL",
                "calc_basis": "MAX_MV_CONSID",
                "stamp_duty_type": "PERCENT",
                "stamp_duty_value": 4.0,
                "transfer_duty_value": 1.5,
                "reg_fee_type": "PERCENT",
                "reg_fee_value": 1.0,
                "effective_from": "2027-06-01",
                "gov_order_ref": "Draft Bad G.O.",
                "source_citation": "Draft unverified G.O. test",
            },
            headers=_admin_headers(),
        )
        assert draft.status_code == 200
        draft_id = draft.json()["rate_id"]

        # Unauthenticated & OFFICER must fail 401 / 403
        assert client.delete(f"/api/admin/rates/{draft_id}/reject").status_code == 401
        assert client.delete(f"/api/admin/rates/{draft_id}/reject", headers=_officer_headers()).status_code == 403

        # Rejecting an already VERIFIED rate returns 400
        bad = client.delete(f"/api/admin/rates/{verified_id}/reject", headers=_admin_headers())
        assert bad.status_code == 400

        # Rejecting the PENDING_REVIEW draft discards it and logs REJECT_DRAFT_RATE
        rej = client.delete(f"/api/admin/rates/{draft_id}/reject?reason=Typo", headers=_admin_headers())
        assert rej.status_code == 200
        assert rej.json()["status"] == "REJECTED"

        chk = IsolatedSession()
        assert chk.query(DutyRate).filter(DutyRate.id == draft_id).one_or_none() is None
        chk.close()

        audit_logs = client.get("/api/admin/governance-audit", headers=_admin_headers()).json()
        assert any(
            l["action"] == "REJECT_DRAFT_RATE" and l["target_id"] == draft_id and "Typo" in (l["details"] or "")
            for l in audit_logs
        )
    finally:
        app.dependency_overrides[get_session] = override_get_session


def test_admin_revert_verified_rate_restores_prior_schedule():
    isolated_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    IsolatedSession = sessionmaker(bind=isolated_engine)
    create_tables(isolated_engine)
    s = IsolatedSession()
    seed_all(s, SEEDS_DIR)
    prior_rate = (
        s.query(DutyRate)
        .filter(
            DutyRate.instrument_code == "01_01",
            DutyRate.area_type == "ALL",
            DutyRate.property_subtype == "ALL",
            DutyRate.verification_status == "VERIFIED",
        )
        .order_by(DutyRate.effective_from.desc())
        .first()
    )
    prior_id = prior_rate.id
    assert prior_rate.effective_to is None
    s.close()

    def override_isolated():
        sess = IsolatedSession()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_session] = override_isolated
    try:
        draft = client.post(
            "/api/admin/rates",
            json={
                "instrument_code": "01_01",
                "article_ref": "Article 47-A",
                "area_type": "ALL",
                "property_subtype": "ALL",
                "calc_basis": "MAX_MV_CONSID",
                "stamp_duty_type": "PERCENT",
                "stamp_duty_value": 4.25,
                "transfer_duty_value": 1.5,
                "reg_fee_type": "PERCENT",
                "reg_fee_value": 1.0,
                "effective_from": "2027-01-01",
                "gov_order_ref": "G.O.Ms.No. 700 Test",
                "source_citation": "G.O.Ms.No. 700, Revenue (Regn-I), dt. 01.01.2027",
            },
            headers=_admin_headers(),
        )
        assert draft.status_code == 200
        new_id = draft.json()["rate_id"]

        # Unauthenticated & OFFICER must fail 401 / 403 on revert; PENDING_REVIEW returns 400
        assert client.post(f"/api/admin/rates/{new_id}/revert").status_code == 401
        assert client.post(f"/api/admin/rates/{new_id}/revert", headers=_officer_headers()).status_code == 403
        assert client.post(f"/api/admin/rates/{new_id}/revert", headers=_admin_headers()).status_code == 400

        # Approve new rate -> sunsets prior_id to 2026-12-31
        app_res = client.post(
            f"/api/admin/rates/{new_id}/approve",
            json={
                "reviewed_by": "pilot_admin",
                "source_document": "G.O.Ms.No. 700",
                "page_reference": "Page 1",
            },
            headers=_admin_headers(),
        )
        assert app_res.status_code == 200
        assert app_res.json()["sunsetting_count"] >= 1

        chk1 = IsolatedSession()
        assert chk1.query(DutyRate).filter(DutyRate.id == prior_id).one().effective_to == date(2026, 12, 31)
        chk1.close()

        # Revert the newly approved rate -> marks REVERTED & restores prior effective_to = NULL
        rev = client.post(
            f"/api/admin/rates/{new_id}/revert",
            json={"reason": "Incorrect draft effective date"},
            headers=_admin_headers(),
        )
        assert rev.status_code == 200
        rev_data = rev.json()
        assert rev_data["status"] == "REVERTED"
        assert prior_id in rev_data["restored_prior_ids"]

        chk2 = IsolatedSession()
        assert chk2.query(DutyRate).filter(DutyRate.id == new_id).one().verification_status == "REVERTED"
        assert chk2.query(DutyRate).filter(DutyRate.id == prior_id).one().effective_to is None
        chk2.close()

        # System status does not miscount REVERTED rows as PENDING_REVIEW
        sys_status = client.get("/api/system-status").json()
        assert sys_status["reverted_rates"] == 1
        assert sys_status["pending_review_rates"] == 2

        audit_logs = client.get("/api/admin/governance-audit", headers=_admin_headers()).json()
        assert any(
            l["action"] == "REVERT_RATE" and l["target_id"] == new_id and str(prior_id) in (l["details"] or "")
            for l in audit_logs
        )
    finally:
        app.dependency_overrides[get_session] = override_get_session
