import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import insights as insights_service
from . import loss_prevention, ops_monitor
from . import online_orders as online_service
from .backup import auto_backup_if_due
from .config import settings
from .database import SessionLocal
from .migrate import run_migrations
from .routers import (
    alerts,
    analyst,
    audit_log,
    auth,
    backup,
    customers,
    devices,
    expenses,
    insights,
    inventory,
    menu,
    menu_engineering,
    online_orders,
    order_assistant,
    orders,
    printing,
    proposals,
    public_order,
    purchase_orders,
    reports,
    reservations,
    roles,
    shifts,
    staff,
    tables,
    whatsapp,
)
from .routers import modifiers
from .routers import settings as settings_router
from .seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.secret_key == "change-me-in-production":
        logging.getLogger("uvicorn.error").warning("SECRET_KEY is the default value - set a strong SECRET_KEY before going live")
    run_migrations()
    with SessionLocal() as db:
        seed(db, demo=settings.seed_demo_data)
    tasks = []
    if settings.backup_interval_hours > 0:
        tasks.append(asyncio.create_task(_auto_backup_loop()))
    if settings.insights_scheduler:
        tasks.append(asyncio.create_task(_insights_loop()))
    if settings.monitor_scheduler:
        tasks.append(asyncio.create_task(_monitor_loop()))
    yield
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def _auto_backup_loop():
    log = logging.getLogger("uvicorn.error")
    await asyncio.sleep(30)  # let startup settle
    while True:
        try:
            await asyncio.to_thread(auto_backup_if_due)
        except Exception:  # never let a failed backup take the app down
            log.exception("Automatic backup failed")
        await asyncio.sleep(15 * 60)


async def _insights_loop():
    """Run the AI morning brief once a day at the time set in Settings (see app/insights.py)."""
    log = logging.getLogger("uvicorn.error")
    await asyncio.sleep(45)  # let startup settle
    while True:
        try:
            await insights_service.scheduled_run_if_due()
        except Exception:  # never let the brief take the app down
            log.exception("AI morning brief scheduler failed")
        await asyncio.sleep(60)


async def _monitor_loop():
    """Every minute: raise or clear kitchen delay alerts, and run the nightly Loss Prevention scan when due
    (app/ops_monitor.py, app/loss_prevention.py)."""
    log = logging.getLogger("uvicorn.error")
    await asyncio.sleep(40)  # let startup settle

    def sync():
        with SessionLocal() as db:
            ops_monitor.sync_kitchen_alerts(db)
        with SessionLocal() as db:
            online_service.purge_old_chats(db)  # customer chat text is kept 2 hours at most

    while True:
        try:
            await asyncio.to_thread(sync)
        except Exception:  # never let the monitor take the app down
            log.exception("Kitchen delay monitor failed")
        try:
            await loss_prevention.scheduled_scan_if_due()
        except Exception:
            log.exception("Loss prevention scheduler failed")
        await asyncio.sleep(60)


app = FastAPI(title="Restaurant Management System", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth, roles, audit_log, alerts, analyst, backup, settings_router, menu, menu_engineering, modifiers, tables, customers, orders, order_assistant, online_orders, public_order, whatsapp, inventory, purchase_orders, proposals, insights, shifts, staff, expenses, reports, reservations, devices, printing):
    app.include_router(r.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
