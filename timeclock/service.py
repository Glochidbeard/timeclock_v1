"""Everything the routes do, as plain functions over a connection.

Permissions in one place:

* **Clocking.** A worker with a lead is clocked in/out (and their breaks
  logged) by that lead. A worker with no lead — or who is their own lead —
  clocks themselves, on the field app or from Viridian on the desktop.
  Payroll can add corrections for anyone.
* **Signing a week.** The chain is frozen when the employee signs:
  employee -> lead -> supervisor -> manager -> payroll, skipping any blank
  step, any step that would be the person approving themselves, and a
  manager who is also the supervisor. Leads sign on the field app; the
  employee signs there too, by typing their own PIN on the lead's device.
  Supervisors, managers and Payroll approve in Viridian.
* **Locking.** Once the employee has signed, that week's punches are frozen.
  Any later approver can return it (with a note), which unlocks it and starts
  the signatures over.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta

from sqlalchemy import and_, or_, select, update

from . import db, hours, roster
from .db import approvers, employees, name_aliases, punches, signatures, timesheets


class Refused(Exception):
    """A request that's understood but not allowed; message is for people."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
#  People
# --------------------------------------------------------------------------- #

def employee(conn, *, id=None, number=None, viridian=None):
    t = employees
    q = select(t)
    if id is not None:
        q = q.where(t.c.id == id)
    elif number is not None:
        q = q.where(t.c.employee_number == str(number).strip())
    else:
        q = q.where(t.c.viridian_username == viridian, t.c.active.is_(True))
    row = conn.execute(q).mappings().first()
    return dict(row) if row else None


def self_clocking(emp) -> bool:
    return emp["lead_id"] is None or emp["lead_id"] == emp["id"]


def crew(conn, lead):
    """The people this lead clocks: everyone they lead, themselves first."""
    rows = conn.execute(select(employees).where(
        employees.c.lead_id == lead["id"], employees.c.active.is_(True))
        .order_by(employees.c.display_name)).mappings().all()
    out = [dict(r) for r in rows]
    out.sort(key=lambda e: e["id"] != lead["id"])
    if not any(e["id"] == lead["id"] for e in out):
        out.insert(0, lead)
    return out


def public(emp) -> dict:
    return {"employee_number": emp["employee_number"], "name": emp["display_name"],
            "self_clocking": self_clocking(emp), "must_change_pin": emp["must_change_pin"]}


def approver_username(conn, name):
    if not name:
        return None
    return conn.execute(select(approvers.c.viridian_username)
                        .where(approvers.c.name == name)).scalar()


# --------------------------------------------------------------------------- #
#  Roster import
# --------------------------------------------------------------------------- #

def import_roster(conn, rows: list[roster.RosterRow], actor: str) -> dict:
    """Create/update every employee in the sheet (by employee #), link leads,
    register supervisor/manager names as approvers, and deactivate anyone no
    longer on the sheet. PINs and Viridian links are kept."""
    alias_rows = conn.execute(
        select(name_aliases.c.name, employees.c.employee_number)
        .join(employees, employees.c.id == name_aliases.c.employee_id)).all()
    aliases = {" ".join(roster._tokens(n)): num for n, num in alias_rows}
    plan = roster.plan_import(rows, aliases)

    existing = {r.employee_number: dict(r._mapping) for r in conn.execute(select(employees))}
    created = updated = 0
    for r in rows:
        values = dict(roster_name=r.name, display_name=r.display_name, lead_name=r.lead or None,
                      supervisor_name=r.supervisor or None, manager_name=r.manager or None,
                      active=True, updated_at=db.utcnow())
        if r.number in existing:
            conn.execute(update(employees).where(employees.c.employee_number == r.number)
                         .values(**values))
            updated += 1
        else:
            conn.execute(employees.insert().values(employee_number=r.number,
                                                   must_change_pin=True, **values))
            created += 1
    ids = {n: i for n, i in conn.execute(select(employees.c.employee_number, employees.c.id))}
    for r in rows:
        lead = plan.lead_of.get(r.number)
        conn.execute(update(employees).where(employees.c.employee_number == r.number)
                     .values(lead_id=ids.get(lead) if lead else None))
    gone = [n for n in existing if n not in {r.number for r in rows}]
    if gone:
        conn.execute(update(employees).where(employees.c.employee_number.in_(gone))
                     .values(active=False, lead_id=None))

    known = {n for (n,) in conn.execute(select(approvers.c.name))}
    for name in plan.approver_names:
        if name not in known:
            conn.execute(approvers.insert().values(
                name=name, viridian_username=roster.guess_username(name), confirmed=False))
    # Approvers who are also on the roster (Juniper, Lorraine...) get their
    # Viridian login linked to their own employee record for desktop clocking.
    for name, user in conn.execute(select(approvers.c.name, approvers.c.viridian_username)):
        num = roster.match_person(name, rows, aliases)
        if num and user:
            conn.execute(update(employees).where(employees.c.employee_number == num,
                                                 employees.c.viridian_username.is_(None))
                         .values(viridian_username=user))
    db.audit(conn, actor, "roster_import", created=created, updated=updated, deactivated=len(gone))
    return {"created": created, "updated": updated, "deactivated": len(gone),
            "unresolved_leads": {k: len(v) for k, v in plan.unresolved_leads.items()},
            "approvers": plan.approver_names}


