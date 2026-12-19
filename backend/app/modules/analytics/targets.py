"""KPI targets and a tenant's own KPI labels, visibility and order (Phase 7c), applied to KPI cards.

A target for an amount or a count (net sales, transactions, waste…) is per open business day and is multiplied by the
open days in the period, and added up over locations. A target for a rate, an average or a time (food cost %,
average check, ticket minutes…) is compared as it is. A location's own target wins over the all-locations one."""
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KpiSetting, KpiTarget, Location
from app.modules.analytics import kpis


@dataclass
class Layout:
    labels: dict[str, str] = field(default_factory=dict)
    hidden: set[str] = field(default_factory=set)
    order: dict[str, int] = field(default_factory=dict)
    targets: dict[tuple[uuid.UUID | None, str], Decimal] = field(default_factory=dict)

    @classmethod
    def load(cls, db: Session) -> "Layout":
        out = cls()
        for s in db.scalars(select(KpiSetting)):
            if s.label:
                out.labels[s.kpi_key] = s.label
            if s.hidden:
                out.hidden.add(s.kpi_key)
            if s.position is not None:
                out.order[s.kpi_key] = s.position
        for t in db.scalars(select(KpiTarget)):
            out.targets[(t.location_id, t.kpi_key)] = t.value
        return out

    def target(self, key: str, locations: list[Location], business_days: int) -> float | None:
        if key in kpis.ADDITIVE:
            per_day = []
            for loc in locations:
                t = self.targets.get((loc.id, key), self.targets.get((None, key)))
                if t is None:
                    return None
                per_day.append(t)
            return float(sum(per_day)) * max(business_days, 1)
        if len(locations) == 1:
            t = self.targets.get((locations[0].id, key), self.targets.get((None, key)))
        else:
            t = self.targets.get((None, key))
        return float(t) if t is not None else None

    def decorate(self, cards: list[dict], locations: list[Location], business_days: int, *,
                 arrange: bool = False) -> list[dict]:
        """Labels and targets on every card; with ``arrange`` (dashboards), hidden KPIs left out and the tenant's
        order applied."""
        for c in cards:
            c["label"] = self.labels.get(c["key"], c["label"])
            t = self.target(c["key"], locations, business_days)
            if t is not None and c["unit"] in ("cents", "count"):
                t = round(t)
            c["target"] = t
            c["target_status"] = status(c["value"], t, c["better"])
        if arrange:
            cards = [c for c in cards if c["key"] not in self.hidden]
            pos = {c["key"]: i for i, c in enumerate(cards)}
            cards.sort(key=lambda c: (self.order.get(c["key"], 1000 + pos[c["key"]])))
        return cards


def status(value: float | None, target: float | None, better: str | None) -> str | None:
    """'met' or 'missed' against the target, when the KPI has a good direction."""
    if value is None or target is None or better is None:
        return None
    return "met" if (value >= target if better == "up" else value <= target) else "missed"
