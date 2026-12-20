"""Platform staff sign-in: email and password, then a code from an authenticator app (required for every account).

Tokens carry ``typ: platform`` and are refused by restaurant APIs (which accept only ``typ: access``); restaurant
tokens are refused here. A token lives for the idle timeout and is renewed while the portal is in use. Changing the
password, resetting two-step sign-in or signing out bumps ``session_epoch``, which ends every session of that user.
"""
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
import segno
from fastapi import APIRouter, Depends, Request
from pydantic import EmailStr, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import client_ip
from app.core.errors import AppError, Forbidden, Unauthorized
from app.core.ratelimit import RateLimiter
from app.core.schemas import Schema
from app.core.security import (
    create_jwt,
    decode_jwt,
    hash_password,
    sha256_hex,
    verify_password,
)
from app.models import PlatformAuditLog, PlatformUser
from app.modules.platform import totp

ROLES = ("owner", "support", "billing")
# platform permission -> roles that hold it
PERMS: dict[str, tuple[str, ...]] = {
    "tenants.view": ROLES,
    "tenants.notes": ROLES,
    "tenants.plan": ("owner", "billing"),  # change plan, overrides
    "tenants.status": ("owner",),  # suspend, reactivate, onboard
    "plans.manage": ("owner", "billing"),
    "staff.manage": ("owner",),
    "audit.view": ("owner",),
    "invites.manage": ("owner", "support"),  # beta tester invites (8a.1)
    "billing.manage": ("owner", "billing"),  # invoices, mark paid, trials, Stripe plan sync (8b)
    "support.access": ("owner", "support"),  # open a tenant read-only under the restaurant's grant (8c)
    "reports.view": ("owner", "billing"),  # usage and revenue reports, CSV exports (8c)
}
CHALLENGE_MINUTES = 5
RECOVERY_CODES = 10

platform_login_limiter = RateLimiter(limit=10, window_seconds=60)
Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]


@dataclass
class PlatformCtx:
    db: Session
    user: PlatformUser
    ip: str | None

    def has(self, perm: str) -> bool:
        return self.user.role in PERMS[perm]

    def audit(self, action: str, *, tenant_id: uuid.UUID | None = None, reason: str | None = None,
              data: dict | None = None) -> None:
        record(self.db, action, actor=self.user, tenant_id=tenant_id, reason=reason, data=data, ip=self.ip)
        self.db.flush()  # no autoflush: a response built after this should already show the entry


def record(db: Session, action: str, *, actor: PlatformUser | None = None, tenant_id: uuid.UUID | None = None,
           reason: str | None = None, data: dict | None = None, ip: str | None = None,
           actor_name: str | None = None) -> None:
    db.add(PlatformAuditLog(actor_id=actor.id if actor else None,
                            actor_name=actor.name if actor else actor_name or "command line",
                            tenant_id=tenant_id, action=action, reason=reason, data=data, ip_address=ip))


def now() -> datetime:
    return datetime.now(UTC)


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthorized("Authentication required")
    return token


def get_platform_ctx(request: Request, db: Session = Depends(get_db)) -> PlatformCtx:
    try:
        claims = decode_jwt(_bearer(request), "platform")
        user_id = uuid.UUID(claims["sub"])
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Session expired", code="token_expired") from None
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("Invalid credentials") from None
    user = db.get(PlatformUser, user_id)
    if user is None or not user.is_active or user.session_epoch != claims.get("ep"):
        raise Unauthorized("Session ended", code="session_ended")
    return PlatformCtx(db=db, user=user, ip=client_ip(request))


def platform(*perms: str):
    def _dep(ctx: PlatformCtx = Depends(get_platform_ctx)) -> PlatformCtx:
        for p in perms:
            if not ctx.has(p):
                raise Forbidden(f"Your platform role cannot do this ({p})", code="permission_denied",
                                details={"permission": p})
        return ctx

    return _dep


