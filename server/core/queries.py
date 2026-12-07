"""Read side: every screen is computed here from the projections."""
import math
import statistics
from datetime import timedelta
from pathlib import Path

from django.db.models import Max, Q, Sum
from django.utils import timezone

from . import profiles
from .models import (
    PRIORITY_RANK,
    ChecklistItem,
    Device,
    Event,
    Location,
    Post,
    Request,
    Resource,
    Setting,
    Shelter,
    SyncBatch,
    Task,
)


def active_hazard():
    return Setting.get("active_hazard", "flood")


def km(a, b):
    (lat1, lon1), (lat2, lon2) = a, b
    if None in (lat1, lon1, lat2, lon2):
        return None
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 1)


def iso(dt):
    return dt.isoformat() if dt else None


def cursor():
    return Event.objects.aggregate(m=Max("seq"))["m"] or 0


# --------------------------------------------------------------- serializers


def loc_brief(loc):
    if not loc:
        return None
    lat, lon = loc.point()
    village = loc.ancestor("village")
    block = loc.ancestor("block")
    return {
        "code": loc.code,
        "name": loc.name,
        "name_hi": loc.name_hi,
        "label": loc.label(),
        "label_hi": loc.label_hi(),
        "level": loc.level,
        "lat": lat,
        "lon": lon,
        "access": (village or loc).access,
        "block": block.name if block else "",
        "block_code": block.code if block else "",
    }


def task_overdue(task, now=None):
    """Return (kind, minutes over the limit) for a task that is not moving, else None."""
    now = now or timezone.now()
    if not task.is_open or task.daily_for:
        return None  # scheduled daily duties are tracked on the duty list, not escalated
    hazard = task.request.hazard if task.request_id else active_hazard()
    limit = profiles.sla(hazard, task.priority)
    if task.status == "assigned":
        over = (now - task.created_at).total_seconds() / 60 - limit["accept"]
        return ("not_accepted", int(over)) if over > 0 else None
    over = (now - task.last_move_at).total_seconds() / 60 - limit["move"]
    return ("not_moving", int(over)) if over > 0 else None


def ser_task(t, now=None):
    od = task_overdue(t, now)
    kind = profiles.task_kind(t.kind)
    return {
        "id": str(t.id),
        "ref": t.ref,
        "kind": t.kind,
        "kind_name": kind["name"],
        "kind_name_hi": kind.get("name_hi", ""),
        "department": t.department,
        "post": t.post.code,
        "post_name": t.post.name,
        "post_phone": t.post.phone,
        "status": t.status,
        "priority": t.priority,
        "note": t.note,
        "resource": {"code": t.resource.code, "name": t.resource.name, "kind": t.resource.kind,
                     "operator": t.resource.operator_name, "phone": t.resource.operator_phone} if t.resource else None,
        "created_at": iso(t.created_at),
        "last_move_at": iso(t.last_move_at),
        "done_at": iso(t.done_at),
        "overdue": {"kind": od[0], "minutes": od[1]} if od else None,
        "conflict": t.conflict,
        "conflict_note": t.conflict_note,
        "request_id": str(t.request_id) if t.request_id else None,
        "request_ref": t.request.ref if t.request_id else None,
        "location": loc_brief(t.location),
        "daily_for": iso(t.daily_for) if t.daily_for else None,
    }


def ser_request(r, now=None, tasks=True):
    cat = profiles.category(r.hazard, r.category) or {"name": r.category, "name_hi": r.category}
    data = {
        "id": str(r.id),
        "ref": r.ref,
        "hazard": r.hazard,
        "category": r.category,
        "category_name": cat["name"],
        "category_name_hi": cat.get("name_hi", ""),
        "phase": r.phase,
        "location": loc_brief(r.location),
        "caller_name": r.caller_name,
        "caller_phone": r.caller_phone,
        "description": r.description,
        "people_count": r.people_count,
        "vulnerability": r.vulnerability,
        "has_vulnerable_person": bool(r.vulnerable_person_id),
        "source": r.source,
        "priority": r.priority,
        "priority_auto": r.priority_auto,
        "priority_reason": r.priority_reason,
        "status": r.status,
        "verified": bool(r.verified_method),
        "verified_by": r.verified_by,
        "verified_method": r.verified_method,
        "merged_into": r.merged_into.ref if r.merged_into_id else None,
        "merged_into_id": str(r.merged_into_id) if r.merged_into_id else None,
        "created_by": r.created_by.code if r.created_by_id else None,
        "created_at": iso(r.created_at),
        "device_time": iso(r.device_time),
        "first_task_at": iso(r.first_task_at),
        "resolved_at": iso(r.resolved_at),
        "confirmed_by_type": r.confirmed_by_type,
        "confirmed_by_name": r.confirmed_by_name,
        "confirmed_via": r.confirmed_via,
        "intake_seconds": r.intake_seconds,
    }
    if tasks:
        data["tasks"] = [ser_task(t, now) for t in r.tasks.select_related("post", "resource", "location").order_by("created_at")]
    return data


