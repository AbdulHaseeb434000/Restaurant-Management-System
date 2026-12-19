from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

# Decimals are stored exactly in the DB but serialised as JSON numbers for the UI.
Num = Annotated[Decimal, PlainSerializer(lambda v: float(v), return_type=float, when_used="json")]
PosNum = Annotated[Decimal, Field(gt=0), PlainSerializer(lambda v: float(v), return_type=float, when_used="json")]
NonNegNum = Annotated[Decimal, Field(ge=0), PlainSerializer(lambda v: float(v), return_type=float, when_used="json")]

OrderType = Literal["dine_in", "takeaway", "delivery"]
# a key of the roles table (built-in: admin, manager, cashier, waiter, kitchen, storekeeper; admins can add more)
Role = Annotated[str, Field(min_length=2, max_length=20, pattern=r"^[a-z][a-z0-9_]*$")]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- auth / users

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: "MeOut"


class UserOut(ORM):
    id: int
    username: str
    full_name: str
    role: str
    is_active: bool
    hourly_rate: Num = Decimal(0)
    created_at: datetime


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=6)
    role: Role = "cashier"
    is_active: bool = True
    hourly_rate: NonNegNum = Decimal(0)


class UserUpdate(BaseModel):
    full_name: str | None = None
    password: str | None = Field(default=None, min_length=6)
    role: Role | None = None
    is_active: bool | None = None
    hourly_rate: NonNegNum | None = None


class MeOut(UserOut):
    role_name: str = ""
    permissions: list[str] = []


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6)


# --------------------------------------------------------------------------- settings

