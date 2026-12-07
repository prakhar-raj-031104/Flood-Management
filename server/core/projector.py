"""The event log and the projector.

record() is the single entry point for every change: console actions, field
phone batches, coded SMS and the drill all come through it. Each event carries
an id created by its client, so a batch that is resent after a dropped
connection is accepted again without duplicating anything.

apply() turns one event into changes to the projections. rebuild() throws the
projections away and replays the whole log, which proves that status is
computed from the log and never stored only in a mutable row.
"""
import threading
import uuid
from datetime import datetime

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import profiles
from .models import (
    PRIORITIES,
    TASK_RANK,
    ChecklistItem,
    Event,
    Location,
    Post,
    Request,
    Resource,
    Setting,
    Shelter,
    Task,
    VulnerablePerson,
)

_lock = threading.RLock()


class ProjectionError(Exception):
    pass


EVENT_TYPES = {
    "request.created", "request.verified", "request.priority_set", "request.merged",
    "request.resolved", "request.reopened", "request.note",
    "task.created", "task.reassigned", "task.resource_attached", "task.resource_released",
    "task.status", "task.cancelled", "task.conflict_resolved",
    "location.access", "shelter.status", "shelter.meals", "resource.status",
    "checklist.done", "handover.acknowledged", "profile.activated",
}


_PLAIN = {"assigned": "assigned", "accepted": "accepted", "en_route": "on the way", "reached": "reached",
          "done": "done", "cancelled": "cancelled"}


def _plain(status):
    return _PLAIN.get(status, str(status).replace("_", " "))


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ProjectionError(f"Bad id: {value!r}")


def _dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    d = parse_datetime(str(value))
    if d and timezone.is_naive(d):
        d = timezone.make_aware(d, timezone.utc)
    return d


def record(events, post=None, device_id="", source="console"):
    """Append events to the log and project them. Returns accepted / duplicate / rejected ids."""
    result = {"accepted": [], "duplicate": [], "rejected": []}
    ordered = sorted(events, key=lambda e: (e.get("device_seq") is None, e.get("device_seq") or 0))
    with _lock:
        for raw in ordered:
            try:
                eid = _uuid(raw.get("id"))
            except ProjectionError as exc:
                result["rejected"].append({"id": raw.get("id"), "reason": str(exc)})
                continue
            if Event.objects.filter(id=eid).exists():
                result["duplicate"].append(str(eid))
                continue
            etype = raw.get("type")
            if etype not in EVENT_TYPES:
                result["rejected"].append({"id": str(eid), "reason": f"Unknown event type {etype}"})
                continue
            try:
                with transaction.atomic():
                    seq = (Event.objects.aggregate(m=Max("seq"))["m"] or 0) + 1
                    ev = Event(
                        id=eid,
                        type=etype,
                        payload=raw.get("payload") or {},
                        post=post,
                        device_id=device_id or "",
                        device_seq=raw.get("device_seq"),
                        device_time=_dt(raw.get("device_time")),
                        server_time=_dt(raw.get("server_time")) or timezone.now(),
                        source=source,
                        seq=seq,
                    )
                    ev.save(force_insert=True)
                    apply(ev)
                result["accepted"].append(str(eid))
            except ProjectionError as exc:
                result["rejected"].append({"id": str(eid), "reason": str(exc)})
    return result


def emit(etype, payload, post=None, source="console", **extra):
    """Convenience for server-side actions: build one event and record it."""
    eid = str(uuid.uuid4())
    res = record([{"id": eid, "type": etype, "payload": payload, **extra}], post=post, source=source)
    if res["rejected"]:
        raise ProjectionError(res["rejected"][0]["reason"])
    return eid


def rebuild():
    """Discard every projection and replay the log from the first event."""
    with _lock, transaction.atomic():
        Resource.objects.update(status="available", assigned_task=None)
        Task.objects.all().delete()
        Request.objects.all().delete()
        Location.objects.update(access="road", access_updated_at=None, access_updated_by="")
        Shelter.objects.update(active=False, occupancy=0, meals_today=0, meals_date=None)
        ChecklistItem.objects.update(done=False, done_at=None, done_by="")
        Setting.put("active_hazard", "flood")
        n = 0
        for ev in Event.objects.order_by("seq").iterator():
            apply(ev)
            n += 1
    return n


# ---------------------------------------------------------------- projection


def _loc(code):
    loc = Location.objects.filter(code=code).first()
    if not loc:
        raise ProjectionError(f"Unknown location {code}")
    return loc