# ---------------------------------------------------------------- attention


def attention(now=None):
    """Everything that should rise to the head of the control room screen."""
    now = now or timezone.now()
    items = []
    open_reqs = Request.objects.filter(status__in=["new", "in_progress"]).select_related("location")
    for r in open_reqs:
        limit = profiles.sla(r.hazard, r.priority)
        if not r.tasks.exists():
            over = (now - r.created_at).total_seconds() / 60 - limit["assign"]
            if over > 0:
                items.append({"kind": "unassigned", "priority": r.priority, "minutes": int(over),
                              "request_id": str(r.id), "ref": r.ref,
                              "text": f"{r.ref}: no team has been sent yet", "action": "Open it and assign a team",
                              "where": r.location.label()})
        if not r.verified_method and r.source != "field":
            age = (now - r.created_at).total_seconds() / 60
            if age > limit["assign"] * 2:
                items.append({"kind": "unverified", "priority": r.priority, "minutes": int(age),
                              "request_id": str(r.id), "ref": r.ref,
                              "text": f"{r.ref}: report not checked yet", "action": "Call the caller back to confirm it",
                              "where": r.location.label()})
    for t in Task.objects.filter(status__in=["assigned", "accepted", "en_route", "reached"], daily_for__isnull=True).select_related("request", "post", "location"):
        od = task_overdue(t, now)
        if od:
            kind_name = profiles.task_kind(t.kind)["name"]
            if od[0] == "not_accepted":
                text, action = f"{kind_name}: {t.post.code} has not replied", "Call the team or give the task to another team"
            else:
                last = {"accepted": "accepted", "en_route": "on the way", "reached": "reached"}.get(t.status, t.status)
                text, action = f"{kind_name}: no update from {t.post.code} since \"{last}\"", "Call the team for an update"
            items.append({"kind": od[0], "priority": t.priority, "minutes": od[1],
                          "request_id": str(t.request_id) if t.request_id else None,
                          "ref": t.request.ref if t.request_id else t.ref, "task_ref": t.ref,
                          "text": text, "action": action,
                          "where": t.location.label() if t.location else ""})
    for t in Task.objects.filter(conflict=True).select_related("request", "location"):
        items.append({"kind": "conflict", "priority": t.priority, "minutes": 0,
                      "request_id": str(t.request_id) if t.request_id else None,
                      "ref": t.request.ref if t.request_id else t.ref, "task_ref": t.ref,
                      "text": t.conflict_note, "action": "Open it and confirm the true status",
                      "where": t.location.label() if t.location else ""})
    order = {"conflict": 0, "unassigned": 1, "not_accepted": 2, "not_moving": 3, "unverified": 4}
    items.sort(key=lambda i: (PRIORITY_RANK[i["priority"]], order[i["kind"]], -i["minutes"]))
    return items


# --------------------------------------------------------------- duplicates


