"""Customer ordering storage: online orders waiting for staff, and the short-lived chats that build them.

Kept in its own module (not models.py) so this feature merges cleanly next to other work. Imported by
app.online_orders, app.customer_agent and app.backup, so the tables are registered whenever the app runs.

Privacy:
- `online_chats` holds a conversation only while it is going on: the chat text is wiped as soon as the
  order is submitted, and the whole row is deleted CHAT_TTL after the last message (see
  app.online_orders.purge_old_chats). Chats are never written to backups.
- The customer's name, phone and address are kept on the online order, exactly like a POS order.
"""

import json
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import Money, Order, User

CHANNELS = ("web", "whatsapp")
# pending (waiting for staff) -> accepted (a real POS order exists) | rejected (with a reason)
STATUSES = ("pending", "accepted", "rejected")
ORDER_TYPES = ("takeaway", "delivery")  # customers can't order dine-in by chat


class OnlineOrder(Base):
    """An order a customer placed by chat. Nothing reaches the kitchen until a staff member accepts it."""

    __tablename__ = "online_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # e.g. WEB-000012
    channel: Mapped[str] = mapped_column(String(20), index=True)  # web | whatsapp
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    order_type: Mapped[str] = mapped_column(String(20))  # takeaway | delivery
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_phone: Mapped[str] = mapped_column(String(40), default="", index=True)
    delivery_address: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # JSON list: [{menu_item_id, name, quantity, option_ids, modifiers: [{group_name, option_name, price}],
    #              unit_price, line_total, notes}] - names and prices as quoted to the customer
    lines: Mapped[str] = mapped_column(Text, default="[]")
    # the total the customer was quoted (computed by the server with the POS billing rules)
    subtotal: Mapped[Decimal] = mapped_column(Money, default=0)
    tax_amount: Mapped[Decimal] = mapped_column(Money, default=0)
    delivery_fee: Mapped[Decimal] = mapped_column(Money, default=0)
    total: Mapped[Decimal] = mapped_column(Money, default=0)
    # WhatsApp only: the customer's WhatsApp id, to tell them when the order is accepted or rejected
    reply_to: Mapped[str] = mapped_column(String(40), default="")
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reject_reason: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    order: Mapped[Order | None] = relationship()
    decided_by: Mapped[User | None] = relationship()

    def line_list(self) -> list[dict]:
        try:
            return json.loads(self.lines or "[]")
        except ValueError:
            return []


class OnlineChat(Base):
    """One customer conversation (a web chat tab or a WhatsApp number). Short-lived; see the module notes."""

    __tablename__ = "online_chats"

    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))  # web | whatsapp
    # sha256 of the web session token, or of "whatsapp:<wa_id>"; the token itself is never stored
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # open | submitted (order placed; the chat text is gone, only the order reference is left)
    status: Mapped[str] = mapped_column(String(20), default="open")
    # JSON: cart lines, customer details, the last quote and whether it was shown (see app.customer_agent)
    state: Mapped[str] = mapped_column(Text, default="{}")
    # JSON list of the last few {role, content} messages (text only), so the agent remembers the talk
    history: Mapped[str] = mapped_column(Text, default="[]")
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    online_order_id: Mapped[int | None] = mapped_column(ForeignKey("online_orders.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    online_order: Mapped[OnlineOrder | None] = relationship()