# --------------------------------------------------------------------------- #
#  Punches
# --------------------------------------------------------------------------- #

def live_punches(conn, emp_id, since=None, until=None):
    q = select(punches).where(punches.c.employee_id == emp_id, punches.c.voided_at.is_(None))
    if since:
        q = q.where(punches.c.at >= since)
    if until:
        q = q.where(punches.c.at < until)
    return [dict(r) for r in conn.execute(q.order_by(punches.c.at, punches.c.uuid)).mappings()]


def status(conn, emp, now=None) -> dict:
    """Where someone is right now, plus today's punches."""
    now = now or db.utcnow()
    recent = live_punches(conn, emp["id"], since=now - timedelta(hours=36))
    state = hours.state_after(recent)
    day = hours.work_day(now)
    today = [p for p in recent if hours.work_day(p["at"]) == day]
    week = hours.week_start_for(now)
    s, e = hours.week_bounds(week)
    worked = hours.compute_week(live_punches(conn, emp["id"], s, e), week, now)
    since = None
    if recent and state != "out":
        since = recent[-1]["at"].isoformat()
    return {**public(emp), "state": state, "since": since,
            "today": [{"kind": p["kind"], "at": p["at"].isoformat()} for p in today],
            "week_worked": worked["totals"]["worked"]}


def _week_locked(conn, emp_id, at: datetime) -> bool:
    ws = hours.week_start_for(at)
    st = conn.execute(select(timesheets.c.status).where(
        timesheets.c.employee_id == emp_id, timesheets.c.week_start == ws)).scalar()
    return st in ("in_review", "approved")


def may_clock(actor_emp, target) -> bool:
    if actor_emp["id"] == target["id"]:
        return self_clocking(target)
    return target["lead_id"] == actor_emp["id"]


def record_punches(conn, items: list[dict], *, actor_emp=None, viridian_user=None,
                   payroll=False, source="field", device=""):
    """Apply punches idempotently, in time order per person. Returns
    (accepted uuids, rejected [{uuid, reason}])."""
    accepted, rejected = [], []
    parsed = []
    for it in items:
        try:
            uuid = str(it["uuid"])[:64]
            kind = it["kind"]
            at = datetime.fromisoformat(str(it["at"]).replace("Z", "+00:00"))
            if at.tzinfo is None:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            rejected.append({"uuid": str(it.get("uuid", "")), "reason": "malformed punch"})
            continue
        if kind not in db.PUNCH_KINDS:
            rejected.append({"uuid": uuid, "reason": f"unknown punch kind {kind!r}"})
            continue
        parsed.append((at, uuid, kind, str(it.get("employee_number", "")).strip()))

    for at, uuid, kind, number in sorted(parsed):
        if conn.execute(select(punches.c.uuid).where(punches.c.uuid == uuid)).first():
            accepted.append(uuid)                    # already have it: a retry
            continue
        target = employee(conn, number=number) if number else actor_emp
        if not target or not target["active"]:
            rejected.append({"uuid": uuid, "reason": "unknown employee"})
            continue
        if payroll:
            allowed = True
        elif viridian_user:
            allowed = target["viridian_username"] == viridian_user and self_clocking(target)
        else:
            allowed = may_clock(actor_emp, target)
        if not allowed:
            rejected.append({"uuid": uuid, "reason": f"you can't clock {target['display_name']}"})
            continue
        if at > db.utcnow() + timedelta(minutes=5):
            rejected.append({"uuid": uuid, "reason": "time is in the future"})
            continue
        if _week_locked(conn, target["id"], at):
            rejected.append({"uuid": uuid, "reason": "that week is signed — ask an approver to return it"})
            continue
        history = live_punches(conn, target["id"], since=at - timedelta(hours=36),
                               until=at + timedelta(hours=36))
        why = hours.check_sequence(history, {"uuid": uuid, "kind": kind, "at": at})
        if why:
            rejected.append({"uuid": uuid, "reason": f"{target['display_name']}: {why}"})
            continue
        conn.execute(punches.insert().values(
            uuid=uuid, employee_id=target["id"], kind=kind, at=at, source=source,
            recorded_by_employee_id=actor_emp["id"] if actor_emp else None,
            recorded_by_viridian=viridian_user, device_label=device[:80]))
        accepted.append(uuid)
    return accepted, rejected