def duplicates(location_code, category=None, hazard=None, hours=12, exclude=None):
    """Suggest open requests that may be the same emergency: same place, close in time, same category."""
    loc = Location.objects.filter(code=location_code).first()
    if not loc:
        return []
    since = timezone.now() - timedelta(hours=hours)
    village = loc.ancestor("village")
    panchayat = loc.ancestor("panchayat")
    qs = Request.objects.filter(status__in=["new", "in_progress"], created_at__gte=since).select_related("location")
    if exclude:
        qs = qs.exclude(id=exclude)
    out = []
    for r in qs:
        rv, rp = r.location.ancestor("village"), r.location.ancestor("panchayat")
        score, why = 0, []
        if village and rv and rv.id == village.id:
            score += 3
            why.append("same village")
        elif panchayat and rp and rp.id == panchayat.id:
            score += 1
            why.append("same panchayat")
        else:
            continue
        if category and r.category == category:
            score += 2
            why.append("same category")
        if hazard and r.hazard != hazard:
            score -= 2
        mins = int((timezone.now() - r.created_at).total_seconds() / 60)
        why.append(f"{mins} min ago")
        if score >= 3:
            d = ser_request(r, tasks=False)
            d["score"] = score
            d["why"] = ", ".join(why)
            out.append(d)
    out.sort(key=lambda d: -d["score"])
    return out[:5]


# --------------------------------------------------------------- dispatch


def resolve_post(dept, location):
    block = location.ancestor("block") if location else None
    if dept == "circle" and block:
        p = Post.objects.filter(level="field", department="circle", area=block).first() or \
            Post.objects.filter(level="circle", area=block).first()
        if p:
            return p
    if block:
        p = Post.objects.filter(department=dept, area=block).exclude(level="field").first()
        if p:
            return p
    return Post.objects.filter(department=dept, area__isnull=True).first() or Post.objects.filter(department=dept).first()


def resource_options(group, location, limit=6):
    kinds = profiles.kinds_in_group(group)
    origin = location.point() if location else (None, None)
    res = []
    for r in Resource.objects.filter(kind__in=kinds).exclude(status="out_of_service").select_related("location", "assigned_task"):
        stock = profiles.common()["resource_kinds"].get(r.kind, {}).get("stock")
        if r.status == "assigned" and not stock:
            continue
        dist = km(origin, r.location.point()) if r.location else None
        res.append({"code": r.code, "name": r.name, "kind": r.kind, "operator": r.operator_name,
                    "phone": r.operator_phone, "km": dist, "verified": r.verified, "owner": r.owner,
                    "where": r.location.name if r.location else ""})
    res.sort(key=lambda x: (x["km"] is None, x["km"] or 0))
    return res[:limit]


def suggestions(r):
    village = r.location.ancestor("village") or r.location
    kinds = profiles.suggested_task_kinds(r.hazard, r.category, r.vulnerability, village.access)
    existing = set(r.tasks.exclude(status="cancelled").values_list("kind", flat=True))
    out = []
    for k in kinds:
        tk = profiles.task_kind(k)
        post = resolve_post(tk["dept"], r.location)
        out.append({
            "kind": k, "name": tk["name"], "name_hi": tk.get("name_hi", ""), "department": tk["dept"],
            "post": post.code if post else None,
            "already": k in existing,
            "resources": resource_options(tk["resource"], r.location) if tk.get("resource") else [],
            "resource_group": tk.get("resource"),
        })
    return out


def nearest_shelters(location, kinds=("relief_camp", "health_facility", "night_shelter"), limit=4):
    origin = location.point()
    out = []
    for s in Shelter.objects.filter(kind__in=kinds).select_related("location"):
        out.append({"code": s.code, "name": s.name, "kind": s.kind, "capacity": s.capacity,
                    "occupancy": s.occupancy, "accessible": s.accessible,
                    "access": (s.location.ancestor("village") or s.location).access,
                    "km": km(origin, s.location.point())})
    out.sort(key=lambda x: (x["access"] == "cut_off", x["km"] if x["km"] is not None else 999))
    return out[:limit]


# --------------------------------------------------------------- dashboard


