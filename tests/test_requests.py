"""Time off and inaccuracy claims: in from Dudleya, decided in Viridian by the
employee's supervisor, read-only for the lead, back out to Dudleya, onto the
timesheet and into the iSolved file."""
import csv
import io
from datetime import timedelta

import pytest

from conftest import viridian
from test_flow import PAYROLL, _auth, _import, _login, _pin, at, last_week

KEY = "d" * 40
D = {"X-Api-Key": KEY}
JUNIPER = viridian("juniper", name="Juniper Allen")       # supervisor of #10-12
LORRAINE = viridian("lorraine", name="Lorraine Kelley")   # manager; decides for #20 (no supervisor)


@pytest.fixture(autouse=True)
def dudleya_key(monkeypatch):
    monkeypatch.setenv("DUDLEYA_API_KEY", KEY)


def ask_off(client, uuid="t1", number="11", start=None, end=None, times=("06:30", "15:00"), kind="pto"):
    wk = last_week()
    body = {"uuid": uuid, "employee_number": number, "kind": kind,
            "start_date": str(start or wk + timedelta(days=2)), "end_date": str(end or wk + timedelta(days=3)),
            "start_time": times[0], "end_time": times[1], "days": 99, "hours_per_day": 99,
            "total_hours": 99, "created_at": "2026-11-20T08:00:00-08:00"}
    return client.post("/api/d/time-off", headers=D, json=body)


def statuses(client, number="11"):
    return {i["uuid"]: i for i in client.get(f"/api/d/time-off?employee_number={number}", headers=D).get_json()["items"]}


def test_time_off_round_trip(client):
    _import(client)
    assert ask_off(client).status_code == 200
    assert ask_off(client).status_code == 200                      # resend: no-op
    assert statuses(client)["t1"]["status"] == "pending"

    req = client.get("/api/v/requests", headers=JUNIPER).get_json()["time_off"]
    assert [(r["uuid"], r["hours_per_day"], r["total_hours"], r["days"]) for r in req] == [("t1", 8.0, 16.0, 2)]
    assert client.get("/api/v/requests", headers=LORRAINE).get_json()["time_off"] == []   # not hers
    assert client.get("/api/v/attention", headers=JUNIPER).get_json()["time_off"] == 1

    assert client.post("/api/v/time-off/t1/approve", headers=LORRAINE).status_code == 403
    assert client.post("/api/v/time-off/t1/approve", headers=JUNIPER).status_code == 200
    s = statuses(client)["t1"]
    assert s["status"] == "approved" and s["decided_by"] == "Juniper Allen" and s["decided_at"]
    assert client.get("/api/v/attention", headers=JUNIPER).get_json()["time_off"] == 0

    # on the week, for Dudleya and for Viridian
    view = client.get(f"/api/d/week?employee_number=11&week={last_week()}", headers=D).get_json()
    off = [d for d in view["days"] if d["time_off"]]
    assert len(off) == 2 and off[0]["time_off"][0] == {
        "kind": "pto", "hours": 8.0, "start_time": "06:30", "end_time": "15:00"}
    assert view["totals"]["time_off"] == 16.0


def test_deny_needs_a_reason(client):
    _import(client)
    ask_off(client, kind="sick")
    assert client.post("/api/v/time-off/t1/deny", headers=JUNIPER, json={"reason": " "}).status_code == 400
    assert client.post("/api/v/time-off/t1/deny", headers=JUNIPER,
                       json={"reason": "Inventory week"}).status_code == 200
    s = statuses(client)["t1"]
    assert (s["status"], s["reason"]) == ("denied", "Inventory week")


def test_meal_rule_and_bad_input(client):
    _import(client)
    wk = last_week()
    for uuid, times, h in (("a", ("06:30", "10:30"), 4.0), ("b", ("06:30", "11:30"), 5.0),
                           ("c", ("06:30", "12:00"), 5.0), ("d", ("06:30", "12:30"), 5.5)):
        ask_off(client, uuid, start=wk, end=wk, times=times)
        assert statuses(client)[uuid] and next(
            r for r in client.get("/api/v/requests", headers=PAYROLL).get_json()["time_off"]
            if r["uuid"] == uuid)["hours_per_day"] == h
    assert ask_off(client, "e", times=("10:00", "09:00")).status_code == 400
    assert ask_off(client, "f", kind="vacation").status_code == 400
    assert ask_off(client, "g", start=wk, end=wk + timedelta(days=60)).status_code == 400
    assert ask_off(client, "h", number="999").status_code == 404
    assert ask_off(client, "a", number="12").status_code == 409     # someone else's uuid


