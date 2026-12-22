import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Response

from app.core.deps import Ctx, require, require_pos
from app.core.permissions import P
from app.modules.stops import service as svc
from app.modules.stops.schemas import PosStopsOut, StartNowIn, StopIn, StopOut, StopPatch

router = APIRouter(tags=["truck stops"])
manage = require(P.LOCATIONS_MANAGE)
sell = require_pos(P.POS_ACCESS, P.ORDERS_CREATE)


@router.get("/locations/{location_id}/stops", response_model=list[StopOut])
def list_stops(location_id: uuid.UUID, start: datetime | None = None, end: datetime | None = None,
               ctx: Ctx = Depends(require(P.LOCATIONS_MANAGE))):
    """The truck's schedule: stops from two weeks ago to two months ahead (or between ``start`` and ``end``)."""
    return svc.listing(ctx, location_id, start, end)


@router.post("/locations/{location_id}/stops", response_model=StopOut, status_code=201)
def create_stop(location_id: uuid.UUID, body: StopIn, ctx: Ctx = Depends(manage)):
    stop = svc.create(ctx, location_id, body)
    ctx.db.commit()
    return svc.out(ctx.db, stop, with_orders=True)


@router.patch("/stops/{stop_id}", response_model=StopOut)
def patch_stop(stop_id: uuid.UUID, body: StopPatch, ctx: Ctx = Depends(manage)):
    stop = svc.update(ctx, stop_id, body)
    ctx.db.commit()
    return svc.out(ctx.db, stop, with_orders=True)


@router.post("/stops/{stop_id}/end", response_model=StopOut)
def end_stop(stop_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    stop, loc = svc._get(ctx, stop_id)
    svc.end(ctx, stop, loc)
    ctx.db.commit()
    return svc.out(ctx.db, stop, with_orders=True)


@router.delete("/stops/{stop_id}", status_code=204)
def delete_stop(stop_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    svc.delete(ctx, stop_id)
    ctx.db.commit()
    return Response(status_code=204)


@router.get("/pos/stops", response_model=PosStopsOut)
def pos_stops(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """The current stop, the next ones and the menus a stop can use, for the POS header."""
    return svc.pos_view(ctx)


@router.post("/pos/stops/start", response_model=StopOut)
def pos_start(body: StartNowIn, ctx: Ctx = Depends(sell)):
    stop = svc.start_now(ctx, body)
    ctx.db.commit()
    return svc.out(ctx.db, stop)


@router.post("/pos/stops/end", response_model=StopOut)
def pos_end(ctx: Ctx = Depends(sell)):
    stop = svc.end_current(ctx)
    ctx.db.commit()
    return svc.out(ctx.db, stop)
