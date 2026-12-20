"""Support access (Phase 8c): the restaurant lets Tablyx support look at its account, read-only, for a set time.

* The owner (or anyone given ``support.grant``) grants access for 1, 24 or 72 hours with an optional note, and can end
  it at any time. A new grant ends the one before it.
* A platform user with ``support.access`` starts a support session for a tenant that has an active grant and gets a
  support token: bound to that tenant, that grant and that platform user; at most an hour, never past the grant.
* Requests with a support token use the restaurant's own API under the tenant's row-level security, as a principal
  with the Owner's permissions except ``support.grant``. Only reads are allowed: any other method is refused, and the
  database transaction itself is read-only, so a GET that would write is refused too.
* Every view (API path, once per five minutes) is written to the tenant's audit log and to the platform audit log.
  The owner sees who looked, what and when on Settings -> Support access.
* Ending the grant, its expiry, or the platform user being deactivated or signed out ends the session at once.
"""
import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.audit import record as tenant_record
from app.core.config import get_settings
from app.core.db import SessionLocal, set_read_only, set_tenant
from app.core.deps import READ_METHODS, Ctx, Principal, require
from app.core.errors import Conflict, Forbidden, NotFound, Unauthorized
from app.core.permissions import ALL_PERMISSIONS, P
from app.core.schemas import Schema
from app.core.security import create_jwt, decode_jwt
from app.models import AuditLog, PlatformAuditLog, PlatformUser, SupportGrant, Tenant
from app.modules.platform.auth import PlatformCtx, platform, record

TOKEN_TYPE = "support"
SESSION_MINUTES = 60
VIEW_DEDUPE_SECONDS = 300
HOURS = (1, 24, 72)

router = APIRouter(tags=["support-access"])
portal = APIRouter(prefix="/platform/support", tags=["platform"])
granter = require(P.SUPPORT_GRANT)


def now() -> datetime:
    return datetime.now(UTC)


def is_active(g: SupportGrant | None, at: datetime | None = None) -> bool:
    return g is not None and g.ended_at is None and g.until > (at or now())


def active_grant(db: Session) -> SupportGrant | None:
    """The bound tenant's active grant, if any."""
    return db.scalar(select(SupportGrant).where(SupportGrant.ended_at.is_(None), SupportGrant.until > now())
                     .order_by(SupportGrant.created_at.desc()).limit(1))


def grant_out(g: SupportGrant | None) -> dict | None:
    if g is None:
        return None
    return {"id": g.id, "granted_by_name": g.granted_by_name, "hours": g.hours, "until": g.until, "note": g.note,
            "created_at": g.created_at, "ended_at": g.ended_at, "ended_by_name": g.ended_by_name,
            "active": is_active(g)}


# ======================= support token -> principal =======================
def _ended(message: str = "Support access has ended") -> Unauthorized:
    return Unauthorized(message, code="support_ended")


def load_principal(db: Session, token: str, method: str) -> Principal:
    """The principal for a support token; raises Unauthorized for any other token."""
    try:
        claims = decode_jwt(token, TOKEN_TYPE)
        tenant_id, grant_id, user_id = (uuid.UUID(claims[k]) for k in ("tid", "gid", "pid"))
    except jwt.ExpiredSignatureError:
        raise _ended("The support session has ended") from None
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("Invalid credentials") from None
    if method.upper() not in READ_METHODS:
        raise Forbidden("Support view is read-only: nothing can be changed", code="support_read_only")
    user = db.get(PlatformUser, user_id)
    if user is None or not user.is_active or user.session_epoch != claims.get("ep"):
        raise _ended("The support session has ended")
    set_tenant(db, tenant_id)
    grant = db.get(SupportGrant, grant_id)
    if grant is None or grant.tenant_id != tenant_id or not is_active(grant):
        raise _ended()
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise _ended()
    set_read_only(db)

    from app.modules.platform.entitlements import features_of, withheld

    features = features_of(db, tenant)
    perms = set(ALL_PERMISSIONS) - {P.SUPPORT_GRANT.value}
    blocked = {p: f for p, f in withheld(features).items() if p in perms}
    return Principal(
        tenant_id=tenant_id, employee_id=None, scope="support", permissions=frozenset(perms - set(blocked)),
        features=features, plan_withheld=blocked, all_locations=True, location_ids=frozenset(),
        support={"grant_id": str(grant.id), "until": grant.until.isoformat(), "staff_name": user.name,
                 "staff_id": str(user.id)},
    )


