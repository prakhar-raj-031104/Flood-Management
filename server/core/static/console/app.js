/* Aapda Setu control room console.
 * Plain JavaScript, no build step, so the district can maintain it.
 * Every change is sent as an event to /api/events, the same interface the phones use.
 * The console asks for changes every 20 seconds; it never holds a live connection open.
 */
(() => {
  "use strict";

  const POLL_MS = 20000;
  const S = { post: null, boot: null, state: null, lastOk: 0, failing: false, route: "", cache: {}, dirty: false, intake: null };
  const app = document.getElementById("app");

  // ------------------------------------------------------------ utilities
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const uuid = () => {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
    const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  };
  const csrf = () => (document.cookie.split("; ").find((c) => c.startsWith("csrftoken=")) || "").split("=")[1] || "";
  const ev = (type, payload) => ({ id: uuid(), type, payload, device_time: new Date().toISOString() });
  const debounce = (fn, ms) => { let t; return function (...a) { clearTimeout(t); t = setTimeout(() => fn.apply(this, a), ms); }; };

  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    if (init.method !== "GET") init.headers["X-CSRFToken"] = csrf();
    let res;
    try { res = await fetch(path, init); } catch (e) { throw new Error("Network unavailable. Retry, or use the printed list."); }
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (res.status === 401 && !path.includes("/api/login") && path !== "/api/me") { S.post = null; renderLogin(); throw new Error("Session ended. Log in again."); }
    if (!res.ok && res.status !== 207) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  async function send(events, okMsg) {
    try {
      const res = await api("/api/events", { method: "POST", body: { events } });
      if (res.rejected && res.rejected.length) toast(res.rejected.map((r) => r.reason).join("; "), true);
      else if (okMsg) toast(okMsg);
      await refreshState();
      return res;
    } catch (e) { toast(e.message, true); throw e; }
  }

  function toast(msg, err = false) {
    let wrap = $(".toast-wrap");
    if (!wrap) { wrap = document.createElement("div"); wrap.className = "toast-wrap"; document.body.appendChild(wrap); }
    const t = document.createElement("div");
    t.className = "toast" + (err ? " err" : "");
    t.textContent = msg;
    wrap.appendChild(t);
    setTimeout(() => t.remove(), err ? 6000 : 3000);
  }

  function modal(title, bodyHtml, { okText = "Save", danger = false, onOk } = {}) {
    const bg = document.createElement("div");
    bg.className = "modal-bg";
    bg.innerHTML = `<div class="modal" role="dialog" aria-label="${esc(title)}"><h3>${esc(title)}</h3><div class="body">${bodyHtml}</div>
      <div class="foot"><button class="btn" data-x>Cancel</button><button class="btn ${danger ? "danger" : "primary"}" data-ok>${esc(okText)}</button></div></div>`;
    document.body.appendChild(bg);
    const close = () => bg.remove();
    bg.addEventListener("click", (e) => { if (e.target === bg || e.target.hasAttribute("data-x")) close(); });
    bg.querySelector("[data-ok]").addEventListener("click", async () => {
      try { const r = onOk ? await onOk(bg) : true; if (r !== false) close(); } catch (e) { toast(e.message, true); }
    });
    const first = bg.querySelector("input, select, textarea");
    if (first) first.focus();
    bg.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
    return bg;
  }

  // ------------------------------------------------------------ formatting
  const C = () => S.boot.profiles.common;
  const P = (code) => S.boot.profiles.profiles[code];
  const loc = (code) => S.cache.locs[code];
  const post = (code) => S.cache.posts[code];
  const prName = (p) => (C().priorities[p] || {}).name || p;
  const pBadge = (p) => `<span class="badge p-${esc(p)}">${p === "life_threatening" ? "⚠ " : ""}${esc(prName(p))}</span>`;
  const STATUS = { new: "New", in_progress: "In progress", resolved: "Resolved", merged: "Merged" };
  const sBadge = (s) => `<span class="badge s-${esc(s)}">${esc(STATUS[s] || s)}</span>`;
  const ACCESS = { road: "By road", boat: "Boat only", cut_off: "Cut off" };
  const aBadge = (a) => `<span class="badge a-${esc(a)}">${a === "cut_off" ? "⛔ " : a === "boat" ? "⛵ " : ""}${esc(ACCESS[a] || a)}</span>`;
  const TSTATUS = { assigned: "Assigned", accepted: "Accepted", en_route: "On the way", reached: "Reached", done: "Done", cancelled: "Cancelled" };
  const tBadge = (s) => `<span class="badge t-${esc(s)}">${esc(TSTATUS[s] || s)}</span>`;
  const hBadge = (h) => `<span class="badge h-${esc(h)}">${esc((P(h) || {}).name || h)}</span>`;
  const vChips = (vs) => (vs || []).map((v) => `<span class="chip v">${esc((C().vulnerability[v] || {}).name || v)}</span>`).join(" ");
  const deptName = (d) => (C().departments[d] || {}).name || d;
  const hhmm = (iso) => iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : "–";
  const dmy = (iso) => iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : "–";
  function ago(iso) {
    if (!iso) return "–";
    const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.floor(m / 60);
    return h < 24 ? `${h} h ${m % 60} min ago` : dmy(iso);
  }
  const mins = (m) => (m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`);
  const isCR = () => S.post && S.post.is_control_room;
  const SOURCE = { console: "📞 Call log", call: "📞 Call log", field: "📱 Field app", sms: "✉ Coded SMS", drill: "🎯 Drill", system: "⚙ System" };

  function locLabel(code) {
    const parts = [];
    let l = loc(code);
    while (l && !["district", "subdivision"].includes(l.level)) { parts.unshift(l.name); l = loc(l.parent); }
    return parts.join(" › ");
  }
  function blockOf(code) {
    let l = loc(code);
    while (l && l.level !== "block") l = loc(l.parent);
    return l;
  }

  // ------------------------------------------------------------ map
  const BBOX = { minLon: 86.24, maxLon: 86.92, minLat: 25.21, maxLat: 25.82 };
  function mapSVG({ requests = [], access = [], height = 420, showVillages = true }) {
    const W = 640, H = height;
    const kx = Math.cos((25.5 * Math.PI) / 180);
    const sx = W / ((BBOX.maxLon - BBOX.minLon) * kx), sy = H / (BBOX.maxLat - BBOX.minLat);
    const s = Math.min(sx, sy);
    const ox = (W - (BBOX.maxLon - BBOX.minLon) * kx * s) / 2, oy = (H - (BBOX.maxLat - BBOX.minLat) * s) / 2;
    const X = (lon) => ox + (lon - BBOX.minLon) * kx * s, Y = (lat) => oy + (BBOX.maxLat - lat) * s;
    const pts = (arr) => arr.map(([lon, lat]) => `${X(lon).toFixed(1)},${Y(lat).toFixed(1)}`).join(" ");
    let out = `<svg class="map" viewBox="0 0 ${W} ${H}" role="img" aria-label="Schematic map of Khagaria district">`;
    out += `<polygon class="boundary" points="${pts(S.boot.boundary)}"/>`;
    for (const r of S.boot.rivers) {
      out += `<polyline class="river" points="${pts(r.points)}"/>`;
      const [lon, lat] = r.points[Math.floor(r.points.length / 2)];
      out += `<text class="rlabel" x="${X(lon) + 6}" y="${Y(lat) - 6}">${esc(r.name)}</text>`;
    }
    for (const b of S.boot.locations.filter((l) => l.level === "block")) {
      out += `<text class="blabel" x="${X(b.lon)}" y="${Y(b.lat) - 22}" text-anchor="middle">${esc(b.name)}</text>`;
    }
    const accessByCode = Object.fromEntries(access.map((a) => [a.code, a.access]));
    if (showVillages) {
      for (const v of S.boot.locations.filter((l) => l.level === "village")) {
        const a = accessByCode[v.code] || "road";
        out += `<circle class="v ${a}" cx="${X(v.lon)}" cy="${Y(v.lat)}" r="${a === "road" ? 3 : 4.5}"><title>${esc(v.name)} · ${ACCESS[a]}</title></circle>`;
        if (a === "cut_off") out += `<circle class="ring" cx="${X(v.lon)}" cy="${Y(v.lat)}" r="9"/>`;
      }
    }
    const order = { routine: 0, urgent: 1, life_threatening: 2 };
    for (const r of [...requests].sort((a, b) => order[a.priority] - order[b.priority])) {
      if (!r.location || r.location.lat == null) continue;
      const jx = ((parseInt(r.ref.slice(-2), 10) % 5) - 2) * 2.5;
      const cx = X(r.location.lon) + jx, cy = Y(r.location.lat) - jx;
      if (r.priority === "life_threatening") out += `<circle class="pulse" cx="${cx}" cy="${cy}" r="9"/>`;
      out += `<circle class="req ${r.priority}" cx="${cx}" cy="${cy}" r="${r.priority === "routine" ? 6 : 8}" data-go="#/r/${r.id}"><title>${esc(r.ref)} · ${esc(r.category_name)} · ${esc(r.location.name)}</title></circle>`;
    }
    out += `</svg><div class="legend"><span><i style="background:var(--life)"></i>Life-threatening</span><span><i style="background:var(--urgent)"></i>Urgent</span>
      <span><i style="background:#64748b"></i>Routine</span><span><i style="background:#60a5fa"></i>Village boat only</span><span><i style="background:#a78bfa"></i>Village cut off</span>
      <span class="faint">Schematic, bundled offline. No paid map service.</span></div>`;
    return out;
  }

  // ------------------------------------------------------------ shell
  // Main work: four places an operator needs all shift. Everything else sits under "More tools".
  const NAV_MAIN = [
    ["", "🏠", "Home", "What needs action"],
    ["intake", "📞", "New call", "Log a phone call", "F2"],
    ["requests", "📋", "Requests", "Every report"],
    ["tasks", "🧭", "Team tasks", "Who is doing what"],
  ];
  const NAV_MORE = [
    ["Plan & report"],
    ["registers", "🗂", "Boats, camps & places"], ["prepare", "✅", "Before-flood checklist"],
    ["sitrep", "📰", "Daily report"], ["handover", "🔁", "Shift handover"],
    ["System"],
    ["sms", "✉", "SMS messages"], ["log", "🧾", "Full history"], ["drill", "🎯", "Practice drill"],
    ["metrics", "📈", "Results"], ["admin", "⚙", "Phones & settings"],
  ];
  const MORE_ROUTES = NAV_MORE.filter((n) => n.length > 1).map((n) => n[0]);

  function shell() {
    const prof = P(S.boot.active_hazard);
    app.className = "";
    app.innerHTML = `<div class="shell">
      <header class="top">
        <div class="brand"><div class="logo">🌊</div><div>Aapda Setu<small>Khagaria district control room · आपदा सेतु</small></div></div>
        <span class="pill drill-ribbon" title="All data shown is made-up sample data">DEMO · SAMPLE DATA</span>
        <div class="grow"></div>
        <label class="row small" style="color:#94a3b8" title="Each disaster type has its own emergency list and time limits">Disaster type
          <select id="hazardSel" ${isCR() ? "" : "disabled"} aria-label="Active hazard profile">
            ${Object.values(S.boot.profiles.profiles).map((p) => `<option value="${p.code}" ${p.code === prof.code ? "selected" : ""}>${esc(p.name)} · ${esc(p.name_hi)}${p.status !== "full" ? ` (${p.status})` : ""}</option>`).join("")}
          </select></label>
        <span class="pill" id="syncPill"><span class="dot"></span><span>Live</span></span>
        <span class="pill" title="${esc(S.post.name)}">👤 ${esc(S.post.code)}</span>
        <button class="btn sm ghost" style="color:#cbd5e1" data-act="logout">Log out</button>
      </header>
      <nav class="nav" id="nav"></nav>
      <main class="main" id="main"></main></div>`;
    $("#hazardSel").addEventListener("change", (e) => {
      const h = e.target.value;
      modal("Switch disaster type", `<p>Switch to <b>${esc(P(h).name)}</b>? New calls will use its categories, forms and time limits. Existing requests keep their own profile.</p>`,
        { okText: "Switch", onOk: async () => { await send([ev("profile.activated", { hazard: h })], `${P(h).name} profile active`); S.boot.active_hazard = h; shell(); route(); } });
      e.target.value = S.boot.active_hazard;
    });
    renderNav();
  }

  function renderNav() {
    const nav = $("#nav");
    if (!nav) return;
    const att = S.state ? S.state.kpis.attention : 0;
    const cur = S.route.split("/")[0];
    const inMore = MORE_ROUTES.includes(cur);
    const open = inMore || localStorage.getItem("navMore") === "1";
    nav.innerHTML = NAV_MAIN.map((n) =>
      `<a href="#/${n[0]}" class="main-item ${cur === n[0] ? "on" : ""}"><span class="ic">${n[1]}</span>
        <span class="lbl">${n[2]}<small>${n[3]}</small></span>
        ${n[0] === "" && att ? `<span class="count" title="${att} need attention">${att}</span>` : ""}${n[4] ? `<kbd>${n[4]}</kbd>` : ""}</a>`).join("") +
      `<details class="more" ${open ? "open" : ""}><summary>More tools</summary>` +
      NAV_MORE.map((n) => n.length === 1 ? `<div class="sec">${n[0]}</div>` :
        `<a href="#/${n[0]}" class="${cur === n[0] ? "on" : ""}"><span class="ic">${n[1]}</span>${n[2]}</a>`).join("") +
      `<div class="sec">Field</div><a href="/field/" target="_blank" rel="noopener"><span class="ic">📱</span>Open field app ↗</a>
       <a href="/print/pending" target="_blank" rel="noopener"><span class="ic">🖨</span>Print pending list ↗</a></details>
       <a href="#/" class="help-link" data-act="showGuide">❓ How this works</a>`;
    const d = nav.querySelector("details.more");
    d.addEventListener("toggle", () => { if (!inMore) localStorage.setItem("navMore", d.open ? "1" : "0"); });
  }

  function updatePill() {
    const pill = $("#syncPill");
    if (!pill) return;
    const age = (Date.now() - S.lastOk) / 1000;
    const cls = S.failing ? "down" : age > 75 ? "stale" : "";
    pill.innerHTML = `<span class="dot ${cls}"></span><span>${S.failing ? "Offline — retrying" : `Updated ${age < 5 ? "now" : Math.round(age) + "s ago"}`}</span>`;
  }

  async function refreshState() {
    try {
      S.state = await api("/api/state");
      S.lastOk = Date.now();
      S.failing = false;
      if (S.state.active_hazard !== S.boot.active_hazard) { S.boot.active_hazard = S.state.active_hazard; shell(); route(); return; }
    } catch (e) { S.failing = true; }
    updatePill();
    renderNav();
  }

  async function poll() {
    if (!S.post) return;
    await refreshState();
    const v = VIEWS[S.route.split("/")[0]];
    if (v && v.live && !S.dirty && !document.querySelector(".modal-bg")) {
      try { await v.live(); } catch (e) { /* keep the last good screen */ }
    }
  }

  // ------------------------------------------------------------ router
  async function route() {
    S.route = (location.hash || "#/").slice(2);
    S.dirty = false;
    renderNav();
    const [name, arg] = S.route.split("/");
    const v = VIEWS[name] || VIEWS[""];
    const main = $("#main");
    if (!main) return;
    try { await v.render(main, arg); } catch (e) { main.innerHTML = `<div class="callout bad">${esc(e.message)}</div>`; }
    main.scrollTop = 0;
  }

  // ------------------------------------------------------------ views
  const VIEWS = {};

  // Dashboard ---------------------------------------------------------
  VIEWS[""] = {
    async render(main) { if (!S.state) await refreshState(); this.draw(main); },
    async live() { this.draw($("#main")); },
    draw(main) {
      const st = S.state, k = st.kpis;
      main.innerHTML = `
      <div class="page-head"><div><h1>Control room</h1><div class="sub">${esc(P(st.active_hazard).name)} · ${k.received_today} reports today · ${k.resolved_today} closed after help arrived</div></div>
        <div class="grow"></div><a class="btn primary lg" href="#/intake">📞 Log a call <span class="faint" style="color:#a5f3fc">F2</span></a></div>
      ${localStorage.getItem("guideHidden") ? "" : `<div class="card guide" id="guide">
        <div class="row between"><b>How this works: one emergency, four steps</b><button class="btn sm ghost" data-act="hideGuide" aria-label="Hide guide">Hide ✕</button></div>
        <ol class="steps4">
          <li><span class="n">1</span><div><b>A report comes in</b><small>A phone call (press <kbd>F2</kbd>), a field phone, or an SMS. Phones without signal send it later on their own.</small></div></li>
          <li><span class="n">2</span><div><b>Check and assign</b><small>Open the request. The system suggests the nearest boat, medical team or post. Tick and assign.</small></div></li>
          <li><span class="n">3</span><div><b>Teams update from the field</b><small>Accepted → on the way → reached → done. Late tasks rise to <i>Needs attention now</i>.</small></div></li>
          <li><span class="n">4</span><div><b>Close when help arrives</b><small>When the person helped confirms, click <i>Close: help received</i>. Everything is kept in the history.</small></div></li>
        </ol></div>`}
      <div class="kpis">
        <a href="#/requests" class="card kpi ${k.life_threatening ? "alert" : ""}" title="Open the request list"><div class="v">${k.life_threatening}</div><div class="l">Life-threatening open</div></a>
        <a href="#/requests" class="card kpi" title="Open the request list"><div class="v">${k.open}</div><div class="l">Open requests</div></a>
        <a href="#attn" class="card kpi ${k.attention ? "alert" : ""}" data-act="toAttention" title="Jump to the list below"><div class="v">${k.attention}</div><div class="l">Need attention now</div></a>
        <a href="#/registers" class="card kpi" title="Boats, camps & places"><div class="v">${k.boats_out}<span class="faint" style="font-size:16px"> / ${k.boats_total}</span></div><div class="l">Boats deployed</div></a>
        <a href="#/registers" class="card kpi" title="Boats, camps & places"><div class="v">${k.camp_occupancy}<span class="faint" style="font-size:16px"> / ${k.camp_capacity}</span></div><div class="l">People in ${k.camps_active} active camps</div></a>
        <a href="#/registers" class="card kpi" title="Boats, camps & places"><div class="v" style="color:var(--cut)">${k.cut_off}<span class="faint" style="font-size:16px"> + ${k.boat_only} boat-only</span></div><div class="l">Villages cut off</div></a>
      </div>
      <div class="grid g-main">
        <div class="stack">
          <div class="card" id="attn"><h2>🚨 Needs attention now <span class="faint small">problems to fix, most urgent first. Click one to open it.</span></h2>
            <div>${st.attention.length ? st.attention.map(attRow).join("") : `<div class="empty">Nothing overdue. Every open task is moving within its time limit.</div>`}</div></div>
          <div class="card"><h2>Open requests <span class="faint small">by priority, then age</span><span class="grow"></span><a class="small" href="#/requests" style="margin-left:auto">All requests →</a></h2>
            ${requestTable(st.requests)}</div>
        </div>
        <div class="stack">
          <div class="card"><h2>🗺 District picture</h2>${mapSVG({ requests: st.requests, access: st.access })}</div>
          <div class="card"><h2>Recent activity</h2><div class="body tl">${st.recent.slice(0, 12).map(tlRow).join("")}</div></div>
        </div>
      </div>`;
    },
  };

  const ATT_ICON = { conflict: "⚡", unassigned: "⏳", not_accepted: "📵", not_moving: "🐢", unverified: "❓" };
  const ATT_LABEL = { conflict: "Phones disagree", unassigned: "No team sent", not_accepted: "Team not replying", not_moving: "No update", unverified: "Not checked" };
  function attRow(a) {
    return `<div class="att ${a.priority} ${a.kind}" data-go="${a.request_id ? "#/r/" + a.request_id : "#/tasks"}">
      <div class="ic">${ATT_ICON[a.kind]}</div>
      <div class="txt"><b>${esc(a.text)}</b>${a.action ? `<span class="todo">👉 ${esc(a.action)}</span>` : ""}<span class="small muted">${esc(a.where)}</span></div>
      <div class="stack" style="text-align:right">${pBadge(a.priority)}${a.minutes > 0 && a.kind !== "unverified" ? `<div class="over">${mins(a.minutes)} late</div>` : ""}</div></div>`;
  }

  function requestTable(rows, { showStatus = false } = {}) {
    if (!rows.length) return `<div class="empty">No requests.</div>`;
    return `<div style="overflow-x:auto"><table class="t"><thead><tr><th>Ref</th><th>Priority</th><th>What · where</th><th>People</th><th>Tasks</th><th>Logged</th>${showStatus ? "<th>Status</th>" : ""}</tr></thead><tbody>
      ${rows.map((r) => {
        const tasks = (r.tasks || []).filter((t) => t.status !== "cancelled");
        const done = tasks.filter((t) => t.status === "done").length;
        const over = tasks.some((t) => t.overdue);
        return `<tr class="click ${r.priority === "life_threatening" ? "life" : r.priority === "urgent" ? "urgent" : ""}" data-go="#/r/${r.id}">
          <td class="nowrap"><b>${esc(r.ref)}</b><div class="small faint">${SOURCE[r.source] || r.source}</div></td>
          <td>${pBadge(r.priority)}${r.verified ? "" : `<div class="small faint" style="margin-top:3px">unverified</div>`}</td>
          <td><div><b>${esc(r.category_name)}</b> ${r.hazard !== S.boot.active_hazard ? hBadge(r.hazard) : ""}</div>
            <div class="small muted">${esc(r.location.label)} ${r.location.access !== "road" ? aBadge(r.location.access) : ""}</div>
            <div style="margin-top:3px">${vChips(r.vulnerability)}</div></td>
          <td>${r.people_count}</td>
          <td class="nowrap">${tasks.length ? `${done}/${tasks.length} done ${over ? '<span class="badge p-life_threatening">overdue</span>' : ""}` : '<span class="badge s-new">none yet</span>'}</td>
          <td class="nowrap small">${hhmm(r.created_at)}<div class="faint">${ago(r.created_at)}</div></td>
          ${showStatus ? `<td>${sBadge(r.status)}${r.merged_into ? `<div class="small faint">into ${esc(r.merged_into)}</div>` : ""}</td>` : ""}</tr>`;
      }).join("")}</tbody></table></div>`;
  }

  function tlRow(e) {
    return `<div class="e ${esc(e.source)}"><div><b>${esc(e.label)}</b> ${esc(e.text)}</div>
      <div class="meta">${hhmm(e.server_time)} · ${esc(e.post || e.source)} · ${SOURCE[e.source] || e.source}${e.device_time && e.source === "field" ? ` · on phone ${hhmm(e.device_time)}` : ""}</div></div>`;
  }

  // Intake ------------------------------------------------------------
  VIEWS.intake = {
    async render(main) {
      const prof = P(S.boot.active_hazard);
      S.intake = { started: Date.now(), location: null, category: null, vuln: new Set(), triage: null, dups: [] };
      main.innerHTML = `
      <div class="page-head"><div><h1>Log a call</h1><div class="sub">${esc(prof.name)} profile · pick-lists first, typing last. Target: under 60 seconds.</div></div>
        <div class="grow"></div><div class="card" style="padding:8px 14px"><div class="small muted">Call time</div><div class="timer" id="timer">0s</div></div></div>
      <div class="grid g-detail">
        <form class="card" id="intakeForm" autocomplete="off"><div class="body stack">
          <div class="fgrid">
            <div><label class="f" for="phone">Caller phone</label><input class="in" id="phone" inputmode="tel" maxlength="15" placeholder="10-digit mobile" autofocus></div>
            <div><label class="f" for="cname">Caller name / role</label><input class="in" id="cname" maxlength="80" placeholder="e.g. Mukhiya, ward member, ASHA"></div>
            <div class="full rel"><label class="f" for="locq">Where? Village or tola (English, हिंदी or code)</label>
              <input class="in" id="locq" placeholder="Start typing: Telihar, तेलिहार, 7101 …" aria-autocomplete="list">
              <div class="suggest" id="locSug" hidden></div>
              <div id="locPicked" class="small" style="margin-top:6px"></div></div>
          </div>
          <div><label class="f">What happened? <span class="faint">(keys 1–9 when not typing)</span></label>
            <div class="tiles" id="cats">${prof.categories.map((c, i) => `<button type="button" class="tile" data-cat="${c.code}">
              ${i < 9 ? `<span class="k">${i + 1}</span>` : ""}<div class="n">${esc(c.name)}</div><div class="hi">${esc(c.name_hi)}</div>
              <div class="pr">${pBadge(c.base)} <span class="small faint">${esc(c.phase)}</span></div></button>`).join("")}</div></div>
          <div class="fgrid">
            <div><label class="f">People affected</label><div class="stepper"><button type="button" data-step="-1">−</button><input id="people" type="number" min="1" value="1" aria-label="People affected"><button type="button" data-step="1">+</button></div></div>
            <div><label class="f">Anyone vulnerable?</label><div class="row" id="vulns">${Object.entries(C().vulnerability).map(([k, v]) =>
              `<button type="button" class="toggle" data-v="${k}">${esc(v.name)}</button>`).join("")}</div></div>
            <div class="full"><label class="f" for="desc">Short note (optional)</label><textarea class="in" id="desc" maxlength="500" placeholder="Landmark, water level, condition…"></textarea></div>
          </div>
          <div class="row between">
            <span class="small muted">Saved as an event in the log; the request is split into tasks on the next screen.</span>
            <button class="btn primary lg" id="submitBtn" type="submit" disabled>Log request ⏎</button>
          </div></div></form>
        <div class="stack" id="intakeSide">
          <div class="card"><h2>Priority by rule</h2><div class="body" id="triageBox"><div class="faint">Pick a category to see the priority.</div></div></div>
          <div class="card"><h2>Possible duplicates</h2><div class="body" id="dupBox"><div class="faint">Shown once a place is picked.</div></div></div>
          <div class="card"><h2>Place</h2><div class="body" id="placeBox"><div class="faint">Access status and the nearest shelters appear here.</div></div></div>
        </div></div>`;
      this.bind(main);
    },
    bind(main) {
      const I = S.intake;
      const timer = $("#timer");
      clearInterval(S.cache.timer);
      S.cache.timer = setInterval(() => {
        if (!document.body.contains(timer)) return clearInterval(S.cache.timer);
        const s = Math.round((Date.now() - I.started) / 1000);
        timer.textContent = `${s}s`;
        timer.className = "timer" + (s > 60 ? " bad" : s > 45 ? " warn" : "");
      }, 500);
      const places = S.boot.locations.filter((l) => ["village", "tola", "panchayat"].includes(l.level));
      const q = $("#locq"), sug = $("#locSug");
      let hits = [], idx = 0;
      const showSug = () => {
        const t = q.value.trim().toLowerCase();
        if (!t) { sug.hidden = true; return; }
        hits = places.filter((l) => l.name.toLowerCase().includes(t) || (l.name_hi || "").includes(q.value.trim()) || l.code.startsWith(t) ||
          locLabel(l.code).toLowerCase().includes(t)).sort((a, b) => (a.level === "village" ? 0 : 1) - (b.level === "village" ? 0 : 1)).slice(0, 12);
        idx = 0;
        sug.innerHTML = hits.length ? hits.map((l, i) => `<div data-i="${i}" class="${i === 0 ? "on" : ""}"><b>${esc(l.name)}</b> <span class="hi">${esc(l.name_hi)}</span>
          <span class="faint small">· ${esc(l.level)} · ${esc(l.code)}</span><div class="small muted">${esc(locLabel(l.code))}</div></div>`).join("") : `<div class="faint">No match. Try the panchayat or the code.</div>`;
        sug.hidden = false;
      };
      const pick = (l) => {
        I.location = l.code; q.value = l.name; sug.hidden = true;
        const vill = l.level === "tola" ? loc(l.parent) : l;
        $("#locPicked").innerHTML = `📍 ${esc(locLabel(l.code))} · <span class="mono">${esc(l.code)}</span>`;
        this.update();
        const tile = $(".tile.on") || $(".tile");  // category next: keys 1-9 work while a tile has focus
        if (!I.category) tile.focus(); else $("#people").focus();
        S.cache.lastVillage = vill;
      };
      q.addEventListener("input", showSug);
      q.addEventListener("keydown", (e) => {
        if (sug.hidden) return;
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault(); idx = (idx + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length;
          $$("div[data-i]", sug).forEach((d, i) => d.classList.toggle("on", i === idx));
        } else if (e.key === "Enter") { e.preventDefault(); if (hits[idx]) pick(hits[idx]); }
        else if (e.key === "Escape") sug.hidden = true;
      });
      sug.addEventListener("mousedown", (e) => { const d = e.target.closest("[data-i]"); if (d) { e.preventDefault(); pick(hits[+d.dataset.i]); } });
      q.addEventListener("blur", () => setTimeout(() => (sug.hidden = true), 150));

      const setCat = (code) => {
        I.category = code;
        $$(".tile", main).forEach((t) => t.classList.toggle("on", t.dataset.cat === code));
        this.update();
        if (I.location) { const p = $("#people"); p.focus(); p.select(); }
      };
      $("#cats").addEventListener("click", (e) => { const t = e.target.closest("[data-cat]"); if (t) setCat(t.dataset.cat); });
      $("#vulns").addEventListener("click", (e) => {
        const t = e.target.closest("[data-v]"); if (!t) return;
        I.vuln.has(t.dataset.v) ? I.vuln.delete(t.dataset.v) : I.vuln.add(t.dataset.v);
        t.classList.toggle("on"); this.update();
      });
      main.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
        const p = $("#people"); p.value = Math.max(1, (+p.value || 1) + +b.dataset.step);
      }));
      main.addEventListener("keydown", (e) => {
        if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
        const n = parseInt(e.key, 10);
        const cats = P(S.boot.active_hazard).categories;
        if (n >= 1 && n <= 9 && cats[n - 1]) { e.preventDefault(); setCat(cats[n - 1].code); }
      });
      $("#intakeForm").addEventListener("input", () => { S.dirty = true; });
      $("#intakeForm").addEventListener("submit", (e) => { e.preventDefault(); this.submit(); });
    },
    update: debounce(async function () {
      const I = S.intake;
      $("#submitBtn").disabled = !(I.location && I.category);
      if (I.category) {
        const t = await api(`/api/triage?hazard=${S.boot.active_hazard}&category=${I.category}&vuln=${[...I.vuln].join(",")}&location=${I.location || ""}`);
        I.triage = t;
        $("#triageBox").innerHTML = `<div class="row">${pBadge(t.priority)}</div><p class="small muted">${esc(t.reason)}</p>
          <div class="small"><b>Tasks it will suggest:</b> ${t.tasks.map((k) => esc((C().task_kinds[k] || {}).name || k)).join(", ")}</div>
          <div class="fgrid" style="margin-top:10px"><div><label class="f" for="override">Operator override</label>
            <select class="in" id="override"><option value="">Keep rule</option>${Object.keys(C().priorities).map((p) => `<option value="${p}">${esc(prName(p))}</option>`).join("")}</select></div>
            <div><label class="f" for="overrideWhy">Reason</label><input class="in" id="overrideWhy" maxlength="120" placeholder="Required for override"></div></div>`;
        if (I.location) this.place(t);
      }
      if (I.location) {
        const d = await api(`/api/duplicates?location=${I.location}&category=${I.category || ""}&hazard=${S.boot.active_hazard}`);
        I.dups = d.duplicates;
        $("#dupBox").innerHTML = d.duplicates.length ? `<div class="callout warn small" style="margin-bottom:8px">Same place, close in time. If it is the same emergency, merge it so one team goes.</div>` +
          d.duplicates.map((r) => `<div class="row between" style="padding:6px 0;border-bottom:1px solid var(--line)"><div><b>${esc(r.ref)}</b> ${pBadge(r.priority)}
            <div class="small">${esc(r.category_name)} · ${esc(r.location.name)} · ${r.people_count} people</div><div class="small faint">${esc(r.why)}</div></div>
            <div class="row"><a class="btn sm" href="#/r/${r.id}" target="_blank">Open</a><button type="button" class="btn sm primary" data-merge="${r.id}">Log &amp; merge</button></div></div>`).join("")
          : `<div class="callout ok small">No open request at this place in the last 12 hours.</div>`;
        $$("[data-merge]").forEach((b) => b.addEventListener("click", () => this.submit(b.dataset.merge)));
        if (!I.category) this.place(null);
      }
    }, 120),
    async place(t) {
      const I = S.intake;
      const l = loc(I.location);
      const vill = l.level === "tola" ? loc(l.parent) : l;
      const tr = t || (await api(`/api/triage?hazard=${S.boot.active_hazard}&category=&location=${I.location}`));
      $("#placeBox").innerHTML = `<div class="row">${aBadge(tr.access)} <span class="small muted">${esc(vill.name)}${vill.access_updated_by ? ` · reported by ${esc(vill.access_updated_by)}` : ""}</span></div>
        ${tr.access !== "road" ? `<div class="callout purple small" style="margin-top:8px">Reachable ${tr.access === "boat" ? "by boat only" : "by nobody right now"}: a boat task is added where the category needs one.</div>` : ""}
        <div style="margin-top:10px" class="small"><b>Nearest shelters and facilities</b>${(tr.shelters || []).map((s) =>
          `<div class="row between" style="padding:4px 0"><span>${esc(s.name)} <span class="faint">${s.km ?? "?"} km</span></span><span>${s.kind === "health_facility" ? "🏥" : `${s.occupancy}/${s.capacity}`} ${s.access !== "road" ? aBadge(s.access) : ""}</span></div>`).join("")}</div>
        <button type="button" class="btn sm" style="margin-top:8px" id="vpBtn">Check vulnerable-person list for this village</button><div id="vpList"></div>`;
      $("#vpBtn").addEventListener("click", async () => {
        try {
          const d = await api(`/api/vulnerable?location=${vill.code}&context=intake+${encodeURIComponent(vill.code)}`);
          $("#vpList").innerHTML = d.people.length ? `<div class="small faint" style="margin:6px 0">This view is logged against ${esc(S.post.code)}.</div>` + d.people.map((p) =>
            `<label class="vp-card row" style="margin-bottom:6px"><input type="radio" name="vp" value="${esc(p.code)}"> <b>${esc(p.name)}</b> · ${esc(p.category)} · ${p.age ?? ""} <span class="small muted">${esc(p.note)} · ${esc(p.location.name)}</span></label>`).join("")
            : `<div class="small faint">No listed person here.</div>`;
          $$("input[name=vp]").forEach((r) => r.addEventListener("change", () => {
            const person = d.people.find((p) => p.code === r.value);
            I.vulnerable_person = r.value;
            if (person && C().vulnerability[person.category] && !I.vuln.has(person.category)) {
              I.vuln.add(person.category);
              $(`[data-v=${person.category}]`).classList.add("on");
              this.update();
            }
          }));
        } catch (e) { $("#vpList").innerHTML = `<div class="callout small">${esc(e.message)}</div>`; }
      });
    },
    async submit(mergeInto) {
      const I = S.intake;
      if (!I.location || !I.category) return toast("Pick a place and a category", true);
      const override = $("#override") ? $("#override").value : "";
      const why = $("#overrideWhy") ? $("#overrideWhy").value.trim() : "";
      if (override && !why) return toast("Give a reason for the override", true);
      const rid = uuid();
      const payload = {
        request_id: rid, hazard: S.boot.active_hazard, category: I.category, location: I.location,
        caller_phone: $("#phone").value.trim(), caller_name: $("#cname").value.trim(), description: $("#desc").value.trim(),
        people_count: Math.max(1, +$("#people").value || 1), vulnerability: [...I.vuln],
        intake_seconds: Math.round((Date.now() - I.started) / 1000),
      };
      if (I.vulnerable_person) payload.vulnerable_person = I.vulnerable_person;
      if (override) { payload.priority_override = override; payload.override_reason = why; }
      const events = [ev("request.created", payload)];
      if (mergeInto) events.push(ev("request.merged", { request_id: rid, into: mergeInto }));
      $("#submitBtn").disabled = true;
      try {
        await send(events, mergeInto ? `Logged in ${payload.intake_seconds}s and merged` : `Logged in ${payload.intake_seconds}s`);
        S.dirty = false;
        location.hash = `#/r/${mergeInto || rid}`;
      } catch (e) { $("#submitBtn").disabled = false; }
    },
  };

  // Request detail ----------------------------------------------------
  // Where a request stands, in the same four steps as the landing page, and what to do next.
  function progress(r, tasks) {
    if (r.status === "merged") return "";
    const checked = r.verified || r.source === "field";
    const sent = tasks.length > 0;
    const reached = sent && tasks.every((t) => ["reached", "done"].includes(t.status));
    const closed = r.status === "resolved";
    const steps = [["📞", "Reported", true], ["🚤", "Team sent", sent], ["📍", "Help reached", reached], ["✅", "Closed", closed]];
    let next = "";
    if (!closed && isCR()) {
      if (!sent) next = "Next: tick the suggested teams below and click <b>Assign selected tasks</b>.";
      else if (!reached) next = "Teams are on it. Their updates appear here as they send them from the phone.";
      else next = "Help has reached. Confirm with the person helped, then click <b>Close: help received</b>.";
      if (!checked) next += " If you can, call the caller back and click <b>Mark as checked</b>.";
    }
    return `<div class="card reqsteps"><ol>${steps.map(([ic, l, ok], i) => {
        const cur = !ok && (i === 0 || steps[i - 1][2]);
        return `<li class="${ok ? "ok" : cur ? "cur" : ""}"><span class="dot">${ok ? "✓" : ic}</span>${l}</li>`; }).join("")}</ol>
      ${next ? `<div class="next">👉 ${next}</div>` : ""}</div>`;
  }

  VIEWS.r = {
    async render(main, id) {
      this.id = id;
      const r = await api(`/api/requests/${id}`);
      this.r = r;
      this.draw(main, r);
    },
    async live() {
      const r = await api(`/api/requests/${this.id}`);
      if (JSON.stringify(r.timeline.map((e) => e.id)) !== JSON.stringify(this.r.timeline.map((e) => e.id)) || JSON.stringify(r.tasks.map((t) => t.overdue)) !== JSON.stringify(this.r.tasks.map((t) => t.overdue))) {
        this.r = r; this.draw($("#main"), r);
      }
    },
    draw(main, r) {
      const open = ["new", "in_progress"].includes(r.status);
      const tasks = r.tasks.filter((t) => t.status !== "cancelled");
      const cancelled = r.tasks.filter((t) => t.status === "cancelled");
      const pendingSugg = r.suggestions.filter((s) => !s.already);
      main.innerHTML = `
      <div class="page-head"><div>
        <div class="row"><a href="#/requests" class="small">← Requests</a></div>
        <h1>${esc(r.ref)} · ${esc(r.category_name)} <span class="hi" style="font-size:16px">${esc(r.category_name_hi)}</span></h1>
        <div class="row" style="margin-top:6px">${pBadge(r.priority)} ${sBadge(r.status)} ${hBadge(r.hazard)} ${r.verified ? `<span class="badge s-resolved">✓ checked (${esc(r.verified_method.replace("_", " "))} by ${esc(r.verified_by)})</span>` : `<span class="badge s-new">not checked yet</span>`}
          <span class="small muted">${SOURCE[r.source] || r.source} · logged ${dmy(r.created_at)}${r.created_by ? ` by ${esc(r.created_by)}` : ""}${r.intake_seconds ? ` in ${r.intake_seconds}s` : ""}</span></div></div>
        <div class="grow"></div>
        ${open && isCR() ? `<div class="row">
          ${r.verified ? "" : `<button class="btn" data-act="verify" title="Confirm the report is real">✓ Mark as checked</button>`}
          <button class="btn" data-act="priority" title="Change how urgent this is">Change priority</button>
          <button class="btn" data-act="merge" title="Join it with another report about the same emergency">Same as another report</button>
          <button class="btn ${tasks.length && tasks.every((t) => ["reached", "done"].includes(t.status)) ? "primary" : ""}" data-act="resolve" title="Close only when the person helped confirms">✅ Close: help received</button></div>` : ""}
        ${r.status === "resolved" && isCR() ? `<button class="btn" data-act="reopen">Reopen</button>` : ""}
      </div>
      ${progress(r, tasks)}
      ${r.status === "merged" ? `<div class="callout" style="margin-bottom:14px">Merged into <a href="#/r/${r.merged_into_id}">${esc(r.merged_into)}</a>. Its people and vulnerabilities were added there.</div>` : ""}
      ${r.status === "resolved" ? `<div class="callout ok" style="margin-bottom:14px">✅ Closed ${dmy(r.resolved_at)}. Help received, confirmed by <b>${esc(r.confirmed_by_type.replace("_", " "))}</b>${r.confirmed_by_name ? ` (${esc(r.confirmed_by_name)})` : ""}, recorded by ${esc(r.confirmed_via)}.</div>` : ""}
      <div class="grid g-detail">
        <div class="stack">
          <div class="card"><div class="body">
            <div class="fgrid">
              <div><div class="small muted">Where</div><b>${esc(r.location.label)}</b> <span class="mono faint">${esc(r.location.code)}</span><div style="margin-top:4px">${aBadge(r.location.access)}</div></div>
              <div><div class="small muted">Caller</div><b>${esc(r.caller_name || "—")}</b> ${r.caller_phone ? `<a href="tel:${esc(r.caller_phone)}">${esc(r.caller_phone)}</a>` : ""}</div>
              <div><div class="small muted">People</div><b>${r.people_count}</b> ${vChips(r.vulnerability)}</div>
              <div><div class="small muted">Priority reason</div><span class="small">${esc(r.priority_reason)}</span></div>
              ${r.description ? `<div class="full"><div class="small muted">Note</div>${esc(r.description)}</div>` : ""}
              ${r.device_time && r.source === "field" ? `<div class="full small callout">📱 Filed on a phone at ${dmy(r.device_time)}, received by the server ${dmy(r.created_at)}. Both clocks are kept; phone clocks are often wrong.</div>` : ""}
            </div>
            ${r.vulnerable_person ? (r.vulnerable_person.restricted ? `<div class="vp-card small" style="margin-top:10px">🔒 A listed vulnerable person is linked. Your post cannot see the record.</div>` :
              `<div class="vp-card" style="margin-top:10px"><div class="small muted">🔒 Vulnerable-person record (this view is logged)</div><b>${esc(r.vulnerable_person.name)}</b> · ${esc(r.vulnerable_person.category)} · age ${r.vulnerable_person.age ?? "?"} · ${esc(r.vulnerable_person.note)} · <a href="tel:${esc(r.vulnerable_person.contact)}">${esc(r.vulnerable_person.contact)}</a></div>`) : ""}
          </div></div>

          <div class="card"><h2>Tasks <span class="faint small">each task goes to one team</span></h2><div class="body stack">
            ${tasks.length ? tasks.map((t) => taskCard(t, open)).join("") : `<div class="callout warn">No team sent yet. Choose teams below and click <b>Assign selected tasks</b>.</div>`}
            ${cancelled.length ? `<details class="small"><summary class="faint">${cancelled.length} cancelled task(s)</summary>${cancelled.map((t) => `<div class="faint" style="margin-top:4px">${esc(t.ref)} ${esc(t.kind_name)} · ${esc(t.post)} · ${esc(t.note)}</div>`).join("")}</details>` : ""}
          </div></div>

          ${open && isCR() ? `<div class="card"><h2>Send help: choose teams</h2><div class="body">
            ${pendingSugg.length ? `<table class="t" id="suggTable"><thead><tr><th></th><th>Task</th><th>Post</th><th>Resource</th></tr></thead><tbody>
              ${pendingSugg.map((s, i) => `<tr data-i="${i}"><td><input type="checkbox" checked aria-label="Include ${esc(s.name)}"></td>
                <td><b>${esc(s.name)}</b><div class="small hi">${esc(s.name_hi)}</div><div class="small faint">${esc(deptName(s.department))}</div></td>
                <td><select class="in" data-f="post">${postOptions(s.department, s.post)}</select></td>
                <td>${s.resource_group ? `<select class="in" data-f="res"><option value="">— none yet —</option>${s.resources.map((o, j) =>
                  `<option value="${esc(o.code)}" ${j === 0 ? "selected" : ""}>${esc(o.name)}${o.km != null ? ` · ${o.km} km` : ""}${o.verified ? "" : " · unverified"}</option>`).join("")}</select>
                  ${s.resources.length ? "" : `<div class="small" style="color:var(--life)">No free ${esc(s.resource_group.replace("_", " "))} nearby</div>`}` : `<span class="faint small">not needed</span>`}</td></tr>`).join("")}
              </tbody></table>
              <div class="row between" style="margin-top:10px"><span class="small muted">Suggested from the ${esc(P(r.hazard).name)} profile, the vulnerabilities and the access status. Nearest free resource first.</span>
              <button class="btn primary" data-act="assign">Assign selected tasks</button></div>`
              : `<div class="small muted">All suggested tasks are assigned.</div>`}
            <details style="margin-top:12px"><summary class="small"><b>Add another task</b></summary>
              <div class="fgrid" style="margin-top:8px"><div><select class="in" id="xKind">${Object.entries(C().task_kinds).map(([k, v]) => `<option value="${k}">${esc(v.name)}</option>`).join("")}</select></div>
              <div><select class="in" id="xPost">${S.boot.posts.filter((p) => !p.is_control_room).map((p) => `<option value="${p.code}">${esc(p.code)} · ${esc(p.name)}</option>`).join("")}</select></div>
              <div class="full"><input class="in" id="xNote" maxlength="200" placeholder="Instruction for the post (optional)"></div></div>
              <button class="btn" style="margin-top:8px" data-act="addTask">Add task</button></details>
          </div></div>` : ""}
        </div>
        <div class="stack">
          ${r.duplicates.length ? `<div class="card"><h2>⚠ Possible duplicates</h2><div class="body">${r.duplicates.map((d) =>
            `<div class="row between" style="padding:5px 0"><span><a href="#/r/${d.id}"><b>${esc(d.ref)}</b></a> ${esc(d.category_name)} <span class="small faint">${esc(d.why)}</span></span>
            ${isCR() ? `<button class="btn sm" data-act="mergeInto" data-into="${d.id}">Merge into ${esc(d.ref)}</button>` : ""}</div>`).join("")}</div></div>` : ""}
          <div class="card"><h2>History <span class="faint small">from the event log</span></h2><div class="body tl">${r.timeline.map(tlRow).join("")}</div></div>
          <div class="card"><h2>Nearest shelters &amp; facilities</h2><div class="body small">${r.shelters.map((s) =>
            `<div class="row between" style="padding:4px 0"><span>${s.kind === "health_facility" ? "🏥" : "🏫"} ${esc(s.name)} <span class="faint">${s.km ?? "?"} km</span></span>
             <span>${s.kind === "health_facility" ? (s.accessible ? "accessible" : "") : `${s.occupancy}/${s.capacity}`} ${s.access !== "road" ? aBadge(s.access) : ""}</span></div>`).join("")}</div></div>
          ${r.attachments.length ? `<div class="card"><h2>Photos &amp; voice notes</h2><div class="body row">${r.attachments.map((a) => a.kind === "photo" ?
            `<a href="${a.url}" target="_blank"><img src="${a.url}" alt="Field photo" style="height:90px;border-radius:6px"></a>` :
            `<audio controls src="${a.url}"></audio>`).join("")}</div></div>` : ""}
          <div class="card"><h2>Map</h2>${mapSVG({ requests: [r], access: S.state ? S.state.access : [], height: 300 })}</div>
        </div></div>`;
      $("#suggTable") && $("#suggTable").addEventListener("change", () => (S.dirty = true));
    },
  };

  function postOptions(dept, selected) {
    const same = S.boot.posts.filter((p) => p.department === dept);
    const others = S.boot.posts.filter((p) => p.department !== dept && !p.is_control_room);
    const opt = (p) => `<option value="${p.code}" ${p.code === selected ? "selected" : ""}>${esc(p.code)} · ${esc(p.area_name)}</option>`;
    return `<optgroup label="${esc(deptName(dept))}">${same.map(opt).join("")}</optgroup><optgroup label="Other posts">${others.map(opt).join("")}</optgroup>`;
  }

  const RES_ICON = { boat: "🚤", medical_team: "🩺", sdrf_team: "🛟", vehicle: "🚚", water_tanker: "🚰", bonfire_point: "🔥", fire_tender: "🚒" };
  const resIcon = (kind) => RES_ICON[(C().resource_kinds[kind] || {}).group] || "🧰";
  const FLOW = ["assigned", "accepted", "en_route", "reached", "done"];
  function taskCard(t, open, compact = false) {
    const i = FLOW.indexOf(t.status);
    const p = post(t.post);
    return `<div class="taskcard ${t.overdue ? "over" : ""} ${t.conflict ? "clash" : ""}" ${compact ? `data-go="${t.request_id ? "#/r/" + t.request_id : "#/tasks"}"` : ""}>
      <div class="row between"><div><b>${esc(t.ref)} · ${esc(t.kind_name)}</b> ${compact && t.request_ref ? `<span class="faint small">${esc(t.request_ref)}</span>` : ""}
        <div class="small muted">${esc(t.post)} · ${esc(p ? p.name : "")}${t.post_phone ? ` · <a href="tel:${esc(t.post_phone)}">${esc(t.post_phone)}</a>` : ""}</div></div>
        <div class="row">${tBadge(t.status)} ${compact ? pBadge(t.priority) : ""}</div></div>
      <div class="steps">${FLOW.map((s, j) => `<span class="${j <= i ? "on" : ""}"></span>`).join("")}</div>
      ${compact ? "" : `<div class="steps-l"><span>Assigned</span><span>Accepted</span><span>On the way</span><span>Reached</span><span>Done</span></div>`}
      ${t.resource ? `<div class="small" style="margin-top:6px">${resIcon(t.resource.kind)} <b>${esc(t.resource.name)}</b>${t.resource.phone ? ` · <a href="tel:${esc(t.resource.phone)}">${esc(t.resource.phone)}</a>` : ""}</div>` : ""}
      ${t.note ? `<div class="small muted" style="margin-top:4px">“${esc(t.note)}”</div>` : ""}
      ${compact && t.location ? `<div class="small faint">${esc(t.location.label)}</div>` : ""}
      ${t.overdue ? `<div class="small" style="color:var(--life);font-weight:700;margin-top:6px">⏰ ${t.overdue.kind === "not_accepted" ? "Not accepted" : "Not moving"} · ${mins(t.overdue.minutes)} over the limit</div>` : ""}
      ${t.conflict ? `<div class="callout purple small" style="margin-top:8px">⚡ ${esc(t.conflict_note)}
        ${isCR() ? `<div class="row" style="margin-top:6px">Confirm true status: ${FLOW.slice(1).map((s) => `<button class="btn sm" data-act="clash" data-task="${t.id}" data-status="${s}">${TSTATUS[s]}</button>`).join("")}</div>` : ""}</div>` : ""}
      ${!compact && open && isCR() && t.status !== "done" ? `<div class="row" style="margin-top:8px">
        <select class="in" style="width:auto" data-act-change="relay" data-task="${t.id}" aria-label="Record an update received by phone">
          <option value="">Record update received by phone…</option>${FLOW.slice(i + 1).map((s) => `<option value="${s}">${TSTATUS[s]}</option>`).join("")}</select>
        <button class="btn sm" data-act="attach" data-task="${t.id}" data-kind="${t.kind}">${t.resource ? "Change" : "Attach"} resource</button>
        ${t.resource ? `<button class="btn sm" data-act="release" data-task="${t.id}">Release</button>` : ""}
        <button class="btn sm" data-act="reassign" data-task="${t.id}" data-dept="${t.department}">Reassign</button>
        <button class="btn sm ghost" data-act="cancelTask" data-task="${t.id}">Cancel</button></div>` : ""}
    </div>`;
  }

  // Requests list -----------------------------------------------------
  VIEWS.requests = {
    filter: "open",
    async render(main) {
      const d = await api(`/api/requests?status=${this.filter === "all" ? "" : this.filter}`);
      const q = (S.cache.reqQ || "").toLowerCase();
      const rows = d.requests.filter((r) => !q || `${r.ref} ${r.category_name} ${r.location.label} ${r.caller_name} ${r.caller_phone}`.toLowerCase().includes(q));
      main.innerHTML = `<div class="page-head"><div><h1>Requests</h1><div class="sub">Every request from report to resolution.</div></div><div class="grow"></div>
        <input class="in" style="width:260px" id="reqQ" placeholder="Search ref, place, caller, phone" value="${esc(S.cache.reqQ || "")}"></div>
        <div class="tabs">${["open", "resolved", "merged", "all"].map((f) => `<button class="${f === this.filter ? "on" : ""}" data-act="reqFilter" data-f="${f}">${f[0].toUpperCase() + f.slice(1)}</button>`).join("")}</div>
        <div class="card">${requestTable(rows, { showStatus: true })}</div>`;
      $("#reqQ").addEventListener("input", debounce((e) => { S.cache.reqQ = e.target.value; this.render(main).then(() => { const i = $("#reqQ"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }); }, 250));
    },
    async live() { if (!$("#reqQ") || document.activeElement !== $("#reqQ")) await this.render($("#main")); },
  };

  // Tasks board -------------------------------------------------------
  VIEWS.tasks = {
    dept: "",
    async render(main) {
      const d = await api(`/api/tasks?${this.dept ? "department=" + this.dept : ""}`);
      const cols = ["assigned", "accepted", "en_route", "reached", "done"];
      const today = new Date().toDateString();
      main.innerHTML = `<div class="page-head"><div><h1>Team tasks</h1><div class="sub">${isCR() ? "All posts" : "Tasks of " + esc(S.post.code)} · overdue tasks are outlined in red</div></div><div class="grow"></div>
        <select class="in" style="width:240px" id="deptSel"><option value="">All departments</option>${Object.entries(C().departments).map(([k, v]) => `<option value="${k}" ${k === this.dept ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select></div>
        <div class="kanban">${cols.map((c) => {
          let list = d.tasks.filter((t) => t.status === c);
          if (c === "done") list = list.filter((t) => t.done_at && new Date(t.done_at).toDateString() === today).slice(0, 25);
          list.sort((a, b) => (b.overdue ? 1 : 0) - (a.overdue ? 1 : 0));
          return `<div class="kcol"><h3>${TSTATUS[c]} <span>${list.length}</span></h3>${list.map((t) => taskCard(t, false, true)).join("") || `<div class="faint small" style="padding:8px">None</div>`}</div>`;
        }).join("")}</div>`;
      $("#deptSel").addEventListener("change", (e) => { this.dept = e.target.value; this.render(main); });
    },
    async live() { await this.render($("#main")); },
  };

  // Registers ---------------------------------------------------------
  VIEWS.registers = {
    tab: "locations",
    async render(main) {
      const d = await api("/api/registers");
      this.d = d;
      main.innerHTML = `<div class="page-head"><div><h1>Boats, camps & places</h1><div class="sub">Villages and road access, shelters, boats and teams, and vulnerable persons. Changes are events, so every value has a history.</div></div></div>
        <div class="tabs">${[["locations", "Locations & access"], ["shelters", "Shelters & kitchens"], ["resources", "Boats & resources"], ["vulnerable", "🔒 Vulnerable persons"]].map(([k, l]) =>
          `<button class="${this.tab === k ? "on" : ""}" data-act="regTab" data-t="${k}">${l}</button>`).join("")}</div><div id="regBody"></div>`;
      await this[this.tab]($("#regBody"));
    },
    locations(el) {
      const blocks = this.d.locations.filter((l) => l.level === "block");
      const villages = this.d.locations.filter((l) => l.level === "village");
      el.innerHTML = blocks.map((b) => `<div class="card" style="margin-bottom:12px"><h2>${esc(b.name)} <span class="hi">${esc(b.name_hi)}</span> <span class="faint small">block ${esc(b.code)}</span></h2>
        <table class="t"><thead><tr><th>Village</th><th>Panchayat</th><th>Code</th><th>Population</th><th>Access</th><th>Last report</th></tr></thead><tbody>
        ${villages.filter((v) => v.code.startsWith(b.code)).map((v) => `<tr><td><b>${esc(v.name)}</b> <span class="hi">${esc(v.name_hi)}</span>
          <div class="small faint">${this.d.locations.filter((t) => t.parent === v.code).map((t) => esc(t.name)).join(", ")}</div></td>
          <td>${esc(loc(v.parent).name)}</td><td class="mono">${esc(v.code)}</td><td>${v.population.toLocaleString("en-IN")}</td>
          <td>${isCR() || S.post.level !== "department" ? `<select class="in" style="width:auto" data-act-change="access" data-loc="${v.code}">${Object.entries(ACCESS).map(([k, l]) => `<option value="${k}" ${k === v.access ? "selected" : ""}>${l}</option>`).join("")}</select>` : aBadge(v.access)}</td>
          <td class="small">${v.access_updated_at ? `${ago(v.access_updated_at)}<div class="faint">${esc(v.access_updated_by)}</div>` : '<span class="faint">—</span>'}</td></tr>`).join("")}
        </tbody></table></div>`).join("");
    },
    shelters(el) {
      el.innerHTML = `<div class="card"><table class="t"><thead><tr><th>Shelter</th><th>Kind</th><th>Where</th><th>Occupancy</th><th>Kitchen today</th><th>Update</th></tr></thead><tbody>
        ${this.d.shelters.map((s) => {
          const pct = s.capacity ? Math.round((100 * s.occupancy) / s.capacity) : 0;
          return `<tr><td><b>${esc(s.name)}</b><div class="hi small">${esc(s.name_hi)}</div></td>
          <td>${esc(s.kind.replace("_", " "))} ${s.active ? '<span class="badge s-resolved">open</span>' : '<span class="badge s-merged">closed</span>'}</td>
          <td class="small">${esc(s.location_name)}</td>
          <td style="min-width:150px">${s.kind === "health_facility" ? `<span class="small faint">${s.accessible ? "Accessible" : ""} · ${s.capacity} beds</span>` :
            `<div class="row"><b>${s.occupancy}</b><span class="faint">/ ${s.capacity}</span></div><div class="bar ${pct >= 100 ? "full" : pct > 80 ? "high" : ""}"><span style="width:${Math.min(100, pct)}%"></span></div>`}</td>
          <td>${s.has_kitchen ? `<b>${s.meals_today}</b> meals` : '<span class="faint">—</span>'}</td>
          <td>${s.kind === "health_facility" ? "" : `<div class="row"><input class="in" style="width:80px" type="number" min="0" value="${s.occupancy}" id="occ-${s.code}" aria-label="Occupancy">
            <button class="btn sm" data-act="occ" data-s="${s.code}">Set</button>
            ${s.has_kitchen ? `<button class="btn sm" data-act="meals" data-s="${s.code}">+ Meals</button>` : ""}
            <button class="btn sm ghost" data-act="shelterToggle" data-s="${s.code}" data-on="${s.active ? 0 : 1}">${s.active ? "Close" : "Open"}</button></div>`}</td></tr>`;
        }).join("")}</tbody></table></div>`;
    },
    resources(el) {
      const groups = {};
      for (const r of this.d.resources) (groups[r.kind] = groups[r.kind] || []).push(r);
      el.innerHTML = Object.entries(groups).map(([k, list]) => {
        const kind = C().resource_kinds[k] || { name: k };
        const out = list.filter((r) => r.status === "assigned").length;
        return `<div class="card" style="margin-bottom:12px"><h2>${esc(kind.name)} <span class="hi">${esc(kind.name_hi || "")}</span> <span class="faint small">${kind.stock ? "stock" : `${out} of ${list.length} deployed`}</span></h2>
        <table class="t"><thead><tr><th>Resource</th><th>Owner</th><th>Base</th><th>Operator</th><th>Status</th><th></th></tr></thead><tbody>
        ${list.map((r) => `<tr><td><b>${esc(r.name)}</b> <span class="mono faint">${esc(r.code)}</span>${kind.stock ? `<div class="small">Quantity ${r.quantity}</div>` : ""}</td>
          <td class="small">${esc(r.owner)} ${r.verified ? '<span class="badge s-resolved">verified</span>' : '<span class="badge p-urgent">unverified</span>'}</td>
          <td class="small">${esc(r.location_name)}<div class="faint">${esc(r.home_post || "")}</div></td>
          <td class="small">${esc(r.operator)} ${r.phone ? `<a href="tel:${esc(r.phone)}">${esc(r.phone)}</a>` : ""}</td>
          <td>${r.status === "assigned" ? `<span class="badge t-en_route">on ${r.task_request_id ? `<a href="#/r/${r.task_request_id}">${esc(r.task)}</a>` : esc(r.task)}</span>` : r.status === "out_of_service" ? '<span class="badge p-life_threatening">out of service</span>' : '<span class="badge s-resolved">available</span>'}</td>
          <td>${isCR() ? `<div class="row">${r.status !== "assigned" ? `<button class="btn sm" data-act="resStatus" data-r="${r.code}" data-s="${r.status === "out_of_service" ? "available" : "out_of_service"}">${r.status === "out_of_service" ? "Back in service" : "Out of service"}</button>` : ""}
            ${r.verified ? "" : `<button class="btn sm" data-act="resVerify" data-r="${r.code}">Mark verified</button>`}</div>` : ""}</td></tr>`).join("")}
        </tbody></table></div>`;
      }).join("");
    },
    async vulnerable(el) {
      try {
        const d = await api("/api/vulnerable?context=register");
        el.innerHTML = `<div class="callout small" style="margin-bottom:12px">🔒 Sensitive health data. Minimum fields only, visible to the control room and the health department's own block, and to a post holding a task for the person. <b>This view was logged against ${esc(S.post.code)}.</b></div>
        <div class="grid g-main"><div class="card"><table class="t"><thead><tr><th>Person</th><th>Category</th><th>Where</th><th>Note</th><th>Contact</th></tr></thead><tbody>
        ${d.people.map((p) => `<tr><td><b>${esc(p.name)}</b> <span class="faint small">${p.age ?? ""}</span><div class="mono faint">${esc(p.code)}</div></td><td>${vChips([p.category])}</td>
          <td class="small">${esc(p.location.label)}</td><td class="small">${esc(p.note)}</td><td class="small">${esc(p.contact)}</td></tr>`).join("")}</tbody></table></div>
        <div class="card"><h2>Access log</h2><div class="body small">${d.view_log.map((l) => `<div class="row between" style="padding:3px 0"><span><b>${esc(l.post)}</b> viewed ${esc(l.person)} <span class="faint">(${esc(l.context)})</span></span><span class="faint">${ago(l.at)}</span></div>`).join("")}</div></div></div>`;
      } catch (e) { el.innerHTML = `<div class="callout bad">🔒 ${esc(e.message)}</div>`; }
    },
  };

  // Preparedness ------------------------------------------------------
  VIEWS.prepare = {
    async render(main) {
      const hz = S.cache.prepHz || S.boot.active_hazard;
      const d = await api(`/api/checklist?hazard=${hz}`);
      const done = d.items.filter((i) => i.done).length;
      const groups = {};
      for (const i of d.items) (groups[i.text] = groups[i.text] || []).push(i);
      main.innerHTML = `<div class="page-head"><div><h1>Before-flood checklist</h1><div class="sub">Each item has an owner post and a due date. ${done} of ${d.items.length} done.</div></div><div class="grow"></div>
        <select class="in" style="width:220px" id="prepHz">${Object.values(S.boot.profiles.profiles).map((p) => `<option value="${p.code}" ${p.code === hz ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></div>
        <div class="progress" style="margin-bottom:16px"><span style="width:${d.items.length ? (100 * done) / d.items.length : 0}%"></span></div>
        ${Object.entries(groups).map(([text, items]) => `<div class="card" style="margin-bottom:12px"><h2>${esc(text)}</h2><div class="body">
          <div class="hi small" style="margin-bottom:8px">${esc(items[0].text_hi)}</div><div class="row">${items.map((i) =>
            `<label class="toggle ${i.done ? "on" : ""}" style="${i.overdue ? "border-color:#fca5a5" : ""}" title="Due ${esc(i.due_date)}${i.done ? ` · done by ${esc(i.done_by)}` : ""}">
              <input type="checkbox" ${i.done ? "checked" : ""} ${isCR() || i.owner === S.post.code ? "" : "disabled"} data-act-change="check" data-item="${i.code}"> ${esc(i.owner)}${i.overdue ? " ⏰" : ""}</label>`).join("")}</div></div></div>`).join("") || `<div class="empty">No checklist for this profile.</div>`}`;
      $("#prepHz").addEventListener("change", (e) => { S.cache.prepHz = e.target.value; this.render(main); });
    },
  };

  // Situation report --------------------------------------------------
  VIEWS.sitrep = {
    async render(main) {
      const s = await api("/api/sitrep");
      main.innerHTML = `<div class="page-head"><div><h1>Daily report</h1><div class="sub">Generated from operational data at ${hhmm(s.generated_at)}. No separate reporting work.</div></div><div class="grow"></div>
        <a class="btn primary" href="/print/sitrep" target="_blank" rel="noopener">🖨 Print / save PDF</a></div>
        <div class="kpis">
          <div class="card kpi"><div class="v">${s.requests.received}</div><div class="l">Requests received today</div></div>
          <div class="card kpi"><div class="v">${s.requests.resolved}</div><div class="l">Closed with confirmation</div></div>
          <div class="card kpi"><div class="v">${s.requests.people_assisted}</div><div class="l">People assisted</div></div>
          <div class="card kpi"><div class="v">${s.boats.deployed} / ${s.boats.total}</div><div class="l">Boats deployed (${s.boats.government} govt, ${s.boats.private} private)</div></div>
          <div class="card kpi"><div class="v">${s.camps.active}</div><div class="l">Relief camps · ${s.camps.occupancy} people</div></div>
          <div class="card kpi"><div class="v">${s.kitchens.running}</div><div class="l">Community kitchens · ${s.kitchens.meals} meals</div></div>
          <div class="card kpi"><div class="v">${s.cold_wave.bonfires_lit} / ${s.cold_wave.bonfires_planned}</div><div class="l">Bonfires lit today</div></div>
          <div class="card kpi"><div class="v">${s.cold_wave.night_shelter_occupancy}</div><div class="l">In ${s.cold_wave.night_shelters_open} night shelters</div></div>
        </div>
        <div class="card" style="margin-bottom:16px"><h2>By block</h2><table class="t"><thead><tr><th>Block</th><th>Received</th><th>Closed</th><th>Open</th><th>Cut off</th><th>Boat only</th><th>Camps</th><th>In camps</th><th>Meals</th><th>Boats out</th></tr></thead><tbody>
          ${s.blocks.map((b) => `<tr><td><b>${esc(b.name)}</b> <span class="hi">${esc(b.name_hi)}</span></td><td>${b.received}</td><td>${b.resolved}</td><td>${b.open}</td><td>${b.cut_off}</td><td>${b.boat_only}</td><td>${b.camps}</td><td>${b.occupancy}</td><td>${b.meals}</td><td>${b.boats_out}</td></tr>`).join("")}
        </tbody></table></div>
        <div class="grid g2"><div class="card"><h2>Open by priority</h2><div class="body">${Object.entries(s.requests.open_by_priority).map(([p, n]) => `<div class="row between" style="padding:4px 0">${pBadge(p)}<b>${n}</b></div>`).join("")}
          <div class="row between" style="padding:4px 0"><span>Tasks overdue now</span><b>${s.tasks_overdue}</b></div></div></div>
          <div class="card"><h2>Restoration: damage reports</h2><div class="body">${Object.entries(s.damage).map(([k, v]) => `<div class="row between" style="padding:4px 0"><span>${esc(k)}</span><span>${v.reported} reported · ${v.closed} closed</span></div>`).join("") || '<span class="faint">None</span>'}</div></div>
          <div class="card"><h2>Villages cut off</h2><div class="body small">${s.access.cut_off.map((v) => `<div>${esc(v.label)}</div>`).join("") || '<span class="faint">None</span>'}</div></div>
          <div class="card"><h2>Villages reachable by boat only</h2><div class="body small">${s.access.boat_only.map((v) => `<div>${esc(v.label)}</div>`).join("") || '<span class="faint">None</span>'}</div></div></div>`;
    },
  };

  // Handover ----------------------------------------------------------
  VIEWS.handover = {
    async render(main) {
      const d = await api("/api/handover");
      const byPost = {};
      for (const t of d.tasks) (byPost[t.post] = byPost[t.post] || []).push(t);
      main.innerHTML = `<div class="page-head"><div><h1>Shift handover</h1><div class="sub">Every open item, so nothing is lost when the shift changes. ${d.last ? `Last handover ${ago(d.last.server_time)} by ${esc(d.last.post)}.` : ""}</div></div><div class="grow"></div>
        <a class="btn" href="/print/pending" target="_blank" rel="noopener">🖨 Print pending list</a></div>
        <div class="grid g-main"><div class="stack">
          <div class="card"><h2>${d.requests.length} open requests</h2>${requestTable(d.requests)}</div>
          <div class="card"><h2>${d.tasks.length} open tasks by post</h2><div class="body">${Object.entries(byPost).map(([p, ts]) => `<div style="margin-bottom:10px"><b>${esc(p)}</b> <span class="faint small">${esc((post(p) || {}).name || "")}</span>
            ${ts.map((t) => `<div class="small row" style="padding:2px 0 2px 12px">${tBadge(t.status)} ${esc(t.ref)} ${esc(t.kind_name)} · ${esc(t.request_ref || "daily")} ${t.overdue ? '<span class="badge p-life_threatening">overdue</span>' : ""}</div>`).join("")}</div>`).join("")}</div></div>
        </div><div class="stack">
          <div class="card"><h2>Needs attention</h2>${d.attention.map(attRow).join("") || '<div class="empty">Nothing overdue.</div>'}</div>
          <div class="card"><h2>Hand over</h2><div class="body stack">
            <textarea class="in" id="hoNote" maxlength="500" placeholder="River levels, promises made to callers, anything the next shift must know"></textarea>
            <button class="btn primary" data-act="handover" data-n="${d.requests.length + d.tasks.length}">Acknowledge handover of ${d.requests.length} requests and ${d.tasks.length} tasks</button>
            <div class="callout small"><b>Paper fallback.</b> Print the pending list every
              <select id="autoPrint" class="in" style="width:auto;display:inline-block"><option value="0">never</option><option value="1">1 hour</option><option value="2">2 hours</option><option value="4">4 hours</option></select>
              while this console is open. If power or network fail, the last printout keeps the room working.</div></div></div>
        </div></div>`;
      const sel = $("#autoPrint");
      sel.value = localStorage.getItem("autoPrintHours") || "0";
      sel.addEventListener("change", () => { localStorage.setItem("autoPrintHours", sel.value); scheduleAutoPrint(); toast(sel.value === "0" ? "Auto print off" : `Pending list prints every ${sel.value} h`); });
    },
  };

  function scheduleAutoPrint() {
    clearInterval(S.cache.autoPrint);
    const h = +localStorage.getItem("autoPrintHours") || 0;
    if (h) S.cache.autoPrint = setInterval(() => window.open("/print/pending?auto=1", "_blank"), h * 3600 * 1000);
  }

  // SMS ---------------------------------------------------------------
  VIEWS.sms = {
    async render(main) {
      const d = await api("/api/sms");
      const prof = P(S.boot.active_hazard);
      main.innerHTML = `<div class="page-head"><div><h1>SMS messages</h1><div class="sub">SMS often gets through when data does not. Messages from the gateway land here and in the event log.</div></div></div>
        <div class="grid g-main"><div class="card"><h2>Inbox</h2><table class="t"><thead><tr><th>Received</th><th>From</th><th>Message</th><th>Result</th></tr></thead><tbody>
          ${d.messages.map((m) => `<tr><td class="small nowrap">${dmy(m.at)}<div class="faint">${esc(m.via)}</div></td><td class="small">${esc(m.sender)}</td><td class="mono">${esc(m.body)}</td>
            <td class="small">${m.ok ? "✅" : "❌"} ${esc(m.result)} ${m.request_id ? `<a href="#/r/${m.request_id}">open</a>` : ""}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">No SMS yet.</td></tr>`}</tbody></table></div>
        <div class="stack"><div class="card"><h2>Log an SMS received on the control room phone</h2><div class="body stack">
          <div class="small muted">No gateway yet? Phones compose the standard SMS to the control room number; paste it here.</div>
          <input class="in" id="smsFrom" placeholder="Sender number" inputmode="tel">
          <input class="in mono" id="smsBody" placeholder="KHG 7101 S 4 P">
          <button class="btn primary" data-act="smsLog" ${isCR() ? "" : "disabled"}>Parse and log</button></div></div>
          <div class="card"><h2>Format</h2><div class="body small stack">
            <div><span class="mono"><b>KHG &lt;place code&gt; &lt;category&gt; [people] [vulnerable]</b></span><br>New request. e.g. <span class="mono">KHG 7101 S 4 P</span> = stranded at Telihar, 4 people, a pregnant woman.</div>
            <div><span class="mono"><b>KHG D &lt;task&gt; [B|F]</b></span><br>Task done; B = beneficiary confirmed, F = field officer confirmed.</div>
            <div><span class="mono"><b>KHG A &lt;place code&gt; R|B|C</b></span><br>Access: by road, boat only, cut off.</div>
            <div><b>${esc(prof.name)} categories:</b> ${prof.categories.map((c) => `<span class="mono">${c.sms}</span> ${esc(c.name)}`).join(" · ")}</div>
            <div><b>Vulnerable:</b> ${Object.values(C().vulnerability).map((v) => `<span class="mono">${v.sms}</span> ${esc(v.name)}`).join(" · ")}</div></div></div></div></div>`;
    },
    async live() { if (document.activeElement && document.activeElement.id && document.activeElement.id.startsWith("sms")) return; await this.render($("#main")); },
  };

  // Event log ---------------------------------------------------------
  VIEWS.log = {
    async render(main) {
      const f = S.cache.logF || {};
      const d = await api(`/api/events/log?limit=200&type=${f.type || ""}&source=${f.source || ""}`);
      main.innerHTML = `<div class="page-head"><div><h1>Full history</h1><div class="sub">${d.total} events, appended and never overwritten. Every screen is computed from this log.</div></div><div class="grow"></div>
        ${isCR() ? `<button class="btn" data-act="rebuild">♻ Rebuild every screen from the log</button>` : ""}</div>
        <div id="rebuildOut"></div>
        <div class="row" style="margin-bottom:12px"><select class="in" style="width:200px" id="logType"><option value="">All types</option>${["request.", "task.", "location.", "shelter.", "resource.", "checklist.", "handover.", "profile."].map((t) => `<option ${f.type === t ? "selected" : ""}>${t}</option>`).join("")}</select>
          <select class="in" style="width:200px" id="logSource"><option value="">All sources</option>${["console", "field", "sms", "drill", "system"].map((s) => `<option ${f.source === s ? "selected" : ""}>${s}</option>`).join("")}</select></div>
        <div class="card" style="overflow-x:auto"><table class="t"><thead><tr><th>#</th><th>Server time</th><th>Phone time</th><th>Source</th><th>Post</th><th>Event</th><th>Detail</th><th>Event id</th></tr></thead><tbody>
          ${d.events.map((e) => `<tr><td class="mono">${e.seq}</td><td class="small nowrap">${dmy(e.server_time)}</td><td class="small nowrap">${e.device_time ? dmy(e.device_time) : '<span class="faint">—</span>'}${e.device_seq ? `<div class="faint mono">seq ${e.device_seq}</div>` : ""}</td>
            <td class="small">${SOURCE[e.source] || e.source}</td><td class="small">${esc(e.post || "")}</td><td><b>${esc(e.label)}</b><div class="mono faint">${esc(e.type)}</div></td><td class="small">${esc(e.text)}</td><td class="mono faint">${esc(e.id.slice(0, 8))}</td></tr>`).join("")}
        </tbody></table></div>`;
      const upd = () => { S.cache.logF = { type: $("#logType").value, source: $("#logSource").value }; this.render(main); };
      $("#logType").addEventListener("change", upd); $("#logSource").addEventListener("change", upd);
    },
  };

  // Drill -------------------------------------------------------------
  VIEWS.drill = {
    async render(main) {
      const d = await api("/api/drill").catch((e) => ({ error: e.message }));
      if (d.error) { main.innerHTML = `<div class="callout bad">${esc(d.error)}</div>`; return; }
      const pct = Math.min(100, (100 * d.minute) / d.end_minute);
      main.innerHTML = `<div class="page-head"><div><h1>Practice drill: replay a flood day</h1><div class="sub">Scripted requests arrive on a compressed clock from callers, field phones and SMS. The control room handles them for real; simulated field teams move the tasks you assign.</div></div></div>
        <div class="grid g-main"><div class="stack">
          <div class="card"><div class="body stack">
            <div class="row between"><b>${d.running ? "▶ Drill running" : "Drill stopped"}</b><span class="small muted">scripted minute ${d.minute} of ${d.end_minute} · ${d.fired}/${d.total} steps fired</span></div>
            <div class="progress"><span style="width:${pct}%"></span></div>
            <div class="row">${d.running ? `<button class="btn danger" data-act="drillStop">■ Stop drill</button>` :
              `<label class="small">Speed <select class="in" id="drillSpeed" style="width:auto;display:inline-block"><option value="1">1 s per scripted minute (fast demo)</option><option value="3" selected>3 s per minute</option><option value="10">10 s per minute</option><option value="60">real time</option></select></label>
               <button class="btn primary" data-act="drillStart">▶ Start drill</button>`}</div>
            <div class="small muted">Score the drill on the Results screen: time to first task, share closed with confirmation, operator call time.</div></div></div>
          <div class="card"><h2>Script</h2><table class="t"><tbody>${d.script.map((s, i) => `<tr style="${i < d.fired ? "opacity:.45" : ""}"><td class="mono">+${s.minute}′</td><td>${esc(s.kind)}</td><td class="small">${esc(s.text)}</td><td>${i < d.fired ? "✓" : ""}</td></tr>`).join("")}</tbody></table></div>
        </div><div class="card"><h2>Drill log</h2><div class="body tl">${[...d.log].reverse().map((l) => `<div class="e drill"><div>${esc(l.text)}</div><div class="meta">minute ${l.minute} · ${hhmm(l.at)}</div></div>`).join("") || '<div class="faint">Not started.</div>'}</div></div></div>`;
      clearTimeout(S.cache.drillT);
      if (d.running) S.cache.drillT = setTimeout(() => { if (S.route === "drill") { refreshState(); this.render(main); } }, 2000);
    },
  };

  // Metrics -----------------------------------------------------------
  VIEWS.metrics = {
    async render(main) {
      const m = await api("/api/metrics");
      const card = (title, v, sub, target) => `<div class="card metric"><div class="body"><div class="small muted">${title}</div><div class="v">${v ?? "—"}</div><div class="small">${sub}</div>${target ? `<div class="target">Target: ${target}</div>` : ""}</div></div>`;
      main.innerHTML = `<div class="page-head"><div><h1>Results: how the district can judge the system</h1><div class="sub">The five measures from the proposal, computed live from the event log.</div></div></div>
        <div class="grid g3" style="margin-bottom:16px">
          ${card("Time from logging to first task assigned", m.time_to_first_task.median_min != null ? `${m.time_to_first_task.median_min} min` : null, `median of ${m.time_to_first_task.n} requests · 90th percentile ${m.time_to_first_task.p90_min ?? "—"} min`, "within the profile's assign limit (5 min for life-threatening)")}
          ${card("Requests closed with a confirmed resolution", m.confirmed_resolution.share != null ? `${m.confirmed_resolution.share}%` : null, `${m.confirmed_resolution.confirmed} confirmed of ${m.confirmed_resolution.total} requests (every closure needs a confirmation)`)}
          ${card("Offline updates that synced correctly", m.sync.integrity != null ? `${m.sync.integrity}%` : null, "unique events received ÷ highest sequence number sent, per phone", "100% on weak signal")}
          ${card("Operator time to log a call", m.intake.median_s != null ? `${m.intake.median_s} s` : null, `median · ${m.intake.share_under_60 ?? "—"}% of ${m.intake.n} calls under 60 s`, "under 60 seconds")}
          ${card("Field app size", `${Math.round(m.field_app_bytes / 1024)} KB`, "whole offline app incl. Hindi strings, before gzip", "small install on budget phones")}
          ${card("Battery", m.sync.devices.filter((d) => d.battery != null).length ? `${Math.round(100 * Math.min(...m.sync.devices.filter((d) => d.battery != null).map((d) => d.battery)))}%` : null, "lowest battery last reported by a field phone", "a full working day on one charge")}
        </div>
        <div class="card"><h2>Sync health per phone</h2><table class="t"><thead><tr><th>Device</th><th>Post</th><th>Events received</th><th>Highest seq</th><th>Integrity</th><th>Resends safely ignored</th><th>Failed attempts reported</th><th>Last seen</th></tr></thead><tbody>
          ${m.sync.devices.map((d) => `<tr><td>${esc(d.label || d.device_id.slice(0, 8))} ${d.revoked ? '<span class="badge p-life_threatening">revoked</span>' : ""}</td><td>${esc(d.post)}</td><td>${d.events}</td><td>${d.max_seq}</td>
            <td>${d.integrity != null ? `<b style="color:${d.integrity === 100 ? "var(--ok)" : "var(--life)"}">${d.integrity}%</b>` : "—"}</td><td>${d.resends_ignored}</td><td>${d.failed_attempts}</td><td class="small">${ago(d.last_seen)}${d.battery != null ? ` · 🔋 ${Math.round(d.battery * 100)}%` : ""}</td></tr>`).join("")}</tbody></table></div>`;
    },
    async live() { await this.render($("#main")); },
  };

  // Admin -------------------------------------------------------------
  VIEWS.admin = {
    async render(main) {
      const d = await api("/api/devices");
      main.innerHTML = `<div class="page-head"><div><h1>Phones & settings</h1><div class="sub">Accounts belong to posts. Phones are registered and can be revoked if lost.</div></div></div>
        <div class="card" style="margin-bottom:16px"><h2>Registered phones</h2><table class="t"><thead><tr><th>Device</th><th>Post</th><th>Registered</th><th>Last sync</th><th>Battery</th><th>Phone</th><th></th></tr></thead><tbody>
          ${d.devices.map((x) => `<tr><td><b>${esc(x.label || "Unnamed phone")}</b><div class="mono faint">${esc(x.device_id)}</div></td><td>${esc(x.post)}</td><td class="small">${dmy(x.registered_at)}</td><td class="small">${ago(x.last_seen)}</td>
            <td>${x.battery != null ? Math.round(x.battery * 100) + "%" : "—"}</td><td class="small">${esc(Object.entries(x.diagnostics || {}).slice(0, 4).map(([k, v]) => `${k}: ${v}`).join(" · "))}</td>
            <td>${isCR() ? `<button class="btn sm ${x.revoked ? "" : "danger"}" data-act="revoke" data-d="${esc(x.device_id)}">${x.revoked ? "Restore" : "Revoke"}</button>` : ""}</td></tr>`).join("")}</tbody></table></div>
        <div class="card" style="margin-bottom:16px"><h2>Hazard profiles <span class="faint small">a new disaster is a new profile, not new code</span></h2><div class="body grid g3">
          ${Object.values(S.boot.profiles.profiles).map((p) => `<div class="card"><div class="body stack">
            <div class="row between"><b>${esc(p.name)} <span class="hi">${esc(p.name_hi)}</span></b><span class="badge ${p.status === "full" ? "s-resolved" : p.status === "pilot" ? "s-in_progress" : "s-merged"}">${esc(p.status)}</span></div>
            <div class="small muted">${esc(p.season)}</div>
            <div class="small"><b>${p.categories.length} categories:</b> ${p.categories.map((c) => esc(c.name)).join(", ")}</div>
            <div class="small"><b>Resources:</b> ${p.resource_kinds.map((k) => esc((C().resource_kinds[k] || {}).name || k)).join(", ")}</div>
            <div class="small"><b>Time limits (accept / move):</b> ${Object.entries(p.sla_minutes).map(([k, v]) => `${esc(prName(k))} ${v.accept}/${v.move} min`).join(" · ")}</div>
            ${p.daily_tasks ? `<div class="small"><b>Daily tasks:</b> ${p.daily_tasks.map((t) => esc((C().task_kinds[t.kind] || {}).name)).join(", ")}</div>` : ""}
            <div class="row">${p.code === S.boot.active_hazard ? '<span class="badge s-resolved">active</span>' : isCR() ? `<button class="btn sm" data-act="activate" data-h="${p.code}">Activate</button>` : ""}
              ${p.daily_tasks && isCR() ? `<button class="btn sm" data-act="daily">Create today's daily tasks</button>` : ""}</div></div></div>`).join("")}</div></div>
        <div class="card"><h2>Posts in the alert chain</h2><table class="t"><thead><tr><th>Post</th><th>Level</th><th>Department</th><th>Area</th><th>Phone</th></tr></thead><tbody>
          ${S.boot.posts.map((p) => `<tr><td><b>${esc(p.code)}</b> ${esc(p.name)} <span class="hi small">${esc(p.name_hi)}</span></td><td>${esc(p.level.replace("_", " "))}</td><td class="small">${esc(deptName(p.department))}</td><td class="small">${esc(p.area_name)}</td><td class="small">${esc(p.phone)}</td></tr>`).join("")}</tbody></table></div>`;
    },
  };

  // ------------------------------------------------------------ actions
  const ACTIONS = {
    showGuide() { localStorage.removeItem("guideHidden"); if (location.hash === "#/" || !location.hash) route(); else location.hash = "#/"; },
    toAttention() { const el = $("#attn"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); },
    hideGuide() { localStorage.setItem("guideHidden", "1"); const g = $("#guide"); if (g) g.remove(); },
    async logout() { await api("/api/logout", { method: "POST" }).catch(() => {}); S.post = null; renderLogin(); },
    reqFilter(el) { VIEWS.requests.filter = el.dataset.f; VIEWS.requests.render($("#main")); },
    regTab(el) { VIEWS.registers.tab = el.dataset.t; VIEWS.registers.render($("#main")); },
    verify() {
      const r = VIEWS.r.r;
      modal(`Mark ${r.ref} as checked`, `<p>How did you confirm this report is real?</p><label class="row"><input type="radio" name="m" value="call_back" checked> Called the caller back</label>
        <label class="row"><input type="radio" name="m" value="field"> Confirmed by the nearest field post</label>`,
        { okText: "Mark as checked", onOk: (bg) => send([ev("request.verified", { request_id: r.id, method: $("input[name=m]:checked", bg).value })], "Verified").then(() => VIEWS.r.render($("#main"), r.id)) });
    },
    priority() {
      const r = VIEWS.r.r;
      modal(`Priority of ${r.ref}`, `<label class="f">Priority</label><select class="in" id="np">${Object.keys(C().priorities).map((p) => `<option value="${p}" ${p === r.priority ? "selected" : ""}>${esc(prName(p))}</option>`).join("")}</select>
        <label class="f" style="margin-top:10px">Reason</label><input class="in" id="nr" maxlength="120" placeholder="Why the change">`,
        { onOk: (bg) => { const why = $("#nr", bg).value.trim(); if (!why) { toast("Give a reason", true); return false; }
          return send([ev("request.priority_set", { request_id: r.id, priority: $("#np", bg).value, reason: why })], "Priority changed").then(() => VIEWS.r.render($("#main"), r.id)); } });
    },
    merge() {
      const r = VIEWS.r.r;
      const opts = (S.state.requests || []).filter((x) => x.id !== r.id);
      modal(`Merge ${r.ref} into another request`, `<p class="small muted">Use when two callers report the same emergency. ${r.ref} closes as merged; its people and vulnerabilities move to the other request.</p>
        <select class="in" id="into">${opts.map((x) => `<option value="${x.id}">${esc(x.ref)} · ${esc(x.category_name)} · ${esc(x.location.name)}</option>`).join("")}</select>`,
        { okText: "Merge", onOk: (bg) => send([ev("request.merged", { request_id: r.id, into: $("#into", bg).value })], "Merged").then(() => VIEWS.r.render($("#main"), r.id)) });
    },
    mergeInto(el) {
      const r = VIEWS.r.r;
      send([ev("request.merged", { request_id: r.id, into: el.dataset.into })], "Merged").then(() => VIEWS.r.render($("#main"), r.id));
    },
    resolve() {
      const r = VIEWS.r.r;
      const open = r.tasks.filter((t) => !["done", "cancelled"].includes(t.status));
      modal(`Close ${r.ref}`, `<p>A request closes only when someone confirms that help arrived.</p>
        ${open.length ? `<div class="callout warn small" style="margin-bottom:10px">${open.length} task(s) still open. They will be closed with the request.</div>` : ""}
        <label class="f">Who confirmed?</label><label class="row"><input type="radio" name="cb" value="beneficiary" checked> The beneficiary (call back)</label>
        <label class="row"><input type="radio" name="cb" value="field_officer"> The field officer on the spot</label>
        <label class="f" style="margin-top:10px">Name</label><input class="in" id="cbn" maxlength="80" placeholder="Name of the person confirming">`,
        { okText: "Close: help received", onOk: (bg) => { const name = $("#cbn", bg).value.trim(); if (!name) { toast("Name the person who confirmed", true); return false; }
          return send([ev("request.resolved", { request_id: r.id, confirmed_by: $("input[name=cb]:checked", bg).value, name })], `${r.ref} closed`).then(() => VIEWS.r.render($("#main"), r.id)); } });
    },
    reopen() {
      const r = VIEWS.r.r;
      send([ev("request.reopened", { request_id: r.id })], "Reopened").then(() => VIEWS.r.render($("#main"), r.id));
    },
    async assign() {
      const r = VIEWS.r.r;
      const sugg = r.suggestions.filter((s) => !s.already);
      const events = [];
      $$("#suggTable tbody tr").forEach((tr) => {
        if (!$("input[type=checkbox]", tr).checked) return;
        const s = sugg[+tr.dataset.i];
        const res = $("[data-f=res]", tr);
        events.push(ev("task.created", { task_id: uuid(), request_id: r.id, kind: s.kind, post: $("[data-f=post]", tr).value, resource: res && res.value ? res.value : null }));
      });
      if (!events.length) return toast("Select at least one task", true);
      await send(events, `${events.length} task(s) assigned`);
      S.dirty = false;
      VIEWS.r.render($("#main"), r.id);
    },
    async addTask() {
      const r = VIEWS.r.r;
      await send([ev("task.created", { task_id: uuid(), request_id: r.id, kind: $("#xKind").value, post: $("#xPost").value, note: $("#xNote").value.trim() })], "Task added");
      VIEWS.r.render($("#main"), r.id);
    },
    async clash(el) {
      await send([ev("task.conflict_resolved", { task_id: el.dataset.task, status: el.dataset.status })], "Clash resolved");
      rerender();
    },
    async attach(el) {
      const group = (C().task_kinds[el.dataset.kind] || {}).resource;
      const regs = await api("/api/registers");
      const kinds = Object.entries(C().resource_kinds).filter(([, v]) => !group || v.group === group).map(([k]) => k);
      const avail = regs.resources.filter((x) => kinds.includes(x.kind) && x.status === "available");
      modal("Attach a resource", avail.length ? `<select class="in" id="resSel">${avail.map((x) => `<option value="${x.code}">${esc(x.name)} · ${esc(x.location_name)}${x.verified ? "" : " · unverified"}</option>`).join("")}</select>`
        : `<div class="callout bad">No free ${esc(group || "resource")} right now. Release one from a closed task or bring a private boat into the register.</div>`,
        { okText: "Attach", onOk: async (bg) => { if (!avail.length) return true; await send([ev("task.resource_attached", { task_id: el.dataset.task, resource: $("#resSel", bg).value })], "Resource attached"); rerender(); } });
    },
    async release(el) { await send([ev("task.resource_released", { task_id: el.dataset.task })], "Resource released"); rerender(); },
    reassign(el) {
      modal("Reassign task", `<select class="in" id="rp">${postOptions(el.dataset.dept, "")}</select><p class="small muted">The new post's time limit to accept starts now.</p>`,
        { okText: "Reassign", onOk: async (bg) => { await send([ev("task.reassigned", { task_id: el.dataset.task, post: $("#rp", bg).value })], "Reassigned"); rerender(); } });
    },
    cancelTask(el) {
      modal("Cancel task", `<label class="f">Reason</label><input class="in" id="cr" maxlength="120" placeholder="e.g. family self-evacuated">`,
        { okText: "Cancel task", danger: true, onOk: async (bg) => { await send([ev("task.cancelled", { task_id: el.dataset.task, reason: $("#cr", bg).value.trim() || "cancelled by control room" })], "Task cancelled"); rerender(); } });
    },
    async occ(el) {
      const v = +$(`#occ-${el.dataset.s}`).value;
      await send([ev("shelter.status", { shelter: el.dataset.s, occupancy: v })], "Occupancy updated");
      VIEWS.registers.render($("#main"));
    },
    meals(el) {
      modal("Community kitchen meals", `<label class="f">Meals served (added to today's total)</label><input class="in" id="mm" type="number" min="1" value="100">`,
        { okText: "Add", onOk: async (bg) => { await send([ev("shelter.meals", { shelter: el.dataset.s, meals: +$("#mm", bg).value, date: new Date().toISOString().slice(0, 10) })], "Meals recorded"); VIEWS.registers.render($("#main")); } });
    },
    async shelterToggle(el) { await send([ev("shelter.status", { shelter: el.dataset.s, active: el.dataset.on === "1" })]); VIEWS.registers.render($("#main")); },
    async resStatus(el) { await send([ev("resource.status", { resource: el.dataset.r, status: el.dataset.s })], "Resource updated"); VIEWS.registers.render($("#main")); },
    async resVerify(el) { await send([ev("resource.status", { resource: el.dataset.r, status: "available", verified: true })], "Marked verified"); VIEWS.registers.render($("#main")); },
    async handover(el) {
      await send([ev("handover.acknowledged", { note: $("#hoNote").value.trim(), open_count: +el.dataset.n })], "Handover recorded");
      VIEWS.handover.render($("#main"));
    },
    async smsLog() {
      const body = $("#smsBody").value.trim();
      if (!body) return toast("Paste the SMS text", true);
      try {
        const r = await api("/api/sms", { method: "POST", body: { from: $("#smsFrom").value.trim() || "unknown", body } });
        toast(r.result, !r.ok);
        await refreshState(); VIEWS.sms.render($("#main"));
      } catch (e) { toast(e.message, true); }
    },
    async rebuild() {
      const out = $("#rebuildOut");
      out.innerHTML = `<div class="callout">Replaying…</div>`;
      try {
        const r = await api("/api/rebuild", { method: "POST" });
        out.innerHTML = `<div class="callout ${r.identical ? "ok" : "warn"}" style="margin-bottom:12px">Discarded every computed table and replayed <b>${r.replayed}</b> events in ${r.ms} ms. ${r.identical ? "The dashboard is identical: status lives in the log, not in mutable rows." : "Figures changed after replay; check recent events."}</div>`;
      } catch (e) { out.innerHTML = `<div class="callout bad">${esc(e.message)}</div>`; }
    },
    async drillStart() {
      await api("/api/drill/start", { method: "POST", body: { seconds_per_minute: +$("#drillSpeed").value } }).catch((e) => toast(e.message, true));
      toast("Drill started. Watch the dashboard."); VIEWS.drill.render($("#main"));
    },
    async drillStop() { await api("/api/drill/stop", { method: "POST", body: {} }); setTimeout(() => VIEWS.drill.render($("#main")), 700); },
    async revoke(el) { await api(`/api/devices/${el.dataset.d}/revoke`, { method: "POST" }); toast("Device updated"); VIEWS.admin.render($("#main")); },
    activate(el) { $("#hazardSel").value = el.dataset.h; $("#hazardSel").dispatchEvent(new Event("change")); },
    async daily() { const r = await api("/api/daily-tasks", { method: "POST" }); toast(`${r.created} daily task(s) created`); },
  };

  const CHANGE = {
    async relay(el) {
      if (!el.value) return;
      await send([ev("task.status", { task_id: el.dataset.task, status: el.value, note: "relayed by phone to control room" })], "Update recorded");
      rerender();
    },
    async access(el) { await send([ev("location.access", { location: el.dataset.loc, access: el.value })], "Access status updated"); },
    async check(el) { await send([ev("checklist.done", { item: el.dataset.item, done: el.checked })], el.checked ? "Marked done" : "Marked not done"); VIEWS.prepare.render($("#main")); },
  };

  function rerender() { const [name, arg] = S.route.split("/"); (VIEWS[name] || VIEWS[""]).render($("#main"), arg); }

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-act]");
    if (a && ACTIONS[a.dataset.act]) { e.preventDefault(); ACTIONS[a.dataset.act](a, e); return; }
    const g = e.target.closest("[data-go]");
    if (g && !e.target.closest("a, button, select, input")) location.hash = g.dataset.go;
  });
  document.addEventListener("change", (e) => {
    const a = e.target.closest("[data-act-change]");
    if (a && CHANGE[a.dataset.actChange]) CHANGE[a.dataset.actChange](a, e);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "F2" && S.post) { e.preventDefault(); location.hash = "#/intake"; if (S.route === "intake") VIEWS.intake.render($("#main")); }
  });

  // ------------------------------------------------------------ login & boot
  async function renderLogin(err) {
    app.className = "";
    let posts = [];
    try { posts = (await api("/api/login-options")).posts; } catch (e) { /* offline */ }
    app.innerHTML = `<div class="login"><form class="card" id="loginForm">
      <div class="brand" style="margin-bottom:14px"><div class="logo">🌊</div><div><h1>Aapda Setu</h1><div class="muted small">Khagaria district control room · आपदा सेतु</div></div></div>
      <label class="f" for="lp">Post</label><select class="in" id="lp">${posts.map((p) => `<option value="${p.code}" ${p.code === "CR-OP1" ? "selected" : ""}>${esc(p.code)} · ${esc(p.name)}</option>`).join("")}</select>
      <label class="f" for="lpin" style="margin-top:12px">PIN</label><input class="in" id="lpin" type="password" inputmode="numeric" maxlength="8" autocomplete="current-password" required>
      ${err ? `<div class="callout bad small" style="margin-top:10px">${esc(err)}</div>` : ""}
      <button class="btn primary lg" style="width:100%;justify-content:center;margin-top:16px" type="submit">Log in</button>
      <div class="demo-hint" style="margin-top:16px"><b>Demo posts.</b> Control room operator <span class="mono">CR-OP1</span> PIN <span class="mono">1234</span> ·
        in-charge <span class="mono">CR-HEAD</span> <span class="mono">1111</span> · circle officer <span class="mono">CO-GOGRI</span> <span class="mono">3333</span> · health <span class="mono">PHC-GOGRI</span> <span class="mono">5555</span>.
        Accounts belong to posts, not people, so transfers need no new accounts.</div>
      <div class="small muted" style="margin-top:12px"><a href="/">← About the system</a> · <a href="/field/">Field app</a></div></form></div>`;
    $("#lpin").focus();
    $("#loginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const r = await api("/api/login", { method: "POST", body: { post: $("#lp").value, pin: $("#lpin").value } });
        S.post = r.post; await boot();
      } catch (er) { renderLogin(er.message); }
    });
  }

  async function boot() {
    S.boot = await api("/api/bootstrap");
    S.post = S.boot.post;
    S.cache.locs = Object.fromEntries(S.boot.locations.map((l) => [l.code, l]));
    S.cache.posts = Object.fromEntries(S.boot.posts.map((p) => [p.code, p]));
    await refreshState();
    shell();
    await route();
    clearInterval(S.cache.poll);
    S.cache.poll = setInterval(poll, POLL_MS);
    clearInterval(S.cache.pill);
    S.cache.pill = setInterval(updatePill, 5000);
    scheduleAutoPrint();
  }

  window.addEventListener("hashchange", () => { if (S.post) route(); });
  (async () => {
    try { const me = await api("/api/me"); if (!me.post) return renderLogin(); S.post = me.post; await boot(); }
    catch (e) { if (!S.post) renderLogin(); }
  })();
})();