def void_punch(conn, uuid, actor: str, reason: str):
    row = conn.execute(select(punches).where(punches.c.uuid == uuid)).mappings().first()
    if not row or row["voided_at"]:
        raise Refused("No such punch.", 404)
    if _week_locked(conn, row["employee_id"], row["at"]):
        raise Refused("That week is signed — return it before correcting punches.", 409)
    conn.execute(update(punches).where(punches.c.uuid == uuid)
                 .values(voided_at=db.utcnow(), voided_by=actor, void_reason=reason or "corrected"))
    db.audit(conn, actor, "void_punch", uuid=uuid, reason=reason)


# --------------------------------------------------------------------------- #
#  Weeks and timesheets
# --------------------------------------------------------------------------- #

def parse_week(value) -> date:
    if not value:
        return hours.week_start_for(db.utcnow())
    d = date.fromisoformat(str(value))
    return hours.week_start_for(datetime.combine(d, datetime.min.time(), hours.TZ)
                                + timedelta(hours=12))


def week_view(conn, emp, week_start: date) -> dict:
    s, e = hours.week_bounds(week_start)
    ps = live_punches(conn, emp["id"], s, e)
    view = hours.compute_week(ps, week_start, db.utcnow())
    view["punches"] = [{"uuid": p["uuid"], "kind": p["kind"], "at": p["at"].isoformat(),
                        "source": p["source"]} for p in ps]
    view["employee"] = {"employee_number": emp["employee_number"], "name": emp["display_name"]}
    from .employee_requests import approved_days          # (it imports this module)
    off = approved_days(conn, emp["id"], week_start, week_start + timedelta(days=6))
    for d in view["days"]:
        d["time_off"] = off.get(date.fromisoformat(d["date"]), [])
    view["totals"]["time_off"] = round(sum(t["hours"] for d in view["days"] for t in d["time_off"]), 2)
    sheet = timesheet_row(conn, emp["id"], week_start)
    view["timesheet"] = sheet_public(conn, sheet, emp) if sheet else {
        "status": "open", "steps": planned_steps(conn, emp), "current_step": 0, "signatures": []}
    return view


def timesheet_row(conn, emp_id, week_start):
    row = conn.execute(select(timesheets).where(
        timesheets.c.employee_id == emp_id, timesheets.c.week_start == week_start)
    ).mappings().first()
    return dict(row) if row else None


def planned_steps(conn, emp) -> list[dict]:
    """The approval chain for this employee, per the org sheet right now."""
    steps = [{"role": "employee", "label": emp["display_name"], "employee_id": emp["id"]}]
    if emp["lead_id"] and emp["lead_id"] != emp["id"]:
        lead = employee(conn, id=emp["lead_id"])
        if lead:
            steps.append({"role": "lead", "label": lead["display_name"], "employee_id": lead["id"]})
    own = emp["viridian_username"]
    seen = set()
    for role, name in (("supervisor", emp["supervisor_name"]), ("manager", emp["manager_name"])):
        user = approver_username(conn, name)
        if not name or (own and user == own) or name in seen:
            continue
        seen.add(name)
        steps.append({"role": role, "label": name, "viridian_username": user})
    steps.append({"role": "payroll", "label": "Payroll"})
    return steps


