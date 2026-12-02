/* Timeclock demo: the real field app (app.js) running against a pretend
   server that lives in this browser. No Viridian, no roster, no Timeclock
   server, no real data: everything here is invented and stays on this device.

   Sign in as #0 (Alex Demo, a crew lead) with PIN 0000 to see a whole crew.
   Every demo person uses PIN 0000; #950 (Sam Solo) has no lead and clocks
   himself. The supervisor, manager and Payroll approvals that would happen in
   Viridian are simulated a minute after the lead signs a week.

   The rules follow the real server (timeclock/service.py and hours.py): punch
   order, who may clock whom, signed weeks are frozen, the week can be signed
   from its Friday, California daily/weekly overtime. "Reset demo" starts over. */
(function () {
  "use strict";

  window.TIMECLOCK_API = "demo:";
  window.TIMECLOCK_STORE = "tcdemo";      // app.js keeps its own state under this prefix
  var KEY = "tcdemo.server", PIN = "0000", AUTO_MS = 60 * 1000;

  var PEOPLE = [
    { n: "0", name: "Alex Demo", lead: "0" },
    { n: "901", name: "Bea Fuentes", lead: "0" },
    { n: "902", name: "Carlos Rivera", lead: "0" },
    { n: "903", name: "Dora Lee", lead: "0" },
    { n: "950", name: "Sam Solo", lead: null }
  ];
  var SUPERVISOR = "Supervisor (demo)", MANAGER = "Manager (demo)";

  // ------------------------------------------------------------------ time
  function pad(x) { return (x < 10 ? "0" : "") + x; }
  function ymd(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function at(day, h, m) { var p = day.split("-"); return new Date(+p[0], p[1] - 1, +p[2], h, m || 0); }
  function addDays(day, n) { var d = at(day, 12); d.setDate(d.getDate() + n); return ymd(d); }
  function weekStart(moment) {                      // the Saturday 01:00 that opens the pay week
    var d = new Date(moment.getTime() - 3600 * 1000);
    d.setDate(d.getDate() - ((d.getDay() - 6 + 7) % 7));
    return ymd(d);
  }
  function weekBounds(ws) { var s = at(ws, 1); return [s, new Date(s.getTime() + 7 * 864e5)]; }
  function iso(d) { return d ? d.toISOString() : null; }
  function h2(min) { return Math.round(min / 60 * 100) / 100; }

  // ----------------------------------------------------------------- state
  var db;
  function save() { localStorage.setItem(KEY, JSON.stringify(db)); }
  function load() {
    try { db = JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { db = null; }
    if (!db) { db = seed(); save(); }
  }
  function person(n) { return db.people.find(function (p) { return p.n === String(n); }); }
  function selfClocking(p) { return !p.lead || p.lead === p.n; }
  function crewOf(lead) {
    var out = db.people.filter(function (p) { return p.lead === lead.n; });
    out.sort(function (a, b) { return (a.n !== lead.n) - (b.n !== lead.n); });
    if (!out.some(function (p) { return p.n === lead.n; })) out.unshift(lead);
    return out;
  }
  function punchesOf(n, from, to) {
    return db.punches.filter(function (p) {
      var t = new Date(p.at);
      return p.n === n && (!from || t >= from) && (!to || t < to);
    }).sort(function (a, b) { return a.at < b.at ? -1 : a.at > b.at ? 1 : (a.uuid < b.uuid ? -1 : 1); });
  }

  // ------------------------------------------------------------------ seed
  function seed() {
    var s = { people: PEOPLE.map(function (p) { return { n: p.n, name: p.name, lead: p.lead, pin: PIN }; }),
              punches: [], sheets: {}, nextId: 1, tokens: {}, time_off: [], claims: [] };
    var now = new Date(), thisWeek = weekStart(now), lastWeek = addDays(thisWeek, -7), u = 0;
    function shift(n, day, inH, inM, outH, outM, meal) {
      var j = (n.charCodeAt(n.length - 1) + day.charCodeAt(9)) % 7;      // a few minutes' variety
      var add = function (kind, h, m) { s.punches.push({ uuid: "seed-" + (u++), n: n, kind: kind, at: iso(at(day, h, m)) }); };
      add("clock_in", inH, inM + j);
      add("rest_start", 9, 0 + j); add("rest_end", 9, 10 + j);
      if (meal) { add("meal_start", 11, 30); add("meal_end", 12, 0); }
      add("rest_start", 13, 30); add("rest_end", 13, 40);
      add("clock_out", outH, outM + (j % 3));
    }
    [lastWeek, thisWeek].forEach(function (ws) {
      for (var i = 2; i <= 6; i++) {                                    // Mon..Fri
        var day = addDays(ws, i);
        if (day >= ymd(now)) continue;                                  // only days before today
        PEOPLE.forEach(function (p) {
          if (p.n === "902" && ws === lastWeek && i === 4) return;      // Carlos: sick on Wednesday
          var late = p.n === "902" && i === 3;                          // Carlos: a long Tuesday
          var noMeal = p.n === "903" && i === 5;                        // Dora: no lunch on Thursday
          shift(p.n, day, 6, 30, late ? 17 : 15, 0, !noMeal);
        });
      }
    });
    // Bea already signed last week on the lead's tablet: waiting on the lead.
    var bea = { id: s.nextId++, n: "901", week: lastWeek, status: "in_review", round: 1, current_step: 1,
                steps: steps("901", s), signatures: [], return_note: null, auto_at: null };
    bea.signatures.push({ role: "employee", signer: "Bea Fuentes", signed_at: iso(at(addDays(lastWeek, 6), 15, 10)),
                          method: "own PIN on the lead's device (demo)" });
    s.sheets["901|" + lastWeek] = bea;
    // Requests the crew sent from PoppyClock.
    var nextMon = addDays(thisWeek, 9);
    s.time_off = [
      { uuid: "d1", n: "901", kind: "pto", start_date: nextMon, end_date: addDays(nextMon, 1), start_time: "06:30",
        end_time: "15:00", days: 2, hours_per_day: 8, total_hours: 16, status: "pending", reason: null,
        decided_by: null, decided_at: null, created_at: iso(now) },
      { uuid: "d2", n: "902", kind: "sick", start_date: addDays(lastWeek, 4), end_date: addDays(lastWeek, 4),
        start_time: "06:30", end_time: "15:00", days: 1, hours_per_day: 8, total_hours: 8, status: "approved",
        reason: null, decided_by: SUPERVISOR, decided_at: iso(at(addDays(lastWeek, 4), 8, 0)), created_at: iso(now) },
      { uuid: "d3", n: "903", kind: "pto", start_date: addDays(nextMon, 3), end_date: addDays(nextMon, 3),
        start_time: "06:30", end_time: "10:30", days: 1, hours_per_day: 4, total_hours: 4, status: "denied",
        reason: "Inventory that day: every hand needed.", decided_by: SUPERVISOR, decided_at: iso(now), created_at: iso(now) }
    ];
    s.claims = [
      { uuid: "c1", n: "902", week_start: lastWeek, text: "Tuesday I left at 5:00, it says 3:00.\nEl martes salí a las 5:00.",
        lang: "es", status: "open", response: null, created_at: iso(now) },
      { uuid: "c2", n: "901", week_start: lastWeek, text: "My Monday rest break is missing.", lang: "en",
        status: "resolved", response: "Added the 9:00 break.", created_at: iso(now) }
    ];
    return s;
  }

  // ----------------------------------------------------------------- hours
  var NEXT = { clock_in: "in", clock_out: "out", meal_start: "meal", meal_end: "in", rest_start: "rest", rest_end: "in" };
  var FROM = { clock_in: ["out"], clock_out: ["in", "meal", "rest"], meal_start: ["in"], meal_end: ["meal"],
               rest_start: ["in"], rest_end: ["rest"] };
  var SAY = { out: "clocked out", in: "clocked in", meal: "on a meal break", rest: "on a rest break" };

  function stateAfter(ps) { var st = "out"; ps.forEach(function (p) { st = NEXT[p.kind]; }); return st; }
  function checkSequence(existing, nw) {
    var merged = existing.concat([nw]).sort(function (a, b) { return a.at < b.at ? -1 : a.at > b.at ? 1 : 0; });
    var st = "out";
    for (var i = 0; i < merged.length; i++) {
      var p = merged[i];
      if (FROM[p.kind].indexOf(st) === -1)
        return p === nw ? "can't " + p.kind.replace("_", " ") + " while " + SAY[st]
                        : "conflicts with a later " + p.kind.replace("_", " ");
      st = NEXT[p.kind];
    }
    return null;
  }
  function buildShifts(ps) {
    var out = [], cur = null;
    ps.forEach(function (p) {
      var t = new Date(p.at);
      if (p.kind === "clock_in") { cur = { cin: t, cout: null, meals: [], rests: [] }; out.push(cur); return; }
      if (!cur) return;
      if (p.kind === "meal_start") cur.meals.push([t, null]);
      else if (p.kind === "meal_end" && cur.meals.length && !cur.meals[cur.meals.length - 1][1]) cur.meals[cur.meals.length - 1][1] = t;
      else if (p.kind === "rest_start") cur.rests.push([t, null]);
      else if (p.kind === "rest_end" && cur.rests.length && !cur.rests[cur.rests.length - 1][1]) cur.rests[cur.rests.length - 1][1] = t;
      else if (p.kind === "clock_out") {
        cur.meals.concat(cur.rests).forEach(function (b) { if (!b[1]) b[1] = t; });
        cur.cout = t; cur = null;
      }
    });
    return out;
  }
  function mealMin(s) {
    return s.meals.reduce(function (m, b) { var e = b[1] || s.cout; return m + (e ? Math.max(0, (e - b[0]) / 6e4) : 0); }, 0);
  }
  function workedMin(s) { return s.cout ? Math.max(0, (s.cout - s.cin) / 6e4 - mealMin(s)) : 0; }

  function computeWeek(n, ws) {
    var b = weekBounds(ws), shifts = buildShifts(punchesOf(n, b[0], b[1])), now = new Date();
    var days = [], reg = 0, ot = 0, dt = 0, run = 0;
    for (var i = 0; i < 7; i++) {
      var day = addDays(ws, i);
      var ss = shifts.filter(function (s) { return ymd(s.cin) === day; });
      var w = ss.reduce(function (m, s) { return m + workedMin(s); }, 0);
      run = w > 0 ? run + 1 : 0;
      var r, o, d;
      if (run === 7) { r = 0; o = Math.min(w, 480); d = Math.max(0, w - 480); }
      else { r = Math.min(w, 480); o = Math.min(Math.max(0, w - 480), 240); d = Math.max(0, w - 720); }
      var room = Math.max(0, 2400 - reg);
      if (r > room) { o += r - room; r = room; }
      reg += r; ot += o; dt += d;
      var flags = [];
      ss.forEach(function (s) {
        if (!s.cout) flags.push(s.cin <= now ? "Still clocked in" : "Missing clock-out");
        else if (workedMin(s) > 300 && !s.meals.length) flags.push("No meal break started by the end of the 5th hour");
      });
      days.push({
        date: day, worked_minutes: Math.round(w * 10) / 10, regular: h2(r), overtime: h2(o), double_time: h2(d), flags: flags,
        shifts: ss.map(function (s) {
          return { clock_in: iso(s.cin), clock_out: iso(s.cout),
                   meals: s.meals.map(function (x) { return [iso(x[0]), iso(x[1])]; }),
                   rests: s.rests.map(function (x) { return [iso(x[0]), iso(x[1])]; }),
                   meal_minutes: Math.round(mealMin(s) * 10) / 10, worked_minutes: Math.round(workedMin(s) * 10) / 10 };
        })
      });
    }
    return { week_start: ws, week_end: addDays(ws, 6), days: days,
             totals: { regular: h2(reg), overtime: h2(ot), double_time: h2(dt), worked: h2(reg + ot + dt) },
             open_shift: shifts.some(function (s) { return !s.cout; }),
             flags: [].concat.apply([], days.map(function (d) { return d.flags.map(function (f) { return d.date + ": " + f; }); })) };
  }

  function status(p) {
    var now = new Date(), recent = punchesOf(p.n, new Date(now - 36 * 3600e3));
    var st = stateAfter(recent), today = ymd(now);
    return { employee_number: p.n, name: p.name, self_clocking: selfClocking(p), must_change_pin: false,
             state: st, since: recent.length && st !== "out" ? recent[recent.length - 1].at : null,
             today: recent.filter(function (x) { return ymd(new Date(x.at)) === today; })
                          .map(function (x) { return { kind: x.kind, at: x.at }; }),
             week_worked: computeWeek(p.n, weekStart(now)).totals.worked };
  }

  // ------------------------------------------------------------ timesheets
  function steps(n, s) {
    var p = (s || db).people.find(function (x) { return x.n === n; });
    var out = [{ role: "employee", label: p.name, n: n }];
    if (p.lead && p.lead !== n) {
      var lead = (s || db).people.find(function (x) { return x.n === p.lead; });
      out.push({ role: "lead", label: lead.name, n: lead.n });
      out.push({ role: "supervisor", label: SUPERVISOR });
    }
    out.push({ role: "manager", label: MANAGER });
    out.push({ role: "payroll", label: "Payroll" });
    return out;
  }
  function sheet(n, ws) { return db.sheets[n + "|" + ws] || null; }
  function sheetPublic(sh, n) {
    if (!sh) return { status: "open", steps: steps(n).map(pub), current_step: 0, signatures: [] };
    return { id: sh.id, status: sh.status, round: sh.round, steps: sh.steps.map(pub), current_step: sh.current_step,
             return_note: sh.return_note, signatures: sh.signatures };
  }
  function pub(s) { return { role: s.role, label: s.label }; }
  function weekView(p, ws) {
    var v = computeWeek(p.n, ws);
    v.employee = { employee_number: p.n, name: p.name };
    v.timesheet = sheetPublic(sheet(p.n, ws), p.n);
    return v;
  }
  function advance(sh) {
    sh.current_step++;
    if (sh.current_step >= sh.steps.length) { sh.status = "approved"; sh.auto_at = null; }
    else if (["supervisor", "manager", "payroll"].indexOf(sh.steps[sh.current_step].role) !== -1 && !sh.auto_at)
      sh.auto_at = Date.now() + AUTO_MS;
  }
  function tick() {                       // the Viridian approvals, simulated
    var changed = false;
    Object.keys(db.sheets).forEach(function (k) {
      var sh = db.sheets[k];
      while (sh.status === "in_review" && sh.auto_at && Date.now() >= sh.auto_at) {
        var st = sh.steps[sh.current_step];
        sh.signatures.push({ role: st.role, signer: st.label, signed_at: iso(new Date()),
                             method: "Viridian approval (simulated in the demo)" });
        advance(sh); changed = true;
      }
    });
    if (changed) save();
  }

  // ----------------------------------------------------------------- routes
  function Fail(msg, code) { this.msg = msg; this.code = code || 400; }
  function me(headers) {
    var tok = ((headers && (headers.Authorization || headers.authorization)) || "").replace(/^Bearer\s+/i, "");
    var n = db.tokens[tok];
    if (!n) throw new Fail("Your sign-in has expired — sign in again.", 401);
    return person(n);
  }
  function crewMember(lead, number) {
    var p = number ? person(number) : lead;
    if (!p || !(p.n === lead.n || p.lead === lead.n)) throw new Fail("Not on your crew.", 403);
    return p;
  }
  function stateFor(p) {
    var crew = crewOf(p);
    return { me: status(p), crew: crew.length > 1 ? crew.map(status) : [], server_time: iso(new Date()) };
  }
  function weekParam(v) { return weekStart(v ? at(v, 12) : new Date()); }

  var ROUTES = {
    "POST /api/login": function (b) {
      var p = person(String(b.employee_number || "").trim());
      if (!p || String(b.pin || "") !== p.pin) throw new Fail("Wrong employee # or PIN. (Demo: try #0, PIN 0000.)", 401);
      var tok = "demo-" + Math.random().toString(36).slice(2);
      db.tokens[tok] = p.n; save();
      var out = stateFor(p); out.token = tok; return out;
    },
    "POST /api/logout": function (b, q, h) { return { ok: true }; },
    "POST /api/pin": function (b, q, h) {
      var p = me(h);
      if (String(b.current_pin) !== p.pin) throw new Fail("Wrong employee # or PIN.", 401);
      if (!/^\d{4,8}$/.test(String(b.new_pin || ""))) throw new Fail("A PIN is 4 to 8 digits.");
      p.pin = String(b.new_pin); save(); return { ok: true };
    },
    "GET /api/state": function (b, q, h) { return stateFor(me(h)); },
    "POST /api/punches": function (b, q, h) {
      var actor = me(h), accepted = [], rejected = [];
      (b.punches || []).slice().sort(function (x, y) { return x.at < y.at ? -1 : 1; }).forEach(function (it) {
        var uuid = String(it.uuid || "");
        if (db.punches.some(function (p) { return p.uuid === uuid; })) { accepted.push(uuid); return; }
        var t = person(it.employee_number || actor.n), when = new Date(it.at);
        if (!t) return rejected.push({ uuid: uuid, reason: "unknown employee" });
        var allowed = actor.n === t.n ? selfClocking(t) : t.lead === actor.n;
        if (!allowed) return rejected.push({ uuid: uuid, reason: "you can't clock " + t.name });
        if (when > new Date(Date.now() + 5 * 6e4)) return rejected.push({ uuid: uuid, reason: "time is in the future" });
        var sh = sheet(t.n, weekStart(when));
        if (sh && (sh.status === "in_review" || sh.status === "approved"))
          return rejected.push({ uuid: uuid, reason: "that week is signed — ask an approver to return it" });
        var nw = { uuid: uuid, n: t.n, kind: it.kind, at: when.toISOString() };
        var why = checkSequence(punchesOf(t.n, new Date(when - 36 * 3600e3), new Date(+when + 36 * 3600e3)), nw);
        if (why) return rejected.push({ uuid: uuid, reason: t.name + ": " + why });
        db.punches.push(nw); accepted.push(uuid);
      });
      save();
      var out = stateFor(actor); out.accepted = accepted; out.rejected = rejected; return out;
    },
    "GET /api/signoff": function (b, q, h) {
      var lead = me(h), ws = weekParam(q.get("week"));
      return { week_start: ws, people: crewOf(lead).map(function (p) {
        var v = weekView(p, ws), sh = sheet(p.n, ws), step = sh && sh.status === "in_review" ? sh.steps[sh.current_step] : null;
        v.can_lead_sign = !!(step && step.role === "lead" && step.n === lead.n);
        v.can_employee_sign = !sh || sh.status === "open" || sh.status === "returned";
        return v;
      }) };
    },
    "POST /api/sign/employee": function (b, q, h) {
      var lead = me(h), p = crewMember(lead, b.employee_number), ws = weekParam(b.week);
      if (String(b.pin || "") !== p.pin) throw new Fail("Wrong employee # or PIN.", 401);
      if (new Date() < new Date(weekBounds(ws)[1] - 864e5)) throw new Fail("A week can be signed from its last day (Friday) on.");
      if (computeWeek(p.n, ws).open_shift) throw new Fail(p.name + " is still clocked in for this week.");
      var sh = sheet(p.n, ws);
      if (sh && (sh.status === "in_review" || sh.status === "approved")) throw new Fail("Already signed.", 409);
      sh = sh || { id: db.nextId++, n: p.n, week: ws, round: 1, signatures: [] };
      sh.status = "in_review"; sh.steps = steps(p.n); sh.current_step = 0; sh.return_note = null; sh.auto_at = null;
      sh.signatures.push({ role: "employee", signer: p.name, signed_at: iso(new Date()),
                           method: p.n === lead.n ? "own PIN on their own device (demo)" : "own PIN on " + lead.name + "'s device (demo)" });
      db.sheets[p.n + "|" + ws] = sh;
      advance(sh); save();
      return weekView(p, ws);
    },
    "POST /api/sign/lead": function (b, q, h) {
      var lead = me(h), sh = null;
      Object.keys(db.sheets).forEach(function (k) { if (db.sheets[k].id === +b.timesheet_id) sh = db.sheets[k]; });
      if (!sh) throw new Fail("No such timesheet.", 404);
      var step = sh.status === "in_review" ? sh.steps[sh.current_step] : null;
      if (!step || step.role !== "lead" || step.n !== lead.n) throw new Fail("It isn't your turn to sign this one.", 403);
      sh.signatures.push({ role: "lead", signer: lead.name, signed_at: iso(new Date()), method: "lead PIN sign-in on the field app (demo)" });
      advance(sh); save();
      return weekView(person(sh.n), sh.week);
    },
    "GET /api/requests": function (b, q, h) {
      var ids = crewOf(me(h)).map(function (p) { return p.n; });
      var named = function (r) { var p = person(r.n); var o = {}; for (var k in r) o[k] = r[k];
                                 o.employee_number = p.n; o.name = p.name; return o; };
      var mine = function (r) { return ids.indexOf(r.n) !== -1; };
      return { time_off: db.time_off.filter(mine).map(named).sort(function (a, b) { return (a.status !== "pending") - (b.status !== "pending"); }),
               claims: db.claims.filter(mine).map(named).sort(function (a, b) { return (a.status !== "open") - (b.status !== "open"); }) };
    },
    "GET /api/health": function () { return { ok: true, demo: true }; }
  };

  // -------------------------------------------------- the pretend network
  var realFetch = window.fetch.bind(window);
  window.fetch = function (url, init) {
    if (typeof url !== "string" || url.indexOf("demo:") !== 0) return realFetch(url, init);
    init = init || {};
    var path = url.slice(5), qi = path.indexOf("?");
    var q = new URLSearchParams(qi === -1 ? "" : path.slice(qi + 1));
    path = qi === -1 ? path : path.slice(0, qi);
    var route = ROUTES[(init.method || "GET").toUpperCase() + " " + path], code = 200, body;
    try {
      load(); tick();
      if (!route) throw new Fail("Not found.", 404);
      body = route(init.body ? JSON.parse(init.body) : {}, q, init.headers || {});
    } catch (e) {
      if (!(e instanceof Fail)) { console.error(e); e = new Fail("Demo error: " + e.message, 500); }
      code = e.code; body = { error: e.msg };
    }
    return new Promise(function (resolve) {
      setTimeout(function () {
        resolve(new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } }));
      }, 120);                                         // a little latency, like the real thing
    });
  };

  window.TIMECLOCK_DEMO_RESET = function () {
    var mine = [];
    for (var i = 0; i < localStorage.length; i++) {
      var k = localStorage.key(i);
      if (k && k.indexOf("tcdemo.") === 0) mine.push(k);
    }
    mine.forEach(function (k) { localStorage.removeItem(k); });
    location.reload();
  };
  load();
})();
