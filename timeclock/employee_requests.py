"""Inaccuracy claims and time-off requests, sent by employees through Dudleya
(PoppyClock).

Who sees and decides them:

* **The decider** is the employee's supervisor, or their manager if the org
  sheet gives them no supervisor (Payroll if neither). Only the decider, or
  Payroll, approves/denies time off, resolves claims, and corrects the punches
  behind a claim. The crew lead can read their crew's requests on the field
  app but can't act on them.
* **Time off** is pending until decided. Approve needs no note; deny needs a
  reason. Approved time off shows on the employee's week (and so on the signed
  timesheet and the PDF) and is paid through the iSolved export.
* Dudleya polls for decisions; Timeclock never calls Dudleya.

Hours per day follow the meal rule (over 5 h, 30 minutes come out, never below
5 h). Timeclock recomputes them rather than trusting the sender.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, or_, select, update

from . import db, hours, service
from .db import claims, employees, time_off
from .service import Refused

KINDS = ("pto", "sick")
MAX_DAYS = 60
MEAL_AFTER_MIN, MEAL_MIN = 300, 30


# --------------------------------------------------------------------------- #
#  Who decides
# --------------------------------------------------------------------------- #

def decider(conn, emp) -> dict:
    """{role, label, viridian_username} of whoever decides for this employee."""
    for s in service.planned_steps(conn, emp):
        if s["role"] in ("supervisor", "manager"):
            return {"role": s["role"], "label": s["label"],
                    "viridian_username": s.get("viridian_username")}
    return {"role": "payroll", "label": "Payroll", "viridian_username": None}


def may_decide(conn, v, payroll: bool, emp) -> bool:
    if payroll:
        return True
    user = decider(conn, emp)["viridian_username"]
    return bool(user) and user == v["username"]


def _decidable_ids(conn, v, payroll: bool):
    """Employee ids this Viridian user decides for (None = everyone, for Payroll)."""
    if payroll:
        return None
    rows = conn.execute(select(employees).where(employees.c.active.is_(True))).mappings().all()
    return [r["id"] for r in rows if may_decide(conn, v, False, dict(r))]


# --------------------------------------------------------------------------- #
#  Parsing what Dudleya sends
# --------------------------------------------------------------------------- #

def _when(value) -> datetime:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return db.utcnow()
    return at if at.tzinfo else at.replace(tzinfo=hours.TZ)


def _hhmm(value) -> time:
    try:
        h, m = str(value).strip().split(":")[:2]
        return time(int(h), int(m))
    except (TypeError, ValueError):
        raise Refused("Times must be HH:MM.")


def minutes_off(start: time, end: time) -> int:
    span = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
    if span <= 0:
        raise Refused("The end time must be after the start time.")
    if span > MEAL_AFTER_MIN:
        span = max(MEAL_AFTER_MIN, span - MEAL_MIN)
    return span


def _uuid(d) -> str:
    u = str(d.get("uuid") or "").strip()
    if not u or len(u) > 64:
        raise Refused("uuid is required.")
    return u


def _existing(conn, table, uuid, emp):
    row = conn.execute(select(table).where(table.c.uuid == uuid)).mappings().first()
    if row and row["employee_id"] != emp["id"]:
        raise Refused("That uuid belongs to someone else.", 409)
    return row


# --------------------------------------------------------------------------- #
#  Claims
# --------------------------------------------------------------------------- #

def add_claim(conn, emp, d: dict):
    uuid = _uuid(d)
    if _existing(conn, claims, uuid, emp):
        return                                    # a resend
    text = str(d.get("text") or "").strip()
    if not text:
        raise Refused("The claim is empty.")
    try:
        week = service.parse_week(d.get("week_start"))
    except ValueError:
        raise Refused("week_start must be a date, YYYY-MM-DD.")
    conn.execute(claims.insert().values(
        uuid=uuid, employee_id=emp["id"], week_start=week, text=text[:5000],
        lang=str(d.get("lang") or "en")[:8], status="open", created_at=_when(d.get("created_at"))))
    db.audit(conn, f"dudleya:{emp['employee_number']}", "claim", uuid=uuid, week=week.isoformat())


def resolve_claim(conn, uuid, v, payroll: bool, response: str):
    row = conn.execute(select(claims).where(claims.c.uuid == uuid)).mappings().first()
    if not row:
        raise Refused("No such claim.", 404)
    emp = service.employee(conn, id=row["employee_id"])
    if not may_decide(conn, v, payroll, emp):
        raise Refused("Only this employee's supervisor (or Payroll) can resolve it.", 403)
    conn.execute(update(claims).where(claims.c.uuid == uuid).values(
        status="resolved", response=(response or "").strip()[:2000] or None,
        resolved_by=v["name"], resolved_by_viridian=v["username"], resolved_at=db.utcnow()))
    db.audit(conn, v["username"], "resolve_claim", uuid=uuid)


def _claim_public(r, emp=None) -> dict:
    out = {"uuid": r["uuid"], "week_start": r["week_start"].isoformat(), "text": r["text"],
           "lang": r["lang"], "status": r["status"], "response": r["response"],
           "resolved_by": r["resolved_by"],
           "resolved_at": r["resolved_at"].isoformat() if r["resolved_at"] else None,
           "created_at": r["created_at"].isoformat()}
    if emp:
        out.update(employee_number=emp["employee_number"], name=emp["display_name"])
    return out


# --------------------------------------------------------------------------- #
#  Time off
# --------------------------------------------------------------------------- #

def add_time_off(conn, emp, d: dict):
    uuid = _uuid(d)
    if _existing(conn, time_off, uuid, emp):
        return
    kind = str(d.get("kind") or "").lower()
    if kind not in KINDS:
        raise Refused("kind must be pto or sick.")
    try:
        start, end = date.fromisoformat(str(d.get("start_date"))), date.fromisoformat(str(d.get("end_date")))
    except ValueError:
        raise Refused("Dates must be YYYY-MM-DD.")
    if end < start:
        start, end = end, start
    days = (end - start).days + 1
    if days > MAX_DAYS:
        raise Refused(f"A request can cover at most {MAX_DAYS} days.")
    t0, t1 = _hhmm(d.get("start_time")), _hhmm(d.get("end_time"))
    per_day = round(minutes_off(t0, t1) / 60, 2)
    conn.execute(time_off.insert().values(
        uuid=uuid, employee_id=emp["id"], kind=kind, start_date=start, end_date=end,
        start_time=t0.strftime("%H:%M"), end_time=t1.strftime("%H:%M"), days=days,
        hours_per_day=per_day, total_hours=round(per_day * days, 2), status="pending",
        created_at=_when(d.get("created_at"))))
    db.audit(conn, f"dudleya:{emp['employee_number']}", "time_off_request", uuid=uuid,
             kind=kind, start=start.isoformat(), end=end.isoformat())


def decide_time_off(conn, uuid, v, payroll: bool, approve: bool, reason: str = ""):
    row = conn.execute(select(time_off).where(time_off.c.uuid == uuid)).mappings().first()
    if not row:
        raise Refused("No such request.", 404)
    emp = service.employee(conn, id=row["employee_id"])
    if not may_decide(conn, v, payroll, emp):
        raise Refused("Only this employee's supervisor (or Payroll) can decide it.", 403)
    reason = (reason or "").strip()
    if not approve and not reason:
        raise Refused("Say why it's denied.")
    conn.execute(update(time_off).where(time_off.c.uuid == uuid).values(
        status="approved" if approve else "denied", reason=None if approve else reason[:2000],
        decided_by=v["name"], decided_by_viridian=v["username"], decided_at=db.utcnow()))
    db.audit(conn, v["username"], "approve_time_off" if approve else "deny_time_off", uuid=uuid)


def _time_off_public(r, emp=None) -> dict:
    out = {"uuid": r["uuid"], "kind": r["kind"], "start_date": r["start_date"].isoformat(),
           "end_date": r["end_date"].isoformat(), "start_time": r["start_time"],
           "end_time": r["end_time"], "days": r["days"], "hours_per_day": r["hours_per_day"],
           "total_hours": r["total_hours"], "status": r["status"], "reason": r["reason"],
           "decided_by": r["decided_by"],
           "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
           "created_at": r["created_at"].isoformat()}
    if emp:
        out.update(employee_number=emp["employee_number"], name=emp["display_name"])
    return out


def approved_days(conn, emp_id, first: date, last: date) -> dict[date, list[dict]]:
    """{day: [{kind, hours, start_time, end_time}]} for approved time off."""
    rows = conn.execute(select(time_off).where(
        time_off.c.employee_id == emp_id, time_off.c.status == "approved",
        time_off.c.start_date <= last, time_off.c.end_date >= first)).mappings().all()
    out: dict[date, list[dict]] = {}
    for r in rows:
        d = max(first, r["start_date"])
        while d <= min(last, r["end_date"]):
            out.setdefault(d, []).append({"kind": r["kind"], "hours": r["hours_per_day"],
                                          "start_time": r["start_time"], "end_time": r["end_time"]})
            d += timedelta(days=1)
    return out


# --------------------------------------------------------------------------- #
#  Lists
# --------------------------------------------------------------------------- #

def for_employee(conn, emp) -> dict:
    """What Dudleya pulls back: the status of everything this employee sent."""
    c = conn.execute(select(claims).where(claims.c.employee_id == emp["id"])
                     .order_by(claims.c.created_at.desc())).mappings().all()
    t = conn.execute(select(time_off).where(time_off.c.employee_id == emp["id"])
                     .order_by(time_off.c.created_at.desc())).mappings().all()
    return {"claims": [{"uuid": r["uuid"], "status": r["status"], "response": r["response"]} for r in c],
            "time_off": [{"uuid": r["uuid"], "status": r["status"], "reason": r["reason"],
                          "decided_by": r["decided_by"],
                          "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None}
                         for r in t]}


def _recent_cut():
    return db.utcnow() - timedelta(days=60)


def _listing(conn, ids, decided_by=None):
    """Claims and time off for these employees: everything open, plus what was
    decided in the last 60 days (and approved time off still ahead)."""
    people = {e["id"]: dict(e) for e in conn.execute(select(employees)).mappings()}
    cq, tq = select(claims), select(time_off)
    if ids is not None:
        if not ids:
            return {"claims": [], "time_off": []}
        cq, tq = cq.where(claims.c.employee_id.in_(ids)), tq.where(time_off.c.employee_id.in_(ids))
    cut, today = _recent_cut(), hours.week_start_for(db.utcnow())
    cq = cq.where(or_(claims.c.status == "open", claims.c.resolved_at >= cut))
    tq = tq.where(or_(time_off.c.status == "pending", time_off.c.decided_at >= cut,
                      and_(time_off.c.status == "approved", time_off.c.end_date >= today)))
    cl = [_claim_public(r, people[r["employee_id"]]) for r in
          conn.execute(cq.order_by(claims.c.created_at.desc()).limit(200)).mappings()]
    to = [_time_off_public(r, people[r["employee_id"]]) for r in
          conn.execute(tq.order_by(time_off.c.start_date).limit(300)).mappings()]
    # open/pending first
    cl.sort(key=lambda x: x["status"] != "open")
    to.sort(key=lambda x: x["status"] != "pending")
    return {"claims": cl, "time_off": to}


def for_viridian(conn, v, payroll: bool) -> dict:
    out = _listing(conn, _decidable_ids(conn, v, payroll))
    for item in out["claims"] + out["time_off"]:
        item["can_decide"] = True
    return out


def for_crew(conn, lead) -> dict:
    """Read-only, for the crew lead on the field app."""
    return _listing(conn, [e["id"] for e in service.crew(conn, lead)])


def attention(conn, v, payroll: bool) -> dict:
    """Counts for the badge on Viridian's Time Clock tile."""
    ids = _decidable_ids(conn, v, payroll)
    cq = select(claims.c.uuid).where(claims.c.status == "open")
    tq = select(time_off.c.uuid).where(time_off.c.status == "pending")
    if ids is not None:
        cq, tq = cq.where(claims.c.employee_id.in_(ids)), tq.where(time_off.c.employee_id.in_(ids))
    n_claims = len(conn.execute(cq).all()) if ids != [] else 0
    n_off = len(conn.execute(tq).all()) if ids != [] else 0
    n_sheets = len(service.queue_for(conn, v, payroll))
    return {"timesheets": n_sheets, "time_off": n_off, "claims": n_claims,
            "total": n_sheets + n_off + n_claims}