def sheet_public(conn, sheet, emp) -> dict:
    sigs = conn.execute(select(signatures).where(signatures.c.timesheet_id == sheet["id"])
                        .order_by(signatures.c.signed_at)).mappings().all()
    return {
        "id": sheet["id"], "status": sheet["status"], "round": sheet["round"],
        "steps": sheet["steps"], "current_step": sheet["current_step"],
        "content_hash": sheet["content_hash"], "return_note": sheet["return_note"],
        "approved_at": sheet["approved_at"].isoformat() if sheet["approved_at"] else None,
        "signatures": [{
            "round": s["round"], "step_index": s["step_index"], "role": s["role"],
            "action": s["action"], "signer": s["signer_label"], "method": s["method"],
            "signed_at": s["signed_at"].isoformat(), "note": s["note"],
            "content_hash": s["content_hash"],
        } for s in sigs],
    }


def _hash(snapshot: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
                          .encode()).hexdigest()


def _snapshot(conn, emp, week_start):
    view = week_view(conn, emp, week_start)
    view.pop("timesheet", None)
    return view


def _sign(conn, sheet, step_index, *, label, method, employee_id=None, viridian=None,
          action="signed", note=None):
    conn.execute(signatures.insert().values(
        timesheet_id=sheet["id"], round=sheet["round"], step_index=step_index,
        role=sheet["steps"][step_index]["role"], action=action, signer_label=label,
        signer_employee_id=employee_id, signer_viridian=viridian, method=method,
        content_hash=sheet["content_hash"] or "", note=note))


def sign_as_employee(conn, emp, week_start, *, method, label=None, now=None):
    """Step 0. Freezes the week; refuses if it isn't over or a shift is open."""
    now = now or db.utcnow()
    start, end = hours.week_bounds(week_start)
    if now < end - timedelta(days=1):
        raise Refused("A week can be signed from its last day (Friday) on.")
    view = week_view(conn, emp, week_start)
    if view["open_shift"]:
        raise Refused(f"{emp['display_name']} is still clocked in for this week.")
    sheet = timesheet_row(conn, emp["id"], week_start)
    if sheet and sheet["status"] in ("in_review", "approved"):
        raise Refused("Already signed.", 409)
    snap = _snapshot(conn, emp, week_start)
    values = dict(snapshot=snap, content_hash=_hash(snap), status="in_review",
                  steps=planned_steps(conn, emp), current_step=1, return_note=None)
    if sheet:
        conn.execute(update(timesheets).where(timesheets.c.id == sheet["id"]).values(**values))
    else:
        conn.execute(timesheets.insert().values(employee_id=emp["id"], week_start=week_start,
                                                round=1, **values))
    sheet = timesheet_row(conn, emp["id"], week_start)
    _sign(conn, sheet, 0, label=label or emp["display_name"], method=method, employee_id=emp["id"])
    db.audit(conn, label or emp["display_name"], "sign_employee", timesheet=sheet["id"])
    return sheet


def _advance(conn, sheet):
    nxt = sheet["current_step"] + 1
    if nxt >= len(sheet["steps"]):
        conn.execute(update(timesheets).where(timesheets.c.id == sheet["id"])
                     .values(current_step=nxt, status="approved", approved_at=db.utcnow()))
    else:
        conn.execute(update(timesheets).where(timesheets.c.id == sheet["id"])
                     .values(current_step=nxt))


def _current(conn, sheet_id):
    sheet = conn.execute(select(timesheets).where(timesheets.c.id == sheet_id)
                         .with_for_update()).mappings().first()
    if not sheet:
        raise Refused("No such timesheet.", 404)
    sheet = dict(sheet)
    if sheet["status"] != "in_review":
        raise Refused(f"This timesheet is {sheet['status'].replace('_', ' ')}.", 409)
    return sheet, sheet["steps"][sheet["current_step"]]


def sign_as_lead(conn, sheet_id, lead):
    sheet, step = _current(conn, sheet_id)
    if step["role"] != "lead" or step.get("employee_id") != lead["id"]:
        raise Refused("It isn't your turn to sign this one.", 403)
    _sign(conn, sheet, sheet["current_step"], label=lead["display_name"],
          method="lead PIN sign-in on the field app", employee_id=lead["id"])
    _advance(conn, sheet)
    db.audit(conn, lead["display_name"], "sign_lead", timesheet=sheet_id)


