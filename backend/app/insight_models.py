"""AI morning brief storage: one row per run of the Insights Agent, and the insight cards it produced.

Kept in its own module (not models.py) so this feature merges cleanly next to other work. Imported by
app.insights and app.backup, so the tables are registered whenever the app runs.
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import User

RUN_STATUSES = ("running", "ok", "error")
TRIGGERS = ("scheduled", "manual")


class InsightRun(Base):
    """One attempt at the morning brief. Only runs with status "ok" have insights."""

    __tablename__ = "ai_insight_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    brief_date: Mapped[date] = mapped_column(Date, index=True)  # the morning it is for; it reviews the day before
    trigger: Mapped[str] = mapped_column(String(20))  # scheduled | manual
    status: Mapped[str] = mapped_column(String(20), index=True)  # running | ok | error
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    model: Mapped[str] = mapped_column(String(80), default="")
    headline: Mapped[str] = mapped_column(String(300), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    dropped: Mapped[int] = mapped_column(Integer, default=0)  # insights refused because a figure wasn't in the data
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requested_by: Mapped[User | None] = relationship()
    insights: Mapped[list["Insight"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="Insight.position"
    )


class Insight(Base):
    """One card of a brief. `action` is a key from app.insights.ACTIONS; the link is built from it, never
    taken from the model."""

    __tablename__ = "ai_insights"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ai_insight_runs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(20))  # sales | stock | staff | cash | other
    severity: Mapped[str] = mapped_column(String(20))  # good | info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(40), default="none")

    run: Mapped[InsightRun] = relationship(back_populates="insights")