class SettingsBase(BaseModel):
    restaurant_name: str = "My Restaurant"
    address: str = ""
    phone: str = ""
    currency: str = "Rs"
    tax_rate: NonNegNum = Decimal(0)
    service_charge_rate: NonNegNum = Decimal(0)
    default_delivery_fee: NonNegNum = Decimal(0)
    receipt_footer: str = ""
    inventory_mode: Literal["issue", "recipe"] = "issue"
    recipe_stock_location: Literal["kitchen", "store"] = "kitchen"
    require_open_shift: bool = False
    blind_close: bool = True
    shift_variance_tolerance: NonNegNum = Decimal(0)
    clock_in_early_minutes: int = Field(default=30, ge=0, le=240)
    late_grace_minutes: int = Field(default=5, ge=0, le=120)
    require_schedule_for_clock_in: bool = False
    require_clock_in_for_till: bool = False
    weekly_overtime_hours: Annotated[Decimal, Field(ge=0, le=168), PlainSerializer(lambda v: float(v), return_type=float, when_used="json")] = Decimal(48)
    insights_enabled: bool = True
    insights_time: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    loss_scan_enabled: bool = True
    loss_scan_time: str = Field(default="05:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    variance_alert_pct: Annotated[Decimal, Field(ge=0, le=1000), PlainSerializer(lambda v: float(v), return_type=float, when_used="json")] = Decimal(15)
    kitchen_delay_minutes: int = Field(default=20, ge=0, le=240)
    staffing_orders_per_person: Annotated[Decimal, Field(ge=0, le=1000), PlainSerializer(lambda v: float(v), return_type=float, when_used="json")] = Decimal(8)
    online_ordering_enabled: bool = False
    online_ordering_takeaway: bool = True
    online_ordering_delivery: bool = True
    opening_hours: str = Field(default="", max_length=255)


class SettingsOut(SettingsBase, ORM):
    pass


# --------------------------------------------------------------------------- menu

class MenuCategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    sort_order: int = 0
    is_active: bool = True


class MenuCategoryOut(MenuCategoryIn, ORM):
    id: int
    item_count: int = 0


class MenuItemIn(BaseModel):
    category_id: int
    name: str = Field(min_length=1, max_length=120)
    code: str | None = None
    description: str = ""
    price: NonNegNum
    cost_price: NonNegNum = Decimal(0)
    is_available: bool = True
    is_active: bool = True
    available_dine_in: bool = True
    available_takeaway: bool = True
    available_delivery: bool = True
    # modifier groups offered with this item, in order; None = leave unchanged
    modifier_group_ids: list[int] | None = None


class MenuItemOut(MenuItemIn, ORM):
    id: int
    category_name: str = ""
    modifier_group_ids: list[int] = []  # type: ignore[assignment]


# modifier groups (Size, Add-ons, Spice level...) offered with menu items

class ModifierOptionIn(BaseModel):
    id: int | None = None  # existing option to keep (its id stays the same), or None for a new one
    name: str = Field(min_length=1, max_length=80)
    price: NonNegNum = Decimal(0)  # up-charge per portion
    inventory_item_id: int | None = None  # ingredient used per portion (recipe mode)
    stock_qty: NonNegNum = Decimal(0)
    is_default: bool = False
    is_available: bool = True
    sort_order: int = 0


class ModifierGroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    min_select: int = Field(default=0, ge=0, le=50)
    max_select: int = Field(default=1, ge=0, le=50)  # 0 = no upper limit
    sort_order: int = 0
    is_active: bool = True
    options: list[ModifierOptionIn] = []


class ModifierOptionOut(ORM):
    id: int
    name: str
    price: Num
    inventory_item_id: int | None
    inventory_item_name: str | None = None
    stock_qty: Num
    is_default: bool
    is_available: bool
    sort_order: int


class ModifierGroupOut(ORM):
    id: int
    name: str
    min_select: int
    max_select: int
    sort_order: int
    is_active: bool
    item_count: int = 0
    options: list[ModifierOptionOut] = []


class RecipeLineIn(BaseModel):
    inventory_item_id: int
    quantity: PosNum  # per one portion, in the ingredient's unit


class RecipeIn(BaseModel):
    lines: list[RecipeLineIn] = []


class RecipeLineOut(BaseModel):
    inventory_item_id: int
    item_name: str
    unit_name: str
    quantity: Num
    unit_cost: Num
    line_cost: Num
    is_active: bool


class RecipeOut(BaseModel):
    menu_item_id: int
    menu_item_name: str
    price: Num
    recipe_cost: Num
    food_cost_pct: Num | None
    lines: list[RecipeLineOut]


class RecipeSummary(BaseModel):
    menu_item_id: int
    line_count: int
    recipe_cost: Num
    food_cost_pct: Num | None


# --------------------------------------------------------------------------- tables

class AreaIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class AreaOut(AreaIn, ORM):
    id: int


class TableIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    area_id: int | None = None
    capacity: int = Field(default=4, ge=1)
    is_active: bool = True


class TableStatusIn(BaseModel):
    status: Literal["available", "reserved", "cleaning"]


class TableOut(ORM):
    id: int
    name: str
    area_id: int | None
    area_name: str | None = None
    capacity: int
    status: str
    is_active: bool
    open_order_id: int | None = None
    open_order_no: str | None = None
    open_order_total: Num | None = None
    open_since: datetime | None = None
    # next booked reservation on this table that hasn't ended (late ones included)
    next_reservation_id: int | None = None
    next_reservation_at: datetime | None = None
    next_reservation_name: str | None = None
    next_reservation_party: int | None = None


# --------------------------------------------------------------------------- customers

class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=3, max_length=40)
    email: str = ""
    address: str = ""
    notes: str = ""


class CustomerOut(CustomerIn, ORM):
    id: int
    created_at: datetime
    order_count: int = 0
    total_spent: Num = Decimal(0)


# --------------------------------------------------------------------------- orders

class OrderItemIn(BaseModel):
    menu_item_id: int
    quantity: int = Field(ge=1)
    notes: str = ""
    modifier_option_ids: list[int] = []  # chosen modifier options (size, add-ons, spice level...)


class OrderCreate(BaseModel):
    order_type: OrderType
    table_id: int | None = None
    customer_id: int | None = None
    customer_name: str = ""
    customer_phone: str = ""
    delivery_address: str = ""
    guests: int = Field(default=1, ge=1)
    notes: str = ""
    items: list[OrderItemIn] = []
    send_to_kitchen: bool = False


class OrderUpdate(BaseModel):
    table_id: int | None = None
    customer_id: int | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    delivery_address: str | None = None
    guests: int | None = Field(default=None, ge=1)
    notes: str | None = None
    rider_name: str | None = None
    delivery_fee: NonNegNum | None = None


class OrderItemsAdd(BaseModel):
    items: list[OrderItemIn] = Field(min_length=1)
    send_to_kitchen: bool = False


class OrderItemUpdate(BaseModel):
    quantity: int | None = Field(default=None, ge=1)
    notes: str | None = None


class CancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=255)


class VoidIn(CancelIn):
    quantity: int | None = Field(default=None, ge=1)  # partial void; default = whole line


