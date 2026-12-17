"""Request / response models for reservations and the waitlist (kept apart from schemas.py)."""

from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Guest(BaseModel):
    guest_name: str = Field(min_length=1, max_length=120)
    guest_phone: str = Field(default="", max_length=40)
    party_size: int = Field(ge=1, le=100)

    @field_validator("guest_name", "guest_phone")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("guest_name")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v:
            raise ValueError("Enter the guest's name")
        return v


class ReservationIn(_Guest):
    """A booking for a local business date and clock time, against a table or just a party size."""

    date: date
    time: time
    duration_minutes: int = Field(default=90, ge=15, le=480)
    table_id: int | None = None
    special_requests: str = Field(default="", max_length=2000)


class ReservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reservation_no: str
    customer_id: int | None
    guest_name: str
    guest_phone: str
    party_size: int
    reserved_at: datetime
    end_at: datetime | None = None
    duration_minutes: int
    table_id: int | None
    table_name: str | None = None
    special_requests: str
    status: str
    late: bool = False
    order_id: int | None
    order_no: str | None = None
    seated_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str
    created_at: datetime


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=255)


class SeatIn(BaseModel):
    table_id: int | None = None
    # Seat even though the table is booked soon after, or the party is bigger than the table.
    force: bool = False


class TableAvailability(BaseModel):
    table_id: int
    name: str
    area_name: str | None
    capacity: int
    fits: bool  # capacity >= party size
    free: bool  # no other booking overlaps the requested time
    conflict: str | None = None  # the booking that overlaps, in words


class WaitlistIn(_Guest):
    quoted_wait_minutes: int | None = Field(default=None, ge=0, le=600)
    notes: str = Field(default="", max_length=2000)


class WaitlistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    guest_name: str
    guest_phone: str
    party_size: int
    quoted_wait_minutes: int | None
    notes: str
    status: str
    table_id: int | None
    table_name: str | None = None
    order_id: int | None
    order_no: str | None = None
    seated_at: datetime | None
    removed_at: datetime | None
    created_at: datetime
    position: int | None = None  # place in the queue, 1 = next
    waited_minutes: int = 0
    estimated_wait_minutes: int | None = None  # None = no table is big enough
    suggested_table_id: int | None = None
    suggested_table_name: str | None = None


class WaitlistBoard(BaseModel):
    avg_turn_minutes: int
    entries: list[WaitlistOut]
