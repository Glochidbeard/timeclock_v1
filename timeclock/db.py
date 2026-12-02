"""Schema and engine.

SQLAlchemy Core, portable between Postgres (Railway) and SQLite (tests, local
tries). Every timestamp is stored as naive UTC and handed back timezone-aware.

Punches are an append-only log: a correction voids a punch and adds a new
one, so the history behind any timesheet is always recoverable.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer,
    MetaData, String, Table, Text, TypeDecorator, create_engine, func,
)

metadata = MetaData()


class UTCDateTime(TypeDecorator):
    """Aware datetimes in, aware UTC datetimes out; stored as naive UTC."""
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: pass a timezone-aware value")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


ID = BigInteger().with_variant(Integer, "sqlite")   # SQLite autoincrements INTEGER only

# --- people ---------------------------------------------------------------------

employees = Table(
    "employees", metadata,
    Column("id", ID, primary_key=True),
    Column("employee_number", String(32), nullable=False, unique=True),
    Column("roster_name", Text, nullable=False),          # as in the org sheet: "LAST, FIRST"
    Column("display_name", Text, nullable=False),         # "First Last"
    Column("lead_name", Text),                            # as written in the sheet
    Column("lead_id", ID, ForeignKey("employees.id", ondelete="SET NULL")),
    Column("supervisor_name", Text),
    Column("manager_name", Text),
    Column("viridian_username", String(64)),              # desktop clock-in + own sign-off
    Column("pin_hash", Text),
    Column("must_change_pin", Boolean, nullable=False, default=True),
    Column("failed_logins", Integer, nullable=False, default=0),
    Column("locked_until", UTCDateTime),
    Column("active", Boolean, nullable=False, default=True),
    Column("updated_at", UTCDateTime, nullable=False, default=utcnow),
)

# Supervisor / manager names from the sheet -> the Viridian login that approves.
approvers = Table(
    "approvers", metadata,
    Column("id", ID, primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("viridian_username", String(64)),
    Column("confirmed", Boolean, nullable=False, default=False),
)

# Lead names the matcher couldn't resolve ("Paty Reyes") -> the employee.
name_aliases = Table(
    "name_aliases", metadata,
    Column("id", ID, primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
)

# Bearer tokens for the field app (a lead's tablet, or a self-clocking worker).
tokens = Table(
    "tokens", metadata,
    Column("id", ID, primary_key=True),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
    Column("device_label", Text, nullable=False, default=""),
    Column("created_at", UTCDateTime, nullable=False, default=utcnow),
    Column("expires_at", UTCDateTime, nullable=False),
    Column("revoked", Boolean, nullable=False, default=False),
)

# --- time -----------------------------------------------------------------------

PUNCH_KINDS = ("clock_in", "clock_out", "meal_start", "meal_end", "rest_start", "rest_end")

punches = Table(
    "punches", metadata,
    Column("uuid", String(64), primary_key=True),          # minted by the client: retries are no-ops
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("at", UTCDateTime, nullable=False),
    Column("source", String(16), nullable=False),          # field | desktop | admin
    Column("recorded_by_employee_id", ID, ForeignKey("employees.id", ondelete="SET NULL")),
    Column("recorded_by_viridian", String(64)),
    Column("device_label", Text, nullable=False, default=""),
    Column("received_at", UTCDateTime, nullable=False, default=utcnow),
    Column("voided_at", UTCDateTime),
    Column("voided_by", Text),
    Column("void_reason", Text),
    Index("ix_punches_emp_at", "employee_id", "at"),
)

# One per employee per pay week once anyone signs. ``snapshot`` freezes the
# computed week at the employee's signature; ``content_hash`` is what every
# later signature attests to.
timesheets = Table(
    "timesheets", metadata,
    Column("id", ID, primary_key=True),
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
    Column("week_start", Date, nullable=False),
    Column("status", String(16), nullable=False, default="open"),   # open | in_review | approved | returned
    Column("round", Integer, nullable=False, default=1),             # +1 each time it's returned
    Column("steps", JSON, nullable=False),                           # approval chain, frozen at first signature
    Column("current_step", Integer, nullable=False, default=0),
    Column("snapshot", JSON),
    Column("content_hash", String(64)),
    Column("return_note", Text),
    Column("created_at", UTCDateTime, nullable=False, default=utcnow),
    Column("approved_at", UTCDateTime),
    Index("uq_timesheet_week", "employee_id", "week_start", unique=True),
)

signatures = Table(
    "signatures", metadata,
    Column("id", ID, primary_key=True),
    Column("timesheet_id", ID, ForeignKey("timesheets.id", ondelete="CASCADE"), nullable=False),
    Column("round", Integer, nullable=False),
    Column("step_index", Integer, nullable=False),
    Column("role", String(16), nullable=False),          # employee | lead | supervisor | manager | payroll
    Column("action", String(16), nullable=False),        # signed | returned
    Column("signer_label", Text, nullable=False),
    Column("signer_employee_id", ID, ForeignKey("employees.id", ondelete="SET NULL")),
    Column("signer_viridian", String(64)),
    Column("method", Text, nullable=False),              # how identity was checked
    Column("content_hash", String(64), nullable=False),
    Column("note", Text),
    Column("signed_at", UTCDateTime, nullable=False, default=utcnow),
)

# --- from employees, through Dudleya (PoppyClock) ----------------------------------
# Both keyed by the uuid Dudleya mints, so a resend is a no-op. The employee's
# supervisor (or manager, if they have none) decides them in Viridian; the
# crew lead can read them on the field app but not act on them.

claims = Table(
    "claims", metadata,
    Column("uuid", String(64), primary_key=True),
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
    Column("week_start", Date, nullable=False),
    Column("text", Text, nullable=False),
    Column("lang", String(8), nullable=False, default="en"),
    Column("status", String(16), nullable=False, default="open"),     # open | resolved
    Column("response", Text),
    Column("resolved_by", Text),
    Column("resolved_by_viridian", String(64)),
    Column("resolved_at", UTCDateTime),
    Column("created_at", UTCDateTime, nullable=False),               # when the employee wrote it
    Column("received_at", UTCDateTime, nullable=False, default=utcnow),
    Index("ix_claims_employee", "employee_id", "status"),
)

time_off = Table(
    "time_off", metadata,
    Column("uuid", String(64), primary_key=True),
    Column("employee_id", ID, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String(8), nullable=False),                       # pto | sick
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("start_time", String(5), nullable=False),                 # "06:30", local
    Column("end_time", String(5), nullable=False),
    Column("days", Integer, nullable=False),
    Column("hours_per_day", Float, nullable=False),
    Column("total_hours", Float, nullable=False),
    Column("status", String(16), nullable=False, default="pending"),  # pending | approved | denied
    Column("reason", Text),                                          # required when denied
    Column("decided_by", Text),
    Column("decided_by_viridian", String(64)),
    Column("decided_at", UTCDateTime),
    Column("created_at", UTCDateTime, nullable=False),
    Column("received_at", UTCDateTime, nullable=False, default=utcnow),
    Index("ix_time_off_employee", "employee_id", "status"),
    Index("ix_time_off_dates", "start_date", "end_date"),
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", ID, primary_key=True),
    Column("at", UTCDateTime, nullable=False, default=utcnow),
    Column("actor", Text, nullable=False),
    Column("action", String(48), nullable=False),
    Column("detail", JSON),
)


# --- engine ---------------------------------------------------------------------

_engine = None


def database_url() -> str:
    url = os.environ.get("DATABASE_URL") or "sqlite:///timeclock.db"
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def engine():
    global _engine
    if _engine is None:
        _engine = create_engine(database_url(), pool_pre_ping=True, future=True)
    return _engine


def reset_engine():
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def init():
    metadata.create_all(engine())


def audit(conn, actor: str, action: str, **detail):
    conn.execute(audit_log.insert().values(actor=actor, action=action, detail=detail or None))