def dashboard(now=None):
    now = now or timezone.now()
    open_reqs = list(Request.objects.filter(status__in=["new", "in_progress"]).select_related("location", "created_by", "merged_into"))
    open_reqs.sort(key=lambda r: (PRIORITY_RANK[r.priority], r.created_at))
    boats = Resource.objects.filter(kind__in=profiles.kinds_in_group("boat"))
    camps = Shelter.objects.filter(kind__in=["relief_camp", "night_shelter"], active=True)
    today = timezone.localdate()
    recent = Event.objects.select_related("post").order_by("-server_time", "-seq")[:20]
    villages = Location.objects.filter(level="village").exclude(access="road")
    att = attention(now)
    return {
        "server_time": iso(now),
        "cursor": cursor(),
        "active_hazard": active_hazard(),
        "kpis": {
            "open": len(open_reqs),
            "life_threatening": sum(1 for r in open_reqs if r.priority == "life_threatening"),
            "attention": len([a for a in att if a["kind"] != "unverified"]),
            "unassigned": sum(1 for a in att if a["kind"] == "unassigned"),
            "resolved_today": Request.objects.filter(status="resolved", resolved_at__date=today).count(),
            "received_today": Request.objects.filter(created_at__date=today).count(),
            "boats_total": boats.count(),
            "boats_out": boats.filter(status="assigned").count(),
            "camps_active": camps.count(),
            "camp_occupancy": camps.aggregate(s=Sum("occupancy"))["s"] or 0,
            "camp_capacity": camps.aggregate(s=Sum("capacity"))["s"] or 0,
            "cut_off": villages.filter(access="cut_off").count(),
            "boat_only": villages.filter(access="boat").count(),
        },
        "attention": att,
        "requests": [ser_request(r, now) for r in open_reqs],
        "access": [loc_brief(v) for v in villages.select_related("parent")],
        "recent": [ser_event(e) for e in recent],
    }


EVENT_LABELS = {
    "request.created": "New request", "request.verified": "Verified", "request.priority_set": "Priority changed",
    "request.merged": "Merged duplicate", "request.resolved": "Resolved", "request.reopened": "Reopened",
    "request.note": "Note", "task.created": "Task assigned", "task.reassigned": "Task reassigned",
    "task.resource_attached": "Resource attached", "task.resource_released": "Resource released",
    "task.status": "Field update", "task.cancelled": "Task cancelled", "task.conflict_resolved": "Clash resolved",
    "location.access": "Access status", "shelter.status": "Shelter update", "shelter.meals": "Kitchen meals",
    "resource.status": "Resource status", "checklist.done": "Checklist", "handover.acknowledged": "Shift handover",
    "profile.activated": "Hazard profile",
}


def describe(e):
    p = e.payload
    t = e.type
    try:
        if t == "request.created":
            cat = profiles.category(p.get("hazard") or "flood", p.get("category")) or {}
            loc = Location.objects.filter(code=p.get("location")).first()
            return f"{cat.get('name', p.get('category'))} · {loc.name if loc else p.get('location')} · {p.get('people_count', 1)} people"
        if t in ("task.created",):
            r = Request.objects.filter(id=p.get("request_id")).first() if p.get("request_id") else None
            return f"{profiles.task_kind(p.get('kind'))['name']} → {p.get('post')}" + (f" for {r.ref}" if r else "")
        if t == "task.status":
            tk = Task.objects.filter(id=p.get("task_id")).first()
            return f"{tk.ref if tk else 'task'} → {p.get('status', '').replace('_', ' ')}" + (f" · {p['note']}" if p.get("note") else "")
        if t == "location.access":
            loc = Location.objects.filter(code=p.get("location")).first()
            return f"{loc.name if loc else p.get('location')}: {dict(Location.ACCESS).get(p.get('access'), p.get('access'))}"
        if t in ("request.resolved", "request.verified", "request.merged", "request.priority_set", "request.reopened", "request.note"):
            r = Request.objects.filter(id=p.get("request_id")).first()
            extra = {
                "request.resolved": f"confirmed by {p.get('confirmed_by', '').replace('_', ' ')} {p.get('name', '')}",
                "request.verified": p.get("method", "").replace("_", " "),
                "request.merged": "into " + (Request.objects.filter(id=p.get("into")).values_list("ref", flat=True).first() or ""),
                "request.priority_set": p.get("priority", "").replace("_", "-"),
                "request.note": p.get("text", ""),
            }.get(t, "")
            return f"{r.ref if r else ''} {extra}".strip()
        if t == "task.resource_attached":
            res = Resource.objects.filter(code=p.get("resource")).first()
            tk = Task.objects.filter(id=p.get("task_id")).first()
            return f"{res.name if res else p.get('resource')} → {tk.ref if tk else ''}"
        if t == "shelter.status":
            s = Shelter.objects.filter(code=p.get("shelter")).first()
            return f"{s.name if s else p.get('shelter')}: occupancy {p.get('occupancy', '–')}"
        if t == "shelter.meals":
            s = Shelter.objects.filter(code=p.get("shelter")).first()
            return f"{s.name if s else ''}: +{p.get('meals')} meals"
        if t == "profile.activated":
            return profiles.profile(p.get("hazard"))["name"]
        if t == "handover.acknowledged":
            return f"{p.get('open_count', '?')} open items handed over. {p.get('note', '')}"
    except Exception:  # describing must never break a screen
        pass
    return ""


