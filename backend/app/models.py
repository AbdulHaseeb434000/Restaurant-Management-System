from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Index,
    false,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

Money = Numeric(12, 2)
Qty = Numeric(12, 3)
Cost = Numeric(12, 4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --------------------------------------------------------------------------- users / settings

class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(200))
    # admin | manager | cashier | waiter | kitchen | storekeeper
    role: Mapped[str] = mapped_column(String(20), default="cashier")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # pay per hour, used only to estimate labour cost on the roster and timesheets (0 = not set)
    hourly_rate: Mapped[Decimal] = mapped_column(Money, default=0, server_default="0")


class AppSetting(Base):
    """Single-row table with restaurant-wide settings."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_name: Mapped[str] = mapped_column(String(120), default="My Restaurant")
    address: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    currency: Mapped[str] = mapped_column(String(10), default="Rs")
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    service_charge_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    default_delivery_fee: Mapped[Decimal] = mapped_column(Money, default=0)
    receipt_footer: Mapped[str] = mapped_column(String(255), default="Thank you for dining with us!")
    # How ingredient consumption is recorded:
    #   "issue"  - store-to-kitchen issues are the food cost (no automatic deduction)
    #   "recipe" - completing an order deducts each dish's recipe from recipe_stock_location
    inventory_mode: Mapped[str] = mapped_column(String(20), default="issue", server_default="issue")
    recipe_stock_location: Mapped[str] = mapped_column(String(20), default="kitchen", server_default="kitchen")
    # Cash shifts (till sessions)
    #   require_open_shift - payments can only be taken by a user with an open shift
    #   blind_close        - cashiers count the drawer without seeing the expected amount
    #   shift_variance_tolerance - a bigger over/short needs a note and is flagged for review
    require_open_shift: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    blind_close: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    shift_variance_tolerance: Mapped[Decimal] = mapped_column(Money, default=0, server_default="0")
    # Staff time clock
    #   clock_in_early_minutes   - how early before a rostered shift a clock-in still counts for that shift
    #   late_grace_minutes       - clocking in later than this after the shift start counts as late
    #   require_schedule_for_clock_in - staff can only clock in for a published rostered shift
    #   require_clock_in_for_till - a cash shift can only be opened while clocked in, and must be
    #                               closed before clocking out
    #   weekly_overtime_hours    - hours worked in a week (Mon-Sun) above this count as overtime
    clock_in_early_minutes: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    late_grace_minutes: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    require_schedule_for_clock_in: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    require_clock_in_for_till: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    weekly_overtime_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=48, server_default="48")
    # AI morning brief: run the Insights Agent each day at insights_time (HH:MM, business timezone)
    insights_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    insights_time: Mapped[str] = mapped_column(String(5), default="07:00", server_default="07:00")
    # Loss Prevention and Operations Monitor (app/loss_prevention.py, app/ops_monitor.py)
    #   loss_scan_enabled / loss_scan_time - scan the day before every night at this time (HH:MM)
    #   variance_alert_pct        - flag an ingredient used this % more than recipes x sales (0 = off)
    #   kitchen_delay_minutes     - a kitchen ticket waiting longer than this is late (0 = off)
    #   staffing_orders_per_person - a busy hour with more orders per rostered person than this is short-staffed
    loss_scan_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    loss_scan_time: Mapped[str] = mapped_column(String(5), default="05:00", server_default="05:00")
    variance_alert_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=15, server_default="15")
    kitchen_delay_minutes: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    staffing_orders_per_person: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=8, server_default="8")
    # Customer ordering by web chat / WhatsApp (app/customer_agent.py). Off until a manager switches it on.
    #   opening_hours - free text the ordering agent tells customers, e.g. "Every day 12:00 to 23:30"
    online_ordering_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    online_ordering_takeaway: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    online_ordering_delivery: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    opening_hours: Mapped[str] = mapped_column(String(255), default="", server_default="")


# --------------------------------------------------------------------------- menu

class MenuCategory(TimestampMixin, Base):
    __tablename__ = "menu_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    items: Mapped[list["MenuItem"]] = relationship(back_populates="category")


class MenuItem(TimestampMixin, Base):
    __tablename__ = "menu_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("menu_categories.id"))
    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str | None] = mapped_column(String(30), unique=True, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[Decimal] = mapped_column(Money)
    cost_price: Mapped[Decimal] = mapped_column(Money, default=0)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # which order types may sell this item
    available_dine_in: Mapped[bool] = mapped_column(Boolean, default=True)
    available_takeaway: Mapped[bool] = mapped_column(Boolean, default=True)
    available_delivery: Mapped[bool] = mapped_column(Boolean, default=True)

    category: Mapped[MenuCategory] = relationship(back_populates="items")


class ModifierGroup(TimestampMixin, Base):
    """A set of choices offered with menu items, e.g. Size, Add-ons, Spice level."""

    __tablename__ = "modifier_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    # how many options the guest must / may pick; max_select 0 = no upper limit
    min_select: Mapped[int] = mapped_column(Integer, default=0)
    max_select: Mapped[int] = mapped_column(Integer, default=1)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    options: Mapped[list["ModifierOption"]] = relationship(
        back_populates="group", cascade="all, delete-orphan",
        order_by=lambda: (ModifierOption.sort_order, ModifierOption.id),
    )


class ModifierOption(TimestampMixin, Base):
    """One choice in a group, with its up-charge and (optionally) the ingredient it uses."""

    __tablename__ = "modifier_options"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("modifier_groups.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    price: Mapped[Decimal] = mapped_column(Money, default=0)  # up-charge per portion
    # recipe mode: ingredient taken out of stock per portion when this option is sold
    inventory_item_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_items.id"), nullable=True)
    stock_qty: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    group: Mapped[ModifierGroup] = relationship(back_populates="options")
    inventory_item: Mapped["InventoryItem | None"] = relationship()


class MenuItemModifierGroup(Base):
    """Which modifier groups a menu item offers, in display order."""

    __tablename__ = "menu_item_modifier_groups"

    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("modifier_groups.id", ondelete="CASCADE"), primary_key=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- tables

class DiningArea(TimestampMixin, Base):
    __tablename__ = "dining_areas"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)

    tables: Mapped[list["DiningTable"]] = relationship(back_populates="area")


class DiningTable(TimestampMixin, Base):
    __tablename__ = "dining_tables"

    id: Mapped[int] = mapped_column(primary_key=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("dining_areas.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)
    capacity: Mapped[int] = mapped_column(Integer, default=4)
    # available | occupied | reserved | cleaning
    status: Mapped[str] = mapped_column(String(20), default="available")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    area: Mapped[DiningArea | None] = relationship(back_populates="tables")


# --------------------------------------------------------------------------- customers / orders

class Customer(TimestampMixin, Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")


class Order(TimestampMixin, Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    # dine_in | takeaway | delivery
    order_type: Mapped[str] = mapped_column(String(20), index=True)
    # open | completed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    table_id: Mapped[int | None] = mapped_column(ForeignKey("dining_tables.id"), nullable=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_phone: Mapped[str] = mapped_column(String(40), default="")
    delivery_address: Mapped[str] = mapped_column(Text, default="")
    guests: Mapped[int] = mapped_column(Integer, default=1)
    notes: Mapped[str] = mapped_column(Text, default="")
    # pending | dispatched | delivered (delivery orders only)
    delivery_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    rider_name: Mapped[str] = mapped_column(String(80), default="")

    subtotal: Mapped[Decimal] = mapped_column(Money, default=0)
    discount_type: Mapped[str] = mapped_column(String(10), default="amount")  # amount | percent
    discount_value: Mapped[Decimal] = mapped_column(Money, default=0)
    discount_amount: Mapped[Decimal] = mapped_column(Money, default=0)
    service_charge: Mapped[Decimal] = mapped_column(Money, default=0)
    tax_amount: Mapped[Decimal] = mapped_column(Money, default=0)
    delivery_fee: Mapped[Decimal] = mapped_column(Money, default=0)
    total: Mapped[Decimal] = mapped_column(Money, default=0)
    paid_amount: Mapped[Decimal] = mapped_column(Money, default=0)

    cancel_reason: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kot_counter: Mapped[int] = mapped_column(Integer, default=0)
    # True while this order's recipe ingredients are deducted from stock (recipe mode)
    stock_deducted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    table: Mapped[DiningTable | None] = relationship()
    customer: Mapped[Customer | None] = relationship()
    created_by: Mapped[User | None] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.id"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="Payment.id"
    )


class OrderItem(TimestampMixin, Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id"))
    name: Mapped[str] = mapped_column(String(120))
    category_name: Mapped[str] = mapped_column(String(80), default="")
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Money)
    line_total: Mapped[Decimal] = mapped_column(Money)
    notes: Mapped[str] = mapped_column(String(255), default="")
    # new (not yet sent) | sent | preparing | ready | served | cancelled
    status: Mapped[str] = mapped_column(String(20), default="new")
    kot_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str] = mapped_column(String(255), default="")
    # ingredient cost of this line, recorded when the recipe was deducted (recipe mode)
    cost_amount: Mapped[Decimal] = mapped_column(Money, default=0, server_default="0")
    # sum of the chosen modifiers' up-charges for ONE portion (already included in unit_price)
    modifier_total: Mapped[Decimal] = mapped_column(Money, default=0, server_default="0")

    order: Mapped[Order] = relationship(back_populates="items")
    menu_item: Mapped[MenuItem] = relationship()
    modifiers: Mapped[list["OrderItemModifier"]] = relationship(
        back_populates="order_item", cascade="all, delete-orphan", order_by="OrderItemModifier.id"
    )


class OrderItemModifier(Base):
    """A modifier chosen on an order line. Names, price and stock use are copied at sale time."""

    __tablename__ = "order_item_modifiers"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"), index=True)
    option_id: Mapped[int | None] = mapped_column(
        ForeignKey("modifier_options.id", ondelete="SET NULL"), nullable=True, index=True
    )
    group_name: Mapped[str] = mapped_column(String(80))
    option_name: Mapped[str] = mapped_column(String(80))
    price: Mapped[Decimal] = mapped_column(Money, default=0)  # per portion
    inventory_item_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_items.id"), nullable=True)
    stock_qty: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=0)  # per portion

    order_item: Mapped[OrderItem] = relationship(back_populates="modifiers")


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    # cash | card | online
    method: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str] = mapped_column(String(80), default="")
    received_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # the cash shift (till session) the money was taken in; NULL when no shift was open
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("cash_shifts.id"), nullable=True, index=True)

    order: Mapped[Order] = relationship(back_populates="payments")


# --------------------------------------------------------------------------- cash shifts

class CashShift(TimestampMixin, Base):
    """A cashier's till session: opened with a float, closed with a cash count.

    While open, the figures are worked out live from payments and cash movements. At close
    they are frozen into the columns below so later edits (a reopened order, a removed
    payment) cannot change a closed shift's report.
    """

    __tablename__ = "cash_shifts"
    __table_args__ = (
        # one open shift per user
        Index("uq_cash_shift_open_user", "user_id", unique=True, postgresql_where=text("status = 'open'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shift_no: Mapped[str] = mapped_column(String(30), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # cashier who owns the till
    # open | closed | reviewed
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    opening_float: Mapped[Decimal] = mapped_column(Money, default=0)
    opening_notes: Mapped[str] = mapped_column(Text, default="")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    counted_cash: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    denominations: Mapped[str] = mapped_column(Text, default="")  # JSON list of {value, count}; optional
    closing_notes: Mapped[str] = mapped_column(Text, default="")

    # frozen at close
    expected_cash: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    variance: Mapped[Decimal | None] = mapped_column(Money, nullable=True)  # counted - expected (+ over, - short)
    over_tolerance: Mapped[bool] = mapped_column(Boolean, default=False)
    cash_sales: Mapped[Decimal] = mapped_column(Money, default=0)
    card_sales: Mapped[Decimal] = mapped_column(Money, default=0)
    online_sales: Mapped[Decimal] = mapped_column(Money, default=0)
    pay_ins: Mapped[Decimal] = mapped_column(Money, default=0)
    pay_outs: Mapped[Decimal] = mapped_column(Money, default=0)
    drops: Mapped[Decimal] = mapped_column(Money, default=0)
    cash_refunds: Mapped[Decimal] = mapped_column(Money, default=0)
    payment_count: Mapped[int] = mapped_column(Integer, default=0)
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    discount_total: Mapped[Decimal] = mapped_column(Money, default=0)
    void_count: Mapped[int] = mapped_column(Integer, default=0)
    void_value: Mapped[Decimal] = mapped_column(Money, default=0)

    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    review_notes: Mapped[str] = mapped_column(Text, default="")

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])
    reviewed_by: Mapped[User | None] = relationship(foreign_keys=[reviewed_by_id])
    movements: Mapped[list["CashMovement"]] = relationship(
        back_populates="shift", cascade="all, delete-orphan", order_by="CashMovement.id"
    )


class CashMovement(TimestampMixin, Base):
    """Cash put into or taken out of a till during a shift, other than sales payments."""

    __tablename__ = "cash_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    shift_id: Mapped[int] = mapped_column(ForeignKey("cash_shifts.id", ondelete="CASCADE"), index=True)
    # pay_in (cash added, e.g. change from the safe) | pay_out (paid from the till, e.g. a delivery)
    # drop (cash moved to the safe / bank) | refund (cash given back for a payment of a closed shift)
    movement_type: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Money)  # always positive; the type gives the direction
    reason: Mapped[str] = mapped_column(String(255), default="")
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    ref_no: Mapped[str] = mapped_column(String(40), default="")
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id", ondelete="SET NULL"), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    shift: Mapped[CashShift] = relationship(back_populates="movements")
    created_by: Mapped[User | None] = relationship()


# --------------------------------------------------------------------------- staff roster / time clock

class RosterShift(TimestampMixin, Base):
    """A planned work shift on the staff roster: who works when, in which position.

    Separate from CashShift (a till session). Times are stored as moments; shift_date is the
    business date the shift starts on, so a shift can run past midnight.
    """

    __tablename__ = "roster_shifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    shift_date: Mapped[date] = mapped_column(Date, index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    break_minutes: Mapped[int] = mapped_column(Integer, default=0)  # planned unpaid break
    position: Mapped[str] = mapped_column(String(40), default="")  # e.g. Cashier, Grill, Floor
    notes: Mapped[str] = mapped_column(String(255), default="")
    # draft (only managers see it) | published (staff see it) | cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id])


class TimeEntry(TimestampMixin, Base):
    """One clock-in to clock-out period of a staff member (a timesheet line)."""

    __tablename__ = "time_entries"
    __table_args__ = (
        # one open (clocked-in) entry per user
        Index("uq_time_entry_open_user", "user_id", unique=True, postgresql_where=text("status = 'open'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    roster_shift_id: Mapped[int | None] = mapped_column(
        ForeignKey("roster_shifts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    work_date: Mapped[date] = mapped_column(Date, index=True)  # business date of the clock-in
    clock_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    clock_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # total unpaid break; worked out from the break punches at clock-out, or set by a manager
    break_minutes: Mapped[int] = mapped_column(Integer, default=0)
    # open (clocked in) | closed (clocked out) | approved (signed off by a manager; locked)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    notes: Mapped[str] = mapped_column(String(255), default="")
    clock_in_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    clock_out_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    edited_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    edit_reason: Mapped[str] = mapped_column(String(255), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    roster_shift: Mapped[RosterShift | None] = relationship()
    edited_by: Mapped[User | None] = relationship(foreign_keys=[edited_by_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    breaks: Mapped[list["TimeBreak"]] = relationship(
        back_populates="entry", cascade="all, delete-orphan", order_by="TimeBreak.id"
    )


class TimeBreak(Base):
    """A break taken while clocked in."""

    __tablename__ = "time_breaks"

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("time_entries.id", ondelete="CASCADE"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    entry: Mapped[TimeEntry] = relationship(back_populates="breaks")


# --------------------------------------------------------------------------- inventory

class Unit(Base):
    __tablename__ = "units"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(30), unique=True)  # e.g. Kilogram
    abbreviation: Mapped[str] = mapped_column(String(10))  # e.g. kg


class ItemCategory(Base):
    __tablename__ = "item_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class InventoryItem(TimestampMixin, Base):
    """Raw material / ingredient kept in store and issued to kitchen."""

    __tablename__ = "inventory_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    sku: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("item_categories.id"), nullable=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"))
    reorder_level: Mapped[Decimal] = mapped_column(Qty, default=0)
    store_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    kitchen_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    avg_cost: Mapped[Decimal] = mapped_column(Cost, default=0)
    last_purchase_price: Mapped[Decimal] = mapped_column(Cost, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    category: Mapped[ItemCategory | None] = relationship()
    unit: Mapped[Unit] = relationship()


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    contact_person: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PurchaseOrder(TimestampMixin, Base):
    """Order placed with a supplier. Receiving goods against it creates Purchase (GRN) records."""

    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    po_no: Mapped[str] = mapped_column(String(30), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # draft | approved | sent | partially_received | received | closed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # manual | reorder | agent  (who/what raised it)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    notes: Mapped[str] = mapped_column(Text, default="")
    total: Mapped[Decimal] = mapped_column(Money, default=0)  # ordered value at PO prices
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    supplier: Mapped[Supplier] = relationship()
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order", cascade="all, delete-orphan", order_by="PurchaseOrderItem.id"
    )
    receipts: Mapped[list["Purchase"]] = relationship(back_populates="purchase_order", order_by="Purchase.id")


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty)  # ordered
    unit_cost: Mapped[Decimal] = mapped_column(Cost)  # agreed / expected price
    line_total: Mapped[Decimal] = mapped_column(Money)
    received_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # accepted into stock so far
    rejected_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # delivered but refused (damaged etc.)

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    item: Mapped[InventoryItem] = relationship()


class Purchase(TimestampMixin, Base):
    """Goods received note: ingredients purchased into the store."""

    __tablename__ = "purchases"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_no: Mapped[str] = mapped_column(String(30), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    purchase_date: Mapped[date] = mapped_column(Date, index=True)
    invoice_no: Mapped[str] = mapped_column(String(60), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    total: Mapped[Decimal] = mapped_column(Money, default=0)
    paid_amount: Mapped[Decimal] = mapped_column(Money, default=0)
    # received | cancelled
    status: Mapped[str] = mapped_column(String(20), default="received")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # set when the goods were received against a purchase order; NULL for direct purchases
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"), nullable=True, index=True)

    supplier: Mapped[Supplier] = relationship()
    created_by: Mapped[User | None] = relationship()
    purchase_order: Mapped[PurchaseOrder | None] = relationship(back_populates="receipts")
    items: Mapped[list["PurchaseItem"]] = relationship(
        back_populates="purchase", cascade="all, delete-orphan", order_by="PurchaseItem.id"
    )


class PurchaseItem(Base):
    __tablename__ = "purchase_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"))
    quantity: Mapped[Decimal] = mapped_column(Qty)  # accepted into stock
    unit_cost: Mapped[Decimal] = mapped_column(Cost)
    line_total: Mapped[Decimal] = mapped_column(Money)
    # receiving against a PO line
    po_item_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_order_items.id"), nullable=True, index=True)
    expected_qty: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)  # still open on the PO at receipt
    rejected_qty: Mapped[Decimal] = mapped_column(Qty, default=0, server_default="0")
    reject_reason: Mapped[str] = mapped_column(String(255), default="", server_default="")

    purchase: Mapped[Purchase] = relationship(back_populates="items")
    item: Mapped[InventoryItem] = relationship()
    po_item: Mapped[PurchaseOrderItem | None] = relationship()


class StockIssue(TimestampMixin, Base):
    """Store-to-kitchen issue."""

    __tablename__ = "stock_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_no: Mapped[str] = mapped_column(String(30), unique=True)
    issue_date: Mapped[date] = mapped_column(Date, index=True)
    issued_to: Mapped[str] = mapped_column(String(120), default="Kitchen")
    notes: Mapped[str] = mapped_column(Text, default="")
    total_value: Mapped[Decimal] = mapped_column(Money, default=0)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    created_by: Mapped[User | None] = relationship()
    items: Mapped[list["StockIssueItem"]] = relationship(
        back_populates="issue", cascade="all, delete-orphan", order_by="StockIssueItem.id"
    )


class StockIssueItem(Base):
    __tablename__ = "stock_issue_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("stock_issues.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"))
    quantity: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(Cost)
    line_total: Mapped[Decimal] = mapped_column(Money)

    issue: Mapped[StockIssue] = relationship(back_populates="items")
    item: Mapped[InventoryItem] = relationship()


class StockAdjustment(TimestampMixin, Base):
    """Manual stock correction: wastage, damage, kitchen consumption, physical count."""

    __tablename__ = "stock_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    adjustment_date: Mapped[date] = mapped_column(Date, index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"))
    location: Mapped[str] = mapped_column(String(20))  # store | kitchen
    # wastage | damage | consumption | count_correction | opening
    reason: Mapped[str] = mapped_column(String(30))
    quantity: Mapped[Decimal] = mapped_column(Qty)  # signed: + adds, - removes
    unit_cost: Mapped[Decimal] = mapped_column(Cost, default=0)
    value: Mapped[Decimal] = mapped_column(Money, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    item: Mapped[InventoryItem] = relationship()
    created_by: Mapped[User | None] = relationship()


class StockMovement(TimestampMixin, Base):
    """Immutable stock ledger. One row per location change."""

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"), index=True)
    location: Mapped[str] = mapped_column(String(20))  # store | kitchen
    movement_type: Mapped[str] = mapped_column(String(30))  # purchase | issue_out | issue_in | adjustment | purchase_cancel
    quantity: Mapped[Decimal] = mapped_column(Qty)  # signed
    unit_cost: Mapped[Decimal] = mapped_column(Cost, default=0)
    balance_after: Mapped[Decimal] = mapped_column(Qty)
    ref_type: Mapped[str] = mapped_column(String(30), default="")
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ref_no: Mapped[str] = mapped_column(String(40), default="")
    movement_date: Mapped[date] = mapped_column(Date, index=True)
    notes: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    item: Mapped[InventoryItem] = relationship()


class RecipeLine(Base):
    """Ingredient quantity used for ONE portion of a menu item."""

    __tablename__ = "recipe_lines"
    __table_args__ = (UniqueConstraint("menu_item_id", "inventory_item_id", name="uq_recipe_menu_inventory"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id", ondelete="CASCADE"), index=True)
    inventory_item_id: Mapped[int] = mapped_column(ForeignKey("inventory_items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 4))

    menu_item: Mapped[MenuItem] = relationship()
    inventory_item: Mapped[InventoryItem] = relationship()


# --------------------------------------------------------------------------- expenses

class ExpenseCategory(Base):
    __tablename__ = "expense_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class Expense(TimestampMixin, Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    expense_date: Mapped[date] = mapped_column(Date, index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("expense_categories.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    paid_to: Mapped[str] = mapped_column(String(120), default="")
    payment_method: Mapped[str] = mapped_column(String(20), default="cash")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    category: Mapped[ExpenseCategory] = relationship()


# --------------------------------------------------------------------------- AI agent proposals

class AgentProposal(TimestampMixin, Base):
    """An action an AI agent suggests (e.g. a reorder or a price change). Nothing in the business data
    changes until a person with the right role approves it; approval then runs the app's normal logic."""

    __tablename__ = "agent_proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_no: Mapped[str] = mapped_column(String(30), unique=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)  # reorder | price_change
    # pending | approved | rejected
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    agent: Mapped[str] = mapped_column(String(60), default="")  # which agent suggested it
    title: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(Text, default="")  # the agent's explanation, shown to the approver
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON: what would be done on approval
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)  # who ran the agent
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    # what approval created or changed, e.g. purchase_order / 12 / PO-000012
    result_type: Mapped[str] = mapped_column(String(30), default="")
    result_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_no: Mapped[str] = mapped_column(String(40), default="")

    requested_by: Mapped[User | None] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])
    events: Mapped[list["AgentProposalEvent"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", order_by="AgentProposalEvent.id"
    )


class AgentProposalEvent(TimestampMixin, Base):
    """Audit trail of a proposal: created, edited, approved, rejected, or an approval that failed."""

    __tablename__ = "agent_proposal_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("agent_proposals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str] = mapped_column(Text, default="")

    proposal: Mapped[AgentProposal] = relationship(back_populates="events")
    user: Mapped[User | None] = relationship()