class DiscountIn(BaseModel):
    discount_type: Literal["amount", "percent"]
    discount_value: NonNegNum


class PaymentIn(BaseModel):
    method: Literal["cash", "card", "online"]
    amount: PosNum
    reference: str = ""


class PayAndCloseIn(BaseModel):
    payments: list[PaymentIn] = []


class TransferIn(BaseModel):
    table_id: int


class KitchenStatusIn(BaseModel):
    status: Literal["preparing", "ready", "served"]


class DeliveryStatusIn(BaseModel):
    delivery_status: Literal["pending", "dispatched", "delivered"]
    rider_name: str | None = None


class OrderItemModifierOut(ORM):
    id: int
    option_id: int | None
    group_name: str
    option_name: str
    price: Num


class OrderItemOut(ORM):
    id: int
    menu_item_id: int
    name: str
    category_name: str
    quantity: int
    unit_price: Num
    line_total: Num
    notes: str
    status: str
    kot_no: int | None
    sent_at: datetime | None
    cancel_reason: str
    created_at: datetime
    modifier_total: Num = Decimal(0)
    modifiers: list[OrderItemModifierOut] = []


class PaymentOut(ORM):
    id: int
    method: str
    amount: Num
    reference: str
    created_at: datetime
    shift_id: int | None = None


class OrderOut(ORM):
    id: int
    order_no: str
    order_type: str
    status: str
    table_id: int | None
    table_name: str | None = None
    customer_id: int | None
    customer_name: str
    customer_phone: str
    delivery_address: str
    guests: int
    notes: str
    delivery_status: str | None
    rider_name: str
    subtotal: Num
    discount_type: str
    discount_value: Num
    discount_amount: Num
    service_charge: Num
    tax_amount: Num
    delivery_fee: Num
    total: Num
    paid_amount: Num
    balance_due: Num = Decimal(0)
    cancel_reason: str
    created_by_name: str | None = None
    created_at: datetime
    completed_at: datetime | None
    items: list[OrderItemOut] = []
    payments: list[PaymentOut] = []


class OrderListOut(ORM):
    id: int
    order_no: str
    order_type: str
    status: str
    table_name: str | None = None
    customer_name: str
    customer_phone: str
    delivery_address: str
    delivery_status: str | None
    rider_name: str
    total: Num
    paid_amount: Num
    item_count: int = 0
    created_by_name: str | None = None
    created_at: datetime
    completed_at: datetime | None


class KitchenTicket(BaseModel):
    order_id: int
    order_no: str
    order_type: str
    table_name: str | None
    customer_name: str
    kot_no: int
    sent_at: datetime | None
    notes: str
    items: list[OrderItemOut]


# --------------------------------------------------------------------------- inventory

class UnitIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    abbreviation: str = Field(min_length=1, max_length=10)


class UnitOut(UnitIn, ORM):
    id: int


class NamedIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class NamedOut(NamedIn, ORM):
    id: int


class InventoryItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sku: str | None = None
    category_id: int | None = None
    unit_id: int
    reorder_level: NonNegNum = Decimal(0)
    is_active: bool = True


class InventoryItemOut(ORM):
    id: int
    name: str
    sku: str | None
    category_id: int | None
    category_name: str | None = None
    unit_id: int
    unit_name: str = ""
    reorder_level: Num
    store_qty: Num
    kitchen_qty: Num
    avg_cost: Num
    last_purchase_price: Num
    stock_value: Num = Decimal(0)
    is_low: bool = False
    is_active: bool


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    contact_person: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    is_active: bool = True


class SupplierOut(SupplierIn, ORM):
    id: int
    total_purchases: Num = Decimal(0)
    balance_due: Num = Decimal(0)


class PurchaseLineIn(BaseModel):
    item_id: int
    quantity: PosNum
    unit_cost: NonNegNum


class PurchaseIn(BaseModel):
    supplier_id: int
    purchase_date: date
    invoice_no: str = ""
    notes: str = ""
    paid_amount: NonNegNum = Decimal(0)
    items: list[PurchaseLineIn] = Field(min_length=1)


class PurchasePaymentIn(BaseModel):
    paid_amount: NonNegNum


class LineOut(ORM):
    id: int
    item_id: int
    item_name: str = ""
    unit_name: str = ""
    quantity: Num
    unit_cost: Num
    line_total: Num