def ser_event(e):
    return {
        "id": str(e.id), "seq": e.seq, "type": e.type, "label": EVENT_LABELS.get(e.type, e.type),
        "text": describe(e), "post": e.post.code if e.post_id else None, "source": e.source,
        "device_id": e.device_id, "device_seq": e.device_seq,
        "device_time": iso(e.device_time), "server_time": iso(e.server_time), "payload": e.payload,
    }


def request_timeline(r):
    ids = [str(r.id)] + [str(t) for t in r.tasks.values_list("id", flat=True)]
    evs = []
    for e in Event.objects.filter(type__startswith="request.").select_related("post"):
        if e.payload.get("request_id") in ids or e.payload.get("into") == str(r.id):
            evs.append(e)
    for e in Event.objects.filter(type__startswith="task.").select_related("post"):
        if e.payload.get("task_id") in ids:
            evs.append(e)
    evs.sort(key=lambda e: e.seq)
    return [ser_event(e) for e in evs]


# --------------------------------------------------------------- sitrep


def sitrep(day=None):
    day = day or timezone.localdate()
    reqs = Request.objects.exclude(status="merged")
    rec_today = reqs.filter(created_at__date=day)
    res_today = reqs.filter(status="resolved", resolved_at__date=day)
    open_r = reqs.filter(status__in=["new", "in_progress"])
    boats = Resource.objects.filter(kind__in=profiles.kinds_in_group("boat"))
    camps = Shelter.objects.filter(kind="relief_camp")
    kitchens = Shelter.objects.filter(has_kitchen=True, meals_date=day)
    night = Shelter.objects.filter(kind="night_shelter")
    bonfire_tasks = Task.objects.filter(kind="bonfire", daily_for=day)
    blocks = []
    for b in Location.objects.filter(level="block").order_by("code"):
        def in_block(qs, field="location"):
            return qs.filter(Q(**{f"{field}__parent__parent": b}) | Q(**{f"{field}__parent__parent__parent": b}) | Q(**{f"{field}__parent": b}))
        villages = Location.objects.filter(level="village", parent__parent=b)
        bc = in_block(camps.filter(active=True))
        blocks.append({
            "name": b.name, "name_hi": b.name_hi,
            "received": in_block(rec_today).count(),
            "resolved": in_block(res_today).count(),
            "open": in_block(open_r).count(),
            "cut_off": villages.filter(access="cut_off").count(),
            "boat_only": villages.filter(access="boat").count(),
            "camps": bc.count(),
            "occupancy": bc.aggregate(s=Sum("occupancy"))["s"] or 0,
            "meals": in_block(kitchens).aggregate(s=Sum("meals_today"))["s"] or 0,
            "boats_out": in_block(boats.filter(status="assigned")).count(),
        })
    damage = {}
    for r in reqs.filter(phase="restoration"):
        cat = profiles.category(r.hazard, r.category)
        d = damage.setdefault(cat["name"] if cat else r.category, {"reported": 0, "closed": 0})
        d["reported"] += 1
        d["closed"] += r.status == "resolved"
    return {
        "date": day.isoformat(),
        "generated_at": iso(timezone.now()),
        "active_hazard": active_hazard(),
        "requests": {
            "received": rec_today.count(), "resolved": res_today.count(), "open": open_r.count(),
            "open_by_priority": {p: open_r.filter(priority=p).count() for p in PRIORITY_RANK},
            "people_assisted": res_today.aggregate(s=Sum("people_count"))["s"] or 0,
            "confirmed_by_beneficiary": res_today.filter(confirmed_by_type="beneficiary").count(),
        },
        "boats": {"total": boats.count(), "deployed": boats.filter(status="assigned").count(),
                  "government": boats.filter(owner="government").count(), "private": boats.filter(owner="private").count(),
                  "verified": boats.filter(verified=True).count()},
        "camps": {"active": camps.filter(active=True).count(), "total": camps.count(),
                  "occupancy": camps.filter(active=True).aggregate(s=Sum("occupancy"))["s"] or 0,
                  "capacity": camps.filter(active=True).aggregate(s=Sum("capacity"))["s"] or 0},
        "kitchens": {"running": kitchens.count(), "meals": kitchens.aggregate(s=Sum("meals_today"))["s"] or 0},
        "cold_wave": {"bonfires_planned": bonfire_tasks.count(), "bonfires_lit": bonfire_tasks.filter(status="done").count(),
                      "night_shelters_open": night.filter(active=True).count(),
                      "night_shelter_occupancy": night.aggregate(s=Sum("occupancy"))["s"] or 0},
        "access": {"cut_off": [loc_brief(v) for v in Location.objects.filter(level="village", access="cut_off")],
                   "boat_only": [loc_brief(v) for v in Location.objects.filter(level="village", access="boat")]},
        "damage": damage,
        "tasks_overdue": sum(1 for a in attention() if a["kind"] in ("not_accepted", "not_moving")),
        "blocks": blocks,
    }


