"""The signed weekly timesheet as a PDF.

Built from the snapshot frozen at the employee's signature, so the PDF shows
exactly what every signer attested to. The content hash on the page lets
anyone check the PDF against the timeclock's record.
"""
from __future__ import annotations

import os
from datetime import datetime

from fpdf import FPDF

from .hours import TZ

COMPANY = os.environ.get("TIMECLOCK_COMPANY", "")
ROLE_LABEL = {"employee": "Employee", "lead": "Lead", "supervisor": "Supervisor",
              "manager": "Manager", "payroll": "Payroll"}


def _t(iso):
    return datetime.fromisoformat(iso).astimezone(TZ).strftime("%-I:%M %p") if iso else "—"


def _stamp(iso):
    return datetime.fromisoformat(iso).astimezone(TZ).strftime("%b %-d, %Y %-I:%M %p")


def _latin(s: str) -> str:
    """The core PDF fonts are Latin-1: keep accents (ñ, á), drop the rest."""
    return (s or "").replace("—", "-").replace("→", "->").encode("latin-1", "replace").decode("latin-1")


def timesheet_pdf(sheet: dict, snapshot: dict, sigs: list[dict]) -> bytes:
    pdf = FPDF(format="Letter")
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    title = "Weekly timesheet" + (f" - {COMPANY}" if COMPANY else "")
    pdf.cell(0, 8, _latin(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    emp = snapshot["employee"]
    pdf.cell(0, 6, _latin(f"{emp['name']}  ·  Employee #{emp['employee_number']}"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, _latin(f"Pay week {snapshot['week_start']} (Sat 1:00 AM) to {snapshot['week_end']}"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    cols = [("Date", 24), ("In", 20), ("Out", 20), ("Meal (min)", 22), ("Worked (h)", 22),
            ("Regular", 20), ("OT", 18), ("DT", 18), ("Rest breaks", 24)]
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(235, 235, 230)
    for name, w in cols:
        pdf.cell(w, 7, name, border=1, fill=True)
    pdf.ln()
    pdf.set_font("Helvetica", "", 9)
    for d in snapshot["days"]:
        shifts = d["shifts"] or [None]
        for i, s in enumerate(shifts):
            first = i == 0
            date_label = datetime.fromisoformat(d["date"]).strftime("%a %b %-d") if first else ""
            row = [date_label,
                   _t(s["clock_in"]) if s else "", _t(s["clock_out"]) if s else "",
                   f"{s['meal_minutes']:.0f}" if s else "",
                   f"{s['worked_minutes'] / 60:.2f}" if s else "",
                   f"{d['regular']:.2f}" if first else "", f"{d['overtime']:.2f}" if first else "",
                   f"{d['double_time']:.2f}" if first else "",
                   str(len(s["rests"])) if s else ""]
            for (_, w), v in zip(cols, row):
                pdf.cell(w, 6, _latin(v), border=1)
            pdf.ln()
    t = snapshot["totals"]
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(sum(w for _, w in cols[:4]), 7, "Week total", border=1)
    for v, (_, w) in zip((t["worked"], t["regular"], t["overtime"], t["double_time"]), cols[4:8]):
        pdf.cell(w, 7, f"{v:.2f}", border=1)
    pdf.cell(cols[8][1], 7, "", border=1)
    pdf.ln(10)

    off = [(d["date"], o) for d in snapshot["days"] for o in d.get("time_off") or []]
    if off:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Approved time off", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for day, o in off:
            label = datetime.fromisoformat(day).strftime("%a %b %-d")
            kind = {"pto": "PTO", "sick": "Sick time"}.get(o["kind"], o["kind"])
            pdf.cell(0, 5, _latin(f"{label}: {kind} {float(o['hours']):.2f} h "
                                  f"({o.get('start_time', '')} to {o.get('end_time', '')})"),
                     new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, f"Time off total: {float(t.get('time_off', 0)):.2f} h",
                 new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    if snapshot.get("flags"):
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Flags for review", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for f in snapshot["flags"]:
            pdf.multi_cell(0, 5, _latin(f"- {f}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, "Signatures", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    current = [s for s in sigs if s["round"] == sheet["round"] and s["action"] == "signed"]
    for s in sorted(current, key=lambda s: s["step_index"]):
        pdf.multi_cell(0, 5, _latin(
            f"{ROLE_LABEL.get(s['role'], s['role'])}: {s['signer_label']} - signed "
            f"{_stamp(s['signed_at'].isoformat() if hasattr(s['signed_at'], 'isoformat') else s['signed_at'])}"
            f" ({s['method']})"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 7)
    pdf.set_text_color(110, 110, 110)
    pdf.multi_cell(0, 4, _latin(
        "Each signer attested to this exact record. Content hash (SHA-256 of the frozen "
        f"timesheet): {sheet['content_hash']}"), new_x="LMARGIN", new_y="NEXT")
    if sheet["round"] > 1:
        pdf.multi_cell(0, 4, _latin(f"Signed on round {sheet['round']} after being returned for "
                                    "correction; earlier rounds are kept in the timeclock's log."),
                       new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
