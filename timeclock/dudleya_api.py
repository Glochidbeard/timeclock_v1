"""``/api/d/*``: Dudleya, the employee portal (shown to employees as PoppyClock).

Dudleya calls Timeclock server to server with the shared ``DUDLEYA_API_KEY``;
Timeclock never calls Dudleya. Dudleya has already checked the employee's
password, and every route answers for the one ``employee_number`` it names:
nothing here returns another person's data. The contract is Dudleya's
``docs/timeclock_api.md``.

"Past timesheets" are the ones fully approved (Payroll signed last), the same
point at which Viridian can download the signed PDF.

Claims and time-off requests are stored in ``employee_requests.py``, which
also says who decides them.
"""
from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import func, select

from . import auth, db, employee_requests, service
from .db import signatures, timesheets
from .pdf import timesheet_pdf
from .service import Refused

bp = Blueprint("dudleya", __name__, url_prefix="/api/d")
MAX_PER_PAGE = 50


@bp.before_request
def _check_key():
    auth.dudleya()


@bp.errorhandler(Refused)
def _refused(e):
    return jsonify({"error": str(e)}), e.status


def _employee(conn, number=None):
    number = str(number if number is not None else request.args.get("employee_number", "")).strip()
    if not number:
        raise Refused("employee_number is required.")
    emp = service.employee(conn, number=number)
    if not emp:
        raise Refused("No such employee.", 404)
    return emp


def _int_arg(name, default, lo, hi):
    try:
        return min(hi, max(lo, int(request.args.get(name, default))))
    except (TypeError, ValueError):
        return default


def _public_steps(steps):
    """The approval chain without internal ids or Viridian logins."""
    return [{"role": s["role"], "label": s["label"]} for s in steps or []]


def _signed(sheet_view: dict, rnd: int) -> list[dict]:
    """The signatures that stand: this round's, not the returned ones."""
    return [s for s in sheet_view["signatures"]
            if s["round"] == rnd and s["action"] == "signed"]


def _for_employee(view: dict) -> dict:
    """A week as Dudleya shows it: no punch ids, and room for time off."""
    view = dict(view)
    view.pop("punches", None)
    view["days"] = [{**d, "time_off": d.get("time_off", [])} for d in view["days"]]
    view["totals"] = {"time_off": 0, **view["totals"]}
    return view


def _approved_sheet(conn, emp, sid):
    sheet = conn.execute(select(timesheets).where(
        timesheets.c.id == sid, timesheets.c.employee_id == emp["id"],
        timesheets.c.status == "approved")).mappings().first()
    if not sheet:
        raise Refused("No such timesheet.", 404)
    return dict(sheet)


# --------------------------------------------------------------------------- #
#  Reads
# --------------------------------------------------------------------------- #

@bp.get("/employees/<number>")
def employee(number):
    with db.engine().connect() as conn:
        emp = _employee(conn, number)
    return {"employee_number": emp["employee_number"], "name": emp["display_name"],
            "active": bool(emp["active"])}


@bp.get("/week")
def week():
    with db.engine().connect() as conn:
        emp = _employee(conn)
        try:
            wk = service.parse_week(request.args.get("week"))
        except ValueError:
            raise Refused("week must be a date, YYYY-MM-DD.")
        view = _for_employee(service.week_view(conn, emp, wk))
        ts = view["timesheet"]
        view["timesheet"] = {
            "id": ts.get("id"), "status": ts["status"], "steps": _public_steps(ts.get("steps")),
            "signatures": _signed(ts, ts.get("round", 1)) if ts.get("id") else [],
            "return_note": ts.get("return_note")}
    return view


@bp.get("/timesheets")
def past_timesheets():
    page = _int_arg("page", 1, 1, 100_000)
    per_page = _int_arg("per_page", 10, 1, MAX_PER_PAGE)
    with db.engine().connect() as conn:
        emp = _employee(conn)
        mine = (timesheets.c.employee_id == emp["id"]) & (timesheets.c.status == "approved")
        total = conn.execute(select(func.count()).select_from(timesheets).where(mine)).scalar()
        rows = conn.execute(select(timesheets).where(mine)
                            .order_by(timesheets.c.week_start.desc())
                            .limit(per_page).offset((page - 1) * per_page)).mappings().all()
        items = []
        for r in rows:
            pub = service.sheet_public(conn, dict(r), emp)
            snap = r["snapshot"] or {}
            items.append({
                "id": r["id"], "week_start": r["week_start"].isoformat(),
                "week_end": (r["week_start"] + timedelta(days=6)).isoformat(),
                "totals": {"time_off": 0, **(snap.get("totals") or {})},
                "approved_at": pub["approved_at"],
                "signatures": _signed(pub, r["round"])})
    return {"total": total, "page": page, "per_page": per_page, "items": items}


@bp.get("/timesheets/<int:sid>")
def timesheet(sid):
    with db.engine().connect() as conn:
        emp = _employee(conn)
        sheet = _approved_sheet(conn, emp, sid)
        view = _for_employee(sheet["snapshot"] or service.week_view(conn, emp, sheet["week_start"]))
        pub = service.sheet_public(conn, sheet, emp)
        view["timesheet"] = {
            "id": sheet["id"], "status": sheet["status"], "approved_at": pub["approved_at"],
            "content_hash": sheet["content_hash"], "steps": _public_steps(sheet["steps"]),
            "signatures": _signed(pub, sheet["round"])}
    return view


@bp.get("/timesheets/<int:sid>/pdf")
def timesheet_pdf_route(sid):
    with db.engine().begin() as conn:
        emp = _employee(conn)
        sheet = _approved_sheet(conn, emp, sid)
        sigs = [dict(r) for r in conn.execute(select(signatures)
                                              .where(signatures.c.timesheet_id == sid)).mappings()]
        data = timesheet_pdf(sheet, sheet["snapshot"], sigs)
        db.audit(conn, f"dudleya:{emp['employee_number']}", "download_pdf", timesheet=sid)
    fname = f"timesheet_{emp['employee_number']}_{sheet['week_start'].isoformat()}.pdf"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# --------------------------------------------------------------------------- #
#  Claims and time off (idempotent on uuid)
# --------------------------------------------------------------------------- #

def _body():
    return request.get_json(silent=True) or {}


@bp.post("/claims")
def add_claim():
    d = _body()
    with db.engine().begin() as conn:
        employee_requests.add_claim(conn, _employee(conn, d.get("employee_number", "")), d)
    return {"ok": True}


@bp.get("/claims")
def claim_updates():
    with db.engine().connect() as conn:
        return {"items": employee_requests.for_employee(conn, _employee(conn))["claims"]}


@bp.post("/time-off")
def add_time_off():
    d = _body()
    with db.engine().begin() as conn:
        employee_requests.add_time_off(conn, _employee(conn, d.get("employee_number", "")), d)
    return {"ok": True}


@bp.get("/time-off")
def time_off_updates():
    with db.engine().connect() as conn:
        return {"items": employee_requests.for_employee(conn, _employee(conn))["time_off"]}