def _req(rid):
    r = Request.objects.filter(id=_uuid(rid)).first()
    if not r:
        raise ProjectionError(f"Unknown request {rid}")
    return r


def _task(tid):
    t = Task.objects.filter(id=_uuid(tid)).first()
    if not t:
        raise ProjectionError(f"Unknown task {tid}")
    return t


def _post(code):
    p = Post.objects.filter(code=code).first()
    if not p:
        raise ProjectionError(f"Unknown post {code}")
    return p


def _who(ev):
    return ev.post.code if ev.post else ev.source


def _label(ident):
    """Readable name for a device id (or a post code, which is returned as is)."""
    from .models import Device
    d = Device.objects.filter(device_id=ident).select_related("post").first()
    if d:
        return d.label or f"{d.post.code} phone …{ident[-4:]}"
    if len(ident) > 30:
        return f"unregistered phone …{ident[-4:]}"
    return ident


def _release(task):
    if task.resource_id:
        Resource.objects.filter(id=task.resource_id, assigned_task=task).update(status="available", assigned_task=None)


def apply(ev):
    p, t = ev.payload, ev.server_time
    handler = HANDLERS.get(ev.type)
    if handler:
        handler(ev, p, t)


def h_request_created(ev, p, t):
    rid = _uuid(p.get("request_id"))
    if Request.objects.filter(id=rid).exists():
        raise ProjectionError("Request already exists")
    hazard = p.get("hazard") or Setting.get("active_hazard", "flood")
    cat = profiles.category(hazard, p.get("category"))
    if not cat:
        raise ProjectionError(f"Unknown category {p.get('category')} for {hazard}")
    loc = _loc(p.get("location"))
    vuln = [v for v in p.get("vulnerability", []) if v in profiles.common()["vulnerability"]]
    auto, reason = profiles.triage(hazard, cat["code"], vuln)
    priority = p.get("priority_override") if p.get("priority_override") in PRIORITIES else auto
    if priority != auto:
        reason = f"Operator override from {auto.replace('_', '-')}: {p.get('override_reason', 'no reason given')}"
    vp = VulnerablePerson.objects.filter(code=p.get("vulnerable_person")).first() if p.get("vulnerable_person") else None
    n = Request.objects.count() + 1
    Request.objects.create(
        id=rid,
        ref=f"KHG-{n:04d}",
        hazard=hazard,
        category=cat["code"],
        phase=cat.get("phase", "response"),
        location=loc,
        caller_name=p.get("caller_name", "")[:80],
        caller_phone=p.get("caller_phone", "")[:20],
        description=p.get("description", ""),
        people_count=max(1, int(p.get("people_count") or 1)),
        vulnerability=vuln,
        vulnerable_person=vp,
        source=ev.source if ev.source != "drill" else p.get("channel", "call"),
        priority=priority,
        priority_auto=auto,
        priority_reason=reason[:200],
        created_by=ev.post,
        created_at=t,
        device_time=ev.device_time,
        intake_seconds=p.get("intake_seconds"),
        updated_at=t,
        # A report filed by a field post is verified by that post's presence.
        verified_by=ev.post.code if ev.source == "field" and ev.post else "",
        verified_method="field_report" if ev.source == "field" else "",
    )


def h_request_verified(ev, p, t):
    r = _req(p.get("request_id"))
    r.verified_by = _who(ev)
    r.verified_method = p.get("method", "call_back")
    r.updated_at = t
    r.save()


def h_priority(ev, p, t):
    r = _req(p.get("request_id"))
    if p.get("priority") not in PRIORITIES:
        raise ProjectionError("Bad priority")
    r.priority = p["priority"]
    r.priority_reason = f"Set by {_who(ev)}: {p.get('reason', '')}"[:200]
    r.updated_at = t
    r.save()
    r.tasks.filter(status__in=["assigned", "accepted", "en_route", "reached"]).update(priority=r.priority)


def h_merged(ev, p, t):
    r = _req(p.get("request_id"))
    into = _req(p.get("into"))
    if r.id == into.id:
        raise ProjectionError("Cannot merge into itself")
    r.status = "merged"
    r.merged_into = into
    r.updated_at = t
    r.save()
    for task in r.tasks.all():
        if task.is_open:
            _release(task)
            task.status = "cancelled"
            task.note = f"Merged into {into.ref}"
            task.save()
    into.people_count = max(into.people_count, r.people_count)
    into.vulnerability = sorted(set(into.vulnerability) | set(r.vulnerability))
    if PRIORITIES.index(r.priority) < PRIORITIES.index(into.priority):
        into.priority = r.priority
        into.priority_reason = f"Raised by merged duplicate {r.ref}"
    into.updated_at = t
    into.save()


