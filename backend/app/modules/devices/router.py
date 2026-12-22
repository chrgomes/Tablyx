import secrets
import uuid
from datetime import datetime

from fastapi import APIRouter, Cookie, Depends, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.permissions import P
from app.core.schemas import Schema, Stamped
from app.core.security import create_jwt, sha256_hex
from app.models import Device, Location, Restaurant
from app.models.enums import DeviceCategory, DeviceRole, DeviceStatus
from app.modules.auth.router import device_from_cookie
from app.modules.auth.service import DEVICE_COOKIE, now
from app.modules.common import apply_patch, get_or_404
from app.modules.offline import service as offline
from app.modules.platform.entitlements import check_limit

router = APIRouter(tags=["devices"])


class Capabilities(Schema):
    category: DeviceCategory = DeviceCategory.UNKNOWN
    os_name: str | None = Field(default=None, max_length=60)
    os_version: str | None = Field(default=None, max_length=60)
    browser_name: str | None = Field(default=None, max_length=60)
    browser_version: str | None = Field(default=None, max_length=60)
    app_version: str | None = Field(default=None, max_length=40)
    user_agent: str | None = Field(default=None, max_length=500)
    is_native_shell: bool = False
    # Browsers cannot accept card payments over NFC; these are reported by the native shell
    # (Stripe Terminal SDK, Phase 2). A plain browser reports false.
    nfc_available: bool = False
    payment_sdk_available: bool = False
    reader_compatible: bool = False
    printer_compatible: bool = False


class RegisterDeviceIn(Schema):
    name: str = Field(min_length=1, max_length=100)
    location_id: uuid.UUID
    role: DeviceRole = DeviceRole.POS
    capabilities: Capabilities = Capabilities()


class DevicePatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    location_id: uuid.UUID | None = None
    status: DeviceStatus | None = None
    offline_enabled: bool | None = None  # this tablet may sell cash orders offline (one per location)
    paired_pos_id: uuid.UUID | None = None  # a customer display: the POS terminal whose order it shows
    unpair: bool | None = None  # set true to clear paired_pos_id


class DeviceOut(Stamped, Capabilities):
    name: str
    location_id: uuid.UUID
    role: DeviceRole
    status: DeviceStatus
    default_reader_id: uuid.UUID | None = None
    offline_enabled: bool = False
    paired_pos_id: uuid.UUID | None = None
    last_seen_at: datetime | None
    registered_by_employee_id: uuid.UUID | None


class DeviceLocationOut(Schema):
    """What the POS needs to know about how its location works (quick service)."""
    business_type: str
    counter_mode: bool
    fire_after_payment: bool
    ask_customer_name: bool
    show_floor: bool
    offline_cash: bool = False
    truck_stops: bool = False


class CurrentDeviceOut(Schema):
    device: DeviceOut
    location_name: str
    location: DeviceLocationOut
    restaurant_name: str
    tenant_id: uuid.UUID


def _set_device_cookie(response: Response, device: Device) -> None:
    s = get_settings()
    jti = secrets.token_hex(16)
    device.token_hash = sha256_hex(jti)
    token, _ = create_jwt({"tid": device.tenant_id, "dev": device.id, "jti": jti}, s.device_token_days * 1440, "device")
    response.set_cookie(DEVICE_COOKIE, token, max_age=s.device_token_days * 86400, httponly=True,
                        secure=s.cookie_secure, samesite="strict", path=s.api_prefix)


@router.post("/devices/register", response_model=DeviceOut, status_code=201)
def register_device(body: RegisterDeviceIn, response: Response, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    """Register the calling browser/terminal. Must be done by a manager signed in on the device itself;
    the terminal credential is returned as an HttpOnly cookie and never exposed to scripts."""
    if ctx.principal.scope != "admin":
        raise AppError("Sign in with email and password to register a terminal", code="admin_only")
    ctx.principal.require_location(body.location_id)
    loc = get_or_404(ctx.db, Location, body.location_id, "Location")
    check_limit(ctx.db, ctx.tenant_id, "devices")
    # the first POS tablet at a location that sells offline becomes its offline tablet (changeable in Devices)
    first_offline = (body.role == DeviceRole.POS and loc.offline_cash and loc.counter_mode and ctx.db.scalar(
        select(Device.id).where(Device.location_id == loc.id, Device.offline_enabled.is_(True))) is None)
    d = Device(name=body.name, location_id=body.location_id, role=body.role, status=DeviceStatus.ACTIVE,
               registered_by_employee_id=ctx.principal.employee_id, last_seen_at=now(),
               offline_enabled=first_offline, **body.capabilities.model_dump())
    ctx.db.add(d)
    ctx.db.flush()
    _set_device_cookie(response, d)
    audit(ctx, "device.registered", entity_type="device", entity_id=d.id, location_id=d.location_id,
          data={"name": d.name, "category": d.category})
    ctx.db.commit()
    return d


@router.get("/devices", response_model=list[DeviceOut])
def list_devices(location_id: uuid.UUID | None = None, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    q = select(Device).order_by(Device.name)
    if location_id:
        q = q.where(Device.location_id == location_id)
    return [d for d in ctx.db.scalars(q) if ctx.principal.can_access_location(d.location_id)]


@router.get("/devices/current", response_model=CurrentDeviceOut)
def current_device(db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)):
    """Lets a terminal discover its own registration (the cookie is not readable by scripts)."""
    d = device_from_cookie(db, pos_device)
    loc = db.get(Location, d.location_id)
    rest = db.get(Restaurant, loc.restaurant_id)
    return CurrentDeviceOut(device=DeviceOut.model_validate(d), location_name=loc.name, restaurant_name=rest.name,
                            tenant_id=d.tenant_id, location=DeviceLocationOut.model_validate(loc, from_attributes=True))


@router.post("/devices/current/heartbeat", response_model=DeviceOut)
def heartbeat(body: Capabilities, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)):
    d = device_from_cookie(db, pos_device)
    for k, v in body.model_dump().items():
        setattr(d, k, v)
    d.last_seen_at = now()
    db.commit()
    return d


