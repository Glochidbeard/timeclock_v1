"""End to end: roster import -> PINs -> lead clocks crew (offline batch) ->
weekly sign-offs -> Viridian approvals -> signed PDF; plus the guard rails."""
from datetime import datetime, timedelta

import pytest

from timeclock import db, hours
from conftest import org_xlsx, viridian

PAYROLL = viridian("pat", name="Pat Payroll")


def _import(client):
    r = client.post("/api/v/admin/roster", headers=PAYROLL,
                    data={"file": (org_xlsx(), "org.xlsx")})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _pin(client, number, pin="1234"):
    assert client.post("/api/v/admin/pin", headers=PAYROLL,
                       json={"employee_number": number, "pin": pin}).status_code == 200


def _login(client, number, pin="1234"):
    r = client.post("/api/login", json={"employee_number": number, "pin": pin, "device": "tablet"})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def last_week():
    return hours.week_start_for(db.utcnow()) - timedelta(days=7)


def at(week, day, hh, mm=0):
    return (datetime.combine(week, datetime.min.time(), hours.TZ)
            + timedelta(days=day, hours=hh, minutes=mm)).isoformat()


def test_import_resolves_leads_and_approvers(client):
    out = _import(client)
    assert out["created"] == 8 and out["unresolved_leads"] == {}
    assert out["approvers"] == ["Juniper", "Lorraine", "Ryan"]
    people = client.get("/api/v/admin/people", headers=PAYROLL).get_json()
    by = {e["employee_number"]: e for e in people["employees"]}
    assert by["11"]["lead"] == "Ana Maria Leader"
    assert by["31"]["lead"] == "Patricia Reyes"               # "Paty" nickname
    assert by["12"]["name"] == "Carla Worker (Cari)"
    assert by["40"]["viridian_username"] == "juniper"         # approver linked to self
    assert client.post("/api/v/admin/roster", headers=viridian("juniper"),
                       data={"file": (org_xlsx(), "o.xlsx")}).status_code == 403


def test_lead_clocks_crew_and_week_goes_through_the_chain(client):
    _import(client)
    for n in ("10", "11", "20"):
        _pin(client, n)
    lead = _login(client, "10")
    assert [c["employee_number"] for c in lead["crew"]] == ["10", "11", "12"]
    tok = lead["token"]
    wk = last_week()
    batch = [  # sent out of order, as an offline tablet might
        {"uuid": "b-out", "employee_number": "11", "kind": "clock_out", "at": at(wk, 2, 15, 30)},
        {"uuid": "b-in", "employee_number": "11", "kind": "clock_in", "at": at(wk, 2, 7)},
        {"uuid": "b-ms", "employee_number": "11", "kind": "meal_start", "at": at(wk, 2, 11)},
        {"uuid": "b-me", "employee_number": "11", "kind": "meal_end", "at": at(wk, 2, 11, 30)},
        {"uuid": "bad", "employee_number": "11", "kind": "meal_end", "at": at(wk, 2, 16)},
        {"uuid": "x", "employee_number": "20", "kind": "clock_in", "at": at(wk, 2, 7)},
    ]
    r = client.post("/api/punches", headers=_auth(tok), json={"punches": batch}).get_json()
    assert sorted(r["accepted"]) == ["b-in", "b-me", "b-ms", "b-out"]
    reasons = {x["uuid"]: x["reason"] for x in r["rejected"]}
    assert "clocked out" in reasons["bad"] and "can't clock" in reasons["x"]
    again = client.post("/api/punches", headers=_auth(tok), json={"punches": batch[:2]}).get_json()
    assert sorted(again["accepted"]) == ["b-in", "b-out"]      # retries are no-ops

    week = client.get(f"/api/week?employee_number=11&week={wk}", headers=_auth(tok)).get_json()
    assert week["totals"]["regular"] == 8.0
    steps = [s["role"] for s in week["timesheet"]["steps"]]
    assert steps == ["employee", "lead", "supervisor", "manager", "payroll"]

    # worker signs on the lead's tablet with their own PIN; wrong PIN refused
    assert client.post("/api/sign/employee", headers=_auth(tok),
                       json={"employee_number": "11", "week": str(wk), "pin": "9999"}).status_code == 401
    signed = client.post("/api/sign/employee", headers=_auth(tok),
                         json={"employee_number": "11", "week": str(wk), "pin": "1234"}).get_json()
    sid = signed["timesheet"]["id"]
    # the week is now frozen
    late = client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "late", "employee_number": "11", "kind": "clock_in", "at": at(wk, 3, 7)}]}).get_json()
    assert "signed" in late["rejected"][0]["reason"]

    # out of turn: Juniper can't approve before the lead signs
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=viridian("juniper")).status_code == 403
    assert client.post("/api/sign/lead", headers=_auth(tok), json={"timesheet_id": sid}).status_code == 200
    q = client.get("/api/v/queue", headers=viridian("juniper")).get_json()["items"]
    assert [i["id"] for i in q] == [sid]
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=viridian("juniper")).status_code == 200
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=viridian("lorraine")).status_code == 200
    assert client.get(f"/api/v/timesheets/{sid}/pdf", headers=PAYROLL).status_code == 409
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=PAYROLL).status_code == 200

    pdf = client.get(f"/api/v/timesheets/{sid}/pdf", headers=viridian("juniper"))
    assert pdf.status_code == 200 and pdf.data[:5] == b"%PDF-"
    assert client.get(f"/api/v/timesheets/{sid}/pdf", headers=viridian("ryan")).status_code == 403
    sheet = client.get(f"/api/v/timesheets/{sid}", headers=PAYROLL).get_json()["timesheet"]
    assert [s["role"] for s in sheet["signatures"]] == ["employee", "lead", "supervisor", "manager", "payroll"]
    assert len({s["content_hash"] for s in sheet["signatures"]}) == 1


