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
  PDFs and Payroll admin (the Time Clock tile on Viridian's Dashboard).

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

Claims and time-off requests aren't stored here yet: their POST routes answer
503, so Dudleya keeps them queued and resends them once they are.

## Develop

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest          # SQLite, no setup needed
python app.py             # http://localhost:5050 (SQLite unless DATABASE_URL is set)
```
