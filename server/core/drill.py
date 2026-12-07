"""Drill replay: a scripted flood day fed into the live system.

Requests arrive on a compressed clock as if from callers, field phones and
coded SMS. The control room triages, tasks and dispatches them for real. Field
teams are simulated: tasks created against drill requests move through
accepted, on the way, reached and done, and requests close on a confirmation.
One scripted clash between two phones tests conflict handling.
"""
import logging
import random
import threading
import time
import uuid

from django.db import close_old_connections, connection
from django.utils import timezone

from .models import Post, Request, Task
from .projector import record

log = logging.getLogger(__name__)

# (scripted minute, kind, data)
SCRIPT = [
    (0, "request", {"key": "telihar", "category": "stranded", "location": "71011", "people_count": 9, "vulnerability": ["elderly"],
                    "caller_name": "Mukhiya, Telihar", "caller_phone": "9000000101", "description": "Nine people on a rooftop, water rising, one elderly man unwell"}),
    (2, "access", {"location": "7201", "access": "cut_off"}),
    (3, "request", {"key": "labour", "category": "medical", "location": "51021", "people_count": 1, "vulnerability": ["pregnant"],
                    "post": "FT-GOGRI-1", "source": "field", "description": "Woman in labour, village by boat only"}),
    (5, "request", {"key": "telihar_dup", "category": "stranded", "location": "71012", "people_count": 6, "vulnerability": [],
                    "caller_name": "Neighbour", "caller_phone": "9000000102", "description": "Family stranded near the school, Telihar"}),
    (6, "sms", {"body": "KHG 6102 S 5 E", "from": "9000000103"}),
    (8, "request", {"key": "kanjri_food", "category": "food_water", "location": "7202", "people_count": 60, "vulnerability": ["infant"],
                    "caller_name": "Ward member", "caller_phone": "9000000104", "description": "No dry ration for two days, small children"}),
    (10, "shelter", {"shelter": "SH-7-1", "occupancy": 210}),
    (12, "request", {"key": "seepage", "category": "embankment", "location": "5202", "people_count": 300, "vulnerability": [],
                     "caller_name": "Chowkidar", "caller_phone": "9000000105", "description": "Seepage on the embankment near the temple"}),
    (15, "request", {"key": "drowning", "category": "drowning", "location": "6202", "people_count": 1, "vulnerability": [],
                     "caller_name": "Villager", "caller_phone": "9000000106", "description": "Boy swept away while crossing"}),
    (18, "request", {"key": "cattle", "category": "livestock", "location": "7102", "people_count": 1, "vulnerability": [],
                     "caller_name": "Farmer", "caller_phone": "9000000107", "description": "12 cattle on the embankment, no fodder"}),
    (20, "meals", {"shelter": "SH-7-1", "meals": 420}),
    (22, "request", {"key": "road", "category": "damage_road", "location": "5101", "people_count": 1, "vulnerability": [],
                     "post": "FT-GOGRI-1", "source": "field", "description": "Culvert washed out on the PMGSY road"}),
    (25, "request", {"key": "kanjri_shelter", "category": "shelter", "location": "72021", "people_count": 30, "vulnerability": ["pregnant"],
                     "caller_name": "ASHA worker", "caller_phone": "9000000108", "description": "Houses flooded, need camp place"}),
    (28, "clash", {}),
]
END_MINUTE = 40

_state = {"running": False, "started_at": None, "speed": 3.0, "fired": 0, "log": [], "keys": {}, "minute": 0}
_thread = None
_stop = threading.Event()


def status():
    return {
        "running": _state["running"], "started_at": _state["started_at"], "speed": _state["speed"],
        "minute": round(_state["minute"], 1), "end_minute": END_MINUTE, "fired": _state["fired"],
        "total": len(SCRIPT), "log": _state["log"][-40:],
        "script": [{"minute": m, "kind": k, "text": _describe(k, d)} for m, k, d in SCRIPT],
    }


def _describe(kind, d):
    if kind == "request":
        return f"{d['category'].replace('_', ' ')} at {d['location']} ({d.get('source', 'call')})"
    if kind == "sms":
        return f"coded SMS: {d['body']}"
    if kind == "access":
        return f"{d['location']} becomes {d['access'].replace('_', ' ')}"
    if kind == "shelter":
        return f"camp {d['shelter']} occupancy {d['occupancy']}"
    if kind == "meals":
        return f"kitchen {d['shelter']} +{d['meals']} meals"
    return "two phones send clashing updates for one task"


def _note(text):
    _state["log"].append({"at": timezone.now().isoformat(), "minute": round(_state["minute"], 1), "text": text})


