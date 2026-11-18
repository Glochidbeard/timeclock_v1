"""California pay-week math and punch sequencing."""
from datetime import date, datetime, timedelta

from timeclock import hours
from timeclock.hours import TZ

SAT = date(2026, 11, 7)          # a Saturday


def at(day_offset, hh, mm=0):
    return datetime(2026, 11, 7, hh, mm, tzinfo=TZ) + timedelta(days=day_offset)


def shift(day, start, end, meal=None):
    ps = [{"uuid": f"{day}a", "kind": "clock_in", "at": at(day, *start)}]
    if meal:
        ps += [{"uuid": f"{day}b", "kind": "meal_start", "at": at(day, *meal[0])},
               {"uuid": f"{day}c", "kind": "meal_end", "at": at(day, *meal[1])}]
    ps.append({"uuid": f"{day}d", "kind": "clock_out", "at": at(day, *end)})
    return ps


def test_week_boundaries_saturday_1am():
    assert hours.week_start_for(at(0, 1, 0)) == SAT
    assert hours.week_start_for(at(0, 0, 59)) == SAT - timedelta(days=7)
    assert hours.week_start_for(at(6, 23, 0)) == SAT            # Friday night
    assert hours.week_start_for(at(7, 1, 0)) == SAT + timedelta(days=7)


def test_daily_overtime_and_double_time():
    # 13 h worked (6:00-19:30 with a 30 min meal)
    w = hours.compute_week(shift(1, (6, 0), (19, 30), meal=((11, 0), (11, 30))), SAT)
    d = w["days"][1]
    assert (d["regular"], d["overtime"], d["double_time"]) == (8.0, 4.0, 1.0)


def test_weekly_overtime_past_40_regular_hours():
    ps = []
    for day in range(1, 7):      # six 8 h days, meal taken
        ps += shift(day, (7, 0), (15, 30), meal=((11, 0), (11, 30)))
    w = hours.compute_week(ps, SAT)
    assert w["totals"] == {"regular": 40.0, "overtime": 8.0, "double_time": 0.0, "worked": 48.0}


def test_seventh_consecutive_day():
    ps = []
    for day in range(7):
        ps += shift(day, (7, 0), (17, 30), meal=((11, 0), (11, 30)))   # 10 h each
    w = hours.compute_week(ps, SAT)
    d7 = w["days"][6]
    assert (d7["regular"], d7["overtime"], d7["double_time"]) == (0.0, 8.0, 2.0)
    assert any("7th consecutive" in f for f in d7["flags"])


def test_rest_breaks_are_paid_meals_are_not():
    ps = shift(1, (7, 0), (12, 0))
    ps.insert(1, {"uuid": "r1", "kind": "rest_start", "at": at(1, 9, 0)})
    ps.insert(2, {"uuid": "r2", "kind": "rest_end", "at": at(1, 9, 10)})
    w = hours.compute_week(ps, SAT)
    assert w["days"][1]["regular"] == 5.0


def test_meal_flags():
    late = hours.compute_week(shift(1, (6, 0), (14, 30), meal=((12, 0), (12, 30))), SAT)
    assert any("5th hour" in f for f in late["flags"])
    ok = hours.compute_week(shift(1, (6, 0), (14, 30), meal=((10, 30), (11, 0))), SAT)
    assert not ok["flags"]
    none = hours.compute_week(shift(1, (6, 0), (11, 30)), SAT)   # 5.5 h, no meal
    assert any("5th hour" in f for f in none["flags"])


def test_sequence_checks():
    hist = [{"uuid": "1", "kind": "clock_in", "at": at(1, 7)}]
    assert hours.check_sequence(hist, {"uuid": "2", "kind": "clock_in", "at": at(1, 8)})
    assert hours.check_sequence(hist, {"uuid": "2", "kind": "meal_start", "at": at(1, 11)}) is None
    assert hours.check_sequence(hist, {"uuid": "2", "kind": "meal_end", "at": at(1, 11)})
    assert "clocked out" in hours.check_sequence([], {"uuid": "2", "kind": "clock_out", "at": at(1, 8)})
    # an offline punch landing before an existing one must still fit
    later = hist + [{"uuid": "3", "kind": "clock_out", "at": at(1, 15)}]
    assert hours.check_sequence(later, {"uuid": "2", "kind": "meal_start", "at": at(1, 11)}) is None
    assert hours.check_sequence(later, {"uuid": "2", "kind": "clock_in", "at": at(1, 12)})


def test_clock_out_closes_open_break():
    ps = [{"uuid": "1", "kind": "clock_in", "at": at(1, 7)},
          {"uuid": "2", "kind": "meal_start", "at": at(1, 11)},
          {"uuid": "3", "kind": "clock_out", "at": at(1, 11, 30)}]
    s = hours.build_shifts(ps)[0]
    assert s.meals == [[at(1, 11), at(1, 11, 30)]] and s.worked_minutes() == 240
