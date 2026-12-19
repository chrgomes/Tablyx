"""Analytics API (Phases 7a and 7b): the live Today dashboard, the KPI dashboard, sales, financial and operations
reports (kitchen, menu engineering, inventory, front of house, labour) and their exports, and a server's own
shift. Every figure comes from the one KPI engine (``kpis`` over ``facts``); access is checked here, per permission
and per location, before anything is read."""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.core.audit import audit
from app.core.deps import Ctx, require, require_pos
from app.core.permissions import P
from app.models.enums import OrderChannel
from app.modules.analytics import exports, kpis, operations, scheduled, service
from app.modules.analytics import today as live
from app.modules.analytics.business_day import COMPARISONS, PRESETS
from app.modules.analytics.targets import Layout

router = APIRouter(prefix="/analytics", tags=["analytics"])
view = require(P.ANALYTICS_VIEW)

Preset = Literal[PRESETS]  # type: ignore[valid-type]
Compare = Literal[COMPARISONS]  # type: ignore[valid-type]


def report_query(
    location_id: list[uuid.UUID] = Query(default=[], description="One or more locations; none = all (needs "
                                                                  "analytics.compare)"),
    period: Preset = "last_7_days",
    start: date | None = None,
    end: date | None = None,
    compare: Compare = "previous",
    compare_start: date | None = None,
    compare_end: date | None = None,
    channel: list[OrderChannel] = Query(default=[]),
    employee_id: uuid.UUID | None = Query(default=None, description="The server on the order (needs analytics.labour)"),
) -> service.Query:
    return service.Query(tuple(location_id), period, start, end, compare, compare_start, compare_end, tuple(channel),
                         employee_id)


@router.get("/kpis")
def kpi_definitions(ctx: Ctx = Depends(view)):
    """What each KPI means and how it is calculated (only the ones this user may see), with the business's own
    labels, visibility and order, and whether a target for it is per business day (amounts and counts)."""
    lay = Layout.load(ctx.db)
    return [{"key": k.key, "label": lay.labels.get(k.key, k.label), "default_label": k.label, "unit": k.unit,
             "better": k.better, "explanation": k.explanation, "permission": k.permission, "tracked": k.tracked,
             "hidden": k.key in lay.hidden, "position": lay.order.get(k.key), "per_day": k.key in kpis.ADDITIVE,
             "primary": k.key in kpis.PRIMARY}
            for k in kpis.KPIS.values() if kpis.allowed(k, ctx.principal.permissions)]


@router.get("/today")
def today(location_id: uuid.UUID, ctx: Ctx = Depends(view)):
    return live.today(ctx, location_id)


@router.get("/dashboard")
def dashboard(q: service.Query = Depends(report_query), ctx: Ctx = Depends(view)):
    return service.dashboard(ctx, service.run(ctx, q))


@router.get("/sales")
def sales(q: service.Query = Depends(report_query), ctx: Ctx = Depends(view)):
    return service.sales(ctx, service.run(ctx, q))


@router.get("/financial")
def financial(q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL))):
    return service.financial(ctx, service.run(ctx, q))


@router.get("/kitchen")
def kitchen(q: service.Query = Depends(report_query), ctx: Ctx = Depends(view)):
    return operations.kitchen(ctx, service.run(ctx, q))


@router.get("/menu")
def menu(q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL))):
    return operations.menu(ctx, service.run(ctx, q))


@router.get("/inventory")
def inventory(q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL))):
    return operations.inventory(ctx, service.run(ctx, q))


@router.get("/front-of-house")
def front_of_house(q: service.Query = Depends(report_query), ctx: Ctx = Depends(view)):
    return operations.front_of_house(ctx, service.run(ctx, q))


@router.get("/labour")
def labour(q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_LABOUR))):
    return operations.labour(ctx, service.run(ctx, q))


@router.get("/locations")
def locations(q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_COMPARE))):
    """Locations side by side for the same period (Phase 7c)."""
    return scheduled.locations(ctx, service.run(ctx, q))


@router.get("/my-shift")
def my_shift(ctx: Ctx = Depends(require_pos())):
    """The signed-in employee's own figures for today's business day at this terminal. No analytics permission."""
    return operations.my_shift(ctx)


Report = Literal["dashboard", "sales", "financial", "kitchen", "menu", "inventory", "front_of_house", "labour",
                 "locations"]


@router.get("/export", response_class=Response)
def export(report: Report = "sales",
           format: Literal["csv", "xlsx", "pdf"] = "csv",  # noqa: A002
           q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_EXPORT))):
    r, data = scheduled.build(ctx, report, q)
    fn, media = exports.FORMATS[format]
    body = fn(report, scheduled.TITLES[report], data)
    audit(ctx, "analytics.exported", entity_type="report", data={
        "report": report, "format": format, "start": str(r.period.start), "end": str(r.period.end),
        "locations": [str(loc.id) for loc in r.locations]},
        location_id=r.locations[0].id if len(r.locations) == 1 else None)
    ctx.db.commit()
    name = f"tablyx-{report}-{r.period.start}-to-{r.period.end}.{format}"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
