"""Customer accounts in the ordering portal: sign-up, sign-in (password, Argon2id) and bearer tokens. An
account belongs to one restaurant company (tenant) and works at all of its locations."""
import uuid
from datetime import timedelta

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import Conflict, Unauthorized
from app.core.ratelimit import RateLimiter
from app.core.security import create_jwt, decode_jwt, hash_password, verify_password
from app.models import Customer

TOKEN_DAYS = 30
MAX_FAILURES, LOCK_MINUTES = 8, 15
login_limiter = RateLimiter(limit=10, window_seconds=300)


def token_for(c: Customer):  # noqa: ANN201
    return create_jwt({"sub": c.id, "tid": c.tenant_id, "ver": c.token_version}, TOKEN_DAYS * 24 * 60, "customer")


def register(db: Session, *, email: str, password: str, **fields) -> Customer:
    """Create an online account. A profile staff created for this email (no password yet) becomes the account:
    the customer keeps their visits and stamps. Online order history only lists orders placed online after
    sign-up, so claiming a profile by its email does not reveal earlier orders."""
    from app.modules.customers import service as crm

    email = email.strip().lower()
    opt_in = fields.pop("marketing_opt_in", False)
    c = db.scalar(select(Customer).where(Customer.email == email).with_for_update())
    if c is not None and c.password_hash is not None:
        raise Conflict("An account with this email already exists; sign in instead", code="email_taken")
    if c is None:
        c = Customer(email=email, source="online", **fields)
        db.add(c)
    else:
        for k, v in fields.items():
            if v and not getattr(c, k, None):
                setattr(c, k, v)
    c.password_hash, c.account_created_at = hash_password(password), utcnow()
    if opt_in:
        crm.set_consent(c, True, "online_signup")
    db.flush()
    return c


def login(db: Session, *, email: str, password: str, ip: str | None) -> Customer:
    email = email.strip().lower()
    login_limiter.hit(f"{ip}:{email}")
    c = db.scalar(select(Customer).where(Customer.email == email))
    now = utcnow()
    if c is not None and c.locked_until and c.locked_until > now:
        raise Unauthorized("Too many attempts; try again in a few minutes", code="account_locked")
    if c is None or not c.is_active or not verify_password(password, c.password_hash if c else None):
        if c is not None:
            c.failed_logins += 1
            if c.failed_logins >= MAX_FAILURES:
                c.locked_until, c.failed_logins = now + timedelta(minutes=LOCK_MINUTES), 0
            db.commit()
        raise Unauthorized("Email or password is incorrect", code="invalid_credentials")
    c.failed_logins, c.locked_until, c.last_login_at = 0, None, now
    return c


def from_token(db: Session, token: str, tenant_id: uuid.UUID) -> Customer:
    try:
        claims = decode_jwt(token, "customer")
        cid, tid = uuid.UUID(claims["sub"]), uuid.UUID(claims["tid"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("Please sign in again", code="customer_session_invalid") from None
    if tid != tenant_id:
        raise Unauthorized("Please sign in again", code="customer_session_invalid")
    c = db.get(Customer, cid)
    if c is None or not c.is_active or c.token_version != claims.get("ver"):
        raise Unauthorized("Please sign in again", code="customer_session_invalid")
    return c