def record_view(principal: Principal, request: Request, ip: str | None) -> None:
    """Write the view to both audit logs, in a session of its own (the request's is read-only). Fails closed."""
    s = principal.support or {}
    path = request.url.path
    prefix = get_settings().api_prefix
    if path.startswith(prefix):
        path = path[len(prefix):] or "/"
    path = path[:300]
    page = request.headers.get("x-support-page", "")
    page = page[:200] if page.startswith("/admin") and all(c.isprintable() for c in page) else None
    grant_id = uuid.UUID(s["grant_id"])
    with SessionLocal() as db:
        set_tenant(db, principal.tenant_id)
        recent = db.scalar(select(AuditLog.id).where(
            AuditLog.action == "support.viewed", AuditLog.entity_id == grant_id,
            AuditLog.data["path"].astext == path,
            AuditLog.data["page"].astext == page if page else AuditLog.data["page"].astext.is_(None),
            AuditLog.created_at > now() - timedelta(seconds=VIEW_DEDUPE_SECONDS)).limit(1))
        if recent is not None:
            return
        data = {"path": path, "page": page, "staff": s.get("staff_name"), "grant": s["grant_id"]}
        tenant_record(db, "support.viewed", tenant_id=principal.tenant_id, entity_type="support_grant",
                      entity_id=grant_id, data=data, ip=ip)
        db.add(PlatformAuditLog(actor_id=uuid.UUID(s["staff_id"]), actor_name=s.get("staff_name"),
                                tenant_id=principal.tenant_id, action="support.viewed", data=data, ip_address=ip))
        db.commit()


# ======================= the restaurant's side =======================
class GrantIn(Schema):
    hours: Literal[1, 24, 72]
    note: str | None = Field(default=None, max_length=500)


def _who(ctx: Ctx) -> str:
    e = ctx.principal.employee
    return " ".join(filter(None, (e.first_name, e.last_name))) if e else "Unknown"