def test_manager_decides_when_there_is_no_supervisor(client):
    _import(client)
    ask_off(client, "x", number="20")
    assert client.post("/api/v/time-off/x/approve", headers=JUNIPER).status_code == 403
    assert client.post("/api/v/time-off/x/approve", headers=LORRAINE).status_code == 200


def test_claim_round_trip_and_supervisor_corrects(client):
    _import(client)
    _pin(client, "10")
    tok, wk = _login(client, "10")["token"], last_week()
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "c-in", "employee_number": "11", "kind": "clock_in", "at": at(wk, 2, 7)},
        {"uuid": "c-out", "employee_number": "11", "kind": "clock_out", "at": at(wk, 2, 13)}]})
    claim = {"uuid": "k1", "employee_number": "11", "week_start": str(wk),
             "text": "Salí a las 3:30, no a la 1", "lang": "es", "created_at": "2026-11-20T15:00:00-08:00"}
    assert client.post("/api/d/claims", headers=D, json=claim).status_code == 200
    assert client.post("/api/d/claims", headers=D, json=claim).status_code == 200
    assert client.post("/api/d/claims", headers=D, json={**claim, "uuid": "k2", "text": ""}).status_code == 400

    # the lead sees it on the field app, read only
    crew = client.get("/api/requests", headers=_auth(tok)).get_json()
    assert [c["uuid"] for c in crew["claims"]] == ["k1"] and "can_decide" not in crew["claims"][0]

    # the supervisor sees it, opens the week, fixes the clock-out, resolves
    mine = client.get("/api/v/requests", headers=JUNIPER).get_json()["claims"]
    assert mine[0]["text"].startswith("Salí") and mine[0]["can_decide"]
    week = client.get(f"/api/v/week?employee_number=11&week={wk}", headers=JUNIPER).get_json()
    assert week["can_correct"]
    out = next(p for p in week["punches"] if p["kind"] == "clock_out")
    # the lead and other approvers can't correct
    assert client.post("/api/v/correct/void", headers=LORRAINE, json={"uuid": out["uuid"]}).status_code == 403
    assert client.post("/api/v/correct/void", headers=JUNIPER,
                       json={"uuid": out["uuid"], "reason": "claim k1"}).status_code == 200
    assert client.post("/api/v/correct/punch", headers=JUNIPER, json={
        "employee_number": "11", "kind": "clock_out", "at": at(wk, 2, 15, 30)}).status_code == 200
    week = client.get(f"/api/v/week?employee_number=11&week={wk}", headers=JUNIPER).get_json()
    assert week["totals"]["worked"] == 8.5
    assert client.post("/api/v/claims/k1/resolve", headers=LORRAINE, json={}).status_code == 403
    assert client.post("/api/v/claims/k1/resolve", headers=JUNIPER,
                       json={"response": "Fixed: out at 3:30"}).status_code == 200
    back = client.get("/api/d/claims?employee_number=11", headers=D).get_json()["items"]
    assert back == [{"uuid": "k1", "status": "resolved", "response": "Fixed: out at 3:30"}]


def test_lead_only_sees_own_crew(client):
    _import(client)
    ask_off(client, "ben", number="11")
    ask_off(client, "eva", number="31")
    _pin(client, "10")
    tok = _login(client, "10")["token"]
    assert [r["uuid"] for r in client.get("/api/requests", headers=_auth(tok)).get_json()["time_off"]] == ["ben"]
    assert client.get("/api/requests").status_code == 401


def _approve_week(client, number, wk, tok, signer):
    sid = client.post("/api/sign/employee", headers=_auth(tok), json={
        "employee_number": number, "week": str(wk), "pin": "1234"}).get_json()["timesheet"]["id"]
    for who in signer:
        assert client.post(f"/api/v/timesheets/{sid}/approve", headers=who).status_code == 200
    return sid


