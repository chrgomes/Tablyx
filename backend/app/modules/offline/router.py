import uuid

from fastapi import APIRouter, Cookie, Depends, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import Ctx, client_ip, require, require_pos
from app.core.errors import Forbidden
from app.core.permissions import P
from app.models.enums import DeviceRole
from app.modules.auth.router import device_from_cookie
from app.modules.offline import service as svc
from app.modules.offline.receipts import public_receipt
from app.modules.offline.schemas import KitIn, OfflineStatusOut, SyncIn, SyncOut

router = APIRouter(tags=["offline"])
public_router = APIRouter(prefix="/public", tags=["customer portal"])


@public_router.get("/receipts/{token}")
def receipt_by_code(token: str, db: Session = Depends(get_db)):
    """The receipt of a sale made offline, from the code in its QR receipt. Found once the sale has uploaded."""
    return public_receipt(db, token)


@router.post("/pos/offline/kit")
def offline_kit(body: KitIn, ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """Download (or refresh) this tablet's offline kit: menu, tax rates, who may sell, receipt details, kitchen
    printing and a block of order numbers. Valid for 72 hours. Only the location's offline tablet gets one."""
    return svc.issue_kit(ctx, body)


@router.post("/pos/offline/sync", response_model=SyncOut)
def offline_sync(body: SyncIn, request: Request, db: Session = Depends(get_db),
                 pos_device: str | None = Cookie(default=None)):
    """Upload sales and drawer counts made offline, in the order they happened. Authenticated by the tablet itself
    (its device cookie), so it can upload while the POS is locked. Sending the same events again is safe: each is
    saved once and reported as a duplicate after that."""
    device = device_from_cookie(db, pos_device)
    if device.role != DeviceRole.POS:
        raise Forbidden("This screen is not a POS terminal", code="wrong_device_role")
    return svc.sync(db, device, body, client_ip(request))


@router.get("/locations/{location_id}/offline", response_model=OfflineStatusOut)
def offline_status(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.DEVICES_MANAGE))):
    """The location's offline tablet: its current kit, and its recent uploads."""
    ctx.principal.require_location(location_id)
    return svc.status(ctx.db, location_id)
