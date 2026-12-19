"""The "unusual for this person" rule, shared by the AI morning brief and Loss Prevention.

A staff member's discounts, voids/cancellations or refunds on one day are compared with their own daily
average over the BASELINE_DAYS days before it. They are unusual when there are at least MIN_COUNT of them
and their value is at least TIMES_USUAL times the person's usual day (or the person had none at all in the
baseline). Both features call the functions here, so the dashboard brief and the Alerts screen always agree
on who was flagged.

Everything here reads through the analyst's READ ONLY, always-rolled-back sessions.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import analyst
from .routers.reports import REPORTS, execute_report
from .utils import get_app_settings

BASELINE_DAYS = 28
MIN_COUNT = 2
TIMES_USUAL = 2


def num(v) -> float:
    return round(float(v or 0), 2)


def report(key: str, d_from: date | None, d_to: date | None) -> dict:
    with analyst.read_only_session() as db:
        return execute_report(db, REPORTS[key], d_from, d_to)


def is_unusual(count: int, value: float, usual_daily_value: float) -> bool:
    """Several of them, and at least double the person's usual day (or no history at all)."""
    return count >= MIN_COUNT and (usual_daily_value == 0 or value >= TIMES_USUAL * usual_daily_value)


def by_staff(rows: list[dict], staff_key: str, value_key: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        s = out.setdefault(r.get(staff_key) or "-", {"count": 0, "value": 0.0})
        s["count"] += 1
        s["value"] += float(r.get(value_key) or 0)
    return out


def compare_staff(day: dict[str, dict], baseline: dict[str, dict]) -> list[dict]:
    out = []
    for staff, cur in day.items():
        base = baseline.get(staff, {"count": 0, "value": 0.0})
        avg_count = round(base["count"] / BASELINE_DAYS, 2)
        avg_value = round(base["value"] / BASELINE_DAYS, 2)
        value = round(cur["value"], 2)
        times = round(value / avg_value, 1) if avg_value else None
        flagged = is_unusual(cur["count"], value, avg_value)
        out.append({
            "staff": staff, "count": cur["count"], "value": value,
            "usual_daily_count": avg_count, "usual_daily_value": avg_value,
            "times_usual_value": times, "flagged": flagged,
            "why": (f"no such entries in the previous {BASELINE_DAYS} days" if flagged and avg_value == 0
                    else f"{times}x their usual daily value" if flagged else ""),
        })
    out.sort(key=lambda r: (-int(r["flagged"]), -r["value"]))
    return out


def baseline_range(day: date) -> tuple[date, date]:
    return day - timedelta(days=BASELINE_DAYS), day - timedelta(days=1)


def cash_shift_rows(day: date) -> tuple[list[dict], float]:
    """Cash shifts opened on `day` with their over/short, flagged when above the tolerance in Settings
    (or marked "Check" at close)."""
    shifts = report("shift-closings", day, day).get("rows") or []
    with analyst.read_only_session() as db:
        tolerance = num(get_app_settings(db).shift_variance_tolerance)
    rows = [
        {"shift_no": s["shift_no"], "cashier": s["cashier"], "status": s["status"],
         "expected_cash": s["expected_cash"], "counted_cash": s["counted_cash"],
         "over_short": s["variance"], "over_short_abs": None if s["variance"] is None else abs(s["variance"]),
         "result": ("not counted yet" if s["variance"] is None else "over" if s["variance"] > 0
                    else "short" if s["variance"] < 0 else "exact"),
         "flagged": s["flag"] == "Check" or (s["variance"] is not None and abs(s["variance"]) > tolerance)}
        for s in shifts
    ]
    return rows, tolerance


def staff_exceptions_for_day(day: date) -> dict:
    """Discounts and voids/cancellations per staff member on `day` against their usual day, and that day's
    cash shifts. The morning brief shows this for yesterday; Loss Prevention raises alerts from it."""
    b_from, b_to = baseline_range(day)
    disc_d = report("discounts", day, day).get("rows") or []
    disc_b = report("discounts", b_from, b_to).get("rows") or []
    canc_d = report("cancellations", day, day).get("rows") or []
    canc_b = report("cancellations", b_from, b_to).get("rows") or []
    cash, tolerance = cash_shift_rows(day)
    return {
        "date": day.isoformat(),
        "baseline": {"date_from": b_from.isoformat(), "date_to": b_to.isoformat(), "days": BASELINE_DAYS},
        "discounts_by_staff": compare_staff(by_staff(disc_d, "staff", "discount"), by_staff(disc_b, "staff", "discount")),
        "voids_and_cancellations_by_order_taker": compare_staff(
            by_staff(canc_d, "staff", "value"), by_staff(canc_b, "staff", "value")),
        "cash_shifts": cash,
        "cash_tolerance": tolerance,
        "notes": "staff in discounts is who took the order; voids and cancellations are grouped by the order taker. "
                 "flagged = unusual by the app's rule (2 or more, and at least double their usual day). "
                 "A cash shift is flagged when its over/short is above the allowed tolerance in Settings.",
    }
