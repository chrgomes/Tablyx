"""Phase 7c: what the analytics engine keeps between requests.

* ``kpi_settings``: a tenant's own label, visibility and order for a KPI (definitions stay in code).
* ``kpi_targets``: a goal per KPI, for one location or all of them. Changes are audited.
* ``analytics_day_closes`` / ``kpi_measurements``: each location's closed business days and their KPI values,
  written by the background worker. Reports still read live data; measurements feed alerts and emails.
* ``kpi_alert_rules`` / ``kpi_alert_events``: thresholds, and the alerts they fired (once per breach).
* ``saved_reports`` / ``report_schedules``: saved Reports views and their recurring email delivery.
* ``dashboard_preferences``: each user's cards and default filters. ``saved_comparison_periods``: named date ranges.
* ``marketing_spend``: monthly marketing spend per location, for customer acquisition cost.

Phase 7d:

* ``analytics_insights``: unusual results found when a business day closes (a KPI far outside its usual range),
  with the figures behind them. Advice only: nothing is ever changed because of an insight.
* ``analytics_forecasts``: the sales forecast for each upcoming business day as it stood the day before, kept so
  forecast accuracy can be measured against what really happened.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import AlertCondition, AlertScope, AlertSeverity, ScheduleFrequency

VALUE = Numeric(16, 4)


class KpiSetting(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "kpi_settings"
    __table_args__ = (UniqueConstraint("tenant_id", "kpi_key", name="uq_kpi_settings_key"),)
    kpi_key: Mapped[str] = mapped_column(String(60))
    label: Mapped[str | None] = mapped_column(String(80))
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int | None] = mapped_column(Integer)


class KpiTarget(UUIDPk, Timestamps, TenantScoped, Base):
    """A goal for a KPI. Amounts and counts are per open business day (scaled to the period); rates, averages and
    times apply as they are. ``location_id`` null = every location without its own target."""
    __tablename__ = "kpi_targets"
    __table_args__ = (
        Index("uq_kpi_targets_location_key", "tenant_id", "location_id", "kpi_key", unique=True,
              postgresql_nulls_not_distinct=True),
    )
    location_id: Mapped[uuid.UUID | None] = fk("locations.id", nullable=True, ondelete="CASCADE", index=False)
    kpi_key: Mapped[str] = mapped_column(String(60))
    value: Mapped[Decimal] = mapped_column(VALUE)
    updated_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)


class DayClose(TenantScoped, Base):
    """A location's business day, closed by the worker after closing time (``final`` once the next day began)."""
    __tablename__ = "analytics_day_closes"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    business_day: Mapped[date] = mapped_column(Date, primary_key=True)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    final: Mapped[bool] = mapped_column(Boolean, default=False)


class KpiMeasurement(TenantScoped, Base):
    __tablename__ = "kpi_measurements"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    business_day: Mapped[date] = mapped_column(Date, primary_key=True)
    kpi_key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[Decimal | None] = mapped_column(VALUE)
    completeness: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AlertRule(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "kpi_alert_rules"
    location_id: Mapped[uuid.UUID | None] = fk("locations.id", nullable=True, ondelete="CASCADE", index=False)
    name: Mapped[str] = mapped_column(String(120))
    kpi_key: Mapped[str] = mapped_column(String(60))
    condition: Mapped[AlertCondition] = mapped_column(str_enum(AlertCondition))
    threshold: Mapped[Decimal] = mapped_column(VALUE)
    scope: Mapped[AlertScope] = mapped_column(str_enum(AlertScope), default=AlertScope.DAY_CLOSE)
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity), default=AlertSeverity.WARNING)
    email: Mapped[bool] = mapped_column(Boolean, default=False)
    recipient_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)  # employees emailed
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # live rules: last check
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)