# --------------------------------------------------------------- metrics


def _median(xs):
    return round(statistics.median(xs), 1) if xs else None


def metrics():
    reqs = Request.objects.exclude(status="merged")
    t_first = [(r.first_task_at - r.created_at).total_seconds() / 60 for r in reqs if r.first_task_at]
    intake = [r.intake_seconds for r in reqs if r.intake_seconds]
    resolved = reqs.filter(status="resolved")
    devices = []
    for d in Device.objects.select_related("post"):
        evs = Event.objects.filter(device_id=d.device_id)
        unique = evs.count()
        max_seq = evs.aggregate(m=Max("device_seq"))["m"] or 0
        dup = SyncBatch.objects.filter(device=d).aggregate(s=Sum("duplicates"))["s"] or 0
        fails = SyncBatch.objects.filter(device=d).aggregate(s=Sum("failed_attempts_reported"))["s"] or 0
        devices.append({
            "device_id": d.device_id, "label": d.label, "post": d.post.code, "revoked": d.revoked,
            "events": unique, "max_seq": max_seq,
            "integrity": round(100 * unique / max_seq, 1) if max_seq else None,
            "resends_ignored": dup, "failed_attempts": fails,
            "batches": SyncBatch.objects.filter(device=d).count(),
            "last_seen": iso(d.last_seen), "battery": d.last_battery, "diagnostics": d.diagnostics,
        })
    total_seq = sum(d["max_seq"] for d in devices)
    total_unique = sum(d["events"] for d in devices)
    field_dir = Path(__file__).parent / "static" / "field"
    app_bytes = sum(f.stat().st_size for f in field_dir.glob("*") if f.is_file())
    return {
        "time_to_first_task": {"median_min": _median(t_first), "p90_min": round(sorted(t_first)[int(len(t_first) * 0.9) - 1], 1) if t_first else None, "n": len(t_first)},
        "confirmed_resolution": {"resolved": resolved.count(), "total": reqs.count(),
                                 "confirmed": resolved.exclude(confirmed_by_type="").count(),
                                 "share": round(100 * resolved.count() / reqs.count(), 1) if reqs.count() else None},
        "sync": {"devices": devices, "integrity": round(100 * total_unique / total_seq, 1) if total_seq else None},
        "intake": {"median_s": _median(intake), "under_60": sum(1 for x in intake if x < 60), "n": len(intake),
                   "share_under_60": round(100 * sum(1 for x in intake if x < 60) / len(intake), 1) if intake else None},
        "field_app_bytes": app_bytes,
    }


def checklist(hazard=None):
    qs = ChecklistItem.objects.select_related("owner").order_by("hazard", "due_date", "code")
    if hazard:
        qs = qs.filter(hazard=hazard)
    today = timezone.localdate()
    return [{"code": c.code, "hazard": c.hazard, "phase": c.phase, "text": c.text, "text_hi": c.text_hi,
             "owner": c.owner.code, "owner_name": c.owner.name, "due_date": c.due_date.isoformat(),
             "overdue": (not c.done) and c.due_date < today, "done": c.done, "done_at": iso(c.done_at),
             "done_by": c.done_by} for c in qs]