def start(speed=3.0, post=None):
    global _thread
    if _state["running"]:
        return
    _stop.clear()
    _state.update(running=True, started_at=timezone.now().isoformat(), speed=max(0.2, min(speed, 60.0)),
                  fired=0, log=[], keys={}, minute=0)
    _note("Drill started: replay of a flood day")
    _thread = threading.Thread(target=_run, args=(post.code if post else "CR-OP2",), daemon=True)
    _thread.start()


def stop():
    _stop.set()


def _ev(etype, payload):
    return {"id": str(uuid.uuid4()), "type": etype, "payload": payload}


def _fire(kind, d, operator):
    from .sms import receive
    if kind == "request":
        rid = str(uuid.uuid4())
        _state["keys"][d["key"]] = rid
        post = Post.objects.get(code=d.get("post", "CR-OP2"))
        payload = {k: v for k, v in d.items() if k not in ("key", "post", "source")}
        payload.update(request_id=rid, hazard="flood", channel=d.get("source", "call"),
                       intake_seconds=random.randint(35, 75) if d.get("source", "call") == "call" else None)
        src = "field" if d.get("source") == "field" else "drill"
        record([_ev("request.created", payload)], post=post, source=src,
               device_id=f"drill-{post.code}" if src == "field" else "")
    elif kind == "sms":
        receive(d["from"], d["body"], via="gateway")
    elif kind == "access":
        record([_ev("location.access", d)], post=Post.objects.filter(code="FT-GOGRI-1").first(), source="drill")
    elif kind == "shelter":
        record([_ev("shelter.status", d)], post=Post.objects.filter(code="CO-BELDAUR").first(), source="drill")
    elif kind == "meals":
        record([_ev("shelter.meals", d)], post=Post.objects.filter(code="CO-BELDAUR").first(), source="drill")
    elif kind == "clash":
        t = Task.objects.filter(request_id__in=list(_state["keys"].values()), status="reached").first() or \
            Task.objects.filter(request_id__in=list(_state["keys"].values()), status="en_route").first()
        if t:
            stale = "accepted" if t.status == "en_route" else "en_route"
            record([_ev("task.status", {"task_id": str(t.id), "status": stale, "note": "sent from a second phone after a long offline spell"})],
                   post=t.post, source="drill", device_id=f"drill-{t.post.code}-phone2")
            _note(f"Clash injected on {t.ref}")
            return
        _note("No moving task to clash on yet; skipped")
        return
    _note(_describe(kind, d))


NEXT = {"assigned": "accepted", "accepted": "en_route", "en_route": "reached", "reached": "done"}


def _advance_field():
    ids = list(_state["keys"].values())
    for t in Task.objects.filter(request_id__in=ids, status__in=list(NEXT)).select_related("post", "request"):
        if t.conflict or random.random() > 0.45:
            continue
        nxt = NEXT[t.status]
        record([_ev("task.status", {"task_id": str(t.id), "status": nxt})], post=t.post, source="drill",
               device_id=f"drill-{t.post.code}")
    for r in Request.objects.filter(id__in=ids, status="in_progress"):
        tasks = list(r.tasks.exclude(status="cancelled"))
        if tasks and all(t.status == "done" for t in tasks):
            record([_ev("request.resolved", {"request_id": str(r.id), "confirmed_by": "beneficiary",
                                             "name": r.caller_name or "beneficiary"})],
                   post=tasks[0].post, source="drill")
            _note(f"{r.ref} closed: beneficiary confirmed help received")


def _run(operator):
    close_old_connections()
    t0 = time.monotonic()
    last_advance = 0.0
    try:
        while not _stop.is_set():
            minute = (time.monotonic() - t0) / _state["speed"]
            _state["minute"] = minute
            while _state["fired"] < len(SCRIPT) and SCRIPT[_state["fired"]][0] <= minute:
                m, kind, d = SCRIPT[_state["fired"]]
                try:
                    _fire(kind, d, operator)
                except Exception as exc:  # a broken step must not end the drill
                    log.exception("drill step failed")
                    _note(f"Step at minute {m} failed: {exc}")
                _state["fired"] += 1
            if minute - last_advance >= 2:
                last_advance = minute
                try:
                    _advance_field()
                except Exception:
                    log.exception("drill field simulation failed")
            if minute >= END_MINUTE:
                _note("Drill finished")
                break
            time.sleep(0.5)
    finally:
        _state["running"] = False
        if _stop.is_set():
            _note("Drill stopped by the control room")
        connection.close()