class AlertEvent(UUIDPk, TenantScoped, Base):
    """One breach of a rule at a location. While it is open (``resolved_at`` null) the rule does not fire again
    there; it resolves when the value is back within the threshold."""
    __tablename__ = "kpi_alert_events"
    __table_args__ = (
        Index("uq_kpi_alert_events_open", "rule_id", "location_id", unique=True,
              postgresql_where="resolved_at IS NULL"),
        Index("ix_kpi_alert_events_fired", "tenant_id", "fired_at"),
    )
    rule_id: Mapped[uuid.UUID] = fk("kpi_alert_rules.id", ondelete="CASCADE", index=False)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    business_day: Mapped[date] = mapped_column(Date)
    kpi_key: Mapped[str] = mapped_column(String(60))
    value: Mapped[Decimal | None] = mapped_column(VALUE)
    threshold: Mapped[Decimal] = mapped_column(VALUE)
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity))
    message: Mapped[str] = mapped_column(String(300))
    fired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_value: Mapped[Decimal | None] = mapped_column(VALUE)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                               index=False)


class SavedReport(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "saved_reports"
    employee_id: Mapped[uuid.UUID] = fk("employees.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    report: Mapped[str] = mapped_column(String(40))  # dashboard, sales, financial, kitchen, … or daily_summary
    query: Mapped[dict] = mapped_column(JSONB, default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)


class ReportSchedule(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "report_schedules"
    __table_args__ = (
        CheckConstraint("send_hour BETWEEN 0 AND 23", name="send_hour_range"),
        Index("ix_report_schedules_next", "is_active", "next_run_at"),
    )
    saved_report_id: Mapped[uuid.UUID] = fk("saved_reports.id", ondelete="CASCADE")
    frequency: Mapped[ScheduleFrequency] = mapped_column(str_enum(ScheduleFrequency))
    weekday: Mapped[int | None] = mapped_column(Integer)  # weekly: 0 = Monday
    day_of_month: Mapped[int | None] = mapped_column(Integer)  # monthly: 1–28
    send_hour: Mapped[int] = mapped_column(Integer, default=7)  # local time of the report's first location
    format: Mapped[str] = mapped_column(String(8), default="pdf")  # pdf | xlsx | csv | none (summary only)
    recipient_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)


class DashboardPreference(Timestamps, TenantScoped, Base):
    __tablename__ = "dashboard_preferences"
    employee_id: Mapped[uuid.UUID] = pk_fk("employees.id")
    cards: Mapped[list[str] | None] = mapped_column(JSONB)  # the overview's KPI cards, in order; null = default
    filters: Mapped[dict] = mapped_column(JSONB, default=dict)  # default period, comparison, scope


class SavedComparisonPeriod(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "saved_comparison_periods"
    __table_args__ = (CheckConstraint("end_day >= start_day", name="end_after_start"),)
    name: Mapped[str] = mapped_column(String(80))
    start_day: Mapped[date] = mapped_column(Date)
    end_day: Mapped[date] = mapped_column(Date)
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)


class MarketingSpend(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "marketing_spend"
    __table_args__ = (
        UniqueConstraint("location_id", "month", name="uq_marketing_spend_month"),
        CheckConstraint("amount_cents >= 0", name="amount_nonneg"),
        CheckConstraint("extract(day from month) = 1", name="first_of_month"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    month: Mapped[date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(200))


class Insight(UUIDPk, TenantScoped, Base):
    """An unusual day-close result at a location: one per business day, kind and subject (a KPI key)."""
    __tablename__ = "analytics_insights"
    __table_args__ = (
        UniqueConstraint("location_id", "business_day", "kind", "subject", name="uq_analytics_insights_day"),
        Index("ix_analytics_insights_created", "tenant_id", "created_at"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    business_day: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(40))  # kpi_anomaly
    subject: Mapped[str] = mapped_column(String(80))  # the KPI key
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity))
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(String(1000))  # the data behind it, in words
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)  # the figures
    permission: Mapped[str | None] = mapped_column(String(40))  # what a user needs to see it
    drill: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                               index=False)


class Forecast(TenantScoped, Base):
    """The forecast for a coming business day, as made at the close of the day before it (overwritten until then)."""
    __tablename__ = "analytics_forecasts"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    kind: Mapped[str] = mapped_column(String(30), primary_key=True)  # net_sales
    business_day: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[Decimal] = mapped_column(VALUE)
    low: Mapped[Decimal] = mapped_column(VALUE)
    high: Mapped[Decimal] = mapped_column(VALUE)
    method: Mapped[str] = mapped_column(String(60))
    made_on: Mapped[date] = mapped_column(Date)  # the last business day of history it used
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