def issue(user: PlatformUser) -> tuple[str, datetime]:
    return create_jwt({"sub": user.id, "ep": user.session_epoch, "role": user.role},
                      get_settings().platform_session_minutes, "platform")


def _challenge(user: PlatformUser, stage: str) -> str:
    token, _ = create_jwt({"sub": user.id, "ep": user.session_epoch, "stage": stage}, CHALLENGE_MINUTES,
                          "platform_challenge")
    return token


def _from_challenge(db: Session, token: str, stage: str) -> PlatformUser:
    try:
        claims = decode_jwt(token, "platform_challenge")
        user = db.get(PlatformUser, uuid.UUID(claims["sub"]), with_for_update=True)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("Sign in again", code="challenge_expired") from None
    if user is None or not user.is_active or claims.get("stage") != stage or claims.get("ep") != user.session_epoch:
        raise Unauthorized("Sign in again", code="challenge_expired")
    _check_lock(user)
    return user


def _check_lock(user: PlatformUser) -> None:
    if user.locked_until and user.locked_until > now():
        raise Unauthorized("Account temporarily locked after failed attempts", code="account_locked")


def _failed(db: Session, user: PlatformUser, ip: str | None, what: str) -> None:
    s = get_settings()
    user.failed_login_count += 1
    if user.failed_login_count >= s.login_max_failures:
        user.locked_until = now() + timedelta(minutes=s.login_lockout_minutes)
        user.failed_login_count = 0
    record(db, f"platform.{what}_failed", actor=user, ip=ip)
    db.commit()


def new_recovery_codes() -> tuple[list[str], list[str]]:
    codes = [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(RECOVERY_CODES)]
    return codes, [sha256_hex(c) for c in codes]


# ---------------- schemas ----------------
class LoginIn(Schema):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class LoginOut(Schema):
    status: Literal["code_required", "setup_required"]
    challenge_token: str
    otpauth_uri: str | None = None  # setup only: for the authenticator app
    qr_image: str | None = None  # setup only: the QR code as an SVG data URI, for an <img>
    secret: str | None = None  # setup only: to type in when the QR code cannot be scanned


class CodeIn(Schema):
    challenge_token: str
    code: Annotated[str, StringConstraints(min_length=6, max_length=20)]


class SessionOut(Schema):
    access_token: str
    expires_at: datetime
    scope: Literal["platform"] = "platform"
    recovery_codes: list[str] | None = None  # shown once, after setup


class MeOut(Schema):
    id: uuid.UUID
    email: str
    name: str
    role: str
    permissions: list[str]


class PasswordIn(Schema):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    new_password: Password


router = APIRouter(prefix="/platform/auth", tags=["platform"])


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    """Step 1: password. Returns a short-lived challenge for the authenticator code (or for its first setup)."""
    ip = client_ip(request)
    platform_login_limiter.hit(f"{ip}:{body.email.lower()}")
    user = db.scalar(select(PlatformUser).where(func.lower(PlatformUser.email) == body.email.lower())
                     .with_for_update())
    if user is None:
        verify_password(body.password, None)  # equalise timing
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    _check_lock(user)
    if not verify_password(body.password, user.password_hash):
        _failed(db, user, ip, "login")
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if not user.is_active:
        raise Unauthorized("Account is not active", code="account_inactive")
    if user.totp_confirmed_at is None:
        if not crypto.available():
            raise AppError("This server has no data encryption key (POS_DATA_ENCRYPTION_KEY), so two-step sign-in "
                           "cannot be set up", code="encryption_unavailable")
        secret = totp.new_secret()
        user.totp_secret_enc = crypto.encrypt_json({"s": secret})
        db.commit()
        uri = totp.otpauth_uri(secret, user.email)
        return LoginOut(status="setup_required", challenge_token=_challenge(user, "setup"), otpauth_uri=uri,
                        qr_image=segno.make(uri, error="m").svg_data_uri(scale=5, border=2), secret=secret)
    db.commit()
    return LoginOut(status="code_required", challenge_token=_challenge(user, "code"))


