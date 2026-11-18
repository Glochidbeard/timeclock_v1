"""The org sheet: who works here, who leads them, who approves their week.

Columns: Employee #, Employee Name ("LAST, FIRST MIDDLE (Nick)"), Lead,
Supervisor, Manager. Lead/Supervisor/Manager are written as people say them
("Paty Reyes", "Franco Guzman", "Juniper"), so leads are matched to roster
rows by name; anything that can't be matched unambiguously is reported, and
can be pinned with an alias.

Leads are employees (they run the field app). Supervisors and managers
approve in Viridian, so they map to Viridian logins instead (``approvers``).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

HEADERS = {"employee #": "number", "employee name": "name", "lead": "lead",
           "supervisor": "supervisor", "manager": "manager"}


def _clean(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def _fold(s: str) -> str:
    """Lowercase, accents off: "NIÑO" -> "nino"."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[\s\-]+", _fold(s)) if t]


# Common nicknames -> the legal first name they stand for.
NICKNAMES = {
    "paty": "patricia", "pati": "patricia", "paty.": "patricia", "lupe": "guadalupe",
    "lupita": "guadalupe", "chuy": "jesus", "pepe": "jose", "paco": "francisco",
    "pancho": "francisco", "beto": "roberto", "memo": "guillermo", "nacho": "ignacio",
    "lalo": "eduardo", "toño": "antonio", "tono": "antonio", "rafa": "rafael",
    "kike": "enrique", "chava": "salvador", "lencho": "lorenzo", "maru": "maria",
}


def _cap(word: str) -> str:
    return "-".join(p[:1].upper() + p[1:].lower() for p in word.split("-"))


@dataclass
class RosterRow:
    number: str
    name: str
    lead: str = ""
    supervisor: str = ""
    manager: str = ""

    @property
    def parts(self):
        """(first-name tokens, last-name tokens, nickname) from "LAST, FIRST (Nick)"."""
        nick_m = re.search(r"\(([^)]*)\)", self.name)
        nick = _fold(nick_m.group(1)).strip() if nick_m else ""
        base = re.sub(r"\([^)]*\)", " ", self.name)
        if "," in base:
            last, first = base.split(",", 1)
        else:                                     # "First Last" fallback
            bits = base.split()
            first, last = " ".join(bits[:-1]), bits[-1] if bits else ""
        return _tokens(first), _tokens(last), nick

    @property
    def display_name(self) -> str:
        first, last, nick = self.parts
        nick_m = re.search(r"\(([^)]*)\)", self.name)
        base = re.sub(r"\([^)]*\)", " ", self.name)
        if "," in base:
            last_s, first_s = (p.strip() for p in base.split(",", 1))
            out = f"{first_s} {last_s}"
        else:
            out = base.strip()
        out = " ".join(_cap(w) if w.isupper() or w.islower() else w for w in out.split())
        return out + (f" ({nick_m.group(1).strip()})" if nick_m else "")


def read_xlsx(file_obj) -> list[RosterRow]:
    """Rows from the first sheet; the header row is found, not assumed."""
    import openpyxl
    wb = openpyxl.load_workbook(file_obj, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    head_i, cols = None, {}
    for i, r in enumerate(rows):
        found = {HEADERS[_clean(v).lower()]: j for j, v in enumerate(r)
                 if _clean(v).lower() in HEADERS}
        if {"number", "name"} <= found.keys():
            head_i, cols = i, found
            break
    if head_i is None:
        raise ValueError("No header row with 'Employee #' and 'Employee Name'.")
    out = []
    for r in rows[head_i + 1:]:
        get = lambda k: _clean(r[cols[k]]) if k in cols and cols[k] < len(r) else ""
        number, name = get("number"), get("name")
        if not number or not name:
            continue
        if number.endswith(".0"):                     # Excel numbers
            number = number[:-2]
        out.append(RosterRow(number, name, get("lead"), get("supervisor"), get("manager")))
    return out


def match_person(spoken: str, rows: list[RosterRow], aliases: dict[str, str] | None = None):
    """The roster number for a name as people say it ("Franco Guzman"), or
    None if it isn't exactly one person. ``aliases`` maps folded names to
    numbers and wins outright."""
    key = " ".join(_tokens(spoken))
    if aliases and key in aliases:
        return aliases[key]
    toks = _tokens(spoken)
    if not toks:
        return None
    first, rest = toks[0], toks[1:]
    legal = NICKNAMES.get(first, first)
    hits = []
    for r in rows:
        f, l, nick = r.parts
        if first not in f and legal not in f and first != nick:
            continue
        if rest and not all(t in l or t in f for t in rest):
            continue
        hits.append(r.number)
    return hits[0] if len(hits) == 1 else None


@dataclass
class ImportPlan:
    rows: list[RosterRow]
    lead_of: dict[str, str | None] = field(default_factory=dict)   # number -> lead number
    unresolved_leads: dict[str, list[str]] = field(default_factory=dict)  # lead name -> numbers led
    approver_names: list[str] = field(default_factory=list)


def plan_import(rows: list[RosterRow], aliases: dict[str, str] | None = None) -> ImportPlan:
    plan = ImportPlan(rows=rows)
    cache: dict[str, str | None] = {}
    for r in rows:
        if not r.lead:
            plan.lead_of[r.number] = None
            continue
        if r.lead not in cache:
            cache[r.lead] = match_person(r.lead, rows, aliases)
        lead = cache[r.lead]
        plan.lead_of[r.number] = lead
        if lead is None:
            plan.unresolved_leads.setdefault(r.lead, []).append(r.number)
    names = []
    for r in rows:
        for n in (r.supervisor, r.manager):
            if n and n not in names:
                names.append(n)
    plan.approver_names = names
    return plan


def guess_username(name: str) -> str:
    """First word, lowercased: Viridian logins are first names ("juniper")."""
    toks = _tokens(name)
    return toks[0] if toks else ""
