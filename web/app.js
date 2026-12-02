/* Timeclock field app — works offline.

   Punches are queued in this browser (localStorage) with an id minted here,
   so sending them twice is harmless. They go to the server whenever there's
   signal: right after each tap, when the device comes back online, and every
   minute. The server is the record; it may refuse a punch (wrong order, a
   signed week), and refusals are listed for the lead to deal with.

   Signing in needs signal once; after that the device stays signed in for
   30 days. The screen locks after 10 idle minutes and unlocks with the same
   PIN, checked on the device so it works without signal. */
(function () {
  "use strict";

  var API = (window.TIMECLOCK_API || "").replace(/\/$/, "");
  var LOCK_AFTER_MS = 10 * 60 * 1000;
  var P = window.TIMECLOCK_STORE || "tc";     // the demo (demo.html) keeps its own, separate state
  var K = { session: P + ".session", queue: P + ".queue", attn: P + ".attn", lang: P + ".lang", sync: P + ".lastSync" };

  // ------------------------------------------------------------------ text
  var T = {
    en: {
      title: "Timeclock", lock: "Lock", signin: "Sign in", number: "Employee #", pin: "PIN",
      signinNeedsSignal: "Signing in needs signal the first time.", online: "Online", offline: "Offline",
      pending: "waiting to send", synced: "Synced", never: "not yet", clock: "Clock", week: "Week sign-off",
      out: "Out", in: "In", meal: "Meal", rest: "Rest", since: "since",
      clockIn: "Clock in", clockOut: "Clock out", mealStart: "Start meal", mealEnd: "End meal",
      restStart: "Start rest", restEnd: "End rest", allIn: "Clock in everyone who's out",
      recordAt: "Record at", now: "Now", earlier: "Earlier time", today: "Today",
      refused: "Not accepted — check and redo:", dismiss: "Dismiss", signout: "Sign out",
      hoursWeek: "h this week", locked: "Locked", unlock: "Unlock", wrongPin: "Wrong PIN.",
      newPin: "Choose a new PIN (4–8 digits)", newPin2: "Type it again", setPin: "Set PIN",
      pinMismatch: "The PINs don't match.", lastWeek: "Last week", thisWeek: "This week",
      needsSignal: "Week sign-off needs signal.", signAs: "Sign as", leadSign: "Sign as lead",
      workerPin: "PIN for", signedSteps: "Sign-off", total: "Total", reg: "Reg", ot: "OT", dt: "DT",
      cancel: "Cancel", ok: "OK", flags: "Check", nothing: "No hours this week.",
      approved: "Approved", returned: "Returned", inReview: "Waiting on", open: "Not signed",
      earlierBad: "Pick a time earlier today.", signOutQ: "Sign out of this device? Unsent punches stay saved.",
      steps: { employee: "Worker", lead: "Lead", supervisor: "Supervisor", manager: "Manager", payroll: "Payroll" },
      requests: "Requests", reqNeedsSignal: "Requests need signal.", reqReadOnly: "Sent by your crew from PoppyClock. Their supervisor decides them in Viridian.",
      timeOff: "Time off", claims: "Timesheet errors reported", noRequests: "Nothing from your crew.",
      pto: "PTO", sick: "Sick time", perDay: "h per day", hTotal: "h total", weekOf: "Week of",
      st: { pending: "Pending", approved: "Approved", denied: "Denied", open: "Open", resolved: "Resolved" },
      reason: "Reason", response: "Response",
      demoNote: "Demo: invented crew and hours, kept on this device only. Sign in as #0, PIN 0000. Supervisor, manager and Payroll approvals are simulated a minute after the lead signs.",
      demoReset: "Reset demo", demoResetQ: "Start the demo over? Everything done in it is erased."
    },
    es: {
      title: "Reloj", lock: "Bloquear", signin: "Entrar", number: "Número de empleado", pin: "PIN",
      signinNeedsSignal: "Para entrar la primera vez se necesita señal.", online: "En línea", offline: "Sin señal",
      pending: "por enviar", synced: "Enviado", never: "todavía no", clock: "Reloj", week: "Firmar semana",
      out: "Fuera", in: "Trabajando", meal: "Comida", rest: "Descanso", since: "desde",
      clockIn: "Entrada", clockOut: "Salida", mealStart: "Empezar comida", mealEnd: "Terminar comida",
      restStart: "Empezar descanso", restEnd: "Terminar descanso", allIn: "Dar entrada a todos los que faltan",
      recordAt: "Registrar a las", now: "Ahora", earlier: "Más temprano", today: "Hoy",
      refused: "No aceptado — revisar y repetir:", dismiss: "Quitar", signout: "Salir",
      hoursWeek: "h esta semana", locked: "Bloqueado", unlock: "Desbloquear", wrongPin: "PIN incorrecto.",
      newPin: "Elija un PIN nuevo (4–8 dígitos)", newPin2: "Escríbalo otra vez", setPin: "Guardar PIN",
      pinMismatch: "Los PIN no coinciden.", lastWeek: "Semana pasada", thisWeek: "Esta semana",
      needsSignal: "Para firmar la semana se necesita señal.", signAs: "Firmar como", leadSign: "Firmar como líder",
      workerPin: "PIN de", signedSteps: "Firmas", total: "Total", reg: "Reg", ot: "Extra", dt: "Doble",
      cancel: "Cancelar", ok: "OK", flags: "Revisar", nothing: "Sin horas esta semana.",
      approved: "Aprobada", returned: "Devuelta", inReview: "Esperando a", open: "Sin firmar",
      earlierBad: "Elija una hora más temprana de hoy.", signOutQ: "¿Salir de este aparato? Lo no enviado se queda guardado.",
      steps: { employee: "Trabajador", lead: "Líder", supervisor: "Supervisor", manager: "Gerente", payroll: "Nómina" },
      requests: "Solicitudes", reqNeedsSignal: "Para ver las solicitudes se necesita señal.", reqReadOnly: "Enviadas por su cuadrilla desde PoppyClock. Su supervisor las decide en Viridian.",
      timeOff: "Tiempo libre", claims: "Errores reportados en la hoja de horas", noRequests: "Nada de su cuadrilla.",
      pto: "PTO", sick: "Enfermedad", perDay: "h por día", hTotal: "h en total", weekOf: "Semana del",
      st: { pending: "Pendiente", approved: "Aprobada", denied: "Negada", open: "Abierto", resolved: "Resuelto" },
      reason: "Motivo", response: "Respuesta",
      demoNote: "Demostración: cuadrilla y horas inventadas, guardadas solo en este aparato. Entre como #0, PIN 0000. Las aprobaciones del supervisor, gerente y nómina se simulan un minuto después de que firma el líder.",
      demoReset: "Reiniciar demo", demoResetQ: "¿Empezar la demostración de nuevo? Se borra todo lo hecho en ella."
    }
  };
  var lang = load(K.lang) || ((navigator.language || "").slice(0, 2) === "es" ? "es" : "en");
  function t(k) { return (T[lang] && T[lang][k]) || T.en[k] || k; }

  // ------------------------------------------------------------- storage
  function load(k) { try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : null; } catch (e) { return null; } }
  function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function drop(k) { try { localStorage.removeItem(k); } catch (e) {} }

  var session = load(K.session);       // {token, me, crew, pinCheck}
  var queue = load(K.queue) || [];     // [{uuid, employee_number, kind, at}]
  var attn = load(K.attn) || [];       // [{uuid, reason, label}]
  var view = "clock", week = "last", locked = !!(session && session.locked), lastActive = Date.now();
  var recordEarlier = false, syncing = false;

  // ---------------------------------------------------------------- helpers
  function $(id) { return document.getElementById(id); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function hhmm(iso) { return new Date(iso).toLocaleTimeString(lang, { hour: "numeric", minute: "2-digit" }); }
  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return "u" + Date.now().toString(36) + Math.random().toString(36).slice(2);
  }
  function api(path, opts) {
    opts = opts || {};
    var headers = { "Content-Type": "application/json" };
    if (session && session.token) headers.Authorization = "Bearer " + session.token;
    return fetch(API + path, { method: opts.method || "GET", headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) { var e = new Error(d.error || ("HTTP " + r.status)); e.status = r.status; throw e; }
          return d;
        });
      });
  }
  function hex(buf) { return Array.prototype.map.call(new Uint8Array(buf), function (b) {
    return ("0" + b.toString(16)).slice(-2); }).join(""); }
  function pinHash(pin, salt) {
    if (!(window.crypto && crypto.subtle)) return Promise.resolve("plain:" + pin);   // non-https dev only
    var enc = new TextEncoder();
    return crypto.subtle.importKey("raw", enc.encode(pin), "PBKDF2", false, ["deriveBits"])
      .then(function (key) {
        return crypto.subtle.deriveBits({ name: "PBKDF2", salt: enc.encode(salt), iterations: 150000, hash: "SHA-256" }, key, 256);
      }).then(hex);
  }

  // ------------------------------------------------------- local state
  var NEXT = { clock_in: "in", clock_out: "out", meal_start: "meal", meal_end: "in", rest_start: "rest", rest_end: "in" };
  var FROM = { clock_in: ["out"], clock_out: ["in", "meal", "rest"], meal_start: ["in"], meal_end: ["meal"],
               rest_start: ["in"], rest_end: ["rest"] };
  function people() {
    if (!session) return [];
    return session.crew && session.crew.length ? session.crew : [session.me];
  }
  function localState(p) {               // server state + this device's unsent punches
    var st = p.state, since = p.since, pending = 0;
    queue.forEach(function (q) {
      if (q.employee_number !== p.employee_number) return;
      st = NEXT[q.kind]; since = st === "out" ? null : q.at; pending++;
    });
    return { state: st, since: since, pending: pending };
  }

  // --------------------------------------------------------------- sync
  function setNet() {
    var on = navigator.onLine, n = queue.length, last = load(K.sync);
    $("net").textContent = (on ? "● " + t("online") : "○ " + t("offline"))
      + (n ? " · " + n + " " + t("pending") : " · " + t("synced") + " " + (last ? hhmm(last) : t("never")));
  }
  function sync() {
    setNet();
    if (syncing || !session || !navigator.onLine) return Promise.resolve();
    syncing = true;
    var batch = queue.slice(0, 500);
    var req = batch.length ? api("/api/punches", { method: "POST", body: { punches: batch } }) : api("/api/state");
    return req.then(function (d) {
      var done = {};
      (d.accepted || []).forEach(function (u) { done[u] = true; });
      (d.rejected || []).forEach(function (r) {
        done[r.uuid] = true;
        var q = batch.find(function (b) { return b.uuid === r.uuid; });
        attn.push({ uuid: r.uuid, reason: r.reason, label: q ? describe(q) : "" });
      });
      queue = queue.filter(function (q) { return !done[q.uuid]; });
      session.me = d.me; session.crew = d.crew;
      save(K.queue, queue); save(K.attn, attn); save(K.session, session); save(K.sync, new Date().toISOString());
    }).catch(function (e) {
      if (e.status === 401) { session.token = null; save(K.session, session); }   // keep the queue
    }).then(function () { syncing = false; render(); });
  }
  function describe(q) {
    var p = people().find(function (x) { return x.employee_number === q.employee_number; });
    var label = { clock_in: t("clockIn"), clock_out: t("clockOut"), meal_start: t("mealStart"),
      meal_end: t("mealEnd"), rest_start: t("restStart"), rest_end: t("restEnd") }[q.kind];
    return (p ? p.name : "#" + q.employee_number) + " · " + label + " · " + hhmm(q.at);
  }

  function punchTime() {
    if (!recordEarlier) return new Date();
    var v = ($("earlier") || {}).value;
    if (!v) return null;
    var parts = v.split(":"), d = new Date();
    d.setHours(+parts[0], +parts[1], 0, 0);
    return d > new Date() ? null : d;
  }
  function punch(number, kind) {
    var p = people().find(function (x) { return x.employee_number === number; });
    var at = punchTime();
    if (!at) { alertBox(t("earlierBad")); return; }
    if (p && FROM[kind].indexOf(localState(p).state) === -1) return;
    queue.push({ uuid: uuid(), employee_number: number, kind: kind, at: at.toISOString() });
    save(K.queue, queue);
    render(); sync();
  }
  function allIn() {
    var at = punchTime();
    if (!at) { alertBox(t("earlierBad")); return; }
    people().forEach(function (p) {
      if (localState(p).state === "out")
        queue.push({ uuid: uuid(), employee_number: p.employee_number, kind: "clock_in", at: at.toISOString() });
    });
    save(K.queue, queue); render(); sync();
  }

  // -------------------------------------------------------------- dialogs
  function dialog(html, onSubmit) {
    var dlg = $("dlg"), form = $("dlgForm");
    form.innerHTML = html;
    form.onsubmit = function (ev) {
      var btn = ev.submitter;
      if (btn && btn.value === "cancel") return;
      ev.preventDefault();
      onSubmit(form, function () { dlg.close(); });
    };
    dlg.showModal();
    var first = form.querySelector("input"); if (first) first.focus();
  }
  function alertBox(msg) {
    dialog('<p>' + esc(msg) + '</p><div class="row"><button class="btn go" value="ok">' + t("ok") + '</button></div>',
      function (f, close) { close(); });
  }

  // ---------------------------------------------------------------- views
  function render() {
    setNet();
    $("lang").textContent = lang === "en" ? "ES" : "EN";
    document.querySelectorAll("[data-t]").forEach(function (el) { el.textContent = t(el.dataset.t); });
    $("lockBtn").hidden = !(session && session.token) || locked;
    var app = $("app");
    if (!session || !session.token) return renderSignin(app);
    if (locked) return renderLock(app);
    if (session.me && session.me.must_change_pin) return renderSetPin(app);
    var tabs = '<div class="tabs"><button type="button" class="' + (view === "clock" ? "on" : "") + '" data-view="clock">' + t("clock")
      + '</button><button type="button" class="' + (view === "week" ? "on" : "") + '" data-view="week">' + t("week")
      + '</button><button type="button" class="' + (view === "requests" ? "on" : "") + '" data-view="requests">' + t("requests") + '</button></div>';
    if (view === "week") { app.innerHTML = tabs + '<div id="weekBody"><p class="muted">…</p></div>'; loadWeek(); }
    else if (view === "requests") { app.innerHTML = tabs + '<div id="reqBody"><p class="muted">…</p></div>'; loadRequests(); }
    else app.innerHTML = tabs + renderClock();
    app.querySelectorAll("[data-view]").forEach(function (b) { b.onclick = function () { view = b.dataset.view; render(); }; });
  }

  function renderSignin(app) {
    var had = session && session.me;
    app.innerHTML = '<div class="panel"><form id="signin">'
      + (had ? '<p class="muted">' + esc(session.me.name) + '</p>' : '')
      + '<label for="num">' + t("number") + '</label><input id="num" inputmode="numeric" autocomplete="username" required value="' + esc(had ? session.me.employee_number : "") + '">'
      + '<label for="pin">' + t("pin") + '</label><input id="pin" type="password" inputmode="numeric" autocomplete="current-password" required>'
      + '<p class="err" id="err"></p><button class="btn go wide">' + t("signin") + '</button>'
      + '<p class="muted center" style="font-size:13px">' + t("signinNeedsSignal") + '</p>'
      + (queue.length ? '<p class="muted center">' + queue.length + ' ' + t("pending") + '</p>' : '')
      + '</form></div>';
    $("signin").onsubmit = function (ev) {
      ev.preventDefault();
      var num = $("num").value.trim(), pin = $("pin").value.trim();
      $("err").textContent = "";
      api("/api/login", { method: "POST", body: { employee_number: num, pin: pin,
        device: (navigator.userAgent.match(/\(([^)]+)\)/) || [, "device"])[1].slice(0, 60) } })
        .then(function (d) {
          var salt = uuid();
          return pinHash(pin, salt).then(function (h) {
            session = { token: d.token, me: d.me, crew: d.crew, pinCheck: { salt: salt, hash: h } };
            save(K.session, session); locked = false; lastActive = Date.now();
            save(K.sync, new Date().toISOString());
            render(); sync();
          });
        }).catch(function (e) { $("err").textContent = navigator.onLine ? e.message : t("signinNeedsSignal"); });
    };
  }

  function renderLock(app) {
    app.innerHTML = '<div class="panel"><form id="unlock"><p><b>' + t("locked") + '</b> · ' + esc(session.me.name) + '</p>'
      + '<label for="pin">' + t("pin") + '</label><input id="pin" type="password" inputmode="numeric" required>'
      + '<p class="err" id="err"></p><button class="btn go wide">' + t("unlock") + '</button></form></div>';
    $("pin").focus();
    $("unlock").onsubmit = function (ev) {
      ev.preventDefault();
      pinHash($("pin").value.trim(), session.pinCheck.salt).then(function (h) {
        if (h !== session.pinCheck.hash) { $("err").textContent = t("wrongPin"); return; }
        locked = false; session.locked = false; save(K.session, session); lastActive = Date.now(); render();
      });
    };
  }

  function renderSetPin(app) {
    app.innerHTML = '<div class="panel"><form id="setpin">'
      + '<label for="p0">' + t("pin") + '</label><input id="p0" type="password" inputmode="numeric" required>'
      + '<label for="p1">' + t("newPin") + '</label><input id="p1" type="password" inputmode="numeric" pattern="[0-9]{4,8}" required>'
      + '<label for="p2">' + t("newPin2") + '</label><input id="p2" type="password" inputmode="numeric" required>'
      + '<p class="err" id="err"></p><button class="btn go wide">' + t("setPin") + '</button></form></div>';
    $("setpin").onsubmit = function (ev) {
      ev.preventDefault();
      var p1 = $("p1").value.trim();
      if (p1 !== $("p2").value.trim()) { $("err").textContent = t("pinMismatch"); return; }
      api("/api/pin", { method: "POST", body: { current_pin: $("p0").value.trim(), new_pin: p1 } })
        .then(function () {
          var salt = uuid();
          return pinHash(p1, salt).then(function (h) {
            session.pinCheck = { salt: salt, hash: h }; session.me.must_change_pin = false;
            save(K.session, session); render();
          });
        }).catch(function (e) { $("err").textContent = e.message; });
    };
  }

  function stateLabel(st) {
    return { out: t("out"), in: t("in"), meal: t("meal"), rest: t("rest") }[st];
  }
  function actions(p, st) {
    var n = esc(p.employee_number), b = function (kind, cls, label) {
      return '<button type="button" class="btn ' + cls + '" data-p="' + n + '" data-k="' + kind + '">' + label + '</button>'; };
    if (st === "out") return b("clock_in", "go", t("clockIn"));
    if (st === "meal") return b("meal_end", "meal", t("mealEnd")) + b("clock_out", "stop", t("clockOut"));
    if (st === "rest") return b("rest_end", "rest", t("restEnd")) + b("clock_out", "stop", t("clockOut"));
    return b("meal_start", "meal", t("mealStart")) + b("rest_start", "rest", t("restStart")) + b("clock_out", "stop", t("clockOut"));
  }

  function renderClock() {
    var ps = people(), lead = ps.length > 1;
    var html = '';
    if (attn.length) {
      html += '<div class="attn"><b>' + t("refused") + '</b><ul>'
        + attn.map(function (a) { return '<li>' + esc(a.label) + ' — ' + esc(a.reason) + '</li>'; }).join("")
        + '</ul><button type="button" class="btn small" id="dismiss">' + t("dismiss") + '</button></div>';
    }
    html += '<div class="when"><span class="muted">' + t("recordAt") + ':</span>'
      + '<button type="button" class="btn small ' + (recordEarlier ? "" : "go") + '" id="atNow">' + t("now") + '</button>'
      + '<button type="button" class="btn small ' + (recordEarlier ? "go" : "") + '" id="atEarlier">' + t("earlier") + '</button>'
      + (recordEarlier ? '<input type="time" id="earlier" aria-label="' + t("earlier") + '">' : '') + '</div>';
    if (lead && ps.some(function (p) { return localState(p).state === "out"; }))
      html += '<button type="button" class="btn go wide" id="allIn" style="margin-bottom:12px">' + t("allIn") + '</button>';
    html += ps.map(function (p) {
      var ls = localState(p);
      return '<div class="card ' + ls.state + '"><div class="top"><span class="name">' + esc(p.name) + '</span>'
        + '<span class="chip ' + ls.state + '">' + stateLabel(ls.state) + (ls.since ? ' ' + t("since") + ' ' + hhmm(ls.since) : '') + '</span>'
        + (ls.pending ? '<span class="chip pending">' + ls.pending + ' ' + t("pending") + '</span>' : '')
        + '</div><div class="sub">#' + esc(p.employee_number) + ' · ' + (p.week_worked || 0).toFixed(2) + ' ' + t("hoursWeek") + '</div>'
        + '<div class="acts">' + actions(p, ls.state) + '</div></div>';
    }).join("");
    html += '<p class="center"><button type="button" class="btn small" id="signout">' + t("signout") + '</button></p>';
    setTimeout(bindClock, 0);
    return html;
  }
  function bindClock() {
    document.querySelectorAll("[data-k]").forEach(function (b) {
      b.onclick = function () { punch(b.dataset.p, b.dataset.k); };
    });
    var x;
    if ((x = $("dismiss"))) x.onclick = function () { attn = []; save(K.attn, attn); render(); };
    if ((x = $("atNow"))) x.onclick = function () { recordEarlier = false; render(); };
    if ((x = $("atEarlier"))) x.onclick = function () { recordEarlier = true; render(); };
    if ((x = $("allIn"))) x.onclick = allIn;
    if ((x = $("signout"))) x.onclick = function () {
      dialog('<p>' + t("signOutQ") + '</p><div class="row"><button class="btn" value="cancel">' + t("cancel")
        + '</button><button class="btn stop">' + t("signout") + '</button></div>', function (f, close) {
        if (session.token && navigator.onLine) api("/api/logout", { method: "POST" }).catch(function () {});
        session.token = null; save(K.session, session); close(); render();
      });
    };
  }

  // ------------------------------------------------------------- sign-off
  function weekParam() {
    var d = new Date(); if (week === "last") d.setDate(d.getDate() - 7);
    return d.toISOString().slice(0, 10);
  }
  function loadWeek() {
    var body = $("weekBody");
    var pick = '<div class="tabs"><button type="button" data-w="last" class="' + (week === "last" ? "on" : "") + '">' + t("lastWeek")
      + '</button><button type="button" data-w="this" class="' + (week === "this" ? "on" : "") + '">' + t("thisWeek") + '</button></div>';
    var bindPick = function () { body.querySelectorAll("[data-w]").forEach(function (b) {
      b.onclick = function () { week = b.dataset.w; render(); }; }); };
    if (!navigator.onLine) { body.innerHTML = pick + '<p class="muted">' + t("needsSignal") + '</p>'; bindPick(); return; }
    api("/api/signoff?week=" + weekParam()).then(function (d) {
      body.innerHTML = pick + d.people.map(personWeek).join("");
      bindPick();
      body.querySelectorAll("[data-sign]").forEach(function (b) {
        b.onclick = function () { signEmployee(b.dataset.sign, b.dataset.name, d.week_start); };
      });
      body.querySelectorAll("[data-lead]").forEach(function (b) {
        b.onclick = function () {
          api("/api/sign/lead", { method: "POST", body: { timesheet_id: +b.dataset.lead } })
            .then(render).catch(function (e) { alertBox(e.message); });
        };
      });
    }).catch(function (e) { body.innerHTML = pick + '<p class="err">' + esc(e.message) + '</p>'; bindPick(); });
  }
  function personWeek(v) {
    var ts = v.timesheet, steps = ts.steps.map(function (s, i) {
      var cls = ts.status === "approved" || (ts.status === "in_review" && i < ts.current_step) ? "done"
        : (ts.status === "in_review" && i === ts.current_step) || (ts.status !== "in_review" && ts.status !== "approved" && i === 0) ? "now" : "";
      return '<span class="' + cls + '">' + esc(t("steps")[s.role] || s.role) + (s.role === "employee" ? "" : ": " + esc(s.label)) + '</span>';
    }).join("");
    var rows = v.days.filter(function (d) { return d.worked_minutes > 0 || d.shifts.length; }).map(function (d) {
      var sh = d.shifts.map(function (s) { return hhmm(s.clock_in) + "–" + (s.clock_out ? hhmm(s.clock_out) : "…"); }).join(", ");
      return '<tr><td>' + new Date(d.date + "T12:00").toLocaleDateString(lang, { weekday: "short", month: "short", day: "numeric" })
        + '<div class="sub">' + esc(sh) + '</div></td><td class="n">' + d.regular.toFixed(2) + '</td><td class="n">'
        + d.overtime.toFixed(2) + '</td><td class="n">' + d.double_time.toFixed(2) + '</td></tr>';
    }).join("");
    var status = ts.status === "approved" ? t("approved") : ts.status === "returned" ? t("returned")
      : ts.status === "in_review" ? t("inReview") + " " + (t("steps")[ts.steps[ts.current_step].role] || "") : t("open");
    var acts = "";
    if (v.can_employee_sign && !v.open_shift)
      acts += '<button type="button" class="btn go" data-sign="' + esc(v.employee.employee_number) + '" data-name="' + esc(v.employee.name) + '">' + t("signAs") + ' ' + esc(v.employee.name) + '</button>';
    if (v.can_lead_sign)
      acts += '<button type="button" class="btn go" data-lead="' + ts.id + '">' + t("leadSign") + '</button>';
    return '<div class="panel week"><div class="top" style="display:flex;gap:8px;align-items:baseline"><b style="flex:1">' + esc(v.employee.name)
      + '</b><span class="chip">' + esc(status) + '</span></div>'
      + (ts.return_note ? '<p class="err">' + esc(ts.return_note) + '</p>' : '')
      + (rows ? '<table><thead><tr><th></th><th class="n">' + t("reg") + '</th><th class="n">' + t("ot") + '</th><th class="n">' + t("dt") + '</th></tr></thead><tbody>'
        + rows + '<tr><th>' + t("total") + '</th><th class="n">' + v.totals.regular.toFixed(2) + '</th><th class="n">' + v.totals.overtime.toFixed(2)
        + '</th><th class="n">' + v.totals.double_time.toFixed(2) + '</th></tr></tbody></table>' : '<p class="muted">' + t("nothing") + '</p>')
      + (v.flags.length ? '<p class="sub"><b>' + t("flags") + ':</b> ' + v.flags.map(esc).join("; ") + '</p>' : '')
      + '<div class="steps">' + steps + '</div>'
      + (acts ? '<div class="acts" style="display:grid;gap:8px">' + acts + '</div>' : '') + '</div>';
  }
  function signEmployee(number, name, weekStart) {
    dialog('<label for="spin">' + t("workerPin") + ' ' + esc(name) + '</label><input id="spin" type="password" inputmode="numeric" required>'
      + '<p class="err" id="serr"></p><div class="row"><button class="btn" value="cancel">' + t("cancel")
      + '</button><button class="btn go">' + t("signAs") + ' ' + esc(name) + '</button></div>', function (f, close) {
      api("/api/sign/employee", { method: "POST", body: { employee_number: number, week: weekStart, pin: $("spin").value.trim() } })
        .then(function () { close(); render(); })
        .catch(function (e) { $("serr").textContent = e.message; });
    });
  }

  // ------------------------------------------------------------- requests
  // The crew's time off and reported errors, read only: the supervisor
  // decides them in Viridian.
  function day(iso) { return new Date(iso + "T12:00").toLocaleDateString(lang, { weekday: "short", month: "short", day: "numeric" }); }
  function loadRequests() {
    var body = $("reqBody");
    if (!navigator.onLine) { body.innerHTML = '<p class="muted">' + t("reqNeedsSignal") + '</p>'; return; }
    api("/api/requests").then(function (d) {
      var st = function (s) { return '<span class="chip' + (s === "pending" || s === "open" ? " pending" : "") + '">' + esc(t("st")[s] || s) + '</span>'; };
      var off = d.time_off.map(function (r) {
        var days = r.start_date === r.end_date ? day(r.start_date) : day(r.start_date) + " – " + day(r.end_date);
        return '<div class="panel"><div class="top" style="display:flex;gap:8px;align-items:baseline"><b style="flex:1">' + esc(r.name)
          + '</b>' + st(r.status) + '</div><div>' + esc(r.kind === "sick" ? t("sick") : t("pto")) + ' · ' + esc(days) + '</div>'
          + '<div class="sub">' + esc(r.start_time) + '–' + esc(r.end_time) + ' · ' + r.hours_per_day.toFixed(2) + ' ' + t("perDay")
          + ' · ' + r.total_hours.toFixed(2) + ' ' + t("hTotal") + '</div>'
          + (r.reason ? '<p class="sub"><b>' + t("reason") + ':</b> ' + esc(r.reason) + '</p>' : '') + '</div>';
      }).join("");
      var cl = d.claims.map(function (c) {
        return '<div class="panel"><div class="top" style="display:flex;gap:8px;align-items:baseline"><b style="flex:1">' + esc(c.name)
          + '</b>' + st(c.status) + '</div><div class="sub">' + t("weekOf") + ' ' + esc(day(c.week_start)) + '</div>'
          + '<p style="white-space:pre-wrap;margin:6px 0">' + esc(c.text) + '</p>'
          + (c.response ? '<p class="sub"><b>' + t("response") + ':</b> ' + esc(c.response) + '</p>' : '') + '</div>';
      }).join("");
      body.innerHTML = '<p class="muted">' + t("reqReadOnly") + '</p>'
        + (off || cl ? (off ? '<h3>' + t("timeOff") + '</h3>' + off : '') + (cl ? '<h3>' + t("claims") + '</h3>' + cl : '')
          : '<p class="muted">' + t("noRequests") + '</p>');
    }).catch(function (e) { body.innerHTML = '<p class="err">' + esc(e.message) + '</p>'; });
  }

  // --------------------------------------------------------------- wiring
  if ($("demoReset")) $("demoReset").onclick = function () {
    dialog('<p>' + t("demoResetQ") + '</p><div class="row"><button class="btn" value="cancel">' + t("cancel")
      + '</button><button class="btn stop">' + t("demoReset") + '</button></div>', function () { window.TIMECLOCK_DEMO_RESET(); });
  };
  $("lang").onclick = function () { lang = lang === "en" ? "es" : "en"; save(K.lang, lang); render(); };
  $("lockBtn").onclick = function () { locked = true; session.locked = true; save(K.session, session); render(); };
  ["click", "keydown", "touchstart"].forEach(function (ev) {
    document.addEventListener(ev, function () { lastActive = Date.now(); }, { passive: true });
  });
  setInterval(function () {
    if (session && session.token && !locked && session.pinCheck && Date.now() - lastActive > LOCK_AFTER_MS) {
      locked = true; session.locked = true; save(K.session, session); render();
    }
  }, 15000);
  window.addEventListener("online", sync);
  window.addEventListener("offline", setNet);
  setInterval(function () { if (!locked) sync(); else setNet(); }, 60000);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(function () {});
  render();
  sync();
})();