def test_isolved_export(client):
    _import(client)
    _pin(client, "20")
    wk = last_week()
    tok = _login(client, "20")["token"]
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "1", "kind": "clock_in", "at": at(wk, 1, 6)},
        {"uuid": "2", "kind": "meal_start", "at": at(wk, 1, 11)},
        {"uuid": "3", "kind": "meal_end", "at": at(wk, 1, 11, 30)},
        {"uuid": "4", "kind": "clock_out", "at": at(wk, 1, 16, 30)}]})        # 10 h: 8 reg + 2 OT
    ask_off(client, "s1", number="20", start=wk + timedelta(days=3), end=wk + timedelta(days=3),
            times=("06:30", "10:30"), kind="sick")
    client.post("/api/v/time-off/s1/approve", headers=LORRAINE)
    ask_off(client, "ben-off", number="11")                    # Ben's week isn't signed
    client.post("/api/v/time-off/ben-off/approve", headers=JUNIPER)

    q = f"from={wk}&to={wk + timedelta(days=6)}"
    before = client.get(f"/api/v/payroll/preview?{q}", headers=PAYROLL).get_json()
    assert before["rows"] == [] and {m["employee_number"] for m in before["missing"]} == {"11", "20"}

    _approve_week(client, "20", wk, tok, [LORRAINE, PAYROLL])
    r = client.get(f"/api/v/payroll/export?{q}", headers=PAYROLL)
    assert r.status_code == 200 and r.mimetype == "text/csv"
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["Key", "#Name", "PayItem", "Hours", "Dollars"]
    assert rows[1:] == [["20", "Dana Solo", "EHourly Regular", "8", "0"],
                        ["20", "Dana Solo", "EOvertime", "2", "0"],
                        ["20", "Dana Solo", "ESick", "4", "0"]]
    assert r.get_data(as_text=True).startswith("Key,#Name,PayItem,Hours,Dollars\r\n")
    left = client.get(f"/api/v/payroll/preview?{q}", headers=PAYROLL).get_json()["missing"]
    assert [m["employee_number"] for m in left] == ["11"]

    # who may export
    assert client.get(f"/api/v/payroll/export?{q}", headers=JUNIPER).status_code == 403
    assert client.get(f"/api/v/payroll/export?{q}", headers=viridian("boss", role="general_manager")).status_code == 200
    assert client.get(f"/api/v/payroll/export?{q}", headers=viridian("pm", role="production_manager")).status_code == 200
    assert client.get(f"/api/v/payroll/export?{q}", headers=viridian("al", role="admin")).status_code == 403
    assert client.get("/api/v/payroll/export?from=x&to=y", headers=PAYROLL).status_code == 400


def test_signed_pdf_lists_time_off(client):
    _import(client)
    _pin(client, "20")
    wk = last_week()
    ask_off(client, "p1", number="20", start=wk + timedelta(days=2), end=wk + timedelta(days=2))
    client.post("/api/v/time-off/p1/approve", headers=LORRAINE)
    tok = _login(client, "20")["token"]
    sid = _approve_week(client, "20", wk, tok, [LORRAINE, PAYROLL])
    one = client.get(f"/api/d/timesheets/{sid}?employee_number=20", headers=D).get_json()
    assert one["totals"]["time_off"] == 8.0
    pdf = client.get(f"/api/v/timesheets/{sid}/pdf", headers=PAYROLL)
    assert pdf.status_code == 200 and pdf.data[:5] == b"%PDF-"


def test_me_says_who_exports(client):
    _import(client)
    assert client.get("/api/v/me", headers=PAYROLL).get_json()["exporter"]
    assert client.get("/api/v/me", headers=viridian("boss", role="general_manager")).get_json()["exporter"]
    assert not client.get("/api/v/me", headers=JUNIPER).get_json()["exporter"]


def test_isolved_text_matches_template():
    from timeclock.payroll import hours_text, isolved_name
    assert [hours_text(h) for h in (80, 77.0, 2.5, 35.45, 0.1)] == ["80", "77", "2.5", "35.45", "0.1"]
    assert isolved_name({"display_name": "Carla Worker (Cari)"}) == "Carla Worker"
    assert isolved_name({"display_name": "Ana, Maria  Leader"}) == "Ana Maria Leader"