@router.get("/support-access")
def support_access(limit: int = Query(default=200, ge=1, le=500), ctx: Ctx = Depends(granter)):
    db = ctx.db
    grants = db.scalars(select(SupportGrant).order_by(SupportGrant.created_at.desc()).limit(20)).all()
    views = db.scalars(select(AuditLog).where(AuditLog.action.in_(
        ("support.viewed", "support.session_started"))).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return {
        "active": grant_out(next((g for g in grants if is_active(g)), None)),
        "grants": [grant_out(g) for g in grants],
        "views": _group_views(views),
        "hours_options": list(HOURS),
    }


def _group_views(rows: list[AuditLog]) -> list[dict]:
    """Newest first: each page support opened (as the admin app reported it) with the data it read there, and each
    session start. Reads without a page (another client) are listed one by one."""
    out: list[dict] = []
    for v in rows:
        d = v.data or {}
        key = (v.entity_id, d.get("page")) if v.action == "support.viewed" and d.get("page") else None
        last = out[-1] if out else None
        if key and last and last["_key"] == key:
            last["reads"].append(d.get("path"))
            last["first_at"] = v.created_at
            continue
        out.append({"_key": key, "id": v.id, "action": v.action, "grant_id": v.entity_id,
                    "page": d.get("page"), "path": d.get("path"), "staff": d.get("staff"),
                    "created_at": v.created_at, "first_at": v.created_at,
                    "reads": [d.get("path")] if v.action == "support.viewed" else []})
    for g in out:
        g.pop("_key")
        g["reads"] = sorted(set(filter(None, g["reads"])))
    return out


@router.post("/support-access", status_code=201)
def grant_access(body: GrantIn, ctx: Ctx = Depends(granter)):
    db, who = ctx.db, _who(ctx)
    for g in db.scalars(select(SupportGrant).where(SupportGrant.ended_at.is_(None)).with_for_update()).all():
        if is_active(g):  # a new grant replaces the one before it
            g.ended_at, g.ended_by_name = now(), who
    note = (body.note or "").strip() or None
    g = SupportGrant(tenant_id=ctx.tenant_id, granted_by=ctx.principal.employee_id, granted_by_name=who,
                     hours=body.hours, until=now() + timedelta(hours=body.hours), note=note)
    db.add(g)
    db.flush()
    data = {"hours": body.hours, "until": g.until.isoformat(), "note": note}
    audit(ctx, "support.granted", entity_type="support_grant", entity_id=g.id, data=data)
    record(db, "support.granted", tenant_id=ctx.tenant_id, actor_name=f"{who} (restaurant)", data=data, ip=ctx.ip)
    db.commit()
    return grant_out(g)


@router.post("/support-access/{grant_id}/end")
def end_access(grant_id: uuid.UUID, ctx: Ctx = Depends(granter)):
    db, who = ctx.db, _who(ctx)
    g = db.get(SupportGrant, grant_id, with_for_update=True)
    if g is None:
        raise NotFound("Grant not found")
    if not is_active(g):
        raise Conflict("This access has already ended", code="grant_ended")
    g.ended_at, g.ended_by_name = now(), who
    audit(ctx, "support.ended", entity_type="support_grant", entity_id=g.id)
    record(db, "support.ended", tenant_id=ctx.tenant_id, actor_name=f"{who} (restaurant)", data={"grant": str(g.id)},
           ip=ctx.ip)
    db.commit()
    return grant_out(g)


# ======================= the portal's side =======================
def _grant_row(r) -> dict:  # noqa: ANN001  (a platform_support_grants() row)
    d = dict(r._mapping)
    d["active"] = d["ended_at"] is None and d["until"] > now()
    return d


@portal.get("/grants")
def list_grants(active: bool = False, limit: int = Query(default=200, ge=1, le=500),
                ctx: PlatformCtx = Depends(platform("support.access"))):
    rows = [_grant_row(r) for r in ctx.db.execute(text("SELECT * FROM platform_support_grants(:n)"), {"n": limit})]
    ctx.db.rollback()
    return [r for r in rows if r["active"]] if active else rows


@portal.post("/{tenant_id}/session")
def start_session(tenant_id: uuid.UUID, ctx: PlatformCtx = Depends(platform("support.access"))):
    db = ctx.db
    set_tenant(db, tenant_id)
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFound("Tenant not found")
    grant = active_grant(db)
    if grant is None:
        raise Forbidden("The restaurant has not granted support access", code="no_support_grant")
    minutes = min(SESSION_MINUTES, (grant.until - now()).total_seconds() / 60)
    token, exp = create_jwt({"tid": tenant.id, "gid": grant.id, "pid": ctx.user.id, "ep": ctx.user.session_epoch},
                            minutes, TOKEN_TYPE)
    data = {"grant": str(grant.id), "staff": ctx.user.name, "expires_at": exp.isoformat()}
    tenant_record(db, "support.session_started", tenant_id=tenant.id, entity_type="support_grant",
                  entity_id=grant.id, data={**data, "path": None}, ip=ctx.ip)
    ctx.audit("support.session_started", tenant_id=tenant.id, data=data)
    db.commit()
    return {"token": token, "expires_at": exp, "minutes": math.floor(minutes),
            "tenant": {"id": tenant.id, "name": tenant.name}, "grant": grant_out(grant)}
