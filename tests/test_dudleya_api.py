"""/api/d/*: what Dudleya (PoppyClock) sees, and only for the employee it names."""
import pytest

from conftest import viridian
from test_flow import PAYROLL, _auth, _import, _login, _pin, at, last_week

KEY = "d" * 40
D = {"X-Api-Key": KEY}


@pytest.fixture(autouse=True)
def dudleya_key(monkeypatch):
    monkeypatch.setenv("DUDLEYA_API_KEY", KEY)


def _signed_week(client, number="20"):
    """#20 has no lead: clocks alone, chain is employee -> manager -> payroll.
    Signed by the employee only; returns (timesheet id, week)."""
    _pin(client, number)
    tok, wk = _login(client, number)["token"], last_week()
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": f"{number}-1", "kind": "clock_in", "at": at(wk, 1, 7)},
        {"uuid": f"{number}-2", "kind": "meal_start", "at": at(wk, 1, 11)},
        {"uuid": f"{number}-3", "kind": "meal_end", "at": at(wk, 1, 11, 30)},
        {"uuid": f"{number}-4", "kind": "clock_out", "at": at(wk, 1, 15, 30)}]})
    sid = client.post("/api/sign/employee", headers=_auth(tok),
                      json={"week": str(wk), "pin": "1234"}).get_json()["timesheet"]["id"]
    return sid, wk


def test_key_is_required(client, monkeypatch):
    _import(client)
    assert client.get("/api/d/employees/20").status_code == 401
    assert client.get("/api/d/employees/20", headers={"X-Api-Key": "k" * 40}).status_code == 401
    monkeypatch.delenv("DUDLEYA_API_KEY")
    r = client.get("/api/d/employees/20", headers=D)
    assert r.status_code == 503 and "DUDLEYA_API_KEY" in r.get_json()["error"]


def test_employee_lookup(client):
    _import(client)
    assert client.get("/api/d/employees/12", headers=D).get_json() == {
        "employee_number": "12", "name": "Carla Worker (Cari)", "active": True}
    assert client.get("/api/d/employees/999", headers=D).status_code == 404


def test_week_is_the_live_record(client):
    _import(client)
    _pin(client, "10")
    tok, wk = _login(client, "10")["token"], last_week()
    client.post("/api/punches", headers=_auth(tok), json={"punches": [
        {"uuid": "a", "employee_number": "11", "kind": "clock_in", "at": at(wk, 2, 7)},
        {"uuid": "b", "employee_number": "11", "kind": "clock_out", "at": at(wk, 2, 15)}]})
    view = client.get(f"/api/d/week?employee_number=11&week={wk}", headers=D).get_json()
    assert view["employee"]["employee_number"] == "11"
    day = next(d for d in view["days"] if d["shifts"])
    assert day["regular"] == 8.0 and day["time_off"] == []
    assert view["totals"]["time_off"] == 0
    assert view["timesheet"]["status"] == "open" and view["timesheet"]["signatures"] == []
    assert "punches" not in view
    assert all(set(s) == {"role", "label"} for s in view["timesheet"]["steps"])
    other = client.get(f"/api/d/week?employee_number=12&week={wk}", headers=D).get_json()
    assert not any(d["shifts"] for d in other["days"])          # Ben's hours aren't Carla's
    assert client.get("/api/d/week", headers=D).status_code == 400
    assert client.get("/api/d/week?employee_number=11&week=nope", headers=D).status_code == 400


def test_only_fully_approved_sheets_are_past(client):
    _import(client)
    sid, wk = _signed_week(client)
    # signed by the employee only: not past yet, and no PDF
    assert client.get("/api/d/timesheets?employee_number=20", headers=D).get_json()["total"] == 0
    assert client.get(f"/api/d/timesheets/{sid}?employee_number=20", headers=D).status_code == 404
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=viridian("lorraine")).status_code == 200
    assert client.get("/api/d/timesheets?employee_number=20", headers=D).get_json()["total"] == 0
    assert client.post(f"/api/v/timesheets/{sid}/approve", headers=PAYROLL).status_code == 200

    page = client.get("/api/d/timesheets?employee_number=20", headers=D).get_json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["id"] == sid and item["week_start"] == str(wk)
    assert item["totals"]["regular"] == 8.0 and item["approved_at"]
    assert [s["role"] for s in item["signatures"]] == ["employee", "manager", "payroll"]

    one = client.get(f"/api/d/timesheets/{sid}?employee_number=20", headers=D).get_json()
    assert one["timesheet"]["content_hash"] and one["timesheet"]["status"] == "approved"
    assert one["days"][1]["shifts"][0]["meal_minutes"] == 30.0

    pdf = client.get(f"/api/d/timesheets/{sid}/pdf?employee_number=20", headers=D)
    assert pdf.status_code == 200 and pdf.data[:5] == b"%PDF-"

    # someone else's number gets nothing
    assert client.get(f"/api/d/timesheets/{sid}?employee_number=12", headers=D).status_code == 404
    assert client.get(f"/api/d/timesheets/{sid}/pdf?employee_number=12", headers=D).status_code == 404
    assert client.get("/api/d/timesheets?employee_number=12", headers=D).get_json()["total"] == 0


def test_returned_signatures_are_left_out(client):
    _import(client)
    sid, wk = _signed_week(client)
    client.post(f"/api/v/timesheets/{sid}/return", headers=viridian("lorraine"),
                json={"note": "Check Monday"})
    tok = _login(client, "20")["token"]
    client.post("/api/sign/employee", headers=_auth(tok), json={"week": str(wk), "pin": "1234"})
    view = client.get(f"/api/d/week?employee_number=20&week={wk}", headers=D).get_json()
    assert [s["role"] for s in view["timesheet"]["signatures"]] == ["employee"]
    client.post(f"/api/v/timesheets/{sid}/approve", headers=viridian("lorraine"))
    client.post(f"/api/v/timesheets/{sid}/approve", headers=PAYROLL)
    item = client.get("/api/d/timesheets?employee_number=20", headers=D).get_json()["items"][0]
    assert [s["role"] for s in item["signatures"]] == ["employee", "manager", "payroll"]


def test_paging(client):
    _import(client)
    _signed_week(client)
    r = client.get("/api/d/timesheets?employee_number=20&page=2&per_page=1", headers=D).get_json()
    assert r["total"] == 0 and r["items"] == []
    r = client.get("/api/d/timesheets?employee_number=20&per_page=999&page=x", headers=D).get_json()
    assert r["per_page"] == 50 and r["page"] == 1


def test_claims_and_time_off_wait_for_now(client):
    """503, not 404: Dudleya keeps them queued instead of marking them sent."""
    _import(client)
    body = {"uuid": "u1", "employee_number": "12"}
    assert client.post("/api/d/claims", headers=D, json=body).status_code == 503
    assert client.post("/api/d/time-off", headers=D, json=body).status_code == 503
    assert client.get("/api/d/claims?employee_number=12", headers=D).get_json() == {"items": []}
    assert client.get("/api/d/time-off?employee_number=12", headers=D).get_json() == {"items": []}