class PurchaseLineOut(LineOut):
    po_item_id: int | None = None
    expected_qty: Num | None = None  # quantity still open on the PO when this delivery arrived
    rejected_qty: Num = Decimal(0)
    reject_reason: str = ""
    # receiving exceptions against the PO: short | rejected | price_up | price_down
    flags: list[str] = []


class PurchaseOut(ORM):
    id: int
    purchase_no: str
    supplier_id: int
    supplier_name: str = ""
    purchase_date: date
    invoice_no: str
    notes: str
    total: Num
    paid_amount: Num
    status: str
    purchase_order_id: int | None = None
    purchase_order_no: str | None = None
    created_by_name: str | None = None
    created_at: datetime
    items: list[PurchaseLineOut] = []


# --------------------------------------------------------------------------- purchase orders

POStatus = Literal["draft", "approved", "sent", "partially_received", "received", "closed", "cancelled"]
POSource = Literal["manual", "reorder", "agent"]


class PurchaseOrderLineIn(BaseModel):
    item_id: int
    quantity: PosNum
    unit_cost: NonNegNum


class PurchaseOrderIn(BaseModel):
    supplier_id: int
    order_date: date
    expected_date: date | None = None
    notes: str = ""
    source: POSource = "manual"
    items: list[PurchaseOrderLineIn] = Field(min_length=1)


class POReceiveLineIn(BaseModel):
    po_item_id: int
    accepted_qty: NonNegNum  # goes into store stock
    rejected_qty: NonNegNum = Decimal(0)  # delivered but refused (damaged, expired, wrong item)
    reject_reason: str = Field(default="", max_length=255)
    unit_cost: NonNegNum | None = None  # invoice price; defaults to the PO price


class POReceiveIn(BaseModel):
    received_date: date
    invoice_no: str = ""
    notes: str = ""
    paid_amount: NonNegNum = Decimal(0)
    items: list[POReceiveLineIn] = Field(min_length=1)


class PurchaseOrderLineOut(ORM):
    id: int
    item_id: int
    item_name: str = ""
    unit_name: str = ""
    quantity: Num
    unit_cost: Num
    line_total: Num
    received_qty: Num
    rejected_qty: Num
    remaining_qty: Num = Decimal(0)


class POReceiptOut(ORM):
    id: int
    purchase_no: str
    purchase_date: date
    invoice_no: str
    total: Num
    status: str
    has_exceptions: bool = False


class PurchaseOrderOut(ORM):
    id: int
    po_no: str
    supplier_id: int
    supplier_name: str = ""
    supplier_phone: str = ""
    supplier_address: str = ""
    order_date: date
    expected_date: date | None
    status: str
    source: str
    notes: str
    total: Num
    received_value: Num = Decimal(0)
    created_by_name: str | None = None
    approved_by_name: str | None = None
    approved_at: datetime | None
    sent_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    items: list[PurchaseOrderLineOut] = []
    receipts: list[POReceiptOut] = []


class ReorderSuggestionOut(BaseModel):
    item_id: int
    item_name: str
    unit_name: str
    store_qty: Num
    kitchen_qty: Num
    reorder_level: Num
    on_order: Num  # still to arrive on approved / sent / partly received POs
    suggested_qty: Num
    last_purchase_price: Num
    est_cost: Num
    last_supplier_id: int | None = None
    last_supplier_name: str | None = None


class IssueLineIn(BaseModel):
    item_id: int
    quantity: PosNum


class IssueIn(BaseModel):
    issue_date: date
    issued_to: str = "Kitchen"
    notes: str = ""
    items: list[IssueLineIn] = Field(min_length=1)


class IssueOut(ORM):
    id: int
    issue_no: str
    issue_date: date
    issued_to: str
    notes: str
    total_value: Num
    created_by_name: str | None = None
    created_at: datetime
    items: list[LineOut] = []


class AdjustmentIn(BaseModel):
    adjustment_date: date
    item_id: int
    location: Literal["store", "kitchen"]
    reason: Literal["wastage", "damage", "consumption", "count_correction", "opening"]
    quantity: Num  # signed
    unit_cost: NonNegNum | None = None
    notes: str = ""


class AdjustmentOut(ORM):
    id: int
    adjustment_date: date
    item_id: int
    item_name: str = ""
    unit_name: str = ""
    location: str
    reason: str
    quantity: Num
    unit_cost: Num
    value: Num
    notes: str
    created_by_name: str | None = None
    created_at: datetime


