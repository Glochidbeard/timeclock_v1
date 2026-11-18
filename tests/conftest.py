"""A throwaway SQLite database per test and a fake org sheet (invented names
only — the real roster never goes in this repo)."""
import io
import os

import openpyxl
import pytest

ORG = [
    ("Employee #", "Employee Name", "Lead", "Supervisor", "Manager"),
    ("10", "LEADER, ANA MARIA", "Ana Leader", "Juniper", "Lorraine"),
    ("11", "WORKER, BEN", "Ana Leader", "Juniper", "Lorraine"),
    ("12", "WORKER, CARLA (Cari)", "Ana Leader", "Juniper", "Lorraine"),
    ("20", "SOLO, DANA", None, None, "Lorraine"),
    ("30", "REYES, PATRICIA", "Paty Reyes", None, "Lorraine"),
    ("31", "HELPER, EVA", "Paty Reyes", None, "Lorraine"),
    ("40", "ALLEN, JUNIPER", None, None, "Lorraine"),
    ("50", "KELLEY, LORRAINE", None, None, "Ryan"),
]


def org_xlsx(rows=ORG):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([])                       # the real sheet starts on row 2
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    monkeypatch.setenv("TIMECLOCK_API_KEY", "k" * 40)
    monkeypatch.setenv("TIMECLOCK_PAYROLL_USERS", "pat")
    monkeypatch.setenv("TIMECLOCK_ALLOWED_ORIGINS", "https://example.github.io")
    from timeclock import create_app, db
    db.reset_engine()
    a = create_app()
    a.config["TESTING"] = True
    yield a
    db.reset_engine()


@pytest.fixture
def client(app):
    return app.test_client()


def viridian(user, role="", name=None):
    return {"X-Api-Key": "k" * 40, "X-Viridian-User": user,
            "X-Viridian-Role": role, "X-Viridian-Name": name or user.title()}