def h_resolved(ev, p, t):
    r = _req(p.get("request_id"))
    if r.status in ("resolved", "merged"):
        return
    if p.get("confirmed_by") not in ("beneficiary", "field_officer"):
        raise ProjectionError("Resolution needs a confirmation by the beneficiary or the field officer")
    r.status = "resolved"
    r.resolved_at = t
    r.confirmed_by_type = p["confirmed_by"]
    r.confirmed_by_name = p.get("name", "")[:80]
    r.confirmed_via = _who(ev)
    r.updated_at = t
    r.save()
    for task in r.tasks.all():
        if task.is_open:
            _release(task)
            task.status = "cancelled"
            task.note = (task.note + " · closed with request").strip(" ·")
            task.save()


def h_reopened(ev, p, t):
    r = _req(p.get("request_id"))
    r.status = "in_progress" if r.tasks.exists() else "new"
    r.resolved_at = None
    r.confirmed_by_type = r.confirmed_by_name = ""
    r.updated_at = t
    r.save()


def h_note(ev, p, t):
    r = _req(p.get("request_id"))
    r.updated_at = t
    r.save()


def h_task_created(ev, p, t):
    tid = _uuid(p.get("task_id"))
    if Task.objects.filter(id=tid).exists():
        raise ProjectionError("Task already exists")
    req = _req(p["request_id"]) if p.get("request_id") else None
    if req and req.status in ("resolved", "merged"):
        raise ProjectionError(f"{req.ref} is already closed")
    kind = profiles.task_kind(p.get("kind"))
    post = _post(p.get("post"))
    loc = _loc(p["location"]) if p.get("location") else (req.location if req else None)
    n = Task.objects.count() + 1
    task = Task.objects.create(
        id=tid,
        ref=f"T-{n:04d}",
        request=req,
        kind=p.get("kind"),
        department=p.get("department") or kind.get("dept", "circle"),
        post=post,
        location=loc,
        note=p.get("note", "")[:200],
        priority=req.priority if req else p.get("priority", "routine"),
        created_at=t,
        last_move_at=t,
        daily_for=p.get("daily_for"),
    )
    if p.get("resource"):
        _attach(task, p["resource"])
    if req:
        if req.first_task_at is None:
            req.first_task_at = t
        if req.status == "new":
            req.status = "in_progress"
        req.updated_at = t
        req.save()


def _attach(task, code):
    res = Resource.objects.filter(code=code).first()
    if not res:
        raise ProjectionError(f"Unknown resource {code}")
    if res.status == "out_of_service":
        raise ProjectionError(f"{res.name} is out of service")
    if res.assigned_task_id and res.assigned_task_id != task.id:
        stock = profiles.common()["resource_kinds"].get(res.kind, {}).get("stock")
        if not stock:
            raise ProjectionError(f"{res.name} is already on task {res.assigned_task.ref}")
    _release(task)
    task.resource = res
    task.save()
    if not profiles.common()["resource_kinds"].get(res.kind, {}).get("stock"):
        res.status = "assigned"
        res.assigned_task = task
        res.save()


def h_reassigned(ev, p, t):
    task = _task(p.get("task_id"))
    task.post = _post(p.get("post"))
    task.status = "assigned"
    task.status_device = ""
    task.last_move_at = t
    task.created_at = t  # the new post's clock to accept starts now
    task.save()


def h_attach(ev, p, t):
    task = _task(p.get("task_id"))
    if not task.is_open:
        raise ProjectionError("Task is closed")
    _attach(task, p.get("resource"))
    task.last_move_at = t
    task.save()


def h_release(ev, p, t):
    task = _task(p.get("task_id"))
    _release(task)
    task.resource = None
    task.save()


def h_task_status(ev, p, t):
    task = _task(p.get("task_id"))
    new = p.get("status")
    if new not in TASK_RANK or new == "assigned":
        raise ProjectionError(f"Bad status {new}")
    who = ev.device_id or _who(ev)
    when = (ev.device_time or t).astimezone(timezone.get_current_timezone()).strftime("%H:%M")
    if task.status in ("done", "cancelled") and new != task.status:
        task.conflict = True
        task.conflict_note = (f"{_label(who)} sent \"{_plain(new)}\" at {when}, but this task is already "
                              f"{_plain(task.status)}. Check with the team.")
        task.save()
        return
    if TASK_RANK.get(new, 0) < TASK_RANK.get(task.status, 0) and task.status_device and who != task.status_device:
        task.conflict = True
        task.conflict_note = (
            f"Two phones disagree: {_label(who)} says \"{_plain(new)}\" ({when}), but {_label(task.status_device)} "
            f"already said \"{_plain(task.status)}\". Call the team and confirm which is true."
        )
        task.save()
        return
    task.status = new
    task.status_device = who
    task.last_move_at = t
    if new == "accepted" and not task.accepted_at:
        task.accepted_at = t
    if p.get("note"):
        task.note = p["note"][:200]
    if new == "done":
        task.done_at = t
        _release(task)
    task.save()