@router.post("/devices/current/forget", status_code=204)
def forget_current(response: Response):
    """Remove the terminal credential from this browser (does not revoke it server-side)."""
    response.delete_cookie(DEVICE_COOKIE, path=get_settings().api_prefix)


@router.get("/devices/{device_id}", response_model=DeviceOut)
def get_device(device_id: uuid.UUID, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    d = get_or_404(ctx.db, Device, device_id, "Device")
    ctx.principal.require_location(d.location_id)
    return d


@router.patch("/devices/{device_id}", response_model=DeviceOut)
def patch_device(device_id: uuid.UUID, body: DevicePatch, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    d = get_or_404(ctx.db, Device, device_id, "Device")
    ctx.principal.require_location(d.location_id)
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if d.status == DeviceStatus.REVOKED:
        raise AppError("A revoked device must be registered again", code="device_revoked")
    if data.get("status") == DeviceStatus.REVOKED:
        raise AppError("Use the revoke action", code="use_revoke")
    if "location_id" in data:
        ctx.principal.require_location(data["location_id"])
        get_or_404(ctx.db, Location, data["location_id"], "Location")
        if data["location_id"] != d.location_id:
            data.setdefault("offline_enabled", False)  # the offline tablet is chosen again at the new location
    if data.pop("unpair", None):
        data["paired_pos_id"] = None
        d.paired_pos_id = None
    if data.get("paired_pos_id"):
        pos = ctx.db.get(Device, data["paired_pos_id"])
        if d.role != DeviceRole.CUSTOMER_DISPLAY:
            raise AppError("Only a customer display is paired with a POS terminal", code="wrong_device_role")
        if (pos is None or pos.role != DeviceRole.POS or pos.status == DeviceStatus.REVOKED
                or pos.location_id != data.get("location_id", d.location_id)):
            raise AppError("Choose a POS terminal at the same location", code="invalid_pos")
    elif "location_id" in data and data["location_id"] != d.location_id:
        data["paired_pos_id"] = None  # a display moved elsewhere is paired again there
        d.paired_pos_id = None
    if data.get("offline_enabled"):
        if d.role != DeviceRole.POS:
            raise AppError("Only a POS terminal can sell offline", code="wrong_device_role")
        loc_id = data.get("location_id", d.location_id)
        for other in ctx.db.scalars(select(Device).where(Device.location_id == loc_id, Device.id != d.id,
                                                         Device.offline_enabled.is_(True))):
            other.offline_enabled = False  # one offline tablet per location
            offline.revoke_kits(ctx.db, other.id)
            audit(ctx, "device.updated", entity_type="device", entity_id=other.id, location_id=loc_id,
                  data={"offline_enabled": [True, False]})
        ctx.db.flush()
    changes = apply_patch(d, data)
    if "offline_enabled" in changes and not d.offline_enabled:
        offline.revoke_kits(ctx.db, d.id)
    audit(ctx, "device.updated", entity_type="device", entity_id=d.id, location_id=d.location_id, data=changes)
    ctx.db.commit()
    return d


@router.post("/devices/{device_id}/revoke", response_model=DeviceOut)
def revoke_device(device_id: uuid.UUID, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    d = get_or_404(ctx.db, Device, device_id, "Device")
    ctx.principal.require_location(d.location_id)
    d.status = DeviceStatus.REVOKED
    d.token_hash = None
    d.offline_enabled = False
    offline.revoke_kits(ctx.db, d.id)
    audit(ctx, "device.revoked", entity_type="device", entity_id=d.id, location_id=d.location_id)
    ctx.db.commit()
    return d


