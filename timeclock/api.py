"""HTTP routes. ``/api/*`` is the field app (bearer token); ``/api/v/*`` is
Viridian (API key + acting user). See service.py for who may do what."""
from __future__ import annotations

import io
import uuid as uuidlib
from datetime import date, datetime

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import select, update

from . import auth, db, employee_requests, payroll as payroll_file, roster, service
from .db import approvers, employees, name_aliases, signatures, timesheets
from .service import Refused

bp = Blueprint("api", __name__, url_prefix="/api")


def body():
    return request.get_json(silent=True) or {}


@bp.errorhandler(Refused)
def _refused(e):
    return jsonify({"error": str(e)}), e.status


@bp.get("/health")
def health():
    with db.engine().connect() as conn:
        conn.execute(select(1))
    return {"ok": True, "time": db.utcnow().isoformat()}


# --------------------------------------------------------------------------- #
#  Field app
# --------------------------------------------------------------------------- #

def _state(conn, me):
    out = {"me": service.status(conn, me), "server_time": db.utcnow().isoformat()}
    people = service.crew(conn, me)
    out["crew"] = [service.status(conn, e) for e in people] if len(people) > 1 else []
    return out


@bp.post("/login")
def login():
    d = body()
    number, pin = str(d.get("employee_number", "")).strip(), str(d.get("pin", "")).strip()
    with db.engine().begin() as conn:
        emp = service.employee(conn, number=number) if number else None
        if not emp or not emp["active"]:
            return {"error": "Wrong employee # or PIN."}, 401
        why = auth.check_pin(conn, emp, pin)
        if why:
            return {"error": why}, 401
        token = auth.issue_token(conn, emp["id"], str(d.get("device", ""))[:80])
        db.audit(conn, emp["display_name"], "login", device=d.get("device", ""))
        return {"token": token, **_state(conn, emp)}


@bp.post("/logout")
def logout():
    with db.engine().begin() as conn:
        auth.person(conn)
        auth.revoke_token(conn, auth._bearer())
    return {"ok": True}


@bp.post("/pin")
def change_pin():
    d = body()
    with db.engine().begin() as conn:
        me = auth.person(conn)
        why = auth.check_pin(conn, me, str(d.get("current_pin", "")))
        if why:
            return {"error": why}, 401
        new = str(d.get("new_pin", ""))
        if not auth.valid_pin_format(new):
            return {"error": "A PIN is 4 to 8 digits."}, 400
        conn.execute(update(employees).where(employees.c.id == me["id"])
                     .values(pin_hash=auth.hash_pin(new), must_change_pin=False))
        db.audit(conn, me["display_name"], "change_pin")
    return {"ok": True}


@bp.get("/state")
def state():
    with db.engine().begin() as conn:
        return _state(conn, auth.person(conn))


@bp.post("/punches")
def post_punches():
    items = body().get("punches") or []
    if not isinstance(items, list) or len(items) > 500:
        return {"error": "Send a list of at most 500 punches."}, 400
    with db.engine().begin() as conn:
        me = auth.person(conn)
        accepted, rejected = service.record_punches(
            conn, items, actor_emp=me, source="field", device=g.get("device_label", ""))
        return {"accepted": accepted, "rejected": rejected, **_state(conn, me)}


def _crew_member(conn, me, number):
    emp = service.employee(conn, number=number) if number else me
    if not emp or not (emp["id"] == me["id"] or emp["lead_id"] == me["id"]):
        raise Refused("Not on your crew.", 403)
    return emp


@bp.get("/week")
def week():
    with db.engine().begin() as conn:
        me = auth.person(conn)
        emp = _crew_member(conn, me, request.args.get("employee_number"))
        return service.week_view(conn, emp, service.parse_week(request.args.get("week")))


@bp.get("/signoff")
def signoff():
    """The lead's end-of-week screen: each crew member's week and its status."""
    with db.engine().begin() as conn:
        me = auth.person(conn)
        wk = service.parse_week(request.args.get("week"))
        people = []
        for e in service.crew(conn, me):
            view = service.week_view(conn, e, wk)
            ts = view["timesheet"]
            step = (ts["steps"][ts["current_step"]]
                    if ts["status"] == "in_review" and ts["current_step"] < len(ts["steps"]) else {})
            view["can_lead_sign"] = step.get("role") == "lead" and step.get("employee_id") == me["id"]
            view["can_employee_sign"] = ts["status"] in ("open", "returned")
            for s in ts["steps"]:
                s.pop("employee_id", None)          # internal ids stay on the server
            people.append(view)
        return {"week_start": wk.isoformat(), "people": people}


