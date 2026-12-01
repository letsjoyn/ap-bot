"""
Admin & Regulatory Management Endpoints.

Allows SRO Administrators and Revenue Department Authorities to:
1. Update and schedule new Government Orders (G.O.) and duty rates with strict date continuity.
2. Ingest and manage Section 22-A prohibited survey numbers.
3. Review immutable audit logs of calculations and SRO operations.
"""
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
from typing import Any, Dict, List, Literal, Optional, cast

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.app.db.models import AdminAuditLog, CardCheckSlipRecord, DutyRate, PilotFeedback, ProhibitedProperty
from backend.app.api.calculator import get_session
from backend.app.core.auth import AuthUser, require_admin_user
from backend.app.core.config import ADMIN_API_TOKEN, APP_ENV, IS_PRODUCTION

router = APIRouter(prefix="/admin", tags=["admin"])


def require_admin_token(user: AuthUser = Depends(require_admin_user)) -> AuthUser:
    """Require ADMIN role via Bearer JWT or configured x-admin-token."""
    return user


class NewRateRequest(BaseModel):
    instrument_code: str
    article_ref: str
    area_type: str = "ALL"  # ALL, MUNICIPAL_CORP, etc.
    property_subtype: str = "ALL"
    calc_basis: str = "MAX_MV_CONSID"
    stamp_duty_type: str = "PERCENT"
    stamp_duty_value: Decimal = Field(..., ge=0, le=1000000)
    stamp_duty_min: Optional[Decimal] = None
    stamp_duty_max: Optional[Decimal] = None
    transfer_duty_value: Optional[Decimal] = Field(default=Decimal("0.0"), ge=0, le=10)
    reg_fee_type: str = "PERCENT"
    reg_fee_value: Decimal = Field(..., ge=0, le=1000000)
    reg_fee_min: Optional[Decimal] = None
    reg_fee_max: Optional[Decimal] = None
    effective_from: date
    effective_to: Optional[date] = date(9999, 12, 31)
    gov_order_ref: str
    source_citation: str = Field(..., min_length=4)
    notes: Optional[str] = None

    @model_validator(mode="after")
    def _validate_rate_caps(self):
        if self.stamp_duty_type == "PERCENT" and self.stamp_duty_value > Decimal("15"):
            raise ValueError("Percentage stamp_duty_value cannot exceed 15%")
        if self.reg_fee_type == "PERCENT" and self.reg_fee_value > Decimal("10"):
            raise ValueError("Percentage reg_fee_value cannot exceed 10%")
        return self


class RateApprovalRequest(BaseModel):
    reviewed_by: str = Field(..., min_length=2)
    source_document: str = Field(..., min_length=3)
    page_reference: str = Field(..., min_length=1)


class BulkRatePreviewRequest(BaseModel):
    rate_ids: List[int] = Field(..., min_length=1, max_length=500)


class BulkRateApprovalItem(BaseModel):
    rate_id: int = Field(..., ge=1)
    source_document: str = Field(..., min_length=3)
    page_reference: str = Field(..., min_length=1)
    reviewed_fingerprint: str = Field(..., pattern=r"^[0-9a-f]{64}$")


class BulkRateApprovalRequest(BaseModel):
    reviewed_by: str = Field(..., min_length=2)
    attestation: Literal[
        "I reviewed every listed rate against its cited authoritative source and approve its rate, dates, scope, calculation basis, and caps."
    ]
    items: List[BulkRateApprovalItem] = Field(..., min_length=1, max_length=500)


class NewProhibitedRequest(BaseModel):
    district: str
    mandal: str
    village: str
    survey_number: str
    subdivision: Optional[str] = "ALL"
    prohibition_category: str  # e.g. 22-A(1)(a)
    prohibition_reason: str    # ASSIGNED_LAND, ENDOWMENTS, WAQF, etc.
    notified_authority: Optional[str] = None
    gazette_notification: Optional[str] = None
    remarks: Optional[str] = None


