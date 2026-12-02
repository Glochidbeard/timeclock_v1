"""The iSolved payroll import file.

Matches the iSolved import template (Ryan's ``iSolved_10242026_11062026``):
``Key,#Name,PayItem,Hours,Dollars``, unquoted, CRLF line endings. One row per
employee per kind of hours; ``Key`` is the employee number, ``#Name`` is
"First Last", hours are written without trailing zeros (``80``, ``2.5``) and
``Dollars`` is always ``0``. It's uploaded into iSolved by hand; there is no
API between the two.

* **Worked hours** (regular / overtime / double time) come only from fully
  approved timesheets, as frozen at the employee's signature.
* **PTO and sick** come from approved time-off requests, by day.
* The period is a run of pay weeks: every week that *starts* between ``from``
  and ``to``. Anyone with hours or time off in it whose week isn't fully
  approved is listed in ``missing`` and left out of the file, so nothing is
  paid that hasn't been signed off.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta

from sqlalchemy import select

from . import hours, service
from .db import employees, time_off, timesheets
from .employee_requests import approved_days

# Codes from the iSolved template. The template has no double-time code:
# "EDouble Time" is a guess; confirm it with Ryan before paying double time.
# (The template also has EHOL for holidays, which Timeclock doesn't track.)
PAY_ITEMS = {
    "regular": "EHourly Regular",
    "overtime": "EOvertime",
    "double_time": "EDouble Time",
    "pto": "EPTO",
    "sick": "ESick",
}
HEADER = ["Key", "#Name", "PayItem", "Hours", "Dollars"]


def weeks_in(first: date, last: date) -> list[date]:
    """Pay weeks (their Saturday start) that start between first and last."""
    if last < first:
        first, last = last, first
    w = service.parse_week(first.isoformat())
    if w < first:
        w += timedelta(days=7)
    out = []
    while w <= last:
        out.append(w)
        w += timedelta(days=7)
    return out


def build(conn, first: date, last: date) -> dict:
    weeks = weeks_in(first, last)
    out = {"from": first.isoformat(), "to": last.isoformat(),
           "weeks": [w.isoformat() for w in weeks], "rows": [], "missing": []}
    if not weeks:
        return out
    span_end = weeks[-1] + timedelta(days=6)
    sheets = {(r["employee_id"], r["week_start"]): dict(r) for r in conn.execute(
        select(timesheets).where(timesheets.c.week_start.in_(weeks))).mappings()}
    with_off = {r[0] for r in conn.execute(select(time_off.c.employee_id).where(
        time_off.c.status == "approved", time_off.c.start_date <= span_end,
        time_off.c.end_date >= weeks[0]))}
    people = conn.execute(select(employees).order_by(employees.c.display_name)).mappings().all()

    for emp in people:
        sums = dict.fromkeys(PAY_ITEMS, 0.0)
        off = approved_days(conn, emp["id"], weeks[0], span_end) if emp["id"] in with_off else {}
        for w in weeks:
            sheet = sheets.get((emp["id"], w))
            week_off = [t for d, ts in off.items() if w <= d <= w + timedelta(days=6) for t in ts]
            if sheet and sheet["status"] == "approved":
                t = (sheet["snapshot"] or {}).get("totals", {})
                for k in ("regular", "overtime", "double_time"):
                    sums[k] += float(t.get(k) or 0)
                for t in week_off:
                    sums[t["kind"]] += float(t["hours"])
            elif sheet or week_off or _worked(conn, emp["id"], w):
                out["missing"].append({
                    "employee_number": emp["employee_number"], "name": emp["display_name"],
                    "week_start": w.isoformat(),
                    "status": sheet["status"] if sheet else "open"})
        for k, code in PAY_ITEMS.items():
            if sums[k] > 0:
                out["rows"].append({"key": emp["employee_number"], "name": isolved_name(emp),
                                    "pay_item": code, "hours": hours_text(sums[k])})
    return out


def isolved_name(emp) -> str:
    """"First Last", without a nickname in parentheses or any commas."""
    name = re.sub(r"\s*\([^)]*\)", "", emp["display_name"] or "")
    return " ".join(name.replace(",", " ").split())


def hours_text(h: float) -> str:
    """80, 2.5, 35.45: two decimals at most, no trailing zeros."""
    return f"{h:.2f}".rstrip("0").rstrip(".")


def _worked(conn, emp_id, week_start) -> bool:
    s, e = hours.week_bounds(week_start)
    return bool(service.live_punches(conn, emp_id, s, e))


def to_csv(report: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow(HEADER)
    for r in report["rows"]:
        w.writerow([r["key"], r["name"], r["pay_item"], r["hours"], "0"])
    return buf.getvalue()
