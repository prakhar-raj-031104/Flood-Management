# Aapda Setu · आपदा सेतु

**Flood management system for the District Control Room, Khagaria (Bihar).**
Working prototype for problem statement PS4. Proposal by IIT Bhilai.

One record follows each emergency through every step:

1. **Report.** A caller phones the control room, a field team reports from a phone, or someone sends a coded SMS.
2. **Assign.** The control room splits the request into tasks: a boat, a medical team, a shelter place.
3. **Update.** Each team updates its task from its phone.
4. **Close.** The request closes only when the person who was helped confirms it.

Field phones work with **no network**. Reports are saved on the phone and sent on their own when the signal comes back. If a send is repeated, the server counts it only once.

![Control room home](docs/screenshots/console-home.png)

> All data in this prototype is **sample data**. It covers the 7 blocks of Khagaria and uses real block names, but village details, people, phone numbers and resources are made up. `import_registers` replaces it with the district's real lists.

---

## Quick start (5 minutes)

You need Python 3.11 or newer.

```bash
git clone https://github.com/prakhar-raj-031104/Flood-Management.git
```

```bash
cd Flood-Management && pip install -r requirements.txt
```

```bash
cd server && export DEBUG=1
```

```bash
python manage.py migrate && python manage.py seed
```

```bash
python manage.py runserver
```

Open <http://127.0.0.1:8000>. The landing page links to both apps:

| App | URL | Who uses it |
|---|---|---|
| Control room console | `/console/` | Control room operators, the DM, the SDO, department desks |
| Field app | `/field/` | Circle field teams, CO, PHC, on a low-cost Android phone |

### Demo logins

**Every demo post uses PIN `123`.**

| Post | Role |
|---|---|
| `CR-OP1`, `CR-OP2`, `CR-HEAD` | Control room operators and in-charge |
| `SDO-SADAR`, `SDO-GOGRI` | Sub-divisional officers |
| `CO-GOGRI` (and other COs) | Circle officers |
| `FT-GOGRI-1`, `FT-ALAULI-1` | Circle field teams (field app) |
| `PHC-GOGRI` (and other PHCs), `CIVIL-SURGEON` | Health posts |
| Department desks (`WRD-EE`, `PHED-EE`, `SDRF-1`, …) | Line departments and SDRF |

Before real use, change every PIN with `set_pin`. Real PINs must have 4–8 digits.

After 5 wrong PINs, a post is locked for 5 minutes.

---

## The demo from the proposal (about 4 minutes)

Open two browser windows side by side.

**Field phone, with no signal**

1. Open `/field/` and log in as `FT-GOGRI-1`, PIN `123`.
2. Tap the green **Signal** button at the top and choose **No signal**.
3. Tap **🆘 Report an emergency** (tap **English** at the top if the app is in Hindi). Choose *People stranded by water*. Choose the village Mahesh Khunt (Gogri › Jamalpur panchayat). Choose 3 people and *Pregnant woman*, then send.
   The report is saved on the phone and shows *waiting to send*. The app offers a coded SMS as a fallback.
4. Switch **Signal** back to **Normal**. The outbox sends on its own.

**Control room**

5. Open `/console/` and log in as `CR-OP1`, PIN `123`.
   The new request is at the top of **Home**, marked *Life-threatening*. A pregnant woman raises the priority by rule.
6. Open it. The system suggests a **boat rescue** (the nearest free boat) and **medical support** (PHC Gogri). Tick both and click **Assign selected tasks**.

**Field teams finish the work**

7. On the field phone, open the boat task: **Accepted → On the way → Reached → Done**.
8. In a private window, log in to `/field/` as `PHC-GOGRI`, PIN `123`, and complete the medical task the same way.
9. When the last task is done, the phone asks: *Was help received and confirmed?* Choose **Yes, the beneficiary confirmed**. The request closes on the console.

**Extra things to try**

* **Weak signal.** Some sends fail and some replies are lost. The phone sends again, and the server answers *duplicate (safely ignored)*. Nothing is counted twice.
* **Late tasks.** If a task is not accepted or does not move in time, it rises to *Needs attention now* on Home.
* **Clash.** Two phones report different statuses for one task. Both updates are kept and the operator confirms the true one.
* **More tools › Practice drill.** Replays a scripted flood day of 14 events on a fast clock, with callers, field phones, SMS and one clash. Then **More tools › Results** scores the drill on the five measures from the proposal.
* **More tools › Daily report** and **Shift handover** are made from the same data and can be printed.
* **Hazard profile** at the top switches to Cold wave, Fire, Lightning or Heatwave. Each profile has its own categories, tasks and time limits.

---

## What is in the console

The left menu has four main items. Everything else is under **More tools**.