@router.post("/rates")
def admin_add_rate(
    req: NewRateRequest,
    session: Session = Depends(get_session),
    current_user: AuthUser = Depends(require_admin_token),
):
    """
    Publish a new Government Order rate schedule.
    Enforces strict temporal continuity: automatically sunsets preceding active rates
    by setting their effective_to to (new_rate.effective_from - 1 day).
    """
    if req.effective_to is not None and req.effective_from > req.effective_to:
        raise HTTPException(status_code=400, detail="effective_from cannot be after effective_to")

    combined_notes = f"{req.gov_order_ref}" + (f" · {req.notes}" if req.notes else "")
    new_rate = DutyRate(
        instrument_code=req.instrument_code.strip().upper(),
        article_ref=req.article_ref.strip(),
        area_type=req.area_type.strip().upper(),
        property_subtype=req.property_subtype.strip().upper(),
        calc_basis=req.calc_basis.strip().upper(),
        stamp_duty_type=req.stamp_duty_type.strip().upper(),
        stamp_duty_value=req.stamp_duty_value,
        stamp_duty_min=req.stamp_duty_min,
        stamp_duty_max=req.stamp_duty_max,
        transfer_duty_pct=req.transfer_duty_value or Decimal("0"),
        reg_fee_type=req.reg_fee_type.strip().upper(),
        reg_fee_value=req.reg_fee_value,
        reg_fee_min=req.reg_fee_min,
        reg_fee_max=req.reg_fee_max,
        effective_from=req.effective_from,
        effective_to=req.effective_to,
        authority_citation=req.source_citation.strip(),
        verification_status="PENDING_REVIEW",
        notes=combined_notes,
    )
    session.add(new_rate)
    session.flush()
    session.add(AdminAuditLog(
        action="CREATE_DRAFT_RATE",
        target_type="DutyRate",
        target_id=new_rate.id,
        instrument_code=new_rate.instrument_code,
        reviewed_by=current_user.username,
        details=f"order={req.gov_order_ref}; effective_from={req.effective_from}",
    ))
    session.commit()
    session.refresh(new_rate)

    return {
        "status": "PENDING_REVIEW",
        "rate_id": new_rate.id,
        "instrument_code": new_rate.instrument_code,
        "effective_from": str(new_rate.effective_from),
        "effective_to": str(new_rate.effective_to),
        "sunsetting_count": 0,
        "citation": new_rate.authority_citation,
        "message": "Draft saved; it is not used for calculations until reviewed and approved.",
    }


@router.post("/rates/{rate_id}/approve")
def admin_approve_rate(
    rate_id: int,
    req: RateApprovalRequest,
    session: Session = Depends(get_session),
    _: None = Depends(require_admin_token),
):
    """Approve a draft only after a reviewer records its official source location."""
    rate = session.query(DutyRate).filter(DutyRate.id == rate_id).one_or_none()
    if rate is None:
        raise HTTPException(status_code=404, detail="Rate draft not found")
    if rate.verification_status != "PENDING_REVIEW":
        raise HTTPException(status_code=409, detail="Only pending rate drafts can be approved")

    active = session.query(DutyRate).filter(
        DutyRate.id != rate.id,
        DutyRate.instrument_code == rate.instrument_code,
        DutyRate.area_type == rate.area_type,
        DutyRate.property_subtype == rate.property_subtype,
        DutyRate.verification_status == "VERIFIED",
        or_(DutyRate.effective_to.is_(None), DutyRate.effective_to >= rate.effective_from),
        DutyRate.effective_from <= (rate.effective_to or date.max),
    ).all()
    later_overlaps = [r for r in active if r.effective_from >= rate.effective_from]
    if later_overlaps:
        raise HTTPException(
            status_code=409,
            detail="The draft overlaps a later approved rate; resolve the date range before approval.",
        )

    for previous in active:
        previous.effective_to = rate.effective_from - timedelta(days=1)
        previous.notes = (previous.notes or "") + (
            f" [Superseded by approved rate {rate.id} on {date.today().isoformat()}]"
        )
    rate.verification_status = "VERIFIED"
    rate.notes = (rate.notes or "") + (
        f" [Reviewed by {req.reviewed_by}; source {req.source_document}, page/reference {req.page_reference}]"
    )
    session.add(AdminAuditLog(
        action="APPROVE_RATE",
        target_type="DutyRate",
        target_id=rate.id,
        instrument_code=rate.instrument_code,
        reviewed_by=req.reviewed_by,
        details=f"source={req.source_document}; page={req.page_reference}; sunsetting={len(active)}",
    ))
    session.commit()
    return {
        "status": "APPROVED",
        "rate_id": rate.id,
        "reviewed_by": req.reviewed_by,
        "source_document": req.source_document,
        "page_reference": req.page_reference,
        "sunsetting_count": len(active),
    }


