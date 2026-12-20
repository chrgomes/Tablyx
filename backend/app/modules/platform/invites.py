"""Beta tester invites (Phase 8a.1).

While ``signup_mode`` is ``invite`` (the default), the public sign-up needs a single-use invite link made in the
platform portal. An invite names a plan and a "free until" date; the tenant it creates is marked as a beta tester
(``tenants.beta_until``) so billing (8b) charges nothing before that date. Only the SHA-256 of the token is stored: the
link is shown once, when it is made. An invite can be tied to one email address, expires, and can be withdrawn.
"""
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import EmailStr, Field, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import client_ip
from app.core.errors import AppError, Forbidden, NotFound
from app.core.ratelimit import invite_lookup_limiter
from app.core.schemas import Schema
from app.core.security import sha256_hex
from app.models import BetaInvite, Plan, Tenant
from app.modules.platform.auth import PlatformCtx, platform, record

Status = Literal["pending", "used", "expired", "revoked"]
INVALID = "This invite link is not valid: it may have expired, been used already or been withdrawn"


def now() -> datetime:
    return datetime.now(UTC)


def status_of(inv: BetaInvite, at: datetime | None = None) -> Status:
    if inv.revoked_at:
        return "revoked"
    if inv.used_at:
        return "used"
    if inv.expires_at <= (at or now()):
        return "expired"
    return "pending"


def _find(db: Session, token: str, *, lock: bool = False) -> BetaInvite:
    q = select(BetaInvite).where(BetaInvite.token_hash == sha256_hex(token.strip()))
    inv = db.scalar(q.with_for_update() if lock else q)
    if inv is None or status_of(inv) != "pending":
        raise NotFound(INVALID, code="invite_invalid")
    return inv


def claim(db: Session, token: str, email: str) -> BetaInvite:
    """Lock a pending invite for a sign-up with this email. The caller marks it used after the tenant exists."""
    inv = _find(db, token, lock=True)
    if inv.email and inv.email.lower() != email.lower():
        raise Forbidden("This invite is for a different email address", code="invite_email_mismatch")
    return inv


def mark_used(db: Session, inv: BetaInvite, tenant: Tenant, ip: str | None) -> None:
    inv.used_at, inv.used_tenant_id = now(), tenant.id
    tenant.beta_until = inv.free_until
    record(db, "platform.invite_used", tenant_id=tenant.id, ip=ip, actor_name="invite link",
           data={"invite_id": str(inv.id), "plan": inv.plan_code, "free_until": inv.free_until.isoformat()})


# ======================= public: the sign-up page reads its invite =======================
public_router = APIRouter(prefix="/auth", tags=["auth"])


@public_router.get("/signup")
def signup_mode():
    """Whether anyone can sign up ("open") or only with a beta invite ("invite"), for the sign-up page."""
    return {"mode": get_settings().signup_mode}


@public_router.get("/invites/{token}")
def read_invite(token: Annotated[str, Path(max_length=100)], request: Request, db: Session = Depends(get_db)):
    """What the sign-up page shows for an invite link (and the email it is tied to, to fill in)."""
    invite_lookup_limiter.hit(client_ip(request) or "?")
    inv = _find(db, token)
    plan = db.get(Plan, inv.plan_code)
    return {"email": inv.email, "plan_code": plan.code, "plan_name": plan.name, "free_until": inv.free_until,
            "expires_at": inv.expires_at}


# ======================= platform portal =======================
router = APIRouter(prefix="/platform/invites", tags=["platform"])


class InviteIn(Schema):
    email: EmailStr | None = None
    note: str | None = Field(default=None, max_length=300)
    plan_code: str = "group"
    free_until: date
    valid_days: int = Field(default=14, ge=1, le=90)  # the link stops working after this many days

    @field_validator("free_until")
    @classmethod
    def _future(cls, v: date) -> date:
        if v <= date.today():
            raise ValueError("free_until must be in the future")
        if v > date.today() + timedelta(days=730):
            raise ValueError("free_until is more than two years away")
        return v


class RevokeIn(Schema):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]


def _out(inv: BetaInvite, names: dict[uuid.UUID, str]) -> dict:
    return {"id": inv.id, "email": inv.email, "note": inv.note, "plan_code": inv.plan_code,
            "free_until": inv.free_until, "expires_at": inv.expires_at, "status": status_of(inv),
            "created_at": inv.created_at, "created_by_name": inv.created_by_name, "used_at": inv.used_at,
            "used_tenant_id": inv.used_tenant_id, "used_tenant_name": names.get(inv.used_tenant_id),
            "revoked_at": inv.revoked_at, "revoke_reason": inv.revoke_reason}


def _tenant_names(db: Session) -> dict[uuid.UUID, str]:
    from app.modules.platform.router import _overview

    return {r.id: r.name for r in _overview(db)}


@router.get("")
def list_invites(status: Status | None = None, limit: int = Query(default=200, ge=1, le=500),
                 ctx: PlatformCtx = Depends(platform("invites.manage"))):
    rows = ctx.db.scalars(select(BetaInvite).order_by(BetaInvite.created_at.desc()).limit(limit)).all()
    names = _tenant_names(ctx.db)
    return [_out(i, names) for i in rows if status is None or status_of(i) == status]


@router.post("", status_code=201)
def create_invite(body: InviteIn, ctx: PlatformCtx = Depends(platform("invites.manage"))):
    """Make a single-use invite. The token comes back only here: the portal shows the link once."""
    plan = ctx.db.get(Plan, body.plan_code)
    if plan is None or not plan.is_active:
        raise AppError("Choose an active plan", code="plan_unavailable")
    token = secrets.token_urlsafe(24)
    inv = BetaInvite(token_hash=sha256_hex(token), email=body.email.lower() if body.email else None, note=body.note,
                     plan_code=plan.code, free_until=body.free_until,
                     expires_at=now() + timedelta(days=body.valid_days), created_by=ctx.user.id,
                     created_by_name=ctx.user.name)
    ctx.db.add(inv)
    ctx.db.flush()
    ctx.audit("platform.invite_created", data={"invite_id": str(inv.id), "email": inv.email, "plan": plan.code,
                                               "free_until": body.free_until.isoformat()})
    ctx.db.commit()
    return _out(inv, {}) | {"token": token}


@router.post("/{invite_id}/revoke")
def revoke_invite(invite_id: uuid.UUID, body: RevokeIn, ctx: PlatformCtx = Depends(platform("invites.manage"))):
    inv = ctx.db.get(BetaInvite, invite_id, with_for_update=True)
    if inv is None:
        raise NotFound("Invite not found")
    if status_of(inv) != "pending":
        raise AppError(f"This invite is already {status_of(inv)}", code="invite_not_pending")
    inv.revoked_at, inv.revoke_reason = now(), body.reason
    ctx.audit("platform.invite_revoked", reason=body.reason, data={"invite_id": str(inv.id)})
    ctx.db.commit()
    return _out(inv, {})