class MovementOut(ORM):
    id: int
    item_id: int
    item_name: str = ""
    unit_name: str = ""
    location: str
    movement_type: str
    quantity: Num
    unit_cost: Num
    balance_after: Num
    ref_type: str
    ref_id: int | None
    ref_no: str
    movement_date: date
    notes: str
    created_at: datetime


# --------------------------------------------------------------------------- expenses

class ExpenseIn(BaseModel):
    expense_date: date
    category_id: int
    amount: PosNum
    paid_to: str = ""
    payment_method: Literal["cash", "card", "online", "bank"] = "cash"
    notes: str = ""


class ExpenseOut(ExpenseIn, ORM):
    id: int
    category_name: str = ""
    created_at: datetime


# --------------------------------------------------------------------------- cash shifts

class ShiftOpenIn(BaseModel):
    opening_float: NonNegNum = Decimal(0)
    notes: str = Field(default="", max_length=1000)


class CashMovementIn(BaseModel):
    movement_type: Literal["pay_in", "pay_out", "drop"]
    amount: PosNum
    reason: str = Field(min_length=1, max_length=255)
    # pay-outs only: also record the money as an expense in this category
    expense_category_id: int | None = None


class Denomination(BaseModel):
    value: PosNum
    count: int = Field(ge=0)


class ShiftCloseIn(BaseModel):
    counted_cash: NonNegNum | None = None  # may be left out when denominations are given
    denominations: list[Denomination] = []
    notes: str = Field(default="", max_length=1000)


class ShiftReviewIn(BaseModel):
    notes: str = Field(default="", max_length=1000)


class CashMovementOut(ORM):
    id: int
    movement_type: str
    amount: Num
    reason: str
    order_id: int | None = None
    ref_no: str
    expense_id: int | None = None
    created_by_name: str | None = None
    created_at: datetime


class ShiftOut(ORM):
    id: int
    shift_no: str
    user_id: int
    user_name: str = ""
    status: str
    opening_float: Num
    opening_notes: str
    opened_at: datetime
    closed_at: datetime | None = None
    closed_by_name: str | None = None
    counted_cash: Num | None = None
    denominations: list[Denomination] = []
    closing_notes: str
    # None while hidden (blind close: a cashier's own open shift)
    expected_cash: Num | None = None
    variance: Num | None = None
    over_tolerance: bool = False
    cash_sales: Num | None = None
    card_sales: Num
    online_sales: Num
    pay_ins: Num
    pay_outs: Num
    drops: Num
    cash_refunds: Num
    payment_count: int
    order_count: int
    discount_total: Num
    void_count: int
    void_value: Num
    total_sales: Num | None = None
    reviewed_at: datetime | None = None
    reviewed_by_name: str | None = None
    review_notes: str
    expected_hidden: bool = False
    movements: list[CashMovementOut] = []


# --------------------------------------------------------------------------- staff roster / time clock

class StaffMemberOut(BaseModel):
    id: int
    full_name: str
    role: str
    hourly_rate: Num | None = None  # managers only


class RosterShiftIn(BaseModel):
    user_id: int
    shift_date: date
    start_time: time  # local business time; an end at or before the start ends the next day
    end_time: time
    break_minutes: int = Field(default=0, ge=0, le=600)
    position: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=255)
    publish: bool = False  # create as published straight away (ignored on update)


class RosterShiftOut(BaseModel):
    id: int
    user_id: int
    user_name: str
    user_role: str
    shift_date: date
    start_at: datetime
    end_at: datetime
    start_time: str
    end_time: str
    break_minutes: int
    paid_hours: Num
    position: str
    notes: str
    status: str
    published_at: datetime | None = None
    estimated_cost: Num | None = None


class RosterTotalsRow(BaseModel):
    user_id: int | None = None
    user_name: str | None = None
    day: date | None = None
    shifts: int
    paid_hours: Num
    estimated_cost: Num | None = None


class RosterOut(BaseModel):
    date_from: date
    date_to: date
    shifts: list[RosterShiftOut]
    people: list[RosterTotalsRow]
    days: list[RosterTotalsRow]
    paid_hours: Num
    estimated_cost: Num | None = None
    shift_count: int


class RosterRangeIn(BaseModel):
    date_from: date
    date_to: date
    user_id: int | None = None