# --------------------------------------------------------------------------- roles, permissions, audit log

class Role(TimestampMixin, Base):
    """A role users can be given. Built-in roles (is_system) can be edited but not deleted;
    admin is always all-powerful and cannot be edited. Permission keys are listed in app/permissions.py."""

    __tablename__ = "roles"

    key: Mapped[str] = mapped_column(String(20), primary_key=True)  # stored in users.role
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(255), default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    permissions: Mapped[list["RolePermission"]] = relationship(
        back_populates="role", cascade="all, delete-orphan", order_by="RolePermission.permission"
    )


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_key: Mapped[str] = mapped_column(ForeignKey("roles.key", ondelete="CASCADE"), primary_key=True)
    permission: Mapped[str] = mapped_column(String(60), primary_key=True)

    role: Mapped[Role] = relationship(back_populates="permissions")


class AuditLog(Base):
    """Who did what, when: one row per sensitive action, written in the same transaction as the
    action itself. Rows are never edited or deleted by the app."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    user_name: Mapped[str] = mapped_column(String(120), default="")  # kept even if the user is later renamed
    user_role: Mapped[str] = mapped_column(String(20), default="")
    action: Mapped[str] = mapped_column(String(50), index=True)  # e.g. menu.price_change, order.cancel
    entity_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    entity_id: Mapped[str] = mapped_column(String(40), default="")
    summary: Mapped[str] = mapped_column(String(500), default="")
    before: Mapped[str] = mapped_column(Text, default="")  # JSON, empty when not relevant
    after: Mapped[str] = mapped_column(Text, default="")  # JSON, empty when not relevant
    source: Mapped[str] = mapped_column(String(20), default="user")  # user | agent | system
    agent: Mapped[str] = mapped_column(String(60), default="")  # agent name when source = agent