def h_task_cancelled(ev, p, t):
    task = _task(p.get("task_id"))
    _release(task)
    task.status = "cancelled"
    task.note = p.get("reason", "")[:200]
    task.conflict = False
    task.save()


def h_conflict_resolved(ev, p, t):
    task = _task(p.get("task_id"))
    status = p.get("status", task.status)
    if status not in TASK_RANK:
        raise ProjectionError("Bad status")
    task.status = status
    task.status_device = _who(ev)
    task.conflict = False
    task.conflict_note = ""
    task.last_move_at = t
    if status == "done":
        task.done_at = t
        _release(task)
    task.save()


def h_access(ev, p, t):
    loc = _loc(p.get("location"))
    if p.get("access") not in ("road", "boat", "cut_off"):
        raise ProjectionError("Bad access status")
    loc.access = p["access"]
    loc.access_updated_at = t
    loc.access_updated_by = _who(ev)
    loc.save()
    if p.get("apply_to_children", True):
        Location.objects.filter(parent=loc, level="tola").update(
            access=p["access"], access_updated_at=t, access_updated_by=_who(ev)
        )


def h_shelter(ev, p, t):
    s = Shelter.objects.filter(code=p.get("shelter")).first()
    if not s:
        raise ProjectionError("Unknown shelter")
    if "active" in p:
        s.active = bool(p["active"])
    if "occupancy" in p:
        s.occupancy = max(0, int(p["occupancy"]))
        if s.occupancy:
            s.active = True
    s.save()


def h_meals(ev, p, t):
    s = Shelter.objects.filter(code=p.get("shelter")).first()
    if not s:
        raise ProjectionError("Unknown shelter")
    try:
        day = datetime.fromisoformat(str(p["date"])[:10]).date() if p.get("date") else timezone.localdate(t)
    except ValueError:
        raise ProjectionError("Bad date")
    if s.meals_date != day:
        s.meals_today = 0
        s.meals_date = day
    s.meals_today += max(0, int(p.get("meals", 0)))
    s.save()


def h_resource(ev, p, t):
    r = Resource.objects.filter(code=p.get("resource")).first()
    if not r:
        raise ProjectionError("Unknown resource")
    if p.get("status") == "out_of_service":
        if r.assigned_task_id:
            raise ProjectionError("Release it from its task first")
        r.status = "out_of_service"
    else:
        r.status = "assigned" if r.assigned_task_id else "available"
    if "verified" in p:
        r.verified = bool(p["verified"])
    r.save()


def h_checklist(ev, p, t):
    item = ChecklistItem.objects.filter(code=p.get("item")).first()
    if not item:
        raise ProjectionError("Unknown checklist item")
    item.done = p.get("done", True)
    item.done_at = t if item.done else None
    item.done_by = _who(ev) if item.done else ""
    item.save()


def h_profile(ev, p, t):
    if p.get("hazard") not in [x["code"] for x in profiles.all_profiles()]:
        raise ProjectionError("Unknown hazard profile")
    Setting.put("active_hazard", p["hazard"])


HANDLERS = {
    "request.created": h_request_created,
    "request.verified": h_request_verified,
    "request.priority_set": h_priority,
    "request.merged": h_merged,
    "request.resolved": h_resolved,
    "request.reopened": h_reopened,
    "request.note": h_note,
    "task.created": h_task_created,
    "task.reassigned": h_reassigned,
    "task.resource_attached": h_attach,
    "task.resource_released": h_release,
    "task.status": h_task_status,
    "task.cancelled": h_task_cancelled,
    "task.conflict_resolved": h_conflict_resolved,
    "location.access": h_access,
    "shelter.status": h_shelter,
    "shelter.meals": h_meals,
    "resource.status": h_resource,
    "checklist.done": h_checklist,
    "handover.acknowledged": lambda ev, p, t: None,
    "profile.activated": h_profile,
}
