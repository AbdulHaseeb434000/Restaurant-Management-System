"""Reservations and the walk-in waitlist.

Kept in their own module (not models.py) so this feature merges cleanly next to other work.
Imported by app.routers.reservations and app.routers.tables, so the models are registered
whenever the app runs.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import Customer, DiningTable, Order, TimestampMixin, User


class Reservation(TimestampMixin, Base):
    """A booked table (or just a party size) for a date and time.

    Status: booked -> seated | cancelled | no_show. Cancelled and no-show bookings can be put
    back to booked if that was a mistake. Seating opens a dine-in order on the table.
    """

    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_no: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    guest_name: Mapped[str] = mapped_column(String(120))
    guest_phone: Mapped[str] = mapped_column(String(40), default="")
    party_size: Mapped[int] = mapped_column(Integer)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=90)
    table_id: Mapped[int | None] = mapped_column(ForeignKey("dining_tables.id"), nullable=True, index=True)
    special_requests: Mapped[str] = mapped_column(Text, default="")
    # booked | seated | cancelled | no_show
    status: Mapped[str] = mapped_column(String(20), default="booked", index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    seated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    table: Mapped[DiningTable | None] = relationship()
    customer: Mapped[Customer | None] = relationship()
    order: Mapped[Order | None] = relationship()
    created_by: Mapped[User | None] = relationship()


class WaitlistEntry(TimestampMixin, Base):
    """A walk-in party waiting for a table.

    Status: waiting -> seated | no_show | cancelled (the party left). created_at is when they
    were added; quoted_wait_minutes is the wait the host told them.
    """

    __tablename__ = "waitlist_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    guest_name: Mapped[str] = mapped_column(String(120))
    guest_phone: Mapped[str] = mapped_column(String(40), default="")
    party_size: Mapped[int] = mapped_column(Integer)
    quoted_wait_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    # waiting | seated | no_show | cancelled
    status: Mapped[str] = mapped_column(String(20), default="waiting", index=True)
    table_id: Mapped[int | None] = mapped_column(ForeignKey("dining_tables.id"), nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    seated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    table: Mapped[DiningTable | None] = relationship()
    order: Mapped[Order | None] = relationship()
