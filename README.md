# timeclock_v1

The nursery's timeclock. It is the record of every punch and weekly timesheet.

- **Field app** (`web/`): crews and leads clock in/out and log meal and rest
  breaks on a phone or tablet. Works with no signal: punches wait on the device
  and send themselves whenever there's signal. Published to GitHub Pages so it
  installs like an app. English / Spanish.
- **Server** (`timeclock/`): Flask + Postgres on Railway. Checks every punch,
  computes California hours, runs the weekly sign-off chain, makes the signed
  PDF.
- **Viridian** talks to it server-to-server for desktop clock-in, approvals,
  PDFs, time off and claims, the iSolved file, and Payroll admin (the Time
  Clock tile on Viridian's Dashboard, `Login_test` branch).
- **Dudleya** (shown to employees as PoppyClock) talks to it server-to-server:
  employees see their week and signed timesheets, report errors, and request
  time off.

## How the week works

1. **Clocking.** A worker with a lead is clocked in/out by that lead, who also
   logs their breaks and lunch. Anyone with no lead (or who is their own lead)
   clocks themselves, on the field app or from Viridian.
2. **End of week** (from Friday on): the worker signs by typing their own PIN,
   on their own device or the lead's. That freezes the week.
3. The lead signs on the field app, then the supervisor and the manager approve
   in Viridian, then Payroll. Blank steps are skipped, so many sheets go
   straight from the employee to the manager.
4. Any approver can **return** a sheet with a note; that unlocks the week for
   corrections and the signatures start over.
5. Once Payroll approves, the **signed PDF** can be downloaded in Viridian. It
   lists every signature and a hash of the exact record they signed.

The chain comes from the **org sheet** (Employee #, Employee Name, Lead,
Supervisor, Manager), which Payroll loads in Viridian. Leads are matched to
employees by name, including common nicknames (Paty → Patricia); anything that
can't be matched is listed so Payroll can map it. Supervisor and manager names
are mapped to Viridian logins; Payroll confirms the guesses.

**Hours.** Pay week is Saturday 1:00 AM to the next Saturday 1:00 AM. Up to
8 h/day regular, 8–12 h overtime, over 12 h double time; regular hours past 40
in the week become overtime; the 7th consecutive day is overtime for the first
8 h and double time after. Meal breaks are unpaid; rest breaks are paid. Missing
meal breaks are flagged for review, not paid out automatically. **Payroll
should check these rules against current practice before relying on them.**

## Demo

`web/demo.html` is the field app running against a pretend server in the browser
(`web/demo.js`): an invented crew with two weeks of hours, time-off requests and
claims. It needs no Viridian, roster or server, works offline, and never touches
real data (it keeps its own `tcdemo.*` storage). It's published with the field
app, at `https://glochidbeard.github.io/timeclock_v1/demo.html` (and `/demo.html`
on the Railway domain).

- Sign in as **#0, PIN 0000** (Alex Demo, a crew lead with three workers). Every
  demo person uses PIN 0000; **#950** has no lead and clocks himself.
- Punch rules, frozen signed weeks, Friday sign-off and overtime follow the real
  server. The supervisor, manager and Payroll approvals that happen in Viridian
  are simulated a minute after the lead signs.
- **Reset demo** (under the header) starts it over.

## Time off and inaccuracy claims

Employees send both from PoppyClock (`employee_requests.py`).

- **Who decides:** the employee's supervisor, or their manager if the org sheet
  gives no supervisor (Payroll can always act). They do it in Viridian, where
  the Time Clock tile shows how many items are waiting. The crew lead sees their
  crew's requests on the field app's **Requests** tab, read only.
- **Time off** is pending until decided. Approve needs no note; deny needs a
  reason, which the employee sees. Hours per day follow the meal rule: over 5 h,
  30 minutes come out, never below 5 h. Approved time off shows on the week, on
  the signed timesheet and its PDF, and in the iSolved file.
- **Claims:** the decider opens the week in Viridian, corrects the punches
  (only they or Payroll can, and only while the week is unsigned or returned),
  then marks the claim resolved with a note for the employee.

## iSolved payroll file

In Viridian, Payroll, developers and the general and production managers pick a date range and download a
CSV for iSolved (`payroll.py`) in the layout of Ryan's iSolved template:
`Key,#Name,PayItem,Hours,Dollars`, one row per employee per kind of hours. It covers every pay week that starts in the range.
Worked hours come only from **fully approved** timesheets; PTO and sick come
from approved time off. Anything not yet approved is listed and left out. The
file is uploaded into iSolved by hand.

Pay item codes come from that template: `EHourly Regular`, `EOvertime`,
`EPTO`, `ESick`. The template has no double-time code, so **`EDouble Time` is a
guess**: confirm it with Ryan before paying any double time.

## Privacy

The roster has real names and employee numbers. It lives only in the server's
database: never commit it (`.gitignore` blocks `*.xlsx` / `*.csv`) and never
put it in `web/`, which is public on GitHub Pages. The field app downloads only
the signed-in person's crew, after sign-in.

## Set up

### 1. GitHub
Create `glochidbeard/timeclock_v1`, then from this folder:
```bash
git remote add origin git@github.com:glochidbeard/timeclock_v1.git
git push -u origin main
```

### 2. Railway
1. New project → **Deploy from GitHub repo** → `timeclock_v1`.
2. Add the **Postgres** plugin (it sets `DATABASE_URL`).
3. Service variables:
   - `TIMECLOCK_API_KEY`: a long random string (`python -c "import secrets; print(secrets.token_urlsafe(40))"`)
   - `TIMECLOCK_PAYROLL_USERS`: `rosa` (Payroll: final approval, everyone's PDFs, the org sheet, PINs, approver mapping). Comma-separate to add more; Viridian's `payroll` and `developer` roles also count.
   - `TIMECLOCK_ALLOWED_ORIGINS`: `https://glochidbeard.github.io`
   - `DUDLEYA_API_KEY`: another long random string, the same value as `DUDLEYA_API_KEY` on Dudleya's service (see 5 below)
   - optional: `TIMECLOCK_COMPANY` (PDF title), `TIMECLOCK_TZ` (default `America/Los_Angeles`)
4. **Settings → Networking → Generate domain.** Check `https://<domain>/api/health`.

The app is also served at that domain's root, so it works without Pages.

### 3. GitHub Pages (offline field app)
1. Repo **Settings → Pages → Source: GitHub Actions**.
2. **Settings → Secrets and variables → Actions → Variables**: add
   `TIMECLOCK_API_URL` = the Railway URL (no trailing slash).
3. Push to `main` (or run the workflow by hand). The app is at
   `https://glochidbeard.github.io/timeclock_v1/`. On a tablet, open it once
   with signal and "Add to Home Screen".

### 4. Viridian
In Viridian's Railway variables (DevDeploy first):
- `TIMECLOCK_URL` = the Railway URL
- `TIMECLOCK_API_KEY` = the same key as above

Then, signed in as Rosa (Payroll) or a developer: **Dashboard → Time Clock → Payroll
admin**:
1. Load the org sheet.
2. Confirm each supervisor/manager → Viridian login.
3. Link desk users to their employee record (for desktop clock-in).
4. Set a starting PIN for each person who'll sign in; they choose their own at
   first sign-in.

### 5. Dudleya (PoppyClock, the employee portal)
Dudleya reads each employee's week and fully approved timesheets from
`/api/d/*` (`timeclock/dudleya_api.py`; contract in Dudleya's
`docs/timeclock_api.md`). In Dudleya's Railway variables:
- `TIMECLOCK_URL` = this service's Railway URL
- `DUDLEYA_API_KEY` = the same value as on this service

## Develop

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest          # SQLite, no setup needed
python app.py             # http://localhost:5050 (SQLite unless DATABASE_URL is set)
```
