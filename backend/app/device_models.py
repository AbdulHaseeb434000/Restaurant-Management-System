"""Device manager: kitchen stations and the devices the app talks to.

Kept in its own module (not models.py) so this feature merges cleanly next to other work. Imported by
app.devices, app.routers.devices, app.routers.orders and app.backup, so the tables are registered
whenever the app runs.

Routing: every menu category can belong to one kitchen station (Grill, Tandoor, Bar...). A kitchen
printer or KDS screen covers some stations, or all of them when none is picked. Items whose category
has no station go to every kitchen device, so nothing is ever lost.
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import TimestampMixin

DEVICE_KINDS = {
    "receipt_printer": "Receipt printer",
    "kitchen_printer": "Kitchen printer",
    "kds_screen": "KDS screen",
    "card_reader": "Card reader",
}
CONNECTIONS = {
    "network": "Network (IP address)",
    "usb": "USB (on this computer)",
    "bluetooth": "Bluetooth",
    "browser": "Browser print dialog",
    "standalone": "Standalone (not connected)",
}
# Kitchen devices take part in station routing.
KITCHEN_KINDS = ("kitchen_printer", "kds_screen")


class KitchenStation(TimestampMixin, Base):
    __tablename__ = "kitchen_stations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class StationCategory(Base):
    """A menu category's station. The category is the key, so it can belong to only one station."""

    __tablename__ = "station_categories"

    category_id: Mapped[int] = mapped_column(ForeignKey("menu_categories.id", ondelete="CASCADE"), primary_key=True)
    station_id: Mapped[int] = mapped_column(ForeignKey("kitchen_stations.id", ondelete="CASCADE"), index=True)


class DeviceStation(Base):
    __tablename__ = "device_stations"

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True)
    station_id: Mapped[int] = mapped_column(ForeignKey("kitchen_stations.id", ondelete="CASCADE"), primary_key=True)


class Device(TimestampMixin, Base):
    """A receipt printer, kitchen printer, KDS screen or card reader.

    Network devices are checked by opening a TCP connection to host:port (printers: raw ESC/POS on 9100).
    A KDS screen is a browser on a tablet or TV: it is paired with a one-time code and then counts as
    online while it keeps polling for tickets.
    """

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20), index=True)
    connection: Mapped[str] = mapped_column(String(20), default="network")
    host: Mapped[str] = mapped_column(String(120), default="")
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # printers
    paper_width: Mapped[int] = mapped_column(Integer, default=80)  # mm: 80 or 58
    copies: Mapped[int] = mapped_column(Integer, default=1)
    # receipt printers: kick the cash drawer after a receipt
    open_drawer: Mapped[bool] = mapped_column(Boolean, default=False)
    # card readers
    provider: Mapped[str] = mapped_column(String(60), default="")
    terminal_id: Mapped[str] = mapped_column(String(60), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # pairing (KDS screens): a short-lived code, then a token the screen keeps (only its hash is stored)
    pairing_code: Mapped[str | None] = mapped_column(String(10), nullable=True, unique=True)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    paired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # status
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(20), default="")  # ok | error | ""
    last_error: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    station_links: Mapped[list[DeviceStation]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def station_ids(self) -> list[int]:
        return sorted(link.station_id for link in self.station_links)
