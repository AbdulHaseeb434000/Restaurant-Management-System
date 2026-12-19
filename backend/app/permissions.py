"""Roles and permissions.

Every protected action in the app checks a permission key from CATALOG, never a role name.
Roles live in the database (tables `roles` and `role_permissions`) and an administrator can edit
them on the Roles & Permissions screen. The six built-in roles are seeded with DEFAULT_GRANTS,
which reproduce exactly what each role could do before roles became editable.

Rules that never change:
- the admin role has every permission and cannot be edited or deleted;
- ADMIN_ONLY permissions (users, roles, backups) cannot be given to any other role, so nobody can
  raise their own access.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Permission:
    key: str
    group: str
    label: str
    description: str = ""


ADMIN_ROLE = "admin"

CATALOG: list[Permission] = [
    # Point of sale
    Permission("dashboard.view", "Point of sale", "See the dashboard", "Today's sales summary on the home screen."),
    Permission("orders.take", "Point of sale", "Take orders",
               "Open and edit orders, add or remove items, send to kitchen, move tables."),
    Permission("orders.discount", "Point of sale", "Give discounts", "Apply a discount to an order."),
    Permission("orders.payment", "Point of sale", "Take payments",
               "Record and delete payments, pay and close orders, update delivery status."),
    Permission("orders.cancel", "Point of sale", "Cancel orders and void items",
               "Cancel a whole order, or void an item already sent to the kitchen."),
    Permission("orders.reopen", "Point of sale", "Reopen completed orders"),
    Permission("kitchen.view", "Point of sale", "Use the kitchen display", "See tickets and mark items cooking or ready."),
    Permission("tables.status", "Point of sale", "Change table status", "Mark a table free, occupied or reserved."),
    Permission("reservations.manage", "Point of sale", "Take reservations and run the waitlist",
               "Book, change, cancel and seat reservations; add and seat walk-ins. Seating also needs Take orders."),
    Permission("online_orders.manage", "Point of sale", "Accept or reject online orders",
               "The Online Orders screen: orders customers placed by web chat or WhatsApp. Accepting one creates the "
               "order and sends it to the kitchen."),
    Permission("customers.edit", "Point of sale", "Add and edit customers"),
    Permission("customers.delete", "Point of sale", "Delete customers"),
    # Cash
    Permission("shifts.till", "Cash", "Run own cash shift", "Open, pay in or out, and close their own till shift."),
    Permission("shifts.manage", "Cash", "Manage all cash shifts", "See every shift, act on others' shifts and review over/short."),
    Permission("expenses.manage", "Cash", "Manage expenses", "Record expenses and edit expense categories."),
    # Menu and setup
    Permission("menu.manage", "Menu and setup", "Edit menu, prices and recipes"),
    Permission("menu.availability", "Menu and setup", "Mark menu items available or sold out"),
    Permission("tables.manage", "Menu and setup", "Edit dining areas and tables"),
    Permission("settings.manage", "Menu and setup", "Change restaurant settings", "Name, tax, service charge, currency."),
    Permission("devices.manage", "Menu and setup", "Manage devices and kitchen stations",
               "Add printers, KDS screens and card readers, pair screens, test printers and route categories to stations."),
    # Inventory
    Permission("inventory.view", "Inventory", "See stock, suppliers and stock history"),
    Permission("inventory.manage", "Inventory", "Manage stock",
               "Items, units, suppliers, purchases (GRN) and store-to-kitchen issues."),
    Permission("inventory.adjust_kitchen", "Inventory", "Adjust kitchen stock", "Record wastage or corrections in the kitchen."),
    Permission("inventory.adjust_store", "Inventory", "Adjust store stock", "Record wastage or corrections in any location."),
    Permission("purchase_orders.view", "Inventory", "See purchase orders and reorder suggestions"),
    Permission("purchase_orders.edit", "Inventory", "Create and edit purchase orders"),
    Permission("purchase_orders.approve", "Inventory", "Approve purchase orders"),
    # Staff
    Permission("staff.manage", "Staff", "Manage staff schedule and timesheets",
               "Edit the roster, fix and approve time entries, see pay rates."),
    # Reports and AI
    Permission("reports.view", "Reports and AI", "Run all reports"),
    Permission("reports.day_end", "Reports and AI", "Run the Day-End (Z) report"),
    Permission("analyst.use", "Reports and AI", "Use Ask AI (Business Analyst)",
               "The analyst reads the reports this role can run."),
    Permission("ai.reorder", "Reports and AI", "Run the Inventory Agent and decide its reorders"),
    Permission("ai.price_change", "Reports and AI", "Run the Pricing Agent and decide its price changes"),
    Permission("ai.insights", "Reports and AI", "See the AI morning brief and refresh it",
               "AI Insights on the dashboard: yesterday's results, stock to reorder and unusual voids, discounts or cash."),
    Permission("alerts.view", "Reports and AI", "See and handle loss prevention and kitchen alerts",
               "The Alerts screen: unusual voids, discounts, removed payments, cash over/short, ingredient variance, "
               "late kitchen tickets and short-staffed hours. Acknowledge or dismiss alerts and run the scan."),
    Permission("audit.view", "Reports and AI", "See the audit log"),
    # Administration (admin only)
    Permission("users.manage", "Administration", "Manage users", "Only the admin role can have this."),
    Permission("roles.manage", "Administration", "Edit roles and permissions", "Only the admin role can have this."),
    Permission("backup.manage", "Administration", "Back up and restore", "Only the admin role can have this."),
]

PERMISSIONS: dict[str, Permission] = {p.key: p for p in CATALOG}
ALL_KEYS: frozenset[str] = frozenset(PERMISSIONS)
ADMIN_ONLY: frozenset[str] = frozenset({"users.manage", "roles.manage", "backup.manage"})

_FOH = ("manager", "cashier", "waiter")
_TILL = ("manager", "cashier")
_STORE = ("manager", "storekeeper")


def _grants() -> dict[str, set[str]]:
    by_perm: dict[str, tuple[str, ...]] = {
        "dashboard.view": _TILL,
        "orders.take": _FOH,
        "orders.discount": _TILL,
        "orders.payment": _TILL,
        "orders.cancel": _TILL,
        "orders.reopen": ("manager",),
        "kitchen.view": ("manager", "kitchen", "cashier", "waiter"),
        "tables.status": _FOH,
        "reservations.manage": _FOH,
        "online_orders.manage": _TILL,
        "customers.edit": _FOH,
        "customers.delete": ("manager",),
        "shifts.till": _TILL,
        "shifts.manage": ("manager",),
        "expenses.manage": ("manager",),
        "menu.manage": ("manager",),
        "menu.availability": ("manager", "kitchen", "cashier"),
        "tables.manage": ("manager",),
        "settings.manage": ("manager",),
        "devices.manage": ("manager",),
        "inventory.view": (*_STORE, "kitchen"),
        "inventory.manage": _STORE,
        "inventory.adjust_kitchen": (*_STORE, "kitchen"),
        "inventory.adjust_store": _STORE,
        "purchase_orders.view": (*_STORE, "kitchen"),
        "purchase_orders.edit": _STORE,
        "purchase_orders.approve": ("manager",),
        "staff.manage": ("manager",),
        "reports.view": ("manager",),
        "reports.day_end": _TILL,
        "analyst.use": ("manager",),
        "ai.reorder": _STORE,
        "ai.price_change": ("manager",),
        "ai.insights": ("manager",),
        "alerts.view": ("manager",),
        "audit.view": ("manager",),
    }
    out: dict[str, set[str]] = {r: set() for r in ("manager", "cashier", "waiter", "kitchen", "storekeeper")}
    for perm, roles in by_perm.items():
        for r in roles:
            out[r].add(perm)
    return out


DEFAULT_GRANTS: dict[str, set[str]] = _grants()

BUILT_IN_ROLES: list[tuple[str, str, str]] = [
    ("admin", "Admin", "Owner or IT. Has every permission; cannot be changed."),
    ("manager", "Manager", "Runs the restaurant day to day."),
    ("cashier", "Cashier", "Takes orders and payments and runs a till."),
    ("waiter", "Waiter", "Takes orders at tables."),
    ("kitchen", "Kitchen", "Kitchen display and kitchen stock."),
    ("storekeeper", "Storekeeper", "Stock, suppliers and purchasing."),
]


def permissions_for_role(db: Session, role: str) -> frozenset[str]:
    """Permission keys held by a role (admin: all of them)."""
    if role == ADMIN_ROLE:
        return ALL_KEYS
    from .models import RolePermission

    keys = db.scalars(select(RolePermission.permission).where(RolePermission.role_key == role)).all()
    return frozenset(k for k in keys if k in PERMISSIONS and k not in ADMIN_ONLY)


def ensure_default_roles(db: Session) -> bool:
    """Create the built-in roles and their default permissions if the roles table is empty
    (new database, or a backup from before roles were editable). Returns True if it seeded."""
    from .models import Role, RolePermission

    if db.scalar(select(Role.key).limit(1)) is not None:
        return False
    for key, name, desc in BUILT_IN_ROLES:
        db.add(Role(key=key, name=name, description=desc, is_system=True))
    db.flush()
    for role, perms in DEFAULT_GRANTS.items():
        db.add_all(RolePermission(role_key=role, permission=p) for p in sorted(perms))
    db.flush()
    return True