def _secret(user: PlatformUser) -> str:
    return crypto.decrypt_json(user.totp_secret_enc)["s"]


def _signed_in(db: Session, user: PlatformUser, ip: str | None, action: str, **extra) -> SessionOut:  # noqa: ANN003
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now()
    record(db, action, actor=user, ip=ip)
    db.commit()
    token, exp = issue(user)
    return SessionOut(access_token=token, expires_at=exp, **extra)


@router.post("/setup", response_model=SessionOut)
def setup(body: CodeIn, request: Request, db: Session = Depends(get_db)):
    """Step 2 on first sign-in: confirm the authenticator app. Returns one-time recovery codes, shown only now."""
    user = _from_challenge(db, body.challenge_token, "setup")
    step = totp.verify(_secret(user), body.code, None)
    if step is None:
        _failed(db, user, client_ip(request), "totp")
        raise Unauthorized("That code is not right; check the time on your phone and try again", code="invalid_code")
    codes, hashes = new_recovery_codes()
    user.totp_confirmed_at, user.totp_last_step, user.recovery_codes = now(), step, hashes
    return _signed_in(db, user, client_ip(request), "platform.totp_enrolled", recovery_codes=codes)


@router.post("/verify", response_model=SessionOut)
def verify(body: CodeIn, request: Request, db: Session = Depends(get_db)):
    """Step 2: the authenticator code (each code works once)."""
    user = _from_challenge(db, body.challenge_token, "code")
    step = totp.verify(_secret(user), body.code, user.totp_last_step)
    if step is None:
        _failed(db, user, client_ip(request), "totp")
        raise Unauthorized("That code is not right or was already used", code="invalid_code")
    user.totp_last_step = step
    return _signed_in(db, user, client_ip(request), "platform.signed_in")


@router.post("/recover", response_model=SessionOut)
def recover(body: CodeIn, request: Request, db: Session = Depends(get_db)):
    """Step 2 without the phone: a one-time recovery code, used up once accepted."""
    user = _from_challenge(db, body.challenge_token, "code")
    h = sha256_hex(body.code.strip().lower())
    if h not in (user.recovery_codes or []):
        _failed(db, user, client_ip(request), "recovery")
        raise Unauthorized("That recovery code is not valid", code="invalid_code")
    user.recovery_codes = [c for c in user.recovery_codes if c != h]
    return _signed_in(db, user, client_ip(request), "platform.signed_in_recovery_code",
                      recovery_codes=None)


@router.post("/refresh", response_model=SessionOut)
def refresh(ctx: PlatformCtx = Depends(get_platform_ctx)):
    """Renew the session while the portal is in use (it ends after the idle timeout otherwise)."""
    token, exp = issue(ctx.user)
    return SessionOut(access_token=token, expires_at=exp)


@router.post("/logout", status_code=204)
def logout(ctx: PlatformCtx = Depends(get_platform_ctx)):
    """Signs this user out everywhere."""
    ctx.user.session_epoch += 1
    ctx.audit("platform.signed_out")
    ctx.db.commit()


@router.get("/me", response_model=MeOut)
def me(ctx: PlatformCtx = Depends(get_platform_ctx)):
    u = ctx.user
    return MeOut(id=u.id, email=u.email, name=u.name, role=u.role,
                 permissions=sorted(p for p, roles in PERMS.items() if u.role in roles))


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, ctx: PlatformCtx = Depends(get_platform_ctx)):
    if not verify_password(body.current_password, ctx.user.password_hash):
        raise Unauthorized("The current password is not right", code="invalid_credentials")
    ctx.user.password_hash = hash_password(body.new_password)
    ctx.user.session_epoch += 1  # signs out every session
    ctx.audit("platform.password_changed")
    ctx.db.commit()