| Menu | What it is for |
|---|---|
| **Home** | What needs action now: late, unassigned or clashing work, key numbers, the district map and recent activity. A "How this works" guide sits at the top; hide it once read. |
| **New call** (F2) | Log a phone call in under 60 seconds. Pick from lists first and type last. Keys 1–9 choose the category. Possible duplicates are shown while you type. |
| **Requests** | Every report, open and closed. Open one to verify it, assign tasks, merge duplicates or close it. |
| **Team tasks** | Board of all tasks by status. Late tasks are outlined in red. |
| *More tools* › Boats, camps & places | Village road access, shelters and kitchens, boats and teams, vulnerable persons. Vulnerable persons are restricted and every view is logged. |
| *More tools* › Before-flood checklist | Preparedness items, each with an owner post and a due date. |
| *More tools* › Daily report / Shift handover | Made from live data; printable. |
| *More tools* › SMS messages | Coded SMS received through the gateway. |
| *More tools* › Full history | The event log every screen is computed from. *Rebuild* replays it from scratch. |
| *More tools* › Practice drill / Results | Scripted flood day and the five measures of success. |
| *More tools* › Phones & settings | Registered phones (revoke a lost one), hazard profiles, posts. |

---

## How it works (short version)

* **One log of events, never edited.** Every action (a request created, a task assigned, a status changed) is stored as an event. Each event has an id made on the device. Every screen is computed from this log, so the history is complete and can be checked. More detail is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
* **Offline first.** The field app keeps an outbox on the phone. It sends batches of up to 10 events, compressed with gzip, and sends photos and voice notes only after the text, on a good link. The PIN unlocks the app without network.
* **Rules, not guesswork.** Each hazard profile ([`server/core/profiles/`](server/core/profiles)) sets the base priority of each category, the vulnerabilities that raise it, the tasks to suggest, and the time limits for each priority.
* **Permissions follow posts.** Only the control room assigns tasks. A field post updates only its own tasks. Vulnerable-person records are visible only to the control room, health posts in their block, and posts with a task for that person.
* **Coded SMS fallback.** `KHG <place code> <category letter> [people] [vulnerability letters]` reports a new request, for example `KHG 51021 S 3 P`. `KHG D <task ref>` marks a task done.

---

## Running in production

The prototype is built to production standards. It needs the district's real data and a server.

1. Copy `.env.example` to `.env` and fill it in. Set a long random `SECRET_KEY`, the real host name, and `SECURE_COOKIES=1` behind HTTPS.
2. Run:

```bash
docker compose up -d --build
```

This starts PostgreSQL and the app. Gunicorn serves the app with migrations applied on start. Static files are compressed and served by whitenoise. Set `SEED_DEMO=0` for real use.

3. Load the real lists. Column formats are in [docs/DATA.md](docs/DATA.md).

```bash
docker compose exec web python manage.py import_registers locations villages.csv
```

4. Change every demo PIN:

```bash
docker compose exec web python manage.py set_pin CR-HEAD
```

Without Docker: set `DATABASE_URL=postgres://…` and run `gunicorn aapda.wsgi` from `server/` after `migrate` and `collectstatic`.

### Checks

```bash
cd server && DEBUG=1 python manage.py test core
```

There are 44 tests. They cover triage rules, the append-only log, resent batches, rebuild, task lifecycle, clashes, late tasks, duplicates, SMS parsing, permissions, login lockout, CSRF and the field sync API. CI (`.github/workflows/ci.yml`) also runs `check --deploy`, a check for missing migrations, and a syntax check of the JavaScript.

---

## Honest notes

* **Field client.** The proposal specifies a native Kotlin Android app with a local database for the field. This prototype uses an offline-first web app (PWA) that follows the same sync protocol, so the whole flow can be shown in a browser. The server API does not change when the Kotlin app replaces it.
* **Map.** The district map is a simple offline drawing of block outlines and rivers. It needs no paid map service. Real boundaries can replace it.
* **SMS gateway.** `/api/sms/gateway` accepts messages from any provider that can POST with a shared key (`SMS_GATEWAY_KEY`). No provider is wired in yet.
* **Docker.** The image definition is included. The production settings were checked with gunicorn and `DEBUG=0`, but the image build itself could not be tested in the build sandbox.

## Repository layout

```
server/
  aapda/                 Django settings and URLs
  core/
    models.py            Event log and projected tables
    projector.py         Applies events to tables; rebuild()
    profiles/*.json      Hazard profiles (flood, cold wave, fire, lightning, heatwave)
    queries.py           Dashboard, suggestions, reports, metrics
    views.py             Console API, field API, pages
    auth.py              Logins, device tokens, permissions
    sms.py, daily.py, drill.py
    management/commands/ seed, import_registers, set_pin, run_drill
    static/console/      Control room console (no build step)
    static/field/        Field PWA with service worker
    tests.py
docs/                    Architecture, data formats, screenshots
```