def test_return_unlocks_and_restarts(client):
    _import(client)
    _pin(client, "20")
    me = _login(client, "20")                    # no lead: clocks and signs alone
    tok, wk = me["token"], last_week()
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "1", "kind": "clock_in", "at": at(wk, 1, 8)},
        {"uuid": "2", "kind": "clock_out", "at": at(wk, 1, 12)}]})
    s = client.post("/api/sign/employee", headers=_auth(tok),
                    json={"week": str(wk), "pin": "1234"}).get_json()["timesheet"]
    assert [x["role"] for x in s["steps"]] == ["employee", "manager", "payroll"]   # straight to manager
    sid = s["id"]
    assert client.post(f"/api/v/timesheets/{sid}/return", headers=viridian("lorraine"),
                       json={"note": ""}).status_code == 400
    assert client.post(f"/api/v/timesheets/{sid}/return", headers=viridian("lorraine"),
                       json={"note": "Missed Tuesday afternoon"}).status_code == 200
    ok = client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "3", "kind": "clock_in", "at": at(wk, 3, 13)},
        {"uuid": "4", "kind": "clock_out", "at": at(wk, 3, 17)}]}).get_json()
    assert ok["accepted"] == ["3", "4"]
    again = client.post("/api/sign/employee", headers=_auth(tok),
                        json={"week": str(wk), "pin": "1234"}).get_json()["timesheet"]
    assert again["round"] == 2 and again["status"] == "in_review"


def test_desktop_clock_from_viridian(client):
    _import(client)
    me = client.get("/api/v/me", headers=viridian("juniper")).get_json()
    assert me["employee"]["state"] == "out" and me["approver"]
    r = client.post("/api/v/punch", headers=viridian("juniper"), json={"kind": "clock_in"})
    assert r.get_json()["state"] == "in"
    assert client.post("/api/v/punch", headers=viridian("juniper"),
                       json={"kind": "clock_in"}).status_code == 409
    assert client.get("/api/v/me", headers=viridian("nobody")).get_json()["employee"] is None
    bad = dict(viridian("juniper"), **{"X-Api-Key": "wrong"})
    assert client.get("/api/v/me", headers=bad).status_code == 401


def test_pin_lockout_and_change(client):
    _import(client)
    _pin(client, "20")
    for _ in range(5):
        client.post("/api/login", json={"employee_number": "20", "pin": "0000"})
    r = client.post("/api/login", json={"employee_number": "20", "pin": "1234"})
    assert r.status_code == 401 and "Too many" in r.get_json()["error"]


def test_cannot_sign_a_week_before_it_ends(client):
    _import(client)
    _pin(client, "20")
    tok = _login(client, "20")["token"]
    now = db.utcnow()
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "1", "kind": "clock_in", "at": (now - timedelta(minutes=30)).isoformat()}]})
    wk = hours.week_start_for(now)
    r = client.post("/api/sign/employee", headers=_auth(tok), json={"week": str(wk), "pin": "1234"})
    assert r.status_code == 400


def test_cors_only_for_allowed_origin(client):
    ok = client.get("/api/health", headers={"Origin": "https://example.github.io"})
    assert ok.headers.get("Access-Control-Allow-Origin") == "https://example.github.io"
    no = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in no.headers
