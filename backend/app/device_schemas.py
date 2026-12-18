"""Request and response models for the device manager."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DeviceKind = Literal["receipt_printer", "kitchen_printer", "kds_screen", "card_reader"]
Connection = Literal["network", "usb", "bluetooth", "browser", "standalone"]


class StationIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    sort_order: int = 0
    is_active: bool = True
    # menu categories cooked at this station; a category moves here from any other station
    category_ids: list[int] = []

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required")
        return v


class StationOut(BaseModel):
    id: int
    name: str
    sort_order: int
    is_active: bool
    category_ids: list[int]
    category_names: list[str]
    device_count: int


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: DeviceKind
    connection: Connection = "network"
    host: str = Field(default="", max_length=120)
    port: int | None = Field(default=None, ge=1, le=65535)
    paper_width: Literal[58, 80] = 80
    copies: int = Field(default=1, ge=1, le=5)
    open_drawer: bool = False
    provider: str = Field(default="", max_length=60)
    terminal_id: str = Field(default="", max_length=60)
    notes: str = Field(default="", max_length=1000)
    is_active: bool = True
    # kitchen printers and KDS screens only; empty = all stations
    station_ids: list[int] = []

    @model_validator(mode="after")
    def _check(self):
        self.name = self.name.strip()
        self.host = self.host.strip()
        if not self.name:
            raise ValueError("Name is required")
        if self.kind == "kds_screen":
            self.connection = "browser"  # a KDS screen is a browser on a tablet or TV, paired with a code
            self.host, self.port = "", None
        if self.connection == "network" and not self.host:
            raise ValueError("Enter the device's IP address or host name for a network connection")
        if self.connection == "network" and self.kind == "card_reader" and not self.port:
            raise ValueError("Enter the card reader's port (see its network settings)")
        if self.connection != "network":
            self.host, self.port = "", None
        if self.kind not in ("kitchen_printer", "kds_screen"):
            self.station_ids = []
        if self.kind != "receipt_printer":
            self.open_drawer = False
        if self.kind not in ("receipt_printer", "kitchen_printer"):
            self.copies, self.paper_width = 1, 80
        if self.kind != "card_reader":
            self.provider, self.terminal_id = "", ""
        return self


class DeviceOut(BaseModel):
    id: int
    name: str
    kind: str
    kind_label: str
    connection: str
    connection_label: str
    host: str
    port: int | None
    effective_port: int | None
    paper_width: int
    copies: int
    open_drawer: bool
    provider: str
    terminal_id: str
    notes: str
    is_active: bool
    station_ids: list[int]
    station_names: list[str]
    status: str  # online | offline | unknown | not_paired | not_monitored | disabled
    last_seen_at: datetime | None
    last_checked_at: datetime | None
    last_error: str
    paired: bool
    paired_at: datetime | None
    pairing_code: str | None  # only while it is still valid
    pairing_expires_at: datetime | None
    created_at: datetime


class TestOut(BaseModel):
    ok: bool
    error: str
    device: DeviceOut


class PairOut(BaseModel):
    code: str
    expires_at: datetime
    device: DeviceOut


class ClaimIn(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class ThisDeviceOut(BaseModel):
    id: int
    name: str
    station_ids: list[int]
    station_names: list[str]  # empty = all stations


class ClaimOut(BaseModel):
    token: str  # the screen keeps this; the server only stores its hash
    device: ThisDeviceOut
