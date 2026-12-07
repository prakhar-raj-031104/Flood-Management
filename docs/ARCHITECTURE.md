# Architecture

## One idea: a log of events

Every change is written as an **event** in one table (`core.Event`). Events are never edited or deleted, and `Event.save()` refuses updates. The tables the screens read (`Request`, `Task`, and the live columns of `Location`, `Shelter` and `Resource`) are **projections**: `core/projector.py` computes them from the events.

This gives the district three things:

* **A full history.** Who did what, when, and from which device. *More tools › Full history* shows it.
* **Safe resends.** The device that creates an event also makes its id, a UUID. When a phone sends a batch again after a lost reply, the server finds the ids it already has and answers `duplicate`. Nothing is counted twice.
* **Rebuild.** `projector.rebuild()` clears the projections and replays the whole log. The result must be identical, and a test checks this. The console offers it under *Full history › Rebuild*.

```
 Field phone (PWA)      Control room console      SMS gateway
   outbox in IndexedDB     session + CSRF           shared key
        │ gzip batches            │                      │
        ▼                         ▼                      ▼
   /api/field/sync          /api/events            /api/sms/gateway
        └──────────── permission check (auth.py) ────────┘
                                  │
                       projector.record()  ──►  Event (append-only)
                                  │
                       handlers per event type
                                  ▼
             Request · Task · Location.access · Shelter · Resource
                                  │
                queries.py (home, suggestions, reports, metrics)
```

## Event envelope

```json
{
  "id": "6f1c…",                 // UUID made on the device
  "type": "task.status",
  "device_time": "2026-07-14T10:42:05+05:30",
  "device_seq": 17,              // order of events on that device
  "payload": { "task_id": "…", "status": "reached" }
}
```

The server adds `seq` (the order it received events), `server_time`, the post and the device. It ignores any `server_time` the client sends. Within a batch, events are applied in `device_seq` order.

### Event types

| Type | Sent by | Effect |
|---|---|---|
| `request.created` | console, field, SMS | New request. Priority is set by the hazard profile's rules. |
| `request.verified` | control room | Marks it confirmed by a call back or by the nearest field post. |
| `request.priority_set` | control room | Overrides the priority. A reason is required. |
| `request.merged` | control room | Joins a duplicate into another request. |
| `request.note` | any | Adds a note. |
| `request.resolved` | control room, or a post holding a task | Closes the request. Needs who confirmed: the beneficiary or the field officer. |
| `request.reopened` | control room | Reopens it. |
| `task.created` | control room | One task for one post, with an optional resource. |
| `task.reassigned`, `task.cancelled` | control room | Changes or cancels a task. |
| `task.resource_attached`, `task.resource_released` | control room | Adds or frees a boat, team or vehicle. |
| `task.status` | the post that owns the task | `accepted → en_route → reached → done` |
| `task.conflict_resolved` | control room | Confirms the true status after a clash. |
| `location.access` | any | Road / boat only / cut off. |
| `shelter.status`, `shelter.meals` | any | Camp open or closed, occupancy, meals served. |
| `resource.status` | control room | Resource available, deployed or out of order. |
| `checklist.done` | the owner post | A preparedness item is done. |
| `handover.acknowledged` | control room | The shift handover was read. |
| `profile.activated` | control room | Switches the active hazard profile. |

### Clashes

Each task stores its status and the device that set it. Suppose a different device sends a *lower* status, for example `en_route` after another phone already said `reached`. The task keeps the higher status, sets `conflict`, and raises the clash on Home. Both events stay in the log, and an operator confirms the true status with `task.conflict_resolved`.

## Field sync protocol

1. **Register once, online.** `POST /api/field/register` takes `{post, pin, device_id, label}` and returns a device token and the post's area snapshot. The phone stores a salted hash of the PIN, so it can unlock later without network.
2. **Sync.** `POST /api/field/sync` with `Authorization: Bearer <token>` and the body `{events: [...], diagnostics: {...}}`. The body may be gzip-compressed (`Content-Encoding: gzip`, 2 MB at most). A batch holds at most 200 events, and the app sends 10.
3. **Response:** `{accepted: [ids], duplicate: [ids], rejected: [{id, reason}], snapshot: {...}, server_time}`. The phone removes accepted and duplicate events from its outbox. It shows rejected ones to the user.
4. **Media.** `POST /api/field/media` takes photos and voice notes (3 MB at most), which are sent only after the text and only on a good link. The server answers 409 if the request or task they belong to has not arrived yet, and the phone tries again later.
5. **Lost phone.** The control room revokes the device under *Phones & settings*. Its token stops working at once.

The web field app simulates the network so the demo can show this:

| Signal | Behaviour |
|---|---|
| Normal | Sends at once |
| Weak | 30% of sends fail; 30% of replies are lost after the server saved the batch |
| No signal | Nothing sent; reports wait in the outbox |

## Hazard profiles

`core/profiles/<hazard>.json` (flood, cold_wave, fire, lightning, heatwave) plus `_common.json`. Each profile lists:

* **categories**, each with a base priority, the vulnerabilities that raise it one step (`bump_on`), the tasks to suggest (`tasks`, `vuln_tasks`), and `boat_if_cut_off`;
* **time limits** in minutes per priority: accept, start moving, assign;
* **daily tasks**, for example cold-wave bonfires, which are not counted as late.

Adding a hazard means adding a JSON file. No code changes are needed.

## Coded SMS

| Message | Meaning |
|---|---|
| `KHG <place code> <category> [people] [vulnerabilities]` | New request. Example: `KHG 51021 S 3 P` means 3 people stranded at tola 51021, with a pregnant woman. |
| `KHG D <task ref> [B\|F]` | Task done. B = the beneficiary confirmed, F = the field officer confirmed. |
| `KHG A <place code> R\|B\|C` | Access: by road / boat only / cut off. |

Flood category letters: S stranded, W drowning, M medical, H house collapsed, B embankment, F food/water, C shelter/camp, L livestock, X disease, R road, P handpump, G public building.
Vulnerability letters: P pregnant, I infant, E elderly, D disability, K sick.

## Security

* Accounts belong to **posts**, not people. PINs are stored as salted SHA-256 hashes. After 5 wrong PINs a post is locked for 5 minutes. `set_pin` rotates a PIN.
* The console uses a Django session with CSRF protection. Phones use a device token that can be revoked.
* `DEBUG` is off by default, and `SECRET_KEY` is required when it is off. Production also sets secure cookies, turns on HSTS when `SECURE_HSTS_SECONDS` is set, and serves static files compressed through whitenoise.
* Vulnerable-person records are visible only to the control room, a health post in its own block, or a post holding a task for that person. Every view is written to `ViewLog`.
