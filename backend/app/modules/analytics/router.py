"""Analytics API (Phase 7a): the live Today dashboard, the KPI dashboard, sales and financial reports and their
exports. Every figure comes from the one KPI engine (``kpis`` over ``facts``); access is checked here, per
permission and per location, before anything is read."""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.core.audit import audit
from app.core.deps import Ctx, require
from app.core.permissions import P
from app.models.enums import OrderChannel
from app.modules.analytics import exports, kpis, service
from app.modules.analytics import today as live
from app.modules.analytics.business_day import COMPARISONS, PRESETS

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
    """What each KPI means and how it is calculated (only the ones this user may see)."""
    return [{"key": k.key, "label": k.label, "unit": k.unit, "better": k.better, "explanation": k.explanation,
             "permission": k.permission, "tracked": k.tracked}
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


TITLES = {"dashboard": "KPI dashboard", "sales": "Sales report", "financial": "Financial performance (estimates)"}


@router.get("/export", response_class=Response)
def export(report: Literal["dashboard", "sales", "financial"] = "sales",
           format: Literal["csv", "xlsx", "pdf"] = "csv",  # noqa: A002
           q: service.Query = Depends(report_query), ctx: Ctx = Depends(require(P.ANALYTICS_EXPORT))):
    r = service.run(ctx, q)
    data = {"dashboard": service.dashboard, "sales": service.sales, "financial": service.financial}[report](ctx, r)
    fn, media = exports.FORMATS[format]
    body = fn(report, TITLES[report], data)
    audit(ctx, "analytics.exported", entity_type="report", data={
        "report": report, "format": format, "start": str(r.period.start), "end": str(r.period.end),
        "locations": [str(loc.id) for loc in r.locations]},
        location_id=r.locations[0].id if len(r.locations) == 1 else None)
    ctx.db.commit()
    name = f"tablyx-{report}-{r.period.start}-to-{r.period.end}.{format}"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