@bp.post("/sign/employee")
def sign_employee():
    """The worker signs their own week, typing their PIN (on their own device
    or the lead's)."""
    d = body()
    with db.engine().begin() as conn:
        me = auth.person(conn)
        emp = _crew_member(conn, me, d.get("employee_number"))
        why = auth.check_pin(conn, emp, str(d.get("pin", "")))
        if why:
            return {"error": why}, 401
        where = "their own device" if emp["id"] == me["id"] else f"{me['display_name']}'s device"
        service.sign_as_employee(conn, emp, service.parse_week(d.get("week")),
                                 method=f"own PIN entered on {where}")
        return service.week_view(conn, emp, service.parse_week(d.get("week")))


@bp.get("/requests")
def crew_requests():
    """Time off and inaccuracy claims for this lead's crew. Read only: the
    supervisor decides them in Viridian."""
    with db.engine().begin() as conn:
        return employee_requests.for_crew(conn, auth.person(conn))


@bp.post("/sign/lead")
def sign_lead():
    d = body()
    with db.engine().begin() as conn:
        me = auth.person(conn)
        service.sign_as_lead(conn, int(d.get("timesheet_id") or 0), me)
        sheet = conn.execute(select(timesheets).where(
            timesheets.c.id == int(d["timesheet_id"]))).mappings().first()
        emp = service.employee(conn, id=sheet["employee_id"])
        return service.week_view(conn, emp, sheet["week_start"])


# --------------------------------------------------------------------------- #
#  Viridian
# --------------------------------------------------------------------------- #

def _v():
    v = auth.viridian()
    return v, auth.is_payroll(v)


@bp.get("/v/me")
def v_me():
    v, payroll = _v()
    with db.engine().begin() as conn:
        emp = service.employee(conn, viridian=v["username"])
        approves = conn.execute(select(approvers.c.id).where(
            approvers.c.viridian_username == v["username"])).first() is not None
        return {"employee": service.status(conn, emp) if emp else None,
                "payroll": payroll, "approver": approves or payroll,
                "exporter": auth.may_export(v),
                "week": service.parse_week(None).isoformat()}


@bp.post("/v/punch")
def v_punch():
    """Desktop clock for the Viridian user's own employee record."""
    v, _ = _v()
    kind = body().get("kind")
    with db.engine().begin() as conn:
        emp = service.employee(conn, viridian=v["username"])
        if not emp:
            raise Refused("Your Viridian login isn't linked to an employee yet — ask Payroll.", 404)
        if not service.self_clocking(emp):
            raise Refused("Your lead clocks you in and out on the field app.", 403)
        item = {"uuid": f"v-{uuidlib.uuid4()}", "kind": kind, "at": db.utcnow().isoformat(),
                "employee_number": emp["employee_number"]}
        accepted, rejected = service.record_punches(
            conn, [item], viridian_user=v["username"], source="desktop", device="Viridian")
        if rejected:
            raise Refused(rejected[0]["reason"], 409)
        return service.status(conn, emp)


def _may_view(conn, v, payroll, emp, sheet=None) -> bool:
    if payroll or emp["viridian_username"] == v["username"]:
        return True
    steps = sheet["steps"] if sheet else service.planned_steps(conn, emp)
    return any(s.get("viridian_username") == v["username"] for s in steps)


@bp.get("/v/week")
def v_week():
    v, payroll = _v()
    with db.engine().begin() as conn:
        number = request.args.get("employee_number")
        emp = (service.employee(conn, number=number) if number
               else service.employee(conn, viridian=v["username"]))
        if not emp or not _may_view(conn, v, payroll, emp):
            raise Refused("You can't see that timesheet.", 403)
        view = service.week_view(conn, emp, service.parse_week(request.args.get("week")))
        view["can_correct"] = employee_requests.may_decide(conn, v, payroll, emp)
        return view


