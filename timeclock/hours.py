"""Punches -> shifts -> a California pay week.

Pure functions; no database. Times are timezone-aware.

Pay week (from the original timeclock): Saturday 01:00 to the next Saturday
01:00, nursery local time. A shift belongs to the day and week it started in.

Hours worked = clock-in to clock-out minus meal breaks. Rest breaks are paid,
so they're recorded but not subtracted.

California overtime, per day then per week:
  * up to 8 h in a day is regular; 8-12 h is overtime; over 12 h is double time
  * regular hours past 40 in the week become overtime
  * the 7th consecutive day worked in the week: the first 8 h are overtime,
    the rest double time
Meal flags: a shift over 5 h worked needs a meal that starts before the end
of the 5th hour; over 10 h needs a second one before the end of the 10th.
These are flags for a person to review, not automatic premiums.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("TIMECLOCK_TZ", "America/Los_Angeles"))
WEEK_START_WEEKDAY = 5          # Saturday
WEEK_START_HOUR = 1             # 01:00


def week_start_for(moment: datetime) -> date:
    """The Saturday that opens the pay week containing ``moment``."""
    local = moment.astimezone(TZ) - timedelta(hours=WEEK_START_HOUR)
    back = (local.weekday() - WEEK_START_WEEKDAY) % 7
    return (local - timedelta(days=back)).date()


def week_bounds(week_start: date) -> tuple[datetime, datetime]:
    start = datetime.combine(week_start, time(WEEK_START_HOUR), TZ)
    return start, start + timedelta(days=7)


def work_day(moment: datetime) -> date:
    return moment.astimezone(TZ).date()


@dataclass
class Shift:
    clock_in: datetime
    clock_out: datetime | None = None
    meals: list = field(default_factory=list)      # [[start, end|None]]
    rests: list = field(default_factory=list)
    punch_ids: list = field(default_factory=list)

    @property
    def open(self) -> bool:
        return self.clock_out is None

    def meal_minutes(self, until: datetime | None = None) -> float:
        end_cap = self.clock_out or until
        total = 0.0
        for s, e in self.meals:
            e = e or end_cap
            if e:
                total += max(0.0, (e - s).total_seconds() / 60)
        return total

    def worked_minutes(self, now: datetime | None = None) -> float:
        end = self.clock_out or now
        if end is None:
            return 0.0
        return max(0.0, (end - self.clock_in).total_seconds() / 60 - self.meal_minutes(end))


def state_after(punches: list[dict]) -> str:
    """'out' | 'in' | 'meal' | 'rest' after these (sorted, unvoided) punches."""
    state = "out"
    for p in punches:
        k = p["kind"]
        state = {"clock_in": "in", "clock_out": "out", "meal_start": "meal",
                 "meal_end": "in", "rest_start": "rest", "rest_end": "in"}.get(k, state)
    return state


# What each punch needs the worker to be doing first.
ALLOWED_FROM = {
    "clock_in": {"out"},
    "clock_out": {"in", "meal", "rest"},        # closes an open break too
    "meal_start": {"in"},
    "meal_end": {"meal"},
    "rest_start": {"in"},
    "rest_end": {"rest"},
}


def check_sequence(existing: list[dict], new: dict) -> str | None:
    """Why ``new`` can't go into this punch history, or None if it fits.
    Inserting in the middle is allowed only if every later punch still fits."""
    merged = sorted(existing + [new], key=lambda p: (p["at"], p.get("uuid", "")))
    state = "out"
    for p in merged:
        if state not in ALLOWED_FROM.get(p["kind"], set()):
            if p is new:
                return f"can't {p['kind'].replace('_', ' ')} while {_say(state)}"
            return f"conflicts with a later {p['kind'].replace('_', ' ')}"
        state = state_after([p]) if p["kind"] != "clock_out" else "out"
    return None


def _say(state):
    return {"out": "clocked out", "in": "clocked in", "meal": "on a meal break",
            "rest": "on a rest break"}[state]


def build_shifts(punches: list[dict]) -> list[Shift]:
    """Pair sorted, unvoided punches into shifts."""
    shifts: list[Shift] = []
    cur: Shift | None = None
    for p in sorted(punches, key=lambda p: p["at"]):
        k, at = p["kind"], p["at"]
        if k == "clock_in":
            cur = Shift(clock_in=at, punch_ids=[p.get("uuid")])
            shifts.append(cur)
            continue
        if cur is None:
            continue
        cur.punch_ids.append(p.get("uuid"))
        if k == "meal_start":
            cur.meals.append([at, None])
        elif k == "meal_end" and cur.meals and cur.meals[-1][1] is None:
            cur.meals[-1][1] = at
        elif k == "rest_start":
            cur.rests.append([at, None])
        elif k == "rest_end" and cur.rests and cur.rests[-1][1] is None:
            cur.rests[-1][1] = at
        elif k == "clock_out":
            for b in cur.meals + cur.rests:       # clocking out ends any open break
                if b[1] is None:
                    b[1] = at
            cur.clock_out = at
            cur = None
    return shifts


def meal_flags(shift: Shift) -> list[str]:
    worked = shift.worked_minutes()
    if shift.open or worked <= 300:
        return []
    def worked_by(t):           # hours worked (not elapsed) when a meal starts
        mins = (t - shift.clock_in).total_seconds() / 60
        for s, e in shift.meals:
            if e and e <= t:
                mins -= (e - s).total_seconds() / 60
        return mins

    flags = []
    marks = sorted(worked_by(s) for s, _ in shift.meals)
    if not marks or marks[0] > 300:
        flags.append("No meal break started by the end of the 5th hour")
    if worked > 600 and (len(marks) < 2 or marks[1] > 600):
        flags.append("No second meal break started by the end of the 10th hour")
    return flags


def compute_week(punches: list[dict], week_start: date, now: datetime | None = None) -> dict:
    """The pay week as numbers: days, shifts, regular / OT / double time, flags."""
    start, end = week_bounds(week_start)
    shifts = [s for s in build_shifts(punches) if start <= s.clock_in < end]
    by_day: dict[date, list[Shift]] = {}
    for s in shifts:
        by_day.setdefault(work_day(s.clock_in), []).append(s)

    days = []
    reg_total = ot_total = dt_total = 0.0
    consecutive = 0
    week_days = [week_start + timedelta(days=i) for i in range(7)]
    for i, d in enumerate(week_days):
        ss = by_day.get(d, [])
        worked = sum(s.worked_minutes() for s in ss)
        consecutive = consecutive + 1 if worked > 0 else 0
        seventh = consecutive == 7
        if seventh:
            reg, ot, dt = 0.0, min(worked, 480), max(0.0, worked - 480)
        else:
            reg = min(worked, 480)
            ot = min(max(0.0, worked - 480), 240)
            dt = max(0.0, worked - 720)
        # weekly: regular past 40 h becomes overtime
        room = max(0.0, 2400 - reg_total)
        if reg > room:
            ot += reg - room
            reg = room
        reg_total += reg
        ot_total += ot
        dt_total += dt
        flags = []
        for s in ss:
            if s.open:
                flags.append("Still clocked in" if now and s.clock_in <= now else "Missing clock-out")
            flags.extend(meal_flags(s))
        if seventh:
            flags.append("7th consecutive day: first 8 h overtime, rest double time")
        days.append({
            "date": d.isoformat(),
            "shifts": [{
                "clock_in": s.clock_in.isoformat(),
                "clock_out": s.clock_out.isoformat() if s.clock_out else None,
                "meals": [[a.isoformat(), b.isoformat() if b else None] for a, b in s.meals],
                "rests": [[a.isoformat(), b.isoformat() if b else None] for a, b in s.rests],
                "meal_minutes": round(s.meal_minutes(), 1),
                "worked_minutes": round(s.worked_minutes(), 1),
            } for s in ss],
            "worked_minutes": round(worked, 1),
            "regular": _h(reg), "overtime": _h(ot), "double_time": _h(dt),
            "flags": flags,
        })
    return {
        "week_start": week_start.isoformat(),
        "week_end": (week_start + timedelta(days=6)).isoformat(),
        "days": days,
        "totals": {"regular": _h(reg_total), "overtime": _h(ot_total),
                   "double_time": _h(dt_total),
                   "worked": _h(reg_total + ot_total + dt_total)},
        "open_shift": any(s.open for s in shifts),
        "flags": [f"{d['date']}: {f}" for d in days for f in d["flags"]],
    }


def _h(minutes: float) -> float:
    return round(minutes / 60, 2)