class RateRevertRequest(BaseModel):
    reason: Optional[str] = None


@router.delete("/rates/{rate_id}/reject")
def admin_reject_draft_rate(
    rate_id: int,
    reason: Optional[str] = Query(default=None),
    session: Session = Depends(get_session),
    current_user: AuthUser = Depends(require_admin_token),
):
    """Reject and discard a PENDING_REVIEW draft rate (returns 400 if already VERIFIED)."""
    rate = session.query(DutyRate).filter(DutyRate.id == rate_id).one_or_none()
    if rate is None:
        raise HTTPException(status_code=404, detail="Rate draft not found")
    if rate.verification_status == "VERIFIED":
        raise HTTPException(status_code=400, detail="Cannot reject an already VERIFIED rate; use revert instead.")
    if rate.verification_status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=400,
            detail=f"Only PENDING_REVIEW draft rates can be rejected (current status: {rate.verification_status}).",
        )

    instrument_code = rate.instrument_code
    citation = rate.authority_citation
    effective_from = str(rate.effective_from)
    session.delete(rate)
    session.add(AdminAuditLog(
        action="REJECT_DRAFT_RATE",
        target_type="DutyRate",
        target_id=rate_id,
        instrument_code=instrument_code,
        reviewed_by=current_user.username,
        details=f"citation={citation}; effective_from={effective_from}" + (f"; reason={reason}" if reason else ""),
    ))
    session.commit()
    return {
        "status": "REJECTED",
        "rate_id": rate_id,
        "instrument_code": instrument_code,
        "reviewed_by": current_user.username,
    }


@router.post("/rates/{rate_id}/revert")
def admin_revert_verified_rate(
    rate_id: int,
    req: Optional[RateRevertRequest] = Body(default=None),
    session: Session = Depends(get_session),
    current_user: AuthUser = Depends(require_admin_token),
):
    """
    Safely revert a mistaken VERIFIED rate by marking it REVERTED and restoring
    effective_to = NULL on any prior VERIFIED row whose effective_to equals (reverted.effective_from - 1 day).
    """
    rate = session.query(DutyRate).filter(DutyRate.id == rate_id).one_or_none()
    if rate is None:
        raise HTTPException(status_code=404, detail="Rate not found")
    if rate.verification_status != "VERIFIED":
        raise HTTPException(
            status_code=400,
            detail=f"Only VERIFIED rates can be reverted (current status: {rate.verification_status}).",
        )

    reason = (req.reason or "").strip() if req and req.reason else ""
    prior_end = rate.effective_from - timedelta(days=1)
    priors = session.query(DutyRate).filter(
        DutyRate.id != rate.id,
        DutyRate.instrument_code == rate.instrument_code,
        DutyRate.area_type == rate.area_type,
        DutyRate.property_subtype == rate.property_subtype,
        DutyRate.verification_status == "VERIFIED",
        DutyRate.effective_to == prior_end,
    ).all()

    restored_ids: list[int] = []
    for prior in priors:
        prior.effective_to = None
        prior.notes = (prior.notes or "") + (
            f" [Restored effective_to=NULL after revert of rate {rate.id} by {current_user.username} on {date.today().isoformat()}]"
        )
        restored_ids.append(prior.id)

    rate.verification_status = "REVERTED"
    rate.notes = (rate.notes or "") + (
        f" [Reverted by {current_user.username} on {date.today().isoformat()}"
        + (f"; reason={reason}" if reason else "")
        + "]"
    )
    session.add(AdminAuditLog(
        action="REVERT_RATE",
        target_type="DutyRate",
        target_id=rate.id,
        instrument_code=rate.instrument_code,
        reviewed_by=current_user.username,
        details=(
            f"restored_prior_ids={restored_ids}; prior_end={prior_end}"
            + (f"; reason={reason}" if reason else "")
        ),
    ))
    session.commit()
    return {
        "status": "REVERTED",
        "rate_id": rate.id,
        "instrument_code": rate.instrument_code,
        "restored_prior_ids": restored_ids,
        "reviewed_by": current_user.username,
    }


