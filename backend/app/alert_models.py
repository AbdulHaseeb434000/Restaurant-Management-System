"""Loss Prevention and Operations Monitor storage: alerts, and the runs of the nightly loss scan.

Kept in its own module (not models.py) so this feature merges cleanly next to other work. Imported by
app.loss_prevention, app.ops_monitor and app.backup, so the tables are registered whenever the app runs.

Alerts are read-only findings: nothing here changes orders, stock or cash.
"""

import json
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import User

KINDS = ("discount", "void", "refund", "cash_shift", "ingredient_variance", "kitchen_delay", "staffing")
LOSS_KINDS = ("discount", "void", "refund", "cash_shift", "ingredient_variance")
CATEGORIES = ("loss", "operations")
SEVERITIES = ("info", "warning", "critical")
# open -> acknowledged -> dismissed (with a reason); resolved = cleared by the app (a late ticket was served)
STATUSES = ("open", "acknowledged", "dismissed", "resolved")
ACTIVE = ("open", "acknowledged")
SCAN_STATUSES = ("running", "ok", "error")


class LossScan(Base):
    """One run of the Loss Prevention scan over one business day."""

    __tablename__ = "loss_scans"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)  # the day that was scanned
    trigger: Mapped[str] = mapped_column(String(20))  # scheduled | manual
    status: Mapped[str] = mapped_column(String(20), index=True)  # running | ok | error
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    findings: Mapped[int] = mapped_column(Integer, default=0)  # alerts the detectors raised (new or updated)
    new_alerts: Mapped[int] = mapped_column(Integer, default=0)
    explained: Mapped[int] = mapped_column(Integer, default=0)  # alerts the AI wrote an explanation for
    ai_status: Mapped[str] = mapped_column(String(20), default="off")  # off | ok | error | skipped
    error: Mapped[str] = mapped_column(Text, default="")  # detector failure (status error) or the AI's failure
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requested_by: Mapped[User | None] = relationship()


class Alert(Base):
    """One finding for a manager to look at. `facts` holds every figure behind it (JSON); the summary is
    written by the app from those facts, the explanation by the AI (every figure checked against them).
    `link` is a screen key from app.loss_prevention.LINKS; the address is built by the app."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # one alert per finding, e.g. "discount:2026-12-18:Ali Khan" or "kitchen_delay:15:2:3"
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)  # loss | operations
    severity: Mapped[str] = mapped_column(String(20))  # info | warning | critical
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    explanation: Mapped[str] = mapped_column(Text, default="")
    explained_by: Mapped[str] = mapped_column(String(60), default="")  # agent name, "" = no AI text
    facts: Mapped[str] = mapped_column(Text, default="{}")
    staff_name: Mapped[str] = mapped_column(String(120), default="")
    station_name: Mapped[str] = mapped_column(String(80), default="")
    link: Mapped[str] = mapped_column(String(40), default="none")
    scan_id: Mapped[int | None] = mapped_column(ForeignKey("loss_scans.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    dismiss_reason: Mapped[str] = mapped_column(String(255), default="")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    acknowledged_by: Mapped[User | None] = relationship(foreign_keys=[acknowledged_by_id])
    dismissed_by: Mapped[User | None] = relationship(foreign_keys=[dismissed_by_id])

    @property
    def facts_dict(self) -> dict:
        try:
            return json.loads(self.facts or "{}")
        except ValueError:
            return {}