class RosterCopyIn(BaseModel):
    from_week: date  # any day in the week to copy (weeks run Monday-Sunday)
    to_week: date


class RosterCopySkipped(BaseModel):
    user_name: str
    shift_date: date
    reason: str


class RosterCopyOut(BaseModel):
    created: int
    skipped: list[RosterCopySkipped]


class ClockIn(BaseModel):
    user_id: int | None = None  # managers only: clock someone else in / out
    notes: str = Field(default="", max_length=255)


class TimeEntryOut(BaseModel):
    id: int
    user_id: int
    user_name: str
    user_role: str
    work_date: date
    clock_in_at: datetime
    clock_out_at: datetime | None = None
    status: str
    on_break: bool
    break_started_at: datetime | None = None
    break_minutes: int
    worked_hours: Num
    roster_shift_id: int | None = None
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    position: str
    late_minutes: int
    is_late: bool
    left_early_minutes: int
    left_early: bool
    needs_attention: bool
    notes: str
    edited_at: datetime | None = None
    edited_by_name: str | None = None
    edit_reason: str
    approved_at: datetime | None = None
    approved_by_name: str | None = None
    cash_shifts: list[str] = []
    estimated_cost: Num | None = None


class ClockShiftOut(BaseModel):
    id: int
    start_at: datetime
    end_at: datetime
    position: str
    break_minutes: int


class ClockStatusOut(BaseModel):
    user_id: int
    user_name: str
    clocked_in: bool
    entry: TimeEntryOut | None = None
    shift: ClockShiftOut | None = None
    open_cash_shift: str | None = None
    require_clock_in_for_till: bool


class TimeEntryCreate(BaseModel):
    user_id: int
    clock_in_at: datetime
    clock_out_at: datetime
    break_minutes: int = Field(default=0, ge=0, le=1440)
    roster_shift_id: int | None = None  # left out: linked to the matching rostered shift, if any
    reason: str = Field(min_length=1, max_length=255)


class TimeEntryUpdate(BaseModel):
    clock_in_at: datetime | None = None
    clock_out_at: datetime | None = None
    break_minutes: int | None = Field(default=None, ge=0, le=1440)
    roster_shift_id: int | None = None
    unlink_roster_shift: bool = False  # set true to clear the link to a rostered shift
    reason: str = Field(min_length=1, max_length=255)


class ApproveIn(BaseModel):
    entry_ids: list[int] = Field(min_length=1, max_length=500)


class TimesheetRow(BaseModel):
    user_id: int
    user_name: str
    user_role: str
    scheduled_shifts: int
    scheduled_hours: Num
    entries: int
    worked_hours: Num
    break_hours: Num
    difference_hours: Num
    overtime_hours: Num
    late_count: int
    late_minutes: int
    left_early_count: int
    no_shows: int
    open_entries: int
    unapproved_entries: int
    hourly_rate: Num | None = None
    estimated_cost: Num | None = None


class NoShowOut(BaseModel):
    id: int
    user_id: int
    user_name: str
    shift_date: date
    start_at: datetime
    end_at: datetime
    position: str


class TimesheetOut(BaseModel):
    date_from: date
    date_to: date
    weekly_overtime_hours: Num
    rows: list[TimesheetRow]
    scheduled_hours: Num
    worked_hours: Num
    overtime_hours: Num
    estimated_cost: Num | None = None
    no_show_shifts: list[NoShowOut]


Token.model_rebuild()


# --------------------------------------------------------------------------- roles, permissions, audit log

class PermissionOut(BaseModel):
    key: str
    group: str
    label: str
    description: str
    admin_only: bool


class RoleOut(BaseModel):
    key: str
    name: str
    description: str
    is_system: bool
    locked: bool  # admin: every permission, cannot be changed
    permissions: list[str]
    user_count: int


class RoleCreate(BaseModel):
    key: Role
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=255)
    permissions: list[str] = []
    copy_from: str | None = None  # start from another role's permissions


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=255)
    permissions: list[str] | None = None


class AuditOut(ORM):
    id: int
    created_at: datetime
    user_id: int | None
    user_name: str
    user_role: str
    action: str
    action_label: str = ""
    entity_type: str
    entity_id: str
    summary: str
    before: dict | None = None
    after: dict | None = None
    source: str
    agent: str


class AuditPage(BaseModel):
    total: int
    items: list[AuditOut]