_RATE_FINGERPRINT_FIELDS = (
    "instrument_code", "article_ref", "area_type", "property_subtype",
    "duration_min_months", "duration_max_months", "calc_basis",
    "stamp_duty_type", "stamp_duty_value", "stamp_duty_min", "stamp_duty_max",
    "transfer_duty_pct", "reg_fee_type", "reg_fee_value", "reg_fee_min", "reg_fee_max",
    "adjustable_sd_pct", "effective_from", "effective_to", "authority_citation",
)
_ALLOWED_CALC_BASES = {
    "MAX_MV_CONSID", "MARKET_VALUE", "HIGHER_EXCHANGE_MV", "VSS",
    "SEPARATED_SHARE", "LOAN_AMOUNT", "TOTAL_RENT", "AAR",
}
_ALLOWED_RATE_TYPES = {"PERCENT", "FIXED"}


def _rate_fingerprint(rate: DutyRate) -> str:
    rate_data = cast(Any, rate)
    values = {}
    for field_name in _RATE_FINGERPRINT_FIELDS:
        value = getattr(rate_data, field_name)
        values[field_name] = None if value is None else str(value)
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _rate_approval_blockers(rate: DutyRate) -> list[str]:
    rate_data = cast(Any, rate)
    blockers = []
    if not rate_data.instrument_code.strip():
        blockers.append("missing instrument code")
    if not rate_data.article_ref.strip() or "UNSPECIFIED" in rate_data.article_ref.upper():
        blockers.append("missing or unspecified article mapping")
    if not rate_data.area_type.strip() or "UNSPECIFIED" in rate_data.area_type.upper():
        blockers.append("missing or unspecified area scope")
    if not rate_data.property_subtype.strip() or "UNSPECIFIED" in rate_data.property_subtype.upper():
        blockers.append("missing or unspecified property subtype")
    if rate_data.calc_basis not in _ALLOWED_CALC_BASES:
        blockers.append("missing or unsupported calculation basis")
    if rate_data.stamp_duty_type not in _ALLOWED_RATE_TYPES:
        blockers.append("missing or unsupported stamp-duty type")
    if rate_data.reg_fee_type not in _ALLOWED_RATE_TYPES:
        blockers.append("missing or unsupported registration-fee type")
    if rate_data.effective_from is None:
        blockers.append("missing effective-from date")
    if rate_data.effective_to is not None and rate_data.effective_to < rate_data.effective_from:
        blockers.append("effective-to date precedes effective-from date")
    if not rate_data.authority_citation.strip():
        blockers.append("missing authority citation")
    if rate_data.stamp_duty_value is None or rate_data.reg_fee_value is None:
        blockers.append("missing duty or fee value")
    if rate_data.verification_status != "PENDING_REVIEW":
        blockers.append(f"status is {rate_data.verification_status}, not PENDING_REVIEW")
    return blockers