def can_approve(step, v, payroll: bool) -> bool:
    if step["role"] == "payroll":
        return payroll
    if step["role"] in ("supervisor", "manager"):
        return bool(step.get("viridian_username")) and step["viridian_username"] == v["username"]
    return False


def approve(conn, sheet_id, v, payroll: bool):
    sheet, step = _current(conn, sheet_id)
    if not can_approve(step, v, payroll):
        raise Refused("It isn't your turn to approve this one.", 403)
    _sign(conn, sheet, sheet["current_step"], label=v["name"],
          method=f"Viridian login ({v['username']})", viridian=v["username"])
    _advance(conn, sheet)
    db.audit(conn, v["username"], f"approve_{step['role']}", timesheet=sheet_id)


def return_sheet(conn, sheet_id, v, payroll: bool, note: str):
    """Send back for correction: unlocks the week and restarts signatures."""
    if not (note or "").strip():
        raise Refused("Say what needs fixing.")
    sheet, step = _current(conn, sheet_id)
    if not can_approve(step, v, payroll):
        raise Refused("Only the current approver (or Payroll at its step) can return this.", 403)
    _sign(conn, sheet, sheet["current_step"], label=v["name"], action="returned",
          method=f"Viridian login ({v['username']})", viridian=v["username"], note=note.strip())
    conn.execute(update(timesheets).where(timesheets.c.id == sheet_id).values(
        status="returned", round=sheet["round"] + 1, current_step=0,
        snapshot=None, content_hash=None, return_note=note.strip()))
    db.audit(conn, v["username"], "return", timesheet=sheet_id, note=note)


def queue_for(conn, v, payroll: bool) -> list[dict]:
    """Timesheets waiting on this Viridian user (or on Payroll)."""
    rows = conn.execute(select(timesheets, employees.c.display_name, employees.c.employee_number)
                        .join(employees, employees.c.id == timesheets.c.employee_id)
                        .where(timesheets.c.status == "in_review")
                        .order_by(timesheets.c.week_start, employees.c.display_name)).mappings()
    out = []
    for r in rows:
        step = r["steps"][r["current_step"]]
        if can_approve(step, v, payroll):
            out.append(_summary(r, step))
    return out


def _summary(r, step=None) -> dict:
    snap = r["snapshot"] or {}
    return {"id": r["id"], "employee_number": r["employee_number"], "name": r["display_name"],
            "week_start": r["week_start"].isoformat(), "status": r["status"],
            "waiting_on": step["role"] if step else None,
            "totals": snap.get("totals"), "flags": snap.get("flags", [])}


def team_for(conn, v, payroll: bool, week_start: date) -> list[dict]:
    """Everyone whose sheet this user approves (all of them for Payroll), with
    that week's status."""
    names = [n for (n,) in conn.execute(select(approvers.c.name)
                                        .where(approvers.c.viridian_username == v["username"]))]
    q = select(employees).where(employees.c.active.is_(True))
    if not payroll:
        if not names:
            return []
        q = q.where(or_(employees.c.supervisor_name.in_(names),
                        employees.c.manager_name.in_(names)))
    out = []
    for emp in conn.execute(q.order_by(employees.c.display_name)).mappings():
        emp = dict(emp)
        sheet = timesheet_row(conn, emp["id"], week_start)
        if sheet and sheet["snapshot"]:
            step = sheet["steps"][sheet["current_step"]] if sheet["status"] == "in_review" else None
            row = _summary({**sheet, "display_name": emp["display_name"],
                            "employee_number": emp["employee_number"]}, step)
        else:                                    # not signed yet (or returned): live numbers
            s, e = hours.week_bounds(week_start)
            view = hours.compute_week(live_punches(conn, emp["id"], s, e), week_start, db.utcnow())
            row = {"id": sheet["id"] if sheet else None, "employee_number": emp["employee_number"],
                   "name": emp["display_name"], "week_start": week_start.isoformat(),
                   "status": sheet["status"] if sheet else "open", "waiting_on": "employee",
                   "totals": view["totals"], "flags": view["flags"]}
        row["can_approve"] = bool(sheet and sheet["status"] == "in_review"
                                  and can_approve(sheet["steps"][sheet["current_step"]], v, payroll))
        out.append(row)
    return out