@bp.post("/v/sign")
def v_sign():
    """Sign your own week from Viridian (you're logged in there already)."""
    v, _ = _v()
    with db.engine().begin() as conn:
        emp = service.employee(conn, viridian=v["username"])
        if not emp:
            raise Refused("Your Viridian login isn't linked to an employee yet.", 404)
        wk = service.parse_week(body().get("week"))
        service.sign_as_employee(conn, emp, wk, method=f"Viridian login ({v['username']})")
        return service.week_view(conn, emp, wk)


@bp.get("/v/queue")
def v_queue():
    v, payroll = _v()
    with db.engine().begin() as conn:
        return {"items": service.queue_for(conn, v, payroll)}


@bp.get("/v/team")
def v_team():
    v, payroll = _v()
    with db.engine().begin() as conn:
        wk = service.parse_week(request.args.get("week"))
        return {"week_start": wk.isoformat(), "people": service.team_for(conn, v, payroll, wk)}


@bp.get("/v/approved")
def v_approved():
    """Approved sheets this user may download (all of them for Payroll)."""
    v, payroll = _v()
    with db.engine().begin() as conn:
        rows = conn.execute(select(timesheets, employees.c.display_name, employees.c.employee_number,
                                   employees.c.viridian_username)
                            .join(employees, employees.c.id == timesheets.c.employee_id)
                            .where(timesheets.c.status == "approved")
                            .order_by(timesheets.c.week_start.desc(), employees.c.display_name)
                            .limit(500)).mappings().all()
        out = []
        for r in rows:
            if payroll or r["viridian_username"] == v["username"] or any(
                    s.get("viridian_username") == v["username"] for s in r["steps"]):
                out.append({**service._summary(r), "approved_at": r["approved_at"].isoformat()})
        return {"items": out}