def _bulk_preview_rate(rate_id: int, rate: DutyRate) -> dict[str, Any]:
    rate_data = cast(Any, rate)
    return {
        "rate_id": rate_id,
        "instrument_code": rate_data.instrument_code,
        "article_ref": rate_data.article_ref,
        "area_type": rate_data.area_type,
        "property_subtype": rate_data.property_subtype,
        "calc_basis": rate_data.calc_basis,
        "stamp_duty_type": rate_data.stamp_duty_type,
        "stamp_duty_value": str(rate_data.stamp_duty_value),
        "transfer_duty_pct": str(rate_data.transfer_duty_pct or 0),
        "reg_fee_type": rate_data.reg_fee_type,
        "reg_fee_value": str(rate_data.reg_fee_value),
        "effective_from": str(rate_data.effective_from),
        "effective_to": str(rate_data.effective_to) if rate_data.effective_to else None,
        "authority_citation": rate_data.authority_citation,
        "verification_status": rate_data.verification_status,
        "blockers": _rate_approval_blockers(rate),
        "reviewed_fingerprint": _rate_fingerprint(rate),
    }


def _require_bulk_admin_token(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> AuthUser:
    """Bulk approvals always require ADMIN_API_TOKEN configured and ADMIN authentication."""
    if not ADMIN_API_TOKEN:
        raise HTTPException(status_code=503, detail="Bulk approval is disabled until ADMIN_API_TOKEN is configured")
    return require_admin_user(authorization=authorization, x_admin_token=x_admin_token)


@router.post("/rates/bulk-approval-preview")
def admin_bulk_approval_preview(
    req: BulkRatePreviewRequest,
    session: Session = Depends(get_session),
    _: None = Depends(_require_bulk_admin_token),
):
    """Return a read-only, fingerprinted review packet for pending runtime rates."""
    if len(set(req.rate_ids)) != len(req.rate_ids):
        raise HTTPException(status_code=422, detail="rate_ids must not contain duplicates")
    rows = session.query(DutyRate).filter(DutyRate.id.in_(req.rate_ids)).all()
    by_id: dict[int, DutyRate] = {}
    for row in rows:
        by_id[int(cast(Any, row).id)] = row
    missing = [rate_id for rate_id in req.rate_ids if rate_id not in by_id]
    if missing:
        raise HTTPException(status_code=404, detail={"missing_rate_ids": missing})

    return {
        "status": "REVIEW_PREVIEW_ONLY",
        "rows": [_bulk_preview_rate(rate_id, by_id[rate_id]) for rate_id in req.rate_ids],
        "note": "Preview only. A human reviewer must verify each source and submit an approval attestation.",
    }


@router.post("/rates/bulk-approve")
def admin_bulk_approve_rates(
    req: BulkRateApprovalRequest,
    session: Session = Depends(get_session),
    _: None = Depends(_require_bulk_admin_token),
):
    """Atomically approve reviewed pending rows; reject any stale, incomplete, or overlapping batch."""
    rate_ids = [item.rate_id for item in req.items]
    if len(set(rate_ids)) != len(rate_ids):
        raise HTTPException(status_code=422, detail="items must not contain duplicate rate_id values")
    rows = session.query(DutyRate).filter(DutyRate.id.in_(rate_ids)).all()
    by_id: dict[int, DutyRate] = {}
    for row in rows:
        by_id[int(cast(Any, row).id)] = row
    missing = [rate_id for rate_id in rate_ids if rate_id not in by_id]
    if missing:
        raise HTTPException(status_code=404, detail={"missing_rate_ids": missing})

    blockers = {}
    for item in req.items:
        rate = by_id[item.rate_id]
        row_blockers = _rate_approval_blockers(rate)
        if _rate_fingerprint(rate) != item.reviewed_fingerprint:
            row_blockers.append("rate changed after review preview; regenerate the preview")
        if row_blockers:
            blockers[item.rate_id] = row_blockers
    if blockers:
        raise HTTPException(status_code=409, detail={"blocked_rates": blockers})

    # Refuse overlapping windows; the batch action never silently changes prior approvals.
    selected_ids = set(rate_ids)
    proposed = [cast(Any, rate) for rate in by_id.values()]
    for rate in proposed:
        proposed_end = rate.effective_to or date.max
        overlaps = session.query(DutyRate).filter(
            DutyRate.id.notin_(selected_ids),
            DutyRate.instrument_code == rate.instrument_code,
            DutyRate.area_type == rate.area_type,
            DutyRate.property_subtype == rate.property_subtype,
            DutyRate.verification_status == "VERIFIED",
            DutyRate.effective_from <= proposed_end,
            or_(DutyRate.effective_to.is_(None), DutyRate.effective_to >= rate.effective_from),
        ).first()
        if overlaps:
            raise HTTPException(
                status_code=409,
                detail={"rate_id": rate.id, "message": "Overlaps an already verified rate; resolve the dates first."},
            )

    for index, rate in enumerate(proposed):
        rate_start = rate.effective_from
        rate_end = rate.effective_to or date.max
        for other in proposed[index + 1:]:
            if (
                rate.instrument_code == other.instrument_code
                and rate.area_type == other.area_type
                and rate.property_subtype == other.property_subtype
                and rate_start <= (other.effective_to or date.max)
                and other.effective_from <= rate_end
            ):
                raise HTTPException(
                    status_code=409,
                    detail={"rate_ids": [rate.id, other.id], "message": "The batch contains overlapping date windows."},
                )

    approved_on = date.today().isoformat()
    for item in req.items:
        rate = cast(Any, by_id[item.rate_id])
        rate.verification_status = "VERIFIED"
        rate.notes = (rate.notes or "") + (
            f" [Bulk-reviewed by {req.reviewed_by} on {approved_on}; "
            f"source {item.source_document}, page/reference {item.page_reference}; "
            f"reviewed fingerprint {item.reviewed_fingerprint}]"
        )
        session.add(AdminAuditLog(
            action="BULK_APPROVE_RATE",
            target_type="DutyRate",
            target_id=rate.id,
            instrument_code=rate.instrument_code,
            reviewed_by=req.reviewed_by,
            details=f"source={item.source_document}; page={item.page_reference}",
        ))
    session.commit()
    return {
        "status": "APPROVED",
        "reviewed_by": req.reviewed_by,
        "approved_on": approved_on,
        "approved_count": len(req.items),
        "rate_ids": rate_ids,
        "note": "Approval records the reviewer attestation; it does not independently validate the cited law.",
    }


@router.get("/rates")
def admin_list_rates(
    instrument_code: Optional[str] = None,
    area_type: Optional[str] = None,
    verification_status: Optional[str] = None,
    session: Session = Depends(get_session),
    _: AuthUser = Depends(require_admin_token),
):
    """Query temporal rate schedules."""
    q = session.query(DutyRate)
    if instrument_code:
        q = q.filter(DutyRate.instrument_code == instrument_code)
    if area_type:
        q = q.filter(DutyRate.area_type == area_type)
    if verification_status:
        q = q.filter(DutyRate.verification_status == verification_status)
    rates = q.order_by(DutyRate.instrument_code, DutyRate.effective_from.desc()).all()
    return [
        {
            "id": r.id,
            "instrument_code": r.instrument_code,
            "article_ref": r.article_ref,
            "area_type": r.area_type,
            "property_subtype": r.property_subtype,
            "calc_basis": r.calc_basis,
            "stamp_duty_type": r.stamp_duty_type,
            "stamp_duty_value": float(r.stamp_duty_value),
            "transfer_duty_value": float(r.transfer_duty_pct or 0),
            "reg_fee_type": r.reg_fee_type,
            "reg_fee_value": float(r.reg_fee_value),
            "effective_from": str(r.effective_from),
            "effective_to": str(r.effective_to) if r.effective_to else None,
            "authority_citation": r.authority_citation,
            "verification_status": r.verification_status,
            "notes": r.notes,
        }
        for r in rates
    ]


@router.get("/governance-audit")
def admin_get_governance_audit(
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: AuthUser = Depends(require_admin_token),
):
    """Retrieve admin governance audit logs (rate approvals and policy updates)."""
    rows = session.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).limit(limit).all()
    return [
        {
            "id": row.id,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "instrument_code": row.instrument_code,
            "reviewed_by": row.reviewed_by,
            "details": row.details,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.get("/feedback")
def admin_get_pilot_feedback(
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: AuthUser = Depends(require_admin_token),
):
    """Retrieve officer pilot feedback submissions."""
    rows = session.query(PilotFeedback).order_by(PilotFeedback.created_at.desc()).limit(limit).all()
    return [
        {
            "id": row.id,
            "user_role": row.user_role,
            "username": row.username,
            "query_text": row.query_text,
            "response_text": row.response_text,
            "rating": row.rating,
            "correction_note": row.correction_note,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.post("/prohibited")
def admin_add_prohibited_property(
    req: NewProhibitedRequest,
    session: Session = Depends(get_session),
    _: None = Depends(require_admin_token),
):
    """Add a survey number to the Section 22-A prohibited register."""
    prop = ProhibitedProperty(
        district=req.district.upper().strip(),
        mandal=req.mandal.upper().strip(),
        village=req.village.upper().strip(),
        survey_number=req.survey_number.strip(),
        subdivision=req.subdivision,
        prohibition_category=req.prohibition_category,
        prohibition_reason=req.prohibition_reason.upper(),
        notified_authority=req.notified_authority,
        gazette_notification=req.gazette_notification,
        remarks=req.remarks,
    )
    session.add(prop)
    session.commit()
    session.refresh(prop)
    return {"status": "REGISTERED", "id": prop.id, "survey_number": prop.survey_number, "category": prop.prohibition_category}


@router.get("/audit-logs")
def admin_get_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: None = Depends(require_admin_token),
):
    """Retrieve immutable SRO calculation check-slips and audit trail."""
    slips = session.query(CardCheckSlipRecord).order_by(CardCheckSlipRecord.created_at.desc()).limit(limit).all()
    return [
        {
            "id": s.id,
            "reference_no": s.reference_no,
            "verification_hash": s.verification_hash,
            "instrument_code": s.instrument_code,
            "area_type": s.area_type,
            "chargeable_value": float(s.chargeable_value),
            "total_payable": float(s.total_payable),
            "execution_date": str(s.execution_date),
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "client_ip": s.client_ip,
        }
        for s in slips
    ]


class Stage6ImportApproveRequest(BaseModel):
    reviewed_by: str = Field(..., min_length=2)
    attestation: Literal[
        "I reviewed every listed rate against its cited authoritative source and approve its rate, dates, scope, calculation basis, and caps."
    ]
    codes: Optional[List[str]] = None


@router.get("/stage6/queue")
def admin_stage6_queue(
    only_pending: bool = Query(False),
    session: Session = Depends(get_session),
    _: None = Depends(require_admin_token),
):
    """Inspect Stage 6 staged_deed_rates paired with runtime verification status."""
    from backend.app.db.stage6_bridge import list_stage6_queue

    return list_stage6_queue(session, only_pending=only_pending)


@router.post("/stage6/import-approve")
def admin_stage6_import_approve(
    req: Stage6ImportApproveRequest,
    session: Session = Depends(get_session),
    _: None = Depends(require_admin_token),
):
    """Promote Stage 6 staged_deed_rates into verified runtime DutyRate records."""
    from backend.app.db.stage6_bridge import import_approve_stage6_rates

    return import_approve_stage6_rates(
        session,
        reviewed_by=req.reviewed_by,
        attestation=req.attestation,
        codes=req.codes,
    )
