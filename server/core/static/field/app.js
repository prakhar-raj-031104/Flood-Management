/* Aapda Setu field app.
 * Local-first: every screen reads from the phone's own storage (IndexedDB).
 * Updates go to an outbox of events, each with an id made on the phone and a
 * sequence number, and are sent in small gzip batches when there is signal.
 * A resend after a lost reply is safe: the server answers "duplicate".
 * Photos and voice notes go last, and only on a good link.
 */
(() => {
  "use strict";
  const root = document.getElementById("app");
  root.innerHTML = '<div id="screen"></div>';
  const screen = root.querySelector("#screen");
  const SMS_NUMBER = root.dataset.sms || "";
  const BATCH = 10;
  const SYNC_EVERY_MS = 15000;

  // -------------------------------------------------------------- storage
  const DB = {
    db: null,
    open() {
      return new Promise((res, rej) => {
        const r = indexedDB.open("aapda-field", 1);
        r.onupgradeneeded = () => r.result.createObjectStore("kv");
        r.onsuccess = () => { this.db = r.result; res(); };
        r.onerror = () => rej(r.error);
      });
    },
    tx(mode) { return this.db.transaction("kv", mode).objectStore("kv"); },
    get(k) { return new Promise((res, rej) => { const q = this.tx("readonly").get(k); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); }); },
    set(k, v) { return new Promise((res, rej) => { const q = this.tx("readwrite").put(v, k); q.onsuccess = () => res(); q.onerror = () => rej(q.error); }); },
    del(k) { return new Promise((res) => { const q = this.tx("readwrite").delete(k); q.onsuccess = () => res(); q.onerror = () => res(); }); },
  };
  const KEYS = ["device", "snap", "profiles", "outbox", "media", "seq", "log", "net", "lang", "failed", "sentBySms"];

  // -------------------------------------------------------------- strings
  const T = {
    hi: {
      appName: "आपदा सेतु", tasks: "मेरे कार्य", report: "सूचना दें", area: "मेरा क्षेत्र", sync: "सिंक",
      signal: "सिग्नल", normal: "सामान्य", weak: "कमज़ोर", none: "सिग्नल नहीं",
      waiting: "भेजने को बाकी", allSent: "सब भेजा गया", lastSync: "पिछला सिंक", never: "कभी नहीं",
      setupTitle: "पहली बार लॉग इन", setupNote: "पहली बार इंटरनेट चाहिए। उसके बाद बिना नेटवर्क के PIN से खुलेगा।",
      postCode: "पद कोड", pin: "PIN", phoneLabel: "फ़ोन का नाम (जैसे Redmi 9A)", login: "लॉग इन करें",
      enterPin: "PIN डालें", wrongPin: "गलत PIN", unlockNote: "बिना नेटवर्क के भी खुलता है",
      noTasks: "अभी कोई कार्य नहीं। कंट्रोल रूम से कार्य आने पर यहाँ दिखेगा।", reportHint: "बिना सिग्नल के भी काम करता है — सूचना फ़ोन में सहेजी जाती है और नेटवर्क आते ही अपने आप भेजी जाती है।", tapToUpdate: "अपडेट करने के लिए छुएँ ›", openTasks: "खुले कार्य", doneToday: "आज पूरे",
      next: "अगला कदम", markAccepted: "✔ स्वीकार किया", markEnRoute: "🚤 रास्ते में", markReached: "📍 पहुँच गए", markDone: "✅ काम पूरा",
      assigned: "सौंपा गया", accepted: "स्वीकार", en_route: "रास्ते में", reached: "पहुँचे", done: "पूरा", cancelled: "रद्द",
      confirmQ: "क्या मदद मिलने की पुष्टि हुई?", confirmBen: "हाँ, लाभार्थी ने पुष्टि की", confirmMe: "मैं फील्ड अधिकारी के रूप में पुष्टि करता/करती हूँ",
      notYet: "अभी नहीं", othersOpen: "इस अनुरोध के अन्य कार्य अभी खुले हैं:",
      callCaller: "📞 कॉल करें", addPhoto: "📷 फ़ोटो", voiceNote: "🎙 आवाज़ नोट", stop: "■ रोकें", addNote: "नोट लिखें (वैकल्पिक)",
      people: "लोग", vulnerable: "संवेदनशील व्यक्ति", whatHappened: "क्या हुआ?", where: "कहाँ?", howMany: "कितने लोग?",
      panchayat: "पंचायत", village: "गाँव", tola: "टोला", wholeVillage: "पूरा गाँव", addGps: "📍 GPS जोड़ें", gpsAdded: "GPS जुड़ा",
      save: "सहेजें", back: "‹ पीछे", continue: "आगे ›", savedOffline: "फ़ोन में सहेजा गया। सिग्नल आने पर भेजा जाएगा।",
      sent: "भेजा गया", priority: "प्राथमिकता", life_threatening: "जान का ख़तरा", urgent: "अति आवश्यक", routine: "सामान्य",
      smsQ: "सिग्नल नहीं है। जान का ख़तरा है — कोड वाला SMS अभी भेजें?", sendSms: "✉ SMS भेजें", smsWent: "SMS चला गया", smsDidnt: "SMS नहीं गया, बाद में सिंक करें",
      access: "रास्ते की स्थिति", road: "सड़क से", boat: "केवल नाव से", cut_off: "संपर्क कटा", updateAccess: "स्थिति बदलें",
      shelters: "शिविर / आश्रय", occupancy: "कितने लोग", meals: "भोजन", addMeals: "+ भोजन", checklist: "तैयारी सूची",
      myReports: "मेरी सूचनाएँ", pendingSync: "⏳ सिंक बाकी", byLocal: "फ़ोन पर",
      outbox: "आउटबॉक्स", syncNow: "अभी सिंक करें", lock: "🔒 लॉक करें", logout: "लॉग आउट", battery: "बैटरी", failed: "असफल प्रयास",
      syncLog: "सिंक रिकॉर्ड", mediaPending: "फ़ोटो/आवाज़ बाकी", netMode: "नेटवर्क (डेमो के लिए)",
      netNote: "कमज़ोर सिग्नल में कुछ भेजना विफल होगा या जवाब खो जाएगा। दोबारा भेजने पर कुछ भी दोहराया नहीं जाता।",
      logoutWarn: "आउटबॉक्स में भेजने को बाकी अपडेट हैं। पहले सिंक करें।", revoked: "यह फ़ोन नियंत्रण कक्ष द्वारा बंद किया गया है।",
      smsDone: "✉ 'पूरा' SMS से भेजें", clash: "⚡ नियंत्रण कक्ष इस कार्य की स्थिति जाँच रहा है",
      newReport: "नई आपात सूचना", reportBtn: "🆘 आपात सूचना दें", resource: "संसाधन", note: "नोट", siblings: "इसी अनुरोध के अन्य कार्य",
      needsSignal: "पहली बार लॉग इन के लिए सिग्नल चाहिए", offlineNow: "अभी सिग्नल नहीं", synced: "सिंक हुआ", rejected: "अस्वीकृत",
    },
    en: {
      appName: "Aapda Setu", tasks: "My tasks", report: "Report", area: "My area", sync: "Sync",
      signal: "Signal", normal: "Normal", weak: "Weak", none: "No signal",
      waiting: "waiting to send", allSent: "All sent", lastSync: "Last sync", never: "never",
      setupTitle: "First login", setupNote: "Needs internet once. After that, the PIN opens the app with no network.",
      postCode: "Post code", pin: "PIN", phoneLabel: "Phone name (e.g. Redmi 9A)", login: "Log in",
      enterPin: "Enter PIN", wrongPin: "Wrong PIN", unlockNote: "Opens without network",
      noTasks: "No tasks right now. When the control room assigns you one, it appears here.", reportHint: "Works with no signal: the report is saved on the phone and sent on its own when the network returns.", tapToUpdate: "Tap to update ›", openTasks: "Open tasks", doneToday: "Done today",
      next: "Next step", markAccepted: "✔ Accepted", markEnRoute: "🚤 On the way", markReached: "📍 Reached", markDone: "✅ Done",
      assigned: "Assigned", accepted: "Accepted", en_route: "On the way", reached: "Reached", done: "Done", cancelled: "Cancelled",
      confirmQ: "Was help received and confirmed?", confirmBen: "Yes, the beneficiary confirmed", confirmMe: "I confirm as the field officer",
      notYet: "Not yet", othersOpen: "Other tasks on this request are still open:",
      callCaller: "📞 Call", addPhoto: "📷 Photo", voiceNote: "🎙 Voice note", stop: "■ Stop", addNote: "Add a note (optional)",
      people: "people", vulnerable: "Vulnerable", whatHappened: "What happened?", where: "Where?", howMany: "How many people?",
      panchayat: "Panchayat", village: "Village", tola: "Tola", wholeVillage: "Whole village", addGps: "📍 Add GPS", gpsAdded: "GPS added",
      save: "Save", back: "‹ Back", continue: "Next ›", savedOffline: "Saved on the phone. It will be sent when there is signal.",
      sent: "Sent", priority: "Priority", life_threatening: "Life-threatening", urgent: "Urgent", routine: "Routine",
      smsQ: "No signal and a life is at risk. Send the coded SMS now?", sendSms: "✉ Send SMS", smsWent: "The SMS went", smsDidnt: "SMS did not go, sync later",
      access: "Access status", road: "By road", boat: "Boat only", cut_off: "Cut off", updateAccess: "Change status",
      shelters: "Camps / shelters", occupancy: "People", meals: "Meals", addMeals: "+ Meals", checklist: "Preparedness checklist",
      myReports: "My reports", pendingSync: "⏳ waiting to sync", byLocal: "on phone",
      outbox: "Outbox", syncNow: "Sync now", lock: "🔒 Lock", logout: "Log out", battery: "Battery", failed: "Failed attempts",
      syncLog: "Sync log", mediaPending: "Photos/voice waiting", netMode: "Network (for the demo)",
      netNote: "On weak signal some sends fail or lose their reply. Resending never duplicates anything.",
      logoutWarn: "Updates are still waiting in the outbox. Sync first.", revoked: "This phone has been revoked by the control room.",
      smsDone: "✉ Send 'done' by SMS", clash: "⚡ The control room is checking this task's status",
      newReport: "New emergency report", reportBtn: "🆘 Report an emergency", resource: "Resource", note: "Note", siblings: "Other tasks on this request",
      needsSignal: "First login needs signal", offlineNow: "No signal right now", synced: "Synced", rejected: "rejected",
    },
  };
  const t = (k) => (T[S.lang] && T[S.lang][k]) || T.en[k] || k;
  const nm = (o) => (o ? (S.lang === "hi" ? o.name_hi || o.name : o.name) : "");

  // -------------------------------------------------------------- state
  const S = {
    lang: "hi", device: null, snap: null, profiles: null, outbox: [], media: [], seq: 0, log: [], net: "normal",
    failed: 0, sentBySms: [], unlocked: false, tab: "tasks", view: null, syncing: false, rep: null, pin: "",
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const uuid = () => {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
    const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : "–");

  async function save(...keys) {
    for (const k of keys.length ? keys : KEYS) await DB.set(k, S[k]);
  }
  async function load() {
    for (const k of KEYS) { const v = await DB.get(k); if (v !== undefined) S[k] = v; }
  }

  // SHA-256 for the offline PIN check. Uses WebCrypto where the page is secure, a small fallback otherwise.
  async function sha256(str) {
    if (window.crypto && crypto.subtle && window.isSecureContext) {
      const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(str));
      return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
    }
    const K = [], H = [];
    let n = 2;
    const frac = (x) => ((x - Math.floor(x)) * 0x100000000) | 0;
    for (let c = 0; c < 64; n++) { let p = true; for (let d = 2; d * d <= n; d++) if (n % d === 0) { p = false; break; } if (p) { if (c < 8) H[c] = frac(Math.pow(n, 1 / 2)); K[c++] = frac(Math.pow(n, 1 / 3)); } }
    const bytes = [...new TextEncoder().encode(str)];
    const bitLen = bytes.length * 8;
    bytes.push(0x80);
    while (bytes.length % 64 !== 56) bytes.push(0);
    for (let i = 7; i >= 0; i--) bytes.push(i >= 4 ? 0 : (bitLen >>> (i * 8)) & 0xff);
    const r = (x, k) => (x >>> k) | (x << (32 - k));
    for (let i = 0; i < bytes.length; i += 64) {
      const w = [];
      for (let j = 0; j < 16; j++) w[j] = (bytes[i + j * 4] << 24) | (bytes[i + j * 4 + 1] << 16) | (bytes[i + j * 4 + 2] << 8) | bytes[i + j * 4 + 3];
      for (let j = 16; j < 64; j++) {
        const s0 = r(w[j - 15], 7) ^ r(w[j - 15], 18) ^ (w[j - 15] >>> 3), s1 = r(w[j - 2], 17) ^ r(w[j - 2], 19) ^ (w[j - 2] >>> 10);
        w[j] = (w[j - 16] + s0 + w[j - 7] + s1) | 0;
      }
      let [a, b, c, d, e, f, g, h] = H;
      for (let j = 0; j < 64; j++) {
        const t1 = (h + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[j] + w[j]) | 0;
        const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      [a, b, c, d, e, f, g, h].forEach((v, k) => (H[k] = (H[k] + v) | 0));
    }
    return H.map((x) => (x >>> 0).toString(16).padStart(8, "0")).join("");
  }

  // -------------------------------------------------------------- helpers over data
  const C = () => S.profiles.common;
  const PROF = (h) => S.profiles.profiles[h || (S.snap && S.snap.active_hazard) || "flood"];
  const locs = () => (S.snap ? S.snap.locations : []);
  const locBy = (code) => locs().find((l) => l.code === code);
  const children = (code, level) => locs().filter((l) => l.parent === code && (!level || l.level === level));

  function localAccess(code) {
    const ev = [...S.outbox].reverse().find((e) => e.type === "location.access" && e.payload.location === code);
    return ev ? { access: ev.payload.access, pending: true } : { access: (locBy(code) || {}).access || "road", pending: false };
  }
  function localTask(task) {
    const evs = S.outbox.filter((e) => e.type === "task.status" && e.payload.task_id === task.id);
    if (!evs.length) return { status: task.status, pending: false };
    return { status: evs[evs.length - 1].payload.status, pending: true };
  }
  function triage(hazard, catCode, vuln) {
    const cat = PROF(hazard).categories.find((c) => c.code === catCode);
    if (!cat) return "urgent";
    const order = ["life_threatening", "urgent", "routine"];
    const hit = vuln.some((v) => (cat.bump_on || []).includes(v));
    return hit && cat.base !== "life_threatening" ? order[order.indexOf(cat.base) - 1] : cat.base;
  }
  const CAT_ICON = { stranded: "🛶", drowning: "🌊", medical: "🩺", house_collapse: "🏚", embankment: "🚧", food_water: "🍚", shelter: "⛺", livestock: "🐄",
    disease: "🦠", damage_road: "🛣", damage_handpump: "🚰", damage_building: "🏫", hypothermia: "🥶", homeless: "🛏", bonfire_request: "🔥", blanket: "🧣",
    house_fire: "🔥", fire_relief: "📦", lightning_injury: "⚡", lightning_death: "🕯", heatstroke: "🥵", water_point: "🚰" };

  async function queue(type, payload) {
    S.seq += 1;
    const e = { id: uuid(), type, payload, device_seq: S.seq, device_time: new Date().toISOString() };
    S.outbox.push(e);
    await save("outbox", "seq");
    render();
    trySync();
    return e;
  }

  function toast(msg, err) {
    const el = document.createElement("div");
    el.className = "toast" + (err ? " err" : "");
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }
  function sheet(html, bind) {
    const bg = document.createElement("div");
    bg.className = "sheet-bg";
    bg.innerHTML = `<div class="sheet">${html}</div>`;
    root.appendChild(bg);
    bg.addEventListener("click", (e) => { if (e.target === bg) bg.remove(); });
    if (bind) bind(bg, () => bg.remove());
    return bg;
  }
  function addLog(text, ok = true) {
    S.log.unshift({ at: new Date().toISOString(), text, ok });
    S.log = S.log.slice(0, 60);
  }

  // -------------------------------------------------------------- network
  const online = () => S.net !== "off" && navigator.onLine;

  async function battery() {
    try { if (navigator.getBattery) return (await navigator.getBattery()).level; } catch (e) { /* not offered */ }
    return null;
  }

  async function post(path, payload, { auth = true } = {}) {
    if (!online()) throw new Error(t("offlineNow"));
    if (S.net === "weak") {
      await sleep(900 + Math.random() * 900);
      if (Math.random() < 0.3) throw new Error("Signal dropped before sending");
    }
    const json = JSON.stringify(payload);
    const headers = { "Content-Type": "application/json" };
    if (auth) headers.Authorization = `Bearer ${S.device.token}`;
    let body = json;
    if (window.CompressionStream && json.length > 400) {
      body = await new Response(new Blob([json]).stream().pipeThrough(new CompressionStream("gzip"))).arrayBuffer();
      headers["Content-Encoding"] = "gzip";
    }
    const res = await fetch(path, { method: "POST", headers, body });
    let data = {};
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (res.status === 403 && auth) { S.revoked = true; render(); }
    if (!res.ok) { const err = new Error(data.error || `HTTP ${res.status}`); err.status = res.status; throw err; }
    if (S.net === "weak" && Math.random() < 0.3) throw new Error("Reply lost on the way back (the server may already have it)");
    return { data, sent: typeof body === "string" ? body.length : body.byteLength, raw: json.length };
  }

  async function trySync(manual = false) {
    if (S.syncing || !S.device || S.revoked) return;
    if (!online()) { if (manual) toast(t("offlineNow"), true); return; }
    S.syncing = true;
    renderBar();
    try {
      do {
        const batch = S.outbox.slice(0, BATCH);
        const { data, sent, raw } = await post("/api/field/sync", {
          events: batch,
          diagnostics: { battery: await battery(), failed_attempts: S.failed, signal: S.net, app_kb: 96,
            ua: navigator.userAgent.slice(0, 80), outbox: S.outbox.length, media_waiting: S.media.length },
        });
        const done = new Set([...data.accepted, ...data.duplicate, ...data.rejected.map((r) => r.id)]);
        S.outbox = S.outbox.filter((e) => !done.has(e.id));
        S.snap = data.snapshot;
        S.failed = 0;
        if (batch.length) {
          addLog(`${t("synced")}: ${data.accepted.length} new, ${data.duplicate.length} duplicate (safely ignored)${data.rejected.length ? `, ${data.rejected.length} ${t("rejected")}: ${data.rejected[0].reason}` : ""} · ${sent} B${sent < raw ? ` gzip of ${raw} B` : ""}`);
        } else addLog(`${t("synced")}: tasks refreshed`);
        await save("outbox", "snap", "failed", "log");
      } while (S.outbox.length);
      await uploadMedia();
    } catch (e) {
      if (e.status === 401) { addLog("Device not recognised. Log in again while online; the outbox is kept.", false); }
      else { S.failed += 1; addLog(`Failed: ${e.message}. ${S.outbox.length} kept in outbox.`, false); }
      await save("failed", "log");
    } finally {
      S.syncing = false;
      // Do not pull the screen from under someone typing or holding a sheet open.
      const typing = ["INPUT", "TEXTAREA"].includes((document.activeElement || {}).tagName);
      if (typing || root.querySelector(".sheet-bg")) renderBar(); else render();
    }
  }

  function goodLink() {
    if (S.net !== "normal") return false;
    const c = navigator.connection;
    return !(c && ["slow-2g", "2g"].includes(c.effectiveType));
  }

  async function uploadMedia() {
    if (!S.media.length || S.outbox.length || !goodLink()) return;
    for (const m of [...S.media]) {
      const fd = new FormData();
      fd.append("id", m.id); fd.append("kind", m.kind); fd.append("parent_id", m.parent_id);
      fd.append("file", m.blob, m.kind === "photo" ? "photo.jpg" : "voice.webm");
      try {
        const res = await fetch("/api/field/media", { method: "POST", headers: { Authorization: `Bearer ${S.device.token}` }, body: fd });
        if (res.ok) { S.media = S.media.filter((x) => x.id !== m.id); addLog(`${m.kind} uploaded (${Math.round(m.blob.size / 1024)} KB)`); }
        else if (res.status !== 409) { S.media = S.media.filter((x) => x.id !== m.id); addLog(`${m.kind} refused (${res.status})`, false); }
      } catch (e) { break; }
    }
    await save("media", "log");
  }

  // -------------------------------------------------------------- media capture
  function compressPhoto(file) {
    return new Promise((res, rej) => {
      const img = new Image();
      img.onload = () => {
        const max = 1024, k = Math.min(1, max / Math.max(img.width, img.height));
        const c = document.createElement("canvas");
        c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        c.toBlob((b) => (b ? res(b) : rej(new Error("compress failed"))), "image/jpeg", 0.6);
        URL.revokeObjectURL(img.src);
      };
      img.onerror = () => rej(new Error("Not an image"));
      img.src = URL.createObjectURL(file);
    });
  }
  async function pickPhoto(parentId) {
    const inp = document.createElement("input");
    inp.type = "file"; inp.accept = "image/*"; inp.capture = "environment";
    inp.onchange = async () => {
      if (!inp.files[0]) return;
      try {
        const blob = await compressPhoto(inp.files[0]);
        S.media.push({ id: uuid(), kind: "photo", parent_id: parentId, blob, created: new Date().toISOString() });
        await save("media");
        toast(`📷 ${Math.round(blob.size / 1024)} KB · sent after text, on a good link`);
        render();
      } catch (e) { toast(e.message, true); }
    };
    inp.click();
  }
  let recorder = null;
  async function toggleVoice(parentId, btn) {
    if (recorder) { recorder.stop(); return; }
    if (!navigator.mediaDevices || !window.MediaRecorder) return toast("Voice notes are not supported on this phone", true);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks = [];
      recorder = new MediaRecorder(stream, { audioBitsPerSecond: 16000 });
      recorder.ondataavailable = (e) => chunks.push(e.data);
      recorder.onstop = async () => {
        stream.getTracks().forEach((tr) => tr.stop());
        const blob = new Blob(chunks, { type: recorder.mimeType.split(";")[0] || "audio/webm" });
        recorder = null;
        S.media.push({ id: uuid(), kind: "voice", parent_id: parentId, blob, created: new Date().toISOString() });
        await save("media");
        toast(`🎙 ${Math.round(blob.size / 1024)} KB saved`);
        render();
      };
      recorder.start();
      btn.textContent = t("stop"); btn.classList.add("rec");
      setTimeout(() => recorder && recorder.stop(), 60000);
    } catch (e) { toast("Microphone not allowed", true); }
  }

  // -------------------------------------------------------------- render: chrome
  function renderBar() {
    const sb = root.querySelector(".syncbar");
    if (!sb) return;
    const n = S.outbox.length;
    const last = S.log.find((l) => l.ok);
    sb.className = "syncbar" + (n ? "" : " clear");
    sb.innerHTML = `<span>${S.syncing ? "⟳ …" : n ? `<b>${n}</b> ${t("waiting")}` : `<b>✓</b> ${t("allSent")}`}${S.media.length ? ` · 📎 ${S.media.length}` : ""}</span>
      <span>${t("lastSync")}: ${last ? hhmm(last.at) : t("never")}</span>`;
  }

  function chrome(content, { title, sub, nav = true } = {}) {
    const netCls = S.net === "off" ? "off" : S.net === "weak" ? "weak" : "";
    screen.innerHTML = `<div class="bar"><div class="t">${esc(title || t("appName"))}<small>${esc(sub || (S.snap ? `${S.snap.post.code} · ${nm(S.snap.post)}` : ""))}</small></div>
      <button class="lang" data-a="lang" title="Language / भाषा">${S.lang === "hi" ? "English" : "हिंदी"}</button>
      <button class="net ${netCls}" data-a="netSheet" aria-label="${t("signal")}"><i></i>${S.net === "off" ? t("none") : S.net === "weak" ? t("weak") : t("signal")}</button></div>
      ${S.device && S.unlocked ? `<div class="syncbar"></div>` : ""}
      <div class="scroll">${content}</div>
      ${nav ? `<nav class="nav">${[["tasks", "🧭"], ["report", "🆘"], ["area", "🗺"], ["sync", "⟳"]].map(([k, ic]) => {
        const badge = k === "tasks" ? openTasks().length : k === "sync" ? S.outbox.length : 0;
        return `<button class="${S.tab === k && !S.view ? "on" : ""}" data-a="tab" data-t="${k}"><span class="ic">${ic}</span>${t(k)}${badge ? `<span class="badge">${badge}</span>` : ""}</button>`;
      }).join("")}</nav>` : ""}`;
    renderBar();
  }

  const openTasks = () => (S.snap ? S.snap.tasks.filter((tk) => !["done", "cancelled"].includes(localTask(tk).status)) : []);

  // -------------------------------------------------------------- screens
  function render() {
    if (S.revoked) return chrome(`<div class="callout bad">${t("revoked")}</div><button class="big alt" data-a="forget">${t("logout")}</button>`, { nav: false });
    if (!S.device) return renderSetup();
    if (!S.unlocked) return renderLock();
    if (S.view) return S.view();
    ({ tasks: renderTasks, report: renderReport, area: renderArea, sync: renderSync }[S.tab] || renderTasks)();
  }

  function renderSetup(err) {
    chrome(`<h1>${t("setupTitle")}</h1><div class="callout">${t("setupNote")}</div>
      <form id="setup"><label class="f">${t("postCode")}</label><input class="in" id="sp" value="FT-GOGRI-1" autocapitalize="characters" required>
      <label class="f">${t("pin")}</label><input class="in" id="spin" type="password" inputmode="numeric" maxlength="8" required>
      <label class="f">${t("phoneLabel")}</label><input class="in" id="sl" maxlength="60" placeholder="Redmi 9A">
      ${err ? `<div class="callout bad" style="margin-top:12px">${esc(err)}</div>` : ""}
      <button class="big" style="margin-top:18px" type="submit">${t("login")}</button></form>
      <p class="small faint" style="margin-top:16px">Demo: FT-GOGRI-1 / FT-ALAULI-1 PIN 4444 · PHC-GOGRI PIN 5555 · CO-GOGRI PIN 3333</p>`, { nav: false });
    root.querySelector("#setup").addEventListener("submit", async (e) => {
      e.preventDefault();
      const code = root.querySelector("#sp").value.trim().toUpperCase(), pin = root.querySelector("#spin").value;
      if (!online()) return renderSetup(t("needsSignal"));
      try {
        const deviceId = uuid();
        const { data } = await post("/api/field/register", { post: code, pin, device_id: deviceId, label: root.querySelector("#sl").value.trim() }, { auth: false });
        const salt = uuid();
        S.device = { id: deviceId, token: data.token, post: code, salt, pinLen: pin.length, pinHash: await sha256(`${salt}:${pin}`) };
        S.snap = data.snapshot; S.profiles = data.profiles; S.unlocked = true; S.outbox = []; S.seq = 0;
        addLog("Registered this phone");
        await save();
        render();
      } catch (er) { renderSetup(er.message); }
    });
  }

  function renderLock(err) {
    chrome(`<div class="center" style="margin-top:20px"><div style="font-size:40px">🔒</div><h1>${t("enterPin")}</h1>
      <div class="muted small">${esc(S.device.post)} · ${t("unlockNote")}</div>
      <div class="dots">${[0, 1, 2, 3].map((i) => `<span class="${S.pin.length > i ? "on" : ""}"></span>`).join("")}</div>
      ${err ? `<div class="callout bad">${t("wrongPin")}</div>` : ""}
      <div class="pinpad">${[1, 2, 3, 4, 5, 6, 7, 8, 9, "", 0, "⌫"].map((k) => k === "" ? "<span></span>" : `<button data-a="pin" data-k="${k}">${k}</button>`).join("")}</div></div>`, { nav: false });
  }

  function taskRow(tk) {
    const lt = localTask(tk);
    const req = tk.request || {};
    const cat = req.category ? PROF(req.hazard).categories.find((c) => c.code === req.category) : null;
    return `<div class="card tap ${tk.priority === "life_threatening" ? "life" : tk.priority}" data-a="openTask" data-id="${tk.id}">
      <div class="row between"><b>${CAT_ICON[req.category] || "📌"} ${esc(nm(C().task_kinds[tk.kind]) || tk.kind_name)}</b><span class="chip p-${tk.priority}">${t(tk.priority)}</span></div>
      <div class="small muted" style="margin-top:4px">${esc(tk.location ? (S.lang === "hi" ? tk.location.label_hi : tk.location.label) : "")}</div>
      ${cat ? `<div class="small" style="margin-top:4px">${esc(nm(cat))} · ${req.people_count} ${t("people")}</div>` : tk.note ? `<div class="small">${esc(tk.note)}</div>` : ""}
      <div class="row between" style="margin-top:8px"><span class="chip">${t(lt.status)}</span>${lt.pending ? `<span class="pending">${t("pendingSync")}</span>` : ""}
        ${tk.conflict ? `<span class="pending">⚡</span>` : ""}<span class="faint small">${lt.status === "done" ? esc(tk.ref) : t("tapToUpdate")}</span></div></div>`;
  }

  function renderTasks() {
    const open = openTasks();
    const done = S.snap.tasks.filter((tk) => localTask(tk).status === "done");
    const order = { life_threatening: 0, urgent: 1, routine: 2 };
    open.sort((a, b) => order[a.priority] - order[b.priority]);
    chrome(`<button class="big danger" data-a="tab" data-t="report" style="margin-bottom:6px">${t("reportBtn")}</button>
      <div class="small faint" style="margin-bottom:14px">${t("reportHint")}</div>
      <h2>${t("openTasks")} (${open.length})</h2>${open.map(taskRow).join("") || `<div class="callout">${t("noTasks")}</div>`}
      ${done.length ? `<h2>${t("doneToday")} (${done.length})</h2>${done.map(taskRow).join("")}` : ""}
      ${myReports()}`);
  }

  function myReports() {
    const pending = S.outbox.filter((e) => e.type === "request.created").map((e) => ({ local: true, ...e.payload, at: e.device_time }));
    const sms = S.sentBySms.slice(-5);
    const server = (S.snap.my_requests || []);
    if (!pending.length && !server.length && !sms.length) return "";
    const catName = (h, c) => nm(PROF(h).categories.find((x) => x.code === c)) || c;
    return `<h2>${t("myReports")}</h2>
      ${pending.map((r) => `<div class="card"><div class="row between"><b>${CAT_ICON[r.category] || ""} ${esc(catName(r.hazard, r.category))}</b><span class="pending">${t("pendingSync")}</span></div>
        <div class="small muted">${esc((locBy(r.location) || {}).name || r.location)} · ${hhmm(r.at)} ${t("byLocal")}</div></div>`).join("")}
      ${sms.map((r) => `<div class="card"><div class="row between"><b>✉ ${esc(r.body)}</b><span class="chip">SMS</span></div><div class="small muted">${hhmm(r.at)}</div></div>`).join("")}
      ${server.map((r) => `<div class="card"><div class="row between"><b>${CAT_ICON[r.category] || ""} ${esc(catName(r.hazard, r.category))}</b><span class="chip p-${r.priority}">${esc(r.ref)}</span></div>
        <div class="small muted">${esc(r.location)} · ${hhmm(r.created_at)} · ${r.status === "resolved" ? "✅" : r.tasks ? `${r.tasks} task(s)` : "⏳"} ${esc(r.status.replace("_", " "))}</div></div>`).join("")}`;
  }

  const FLOW = ["assigned", "accepted", "en_route", "reached", "done"];
  const NEXT_LABEL = { accepted: "markAccepted", en_route: "markEnRoute", reached: "markReached", done: "markDone" };

  function renderTaskDetail(id) {
    const tk = S.snap.tasks.find((x) => x.id === id);
    if (!tk) { S.view = null; return render(); }
    const lt = localTask(tk);
    const i = FLOW.indexOf(lt.status);
    const next = FLOW[i + 1];
    const req = tk.request || {};
    const cat = req.category ? PROF(req.hazard).categories.find((c) => c.code === req.category) : null;
    const vp = req.vulnerable_person;
    const media = S.media.filter((m) => m.parent_id === tk.id);
    chrome(`<button class="big alt mid" data-a="back" style="margin-bottom:12px">${t("back")}</button>
      <div class="card ${tk.priority === "life_threatening" ? "life" : tk.priority}">
        <div class="row between"><b style="font-size:18px">${esc(nm(C().task_kinds[tk.kind]))}</b><span class="chip p-${tk.priority}">${t(tk.priority)}</span></div>
        <div class="muted" style="margin-top:6px">📍 ${esc(tk.location ? (S.lang === "hi" ? tk.location.label_hi : tk.location.label) : "")}</div>
        ${tk.location ? `<div class="small a-${localAccess(tk.location.code.slice(0, 4)).access}">${t(localAccess(tk.location.code.slice(0, 4)).access)}</div>` : ""}
        ${cat ? `<div style="margin-top:8px">${CAT_ICON[req.category] || ""} ${esc(nm(cat))} · <b>${req.people_count}</b> ${t("people")} ${(req.vulnerability || []).map((v) => `<span class="chip">${esc(nm(C().vulnerability[v]))}</span>`).join(" ")}</div>` : ""}
        ${req.description ? `<div class="small muted" style="margin-top:6px">“${esc(req.description)}”</div>` : ""}
        ${vp ? `<div class="callout" style="margin-top:8px">🔒 ${esc(vp.name)} · ${esc(vp.category)} · ${vp.age ?? ""} · ${esc(vp.note)}</div>` : ""}
        ${tk.resource ? `<div class="small" style="margin-top:6px">${t("resource")}: <b>${esc(tk.resource.name)}</b> ${tk.resource.phone ? `<a href="tel:${esc(tk.resource.phone)}" style="color:var(--accent)">${esc(tk.resource.phone)}</a>` : ""}</div>` : ""}
        ${tk.note ? `<div class="small" style="margin-top:4px">${t("note")}: ${esc(tk.note)}</div>` : ""}
        <div class="steps">${FLOW.map((s, j) => `<span class="${j <= i ? "on" : ""}"></span>`).join("")}</div>
        <div class="row between small"><span>${t(lt.status)}</span>${lt.pending ? `<span class="pending">${t("pendingSync")}</span>` : `<span class="faint">${esc(tk.ref)}</span>`}</div>
      </div>
      ${tk.conflict ? `<div class="callout warn">${t("clash")}</div>` : ""}
      ${next && tk.status !== "cancelled" ? `<button class="big ${next === "done" ? "ok" : ""}" data-a="advance" data-id="${tk.id}" data-s="${next}">${t(NEXT_LABEL[next])}</button>` : ""}
      ${next === "done" && !online() ? `<a class="big alt mid" style="margin-top:10px;text-decoration:none" href="sms:${esc(SMS_NUMBER)}?body=${encodeURIComponent(`KHG D ${tk.ref} F`)}">${t("smsDone")}</a>` : ""}
      ${tk.siblings && tk.siblings.length ? `<h2>${t("siblings")}</h2>${tk.siblings.map((s) => `<div class="card small row between"><span>${esc(s.kind_name)} · ${esc(s.post)}</span><span class="chip">${t(s.status)}</span></div>`).join("")}` : ""}
      <div class="tiles" style="margin-top:14px">
        ${req.caller_phone ? `<a class="tile" style="text-decoration:none;color:inherit" href="tel:${esc(req.caller_phone)}"><span class="e">📞</span><span class="n">${t("callCaller")}</span><span class="s">${esc(req.caller_phone)}</span></a>` : ""}
        <button class="tile" data-a="photo" data-id="${tk.id}"><span class="e">📷</span><span class="n">${t("addPhoto")}</span><span class="s">${media.filter((m) => m.kind === "photo").length || ""}</span></button>
        <button class="tile" data-a="voice" data-id="${tk.id}"><span class="e">🎙</span><span class="n">${t("voiceNote")}</span><span class="s">${media.filter((m) => m.kind === "voice").length || ""}</span></button>
      </div>`, { title: tk.ref, sub: tk.request ? tk.request.ref : "" });
  }

  async function advance(id, status) {
    const tk = S.snap.tasks.find((x) => x.id === id);
    await queue("task.status", { task_id: id, status });
    if (status !== "done" || !tk.request) return;
    const others = (tk.siblings || []).filter((s) => !["done", "cancelled"].includes(s.status));
    sheet(`<h3>${t("confirmQ")}</h3>
      ${others.length ? `<div class="callout warn">${t("othersOpen")} ${others.map((s) => esc(s.kind_name)).join(", ")}</div>` : ""}
      <button class="big ok" data-c="beneficiary" ${others.length ? "disabled" : ""}>${t("confirmBen")}</button>
      <button class="big alt" data-c="field_officer" ${others.length ? "disabled" : ""}>${t("confirmMe")}</button>
      <button class="big alt mid" data-c="">${t("notYet")}</button>`, (bg, close) => {
      bg.querySelectorAll("[data-c]").forEach((b) => b.addEventListener("click", async () => {
        close();
        if (b.dataset.c) {
          await queue("request.resolved", { request_id: tk.request.id, confirmed_by: b.dataset.c, name: b.dataset.c === "beneficiary" ? "beneficiary, at the spot" : S.device.post });
          toast("✅");
        }
      }));
    });
  }

  // Report wizard ---------------------------------------------------
  function renderReport() {
    const R = S.rep || (S.rep = { step: 1, category: null, village: null, tola: null, panchayat: null, block: null, people: 1, vuln: [], note: "", gps: null, id: uuid() });
    const hazard = S.snap.active_hazard;
    const prof = PROF(hazard);
    const steps = `<div class="steps">${[1, 2, 3, 4].map((s) => `<span class="${s <= R.step ? "on" : ""}"></span>`).join("")}</div>`;
    let body = "";
    if (R.step === 1) {
      body = `<h1>${t("whatHappened")}</h1><div class="tiles">${prof.categories.map((c) => `<button class="tile ${R.category === c.code ? "on" : ""}" data-a="repCat" data-c="${c.code}">
        <span class="e">${CAT_ICON[c.code] || "📌"}</span><span class="n">${esc(nm(c))}</span><span class="s">${t(c.base)}</span></button>`).join("")}</div>`;
    } else if (R.step === 2) {
      const blocks = locs().filter((l) => l.level === "block");
      if (!R.block && blocks.length === 1) R.block = blocks[0].code;
      body = `<h1>${t("where")}</h1>`;
      if (!R.block) body += `<div class="pick">${blocks.map((b) => `<button data-a="repLoc" data-k="block" data-v="${b.code}">${esc(nm(b))}</button>`).join("")}</div>`;
      else {
        body += `<label class="f">${t("panchayat")}</label><div class="pick">${children(R.block, "panchayat").map((p) => `<button class="${R.panchayat === p.code ? "on" : ""}" data-a="repLoc" data-k="panchayat" data-v="${p.code}">${esc(nm(p))}</button>`).join("")}</div>`;
        if (R.panchayat) body += `<label class="f">${t("village")}</label><div class="pick">${children(R.panchayat, "village").map((v) => {
          const a = localAccess(v.code).access;
          return `<button class="${R.village === v.code ? "on" : ""}" data-a="repLoc" data-k="village" data-v="${v.code}">${esc(nm(v))}<small class="a-${a}">${t(a)}</small></button>`; }).join("")}</div>`;
        if (R.village) body += `<label class="f">${t("tola")}</label><div class="pick"><button class="${!R.tola ? "on" : ""}" data-a="repLoc" data-k="tola" data-v="">${t("wholeVillage")}</button>
          ${children(R.village, "tola").map((x) => `<button class="${R.tola === x.code ? "on" : ""}" data-a="repLoc" data-k="tola" data-v="${x.code}">${esc(nm(x))}</button>`).join("")}</div>
          <button class="big alt mid" style="margin-top:12px" data-a="gps">${R.gps ? `✓ ${t("gpsAdded")} (±${Math.round(R.gps.acc)} m)` : t("addGps")}</button>`;
      }
    } else if (R.step === 3) {
      body = `<h1>${t("howMany")}</h1><div class="stepper"><button data-a="repPeople" data-d="-1">−</button><span class="v">${R.people}</span><button data-a="repPeople" data-d="1">+</button><button data-a="repPeople" data-d="10" style="font-size:16px">+10</button></div>
        <label class="f">${t("vulnerable")}</label><div class="row">${Object.entries(C().vulnerability).map(([k, v]) => `<button class="toggle ${R.vuln.includes(k) ? "on" : ""}" data-a="repVuln" data-v="${k}">${esc(nm(v))}</button>`).join("")}</div>`;
    } else {
      const pr = triage(hazard, R.category, R.vuln);
      const cat = prof.categories.find((c) => c.code === R.category);
      const where = locBy(R.tola || R.village);
      const media = S.media.filter((m) => m.parent_id === R.id);
      body = `<h1>${t("newReport")}</h1><div class="card ${pr === "life_threatening" ? "life" : pr}">
        <div class="row between"><b>${CAT_ICON[R.category] || ""} ${esc(nm(cat))}</b><span class="chip p-${pr}">${t(pr)}</span></div>
        <div class="muted small" style="margin-top:6px">📍 ${esc(S.lang === "hi" ? where.name_hi || where.name : where.name)} · ${esc(nm(locBy(R.village)))}</div>
        <div class="small" style="margin-top:4px">${R.people} ${t("people")} ${R.vuln.map((v) => `<span class="chip">${esc(nm(C().vulnerability[v]))}</span>`).join(" ")}</div></div>
        <textarea class="in" id="repNote" rows="2" placeholder="${t("addNote")}">${esc(R.note)}</textarea>
        <div class="row" style="margin:10px 0"><button class="toggle" data-a="photo" data-id="${R.id}">${t("addPhoto")} ${media.filter((m) => m.kind === "photo").length || ""}</button>
          <button class="toggle" data-a="voice" data-id="${R.id}">${t("voiceNote")} ${media.filter((m) => m.kind === "voice").length || ""}</button></div>
        <button class="big ${pr === "life_threatening" ? "danger" : ""}" data-a="repSave">${t("save")}</button>`;
    }
    const canNext = (R.step === 1 && R.category) || (R.step === 2 && R.village) || R.step === 3;
    chrome(`${steps}${body}<div class="row" style="margin-top:16px;flex-wrap:nowrap">${R.step > 1 ? `<button class="big alt mid" data-a="repStep" data-d="-1">${t("back")}</button>` : ""}
      ${R.step < 4 ? `<button class="big mid" data-a="repStep" data-d="1" ${canNext ? "" : "disabled"}>${t("continue")}</button>` : ""}</div>`, { title: t("newReport") });
    const note = root.querySelector("#repNote");
    if (note) note.addEventListener("input", () => (R.note = note.value));
  }

  async function saveReport() {
    const R = S.rep;
    const hazard = S.snap.active_hazard;
    const pr = triage(hazard, R.category, R.vuln);
    const code = R.tola || R.village;
    const payload = { request_id: R.id, hazard, category: R.category, location: code, people_count: R.people, vulnerability: R.vuln,
      description: [R.note, R.gps ? `GPS ${R.gps.lat.toFixed(5)},${R.gps.lon.toFixed(5)} ±${Math.round(R.gps.acc)}m` : ""].filter(Boolean).join(" · ") };
    const e = await queue("request.created", payload);
    S.rep = null;
    S.tab = "tasks";
    render();
    if (!online() && pr === "life_threatening") {
      const cat = PROF(hazard).categories.find((c) => c.code === payload.category);
      const v = R.vuln.map((x) => C().vulnerability[x].sms).join("");
      const body = `KHG ${R.village} ${cat.sms} ${R.people}${v ? " " + v : ""}`;
      sheet(`<h3>${t("smsQ")}</h3><div class="callout" style="font-family:monospace;font-size:16px">${esc(body)}</div>
        <a class="big danger" style="text-decoration:none" href="sms:${esc(SMS_NUMBER)}?body=${encodeURIComponent(body)}" data-sms>${t("sendSms")}</a>
        <button class="big ok mid" data-went>${t("smsWent")}</button><button class="big alt mid" data-close>${t("smsDidnt")}</button>`, (bg, close) => {
        bg.querySelector("[data-went]").addEventListener("click", async () => {
          // The control room receives it by SMS; drop the queued copy so the request is not logged twice.
          S.outbox = S.outbox.filter((x) => x.id !== e.id);
          S.media = S.media.filter((m) => m.parent_id !== payload.request_id);
          S.sentBySms.push({ body, at: new Date().toISOString() });
          await save("outbox", "media", "sentBySms");
          close(); render();
        });
        bg.querySelector("[data-close]").addEventListener("click", close);
      });
    } else toast(online() ? t("sent") : t("savedOffline"));
  }

  // Area ------------------------------------------------------------
  function renderArea() {
    const villages = locs().filter((l) => l.level === "village");
    const shelters = S.snap.shelters.filter((s) => s.kind !== "health_facility");
    const checklist = S.snap.checklist || [];
    chrome(`<h2>${t("access")}</h2>${villages.map((v) => {
      const a = localAccess(v.code);
      return `<div class="card tap row between" data-a="accessSheet" data-v="${v.code}"><div><b>${esc(nm(v))}</b><div class="small faint">${esc(nm(locBy(v.parent)))}</div></div>
        <div style="text-align:right"><b class="a-${a.access}">${a.access === "cut_off" ? "⛔ " : a.access === "boat" ? "⛵ " : ""}${t(a.access)}</b>${a.pending ? `<div class="pending">${t("pendingSync")}</div>` : ""}</div></div>`;
    }).join("")}
    ${shelters.length ? `<h2>${t("shelters")}</h2>${shelters.map((s) => {
      const pend = [...S.outbox].reverse().find((e) => e.type === "shelter.status" && e.payload.shelter === s.code && "occupancy" in e.payload);
      const occ = pend ? pend.payload.occupancy : s.occupancy;
      const meals = s.meals_today + S.outbox.filter((e) => e.type === "shelter.meals" && e.payload.shelter === s.code).reduce((a, e) => a + e.payload.meals, 0);
      return `<div class="card"><div class="row between"><b>${esc(nm(s))}</b><span class="small faint">${occ}/${s.capacity}</span></div>
        <div class="stepper" style="margin-top:10px"><button data-a="occ" data-s="${s.code}" data-d="-10">−</button><span class="v" style="font-size:24px">${occ}</span><button data-a="occ" data-s="${s.code}" data-d="10">+</button>
        ${s.has_kitchen ? `<button data-a="meals" data-s="${s.code}" style="width:auto;padding:0 12px;font-size:14px">${t("addMeals")}<br>${meals}</button>` : ""}</div>
        ${pend ? `<div class="pending" style="margin-top:6px">${t("pendingSync")}</div>` : ""}</div>`;
    }).join("")}` : ""}
    ${checklist.length ? `<h2>${t("checklist")}</h2>${checklist.map((c) => {
      const pend = S.outbox.find((e) => e.type === "checklist.done" && e.payload.item === c.code);
      const done = pend ? pend.payload.done : c.done;
      return `<div class="card tap row between" data-a="check" data-c="${c.code}" data-done="${done ? 1 : 0}"><span class="small">${esc(S.lang === "hi" ? c.text_hi || c.text : c.text)}</span><span style="font-size:22px">${done ? "✅" : "⬜"}</span></div>`;
    }).join("")}` : ""}`);
  }

  // Sync ------------------------------------------------------------
  function renderSync() {
    battery().then((b) => { const el = root.querySelector("#batt"); if (el && b != null) el.textContent = `${Math.round(b * 100)}%`; });
    chrome(`<h2>${t("netMode")}</h2><div class="pick" style="grid-template-columns:1fr 1fr 1fr">${["normal", "weak", "off"].map((m) =>
      `<button class="${S.net === m ? "on" : ""}" data-a="net" data-m="${m}">${m === "normal" ? "📶 " + t("normal") : m === "weak" ? "📉 " + t("weak") : "🚫 " + t("none")}</button>`).join("")}</div>
      <div class="small faint" style="margin:8px 0 14px">${t("netNote")}</div>
      <div class="tiles"><div class="tile"><span class="s">${t("outbox")}</span><span class="n" style="font-size:26px">${S.outbox.length}</span></div>
        <div class="tile"><span class="s">${t("mediaPending")}</span><span class="n" style="font-size:26px">${S.media.length}</span></div>
        <div class="tile"><span class="s">${t("failed")}</span><span class="n" style="font-size:26px">${S.failed}</span></div>
        <div class="tile"><span class="s">${t("battery")}</span><span class="n" style="font-size:26px" id="batt">–</span></div></div>
      <button class="big" style="margin-top:12px" data-a="syncNow" ${S.syncing ? "disabled" : ""}>${S.syncing ? "⟳ …" : t("syncNow")}</button>
      ${S.outbox.length ? `<h2>${t("outbox")}</h2><div class="log">${S.outbox.map((e) => `<div>#${e.device_seq} ${esc(e.type)} · ${hhmm(e.device_time)} · ${esc(e.id.slice(0, 8))}</div>`).join("")}</div>` : ""}
      <h2>${t("syncLog")}</h2><div class="log">${S.log.map((l) => `<div style="${l.ok ? "" : "color:#fca5a5"}">${hhmm(l.at)} ${esc(l.text)}</div>`).join("") || "–"}</div>
      <div class="row" style="margin-top:16px;flex-wrap:nowrap"><button class="big alt mid" data-a="lockNow">${t("lock")}</button><button class="big alt mid" data-a="forget">${t("logout")}</button></div>
      <p class="small faint">${esc(S.device.post)} · device ${esc(S.device.id.slice(0, 8))}</p>`);
  }

  // -------------------------------------------------------------- actions
  const A = {
    async lang() { S.lang = S.lang === "hi" ? "en" : "hi"; document.documentElement.lang = S.lang; await save("lang"); render(); },
    netSheet() {
      sheet(`<h3>${t("netMode")}</h3>${["normal", "weak", "off"].map((m) => `<button class="big ${S.net === m ? "" : "alt"} mid" data-m="${m}" style="margin-bottom:8px">${m === "normal" ? "📶 " + t("normal") : m === "weak" ? "📉 " + t("weak") : "🚫 " + t("none")}</button>`).join("")}
        <div class="small faint">${t("netNote")}</div>`, (bg, close) => bg.querySelectorAll("[data-m]").forEach((b) => b.addEventListener("click", () => { close(); A.net(b); })));
    },
    async net(el) { S.net = el.dataset.m; await save("net"); render(); if (S.net !== "off") trySync(); },
    tab(el) { S.view = null; S.tab = el.dataset.t; render(); root.querySelector(".scroll") && (root.querySelector(".scroll").scrollTop = 0); },
    back() { S.view = null; render(); },
    async pin(el) {
      const k = el.dataset.k;
      if (k === "⌫") S.pin = S.pin.slice(0, -1); else if (S.pin.length < 8) S.pin += k;
      if (S.pin.length >= 4) {
        const ok = (await sha256(`${S.device.salt}:${S.pin}`)) === S.device.pinHash;
        if (ok) { S.pin = ""; S.unlocked = true; render(); trySync(); return; }
        if (S.pin.length >= 4 && S.pin.length === (S.device.pinLen || 4)) { S.pin = ""; return renderLock(true); }
      }
      renderLock();
    },
    openTask(el) { S.view = () => renderTaskDetail(el.dataset.id); render(); },
    advance(el) { advance(el.dataset.id, el.dataset.s); },
    photo(el) { pickPhoto(el.dataset.id); },
    voice(el) { toggleVoice(el.dataset.id, el); },
    repCat(el) { S.rep.category = el.dataset.c; S.rep.step = 2; render(); },
    repLoc(el) {
      const R = S.rep, k = el.dataset.k, v = el.dataset.v;
      if (k === "block") { R.block = v; R.panchayat = R.village = R.tola = null; }
      if (k === "panchayat") { R.panchayat = v; R.village = R.tola = null; }
      if (k === "village") { R.village = v; R.tola = null; }
      if (k === "tola") R.tola = v || null;
      render();
    },
    gps() {
      if (!navigator.geolocation) return toast("No GPS", true);
      navigator.geolocation.getCurrentPosition((p) => { S.rep.gps = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }; render(); },
        () => toast("GPS unavailable; the place list is enough", true), { enableHighAccuracy: false, timeout: 15000, maximumAge: 300000 });
    },
    repPeople(el) { S.rep.people = Math.max(1, S.rep.people + +el.dataset.d); render(); },
    repVuln(el) { const v = el.dataset.v, a = S.rep.vuln; a.includes(v) ? a.splice(a.indexOf(v), 1) : a.push(v); render(); },
    repStep(el) { S.rep.step = Math.min(4, Math.max(1, S.rep.step + +el.dataset.d)); render(); },
    repSave() { saveReport(); },
    accessSheet(el) {
      const v = locBy(el.dataset.v);
      sheet(`<h3>${esc(nm(v))} · ${t("updateAccess")}</h3>${["road", "boat", "cut_off"].map((a) => `<button class="big ${a === "road" ? "ok" : a === "boat" ? "" : "danger"}" data-x="${a}" style="margin-bottom:8px">${a === "cut_off" ? "⛔ " : a === "boat" ? "⛵ " : "🛣 "}${t(a)}</button>`).join("")}`,
        (bg, close) => bg.querySelectorAll("[data-x]").forEach((b) => b.addEventListener("click", () => { close(); queue("location.access", { location: v.code, access: b.dataset.x }); })));
    },
    occ(el) {
      const s = S.snap.shelters.find((x) => x.code === el.dataset.s);
      const pend = [...S.outbox].reverse().find((e) => e.type === "shelter.status" && e.payload.shelter === s.code && "occupancy" in e.payload);
      const cur = pend ? pend.payload.occupancy : s.occupancy;
      queue("shelter.status", { shelter: s.code, occupancy: Math.max(0, cur + +el.dataset.d) });
    },
    meals(el) {
      sheet(`<h3>${t("meals")}</h3><div class="pick">${[50, 100, 200, 500].map((n) => `<button data-n="${n}">+${n}</button>`).join("")}</div>`, (bg, close) =>
        bg.querySelectorAll("[data-n]").forEach((b) => b.addEventListener("click", () => { close(); queue("shelter.meals", { shelter: el.dataset.s, meals: +b.dataset.n, date: new Date().toISOString().slice(0, 10) }); })));
    },
    check(el) { queue("checklist.done", { item: el.dataset.c, done: el.dataset.done !== "1" }); },
    syncNow() { trySync(true); },
    lockNow() { S.unlocked = false; S.view = null; render(); },
    async forget() {
      if (S.outbox.length && !S.revoked) return toast(t("logoutWarn"), true);
      for (const k of KEYS) if (k !== "lang") await DB.del(k);
      Object.assign(S, { device: null, snap: null, outbox: [], media: [], seq: 0, log: [], unlocked: false, revoked: false, view: null, failed: 0, sentBySms: [] });
      render();
    },
  };

  root.addEventListener("click", (e) => {
    const el = e.target.closest("[data-a]");
    if (el && A[el.dataset.a]) { e.preventDefault(); A[el.dataset.a](el, e); }
  });

  // -------------------------------------------------------------- boot
  (async () => {
    try { await DB.open(); await load(); } catch (e) { screen.innerHTML = `<div class="scroll"><div class="callout bad">Storage unavailable: ${esc(e.message)}</div></div>`; return; }
    document.documentElement.lang = S.lang;
    render();
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/field/sw.js", { scope: "/field/" }).catch(() => {});
    window.addEventListener("online", () => trySync());
    // No background drain: sync only while the app is open and visible.
    setInterval(() => { if (document.visibilityState === "visible" && S.unlocked) trySync(); }, SYNC_EVERY_MS);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && S.unlocked) trySync(); });
  })();
})();