@bp.post("/v/timesheets/<int:sid>/approve")
def v_approve(sid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        service.approve(conn, sid, v, payroll)
    return {"ok": True}


@bp.post("/v/timesheets/<int:sid>/return")
def v_return(sid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        service.return_sheet(conn, sid, v, payroll, body().get("note", ""))
    return {"ok": True}


@bp.get("/v/timesheets/<int:sid>")
def v_timesheet(sid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        sheet = conn.execute(select(timesheets).where(timesheets.c.id == sid)).mappings().first()
        if not sheet:
            raise Refused("No such timesheet.", 404)
        emp = service.employee(conn, id=sheet["employee_id"])
        if not _may_view(conn, v, payroll, emp, sheet):
            raise Refused("You can't see that timesheet.", 403)
        view = dict(sheet["snapshot"] or service.week_view(conn, emp, sheet["week_start"]))
        view["timesheet"] = service.sheet_public(conn, dict(sheet), emp)
        return view


@bp.get("/v/timesheets/<int:sid>/pdf")
def v_pdf(sid):
    v, payroll = _v()
    from .pdf import timesheet_pdf
    with db.engine().begin() as conn:
        sheet = conn.execute(select(timesheets).where(timesheets.c.id == sid)).mappings().first()
        if not sheet or sheet["status"] != "approved":
            raise Refused("Only fully approved timesheets can be downloaded.", 409)
        emp = service.employee(conn, id=sheet["employee_id"])
        if not _may_view(conn, v, payroll, emp, sheet):
            raise Refused("You can't see that timesheet.", 403)
        sigs = [dict(r) for r in conn.execute(select(signatures)
                                              .where(signatures.c.timesheet_id == sid)).mappings()]
        data = timesheet_pdf(dict(sheet), sheet["snapshot"], sigs)
        db.audit(conn, v["username"], "download_pdf", timesheet=sid)
    fname = f"timesheet_{emp['employee_number']}_{sheet['week_start'].isoformat()}.pdf"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# --------------------------------------------------------------------------- #
#  Time off and inaccuracy claims (sent by employees through Dudleya)
# --------------------------------------------------------------------------- #

@bp.get("/v/attention")
def v_attention():
    """Counts for the badge on Viridian's Time Clock tile."""
    v, payroll = _v()
    with db.engine().begin() as conn:
        return employee_requests.attention(conn, v, payroll)


@bp.get("/v/requests")
def v_requests():
    v, payroll = _v()
    with db.engine().begin() as conn:
        return employee_requests.for_viridian(conn, v, payroll)


@bp.post("/v/time-off/<uuid>/approve")
def v_time_off_approve(uuid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        employee_requests.decide_time_off(conn, uuid, v, payroll, True)
    return {"ok": True}


@bp.post("/v/time-off/<uuid>/deny")
def v_time_off_deny(uuid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        employee_requests.decide_time_off(conn, uuid, v, payroll, False, body().get("reason", ""))
    return {"ok": True}


@bp.post("/v/claims/<uuid>/resolve")
def v_claim_resolve(uuid):
    v, payroll = _v()
    with db.engine().begin() as conn:
        employee_requests.resolve_claim(conn, uuid, v, payroll, body().get("response", ""))
    return {"ok": True}


def _corrector(conn, v, payroll, number):
    emp = service.employee(conn, number=number)
    if not emp:
        raise Refused("No such employee.", 404)
    if not employee_requests.may_decide(conn, v, payroll, emp):
        raise Refused("Only this employee's supervisor (or Payroll) can correct their hours.", 403)
    return emp


@bp.post("/v/correct/punch")
def v_correct_punch():
    """The supervisor adds a missed or corrected punch (after a claim, say)."""
    v, payroll = _v()
    d = body()
    with db.engine().begin() as conn:
        emp = _corrector(conn, v, payroll, d.get("employee_number"))
        item = {"uuid": f"fix-{uuidlib.uuid4()}", "kind": d.get("kind"), "at": d.get("at"),
                "employee_number": emp["employee_number"]}
        accepted, rejected = service.record_punches(
            conn, [item], viridian_user=v["username"], payroll=True, source="admin",
            device=f"Viridian correction ({v['username']})")
        if rejected:
            raise Refused(rejected[0]["reason"], 409)
        db.audit(conn, v["username"], "correct_punch", **item)
    return {"ok": True}


@bp.post("/v/correct/void")
def v_correct_void():
    v, payroll = _v()
    d = body()
    with db.engine().begin() as conn:
        row = conn.execute(select(db.punches).where(db.punches.c.uuid == d.get("uuid"))).mappings().first()
        if not row:
            raise Refused("No such punch.", 404)
        emp = service.employee(conn, id=row["employee_id"])
        _corrector(conn, v, payroll, emp["employee_number"])
        service.void_punch(conn, d.get("uuid"), v["username"], d.get("reason", ""))
    return {"ok": True}


# --------------------------------------------------------------------------- #
#  iSolved payroll file
# --------------------------------------------------------------------------- #

def _period():
    v = auth.viridian()
    if not auth.may_export(v):
        raise Refused("Payroll, managers and developers only.", 403)
    try:
        first = date.fromisoformat(request.args.get("from", ""))
        last = date.fromisoformat(request.args.get("to", ""))
    except ValueError:
        raise Refused("Give from and to as YYYY-MM-DD.")
    if abs((last - first).days) > 93:
        raise Refused("Export at most three months at a time.")
    return v, first, last


@bp.get("/v/payroll/preview")
def v_payroll_preview():
    v, first, last = _period()
    with db.engine().begin() as conn:
        return payroll_file.build(conn, first, last)


@bp.get("/v/payroll/export")
def v_payroll_export():
    v, first, last = _period()
    with db.engine().begin() as conn:
        report = payroll_file.build(conn, first, last)
        db.audit(conn, v["username"], "payroll_export", weeks=report["weeks"],
                 rows=len(report["rows"]), missing=len(report["missing"]))
    fname = f"isolved_{report['from']}_to_{report['to']}.csv"
    return Response(payroll_file.to_csv(report), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# --------------------------------------------------------------------------- #
#  Payroll admin (through Viridian)
# --------------------------------------------------------------------------- #

def _admin():
    v, payroll = _v()
    if not payroll:
        raise Refused("Payroll only.", 403)
    return v


@bp.post("/v/admin/roster")
def admin_roster():
    v = _admin()
    f = request.files.get("file")
    if not f:
        raise Refused("Attach the org sheet (.xlsx).")
    try:
        rows = roster.read_xlsx(io.BytesIO(f.read()))
    except Exception as exc:
        raise Refused(f"Couldn't read that sheet: {exc}")
    with db.engine().begin() as conn:
        return service.import_roster(conn, rows, v["username"])


@bp.get("/v/admin/people")
def admin_people():
    _admin()
    with db.engine().begin() as conn:
        emps = conn.execute(select(employees).order_by(employees.c.display_name)).mappings().all()
        by_id = {e["id"]: e for e in emps}
        return {
            "employees": [{
                "employee_number": e["employee_number"], "name": e["display_name"],
                "lead": by_id[e["lead_id"]]["display_name"] if e["lead_id"] in by_id else None,
                "lead_name": e["lead_name"], "supervisor": e["supervisor_name"],
                "manager": e["manager_name"], "viridian_username": e["viridian_username"],
                "has_pin": bool(e["pin_hash"]), "active": e["active"],
                "unresolved_lead": bool(e["lead_name"]) and e["lead_id"] is None,
            } for e in emps],
            "approvers": [dict(r) for r in conn.execute(
                select(approvers.c.name, approvers.c.viridian_username, approvers.c.confirmed)
                .order_by(approvers.c.name)).mappings()],
        }


@bp.post("/v/admin/pin")
def admin_pin():
    """Set a starting PIN; the employee must change it at first sign-in."""
    v = _admin()
    d = body()
    pin = str(d.get("pin", ""))
    if not auth.valid_pin_format(pin):
        raise Refused("A PIN is 4 to 8 digits.")
    with db.engine().begin() as conn:
        emp = service.employee(conn, number=d.get("employee_number"))
        if not emp:
            raise Refused("No such employee.", 404)
        conn.execute(update(employees).where(employees.c.id == emp["id"]).values(
            pin_hash=auth.hash_pin(pin), must_change_pin=True, failed_logins=0, locked_until=None))
        db.audit(conn, v["username"], "set_pin", employee=emp["employee_number"])
    return {"ok": True}


@bp.post("/v/admin/approver")
def admin_approver():
    v = _admin()
    d = body()
    with db.engine().begin() as conn:
        n = conn.execute(update(approvers).where(approvers.c.name == d.get("name"))
                         .values(viridian_username=(d.get("viridian_username") or "").strip().lower() or None,
                                 confirmed=True)).rowcount
        if not n:
            raise Refused("No such approver name.", 404)
        db.audit(conn, v["username"], "map_approver", **d)
    return {"ok": True}


@bp.post("/v/admin/link")
def admin_link():
    """Link an employee to a Viridian login (desktop clock + own sign-off)."""
    v = _admin()
    d = body()
    user = (d.get("viridian_username") or "").strip().lower() or None
    with db.engine().begin() as conn:
        if user:
            conn.execute(update(employees).where(employees.c.viridian_username == user)
                         .values(viridian_username=None))
        n = conn.execute(update(employees).where(
            employees.c.employee_number == str(d.get("employee_number", "")))
            .values(viridian_username=user)).rowcount
        if not n:
            raise Refused("No such employee.", 404)
        db.audit(conn, v["username"], "link_viridian", **d)
    return {"ok": True}


@bp.post("/v/admin/alias")
def admin_alias():
    """Tell the importer who a lead name means ("Paty Reyes" -> #49)."""
    v = _admin()
    d = body()
    with db.engine().begin() as conn:
        emp = service.employee(conn, number=d.get("employee_number"))
        if not emp or not (d.get("name") or "").strip():
            raise Refused("Give a name and an employee #.")
        conn.execute(name_aliases.delete().where(name_aliases.c.name == d["name"].strip()))
        conn.execute(name_aliases.insert().values(name=d["name"].strip(), employee_id=emp["id"]))
        conn.execute(update(employees).where(employees.c.lead_name == d["name"].strip())
                     .values(lead_id=emp["id"]))
        db.audit(conn, v["username"], "alias", **d)
    return {"ok": True}


@bp.post("/v/admin/punch")
def admin_punch():
    """Payroll correction: add a missed punch for anyone."""
    v = _admin()
    d = body()
    item = {"uuid": f"admin-{uuidlib.uuid4()}", "kind": d.get("kind"), "at": d.get("at"),
            "employee_number": d.get("employee_number")}
    with db.engine().begin() as conn:
        accepted, rejected = service.record_punches(
            conn, [item], viridian_user=v["username"], payroll=True, source="admin",
            device="Viridian (Payroll)")
        if rejected:
            raise Refused(rejected[0]["reason"], 409)
        db.audit(conn, v["username"], "admin_punch", **item)
    return {"ok": True}


@bp.post("/v/admin/void")
def admin_void():
    v = _admin()
    d = body()
    with db.engine().begin() as conn:
        service.void_punch(conn, d.get("uuid"), v["username"], d.get("reason", ""))
    return {"ok": True}
