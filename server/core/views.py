import gzip
import io
import json
import logging
import uuid
from datetime import date, timedelta

from django.conf import settings
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from . import daily, drill, profiles, queries, sms
from .auth import (
    check_login,
    console_post,
    console_required,
    control_room_required,
    device_required,
    may_see_vulnerable,
    new_token,
    permission_error,
)
from .models import (
    Attachment,
    Device,
    Event,
    Location,
    Post,
    Request,
    Resource,
    Shelter,
    SmsMessage,
    SyncBatch,
    Task,
    ViewLog,
    VulnerablePerson,
)
from .projector import ProjectionError, emit, rebuild, record

log = logging.getLogger(__name__)
MAX_BODY = 2 * 1024 * 1024
MAX_BATCH = 200


class BadRequest(Exception):
    pass


def body_json(request):
    raw = request.body
    if request.headers.get("Content-Encoding", "").lower() == "gzip":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
                raw = f.read(MAX_BODY + 1)
        except OSError:
            raise BadRequest("Body is not valid gzip")
        if len(raw) > MAX_BODY:
            raise BadRequest("Body too large")
    try:
        data = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise BadRequest("Body is not valid JSON")
    if not isinstance(data, dict):
        raise BadRequest("Body must be a JSON object")
    return data


def api(view):
    """Turn BadRequest and ProjectionError into clean 400 responses."""
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except BadRequest as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        except ProjectionError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
    wrapper.__name__ = view.__name__
    wrapper.__doc__ = view.__doc__
    return wrapper


def ser_post(p):
    return {"code": p.code, "name": p.name, "name_hi": p.name_hi, "level": p.level, "department": p.department,
            "area": p.area.code if p.area_id else None, "area_name": p.area.name if p.area_id else "District",
            "phone": p.phone, "holder": p.holder, "is_control_room": p.is_control_room}


def ser_location(loc):
    return {"code": loc.code, "name": loc.name, "name_hi": loc.name_hi, "level": loc.level,
            "parent": loc.parent.code if loc.parent_id else None, "lat": loc.lat, "lon": loc.lon,
            "access": loc.access, "access_updated_at": queries.iso(loc.access_updated_at),
            "access_updated_by": loc.access_updated_by, "population": loc.population}


def ser_shelter(s):
    return {"code": s.code, "name": s.name, "name_hi": s.name_hi, "kind": s.kind, "location": s.location.code,
            "location_name": s.location.name, "capacity": s.capacity, "occupancy": s.occupancy,
            "active": s.active, "has_kitchen": s.has_kitchen, "accessible": s.accessible,
            "meals_today": s.meals_today if s.meals_date == timezone.localdate() else 0, "hazards": s.hazards}


def ser_resource(r):
    return {"code": r.code, "kind": r.kind, "name": r.name, "quantity": r.quantity, "owner": r.owner,
            "home_post": r.home_post.code if r.home_post_id else None,
            "location": r.location.code if r.location_id else None,
            "location_name": r.location.name if r.location_id else "",
            "operator": r.operator_name, "phone": r.operator_phone, "verified": r.verified, "status": r.status,
            "task": r.assigned_task.ref if r.assigned_task_id else None,
            "task_request_id": str(r.assigned_task.request_id) if r.assigned_task_id and r.assigned_task.request_id else None}


# ------------------------------------------------------------------ pages


def _hero_map(w=560, h=520, pad=28):
    """The district outline and its rivers as smooth SVG paths for the landing page."""
    lons = [p[0] for p in BOUNDARY] + [p[0] for r in RIVERS for p in r["points"]]
    lats = [p[1] for p in BOUNDARY] + [p[1] for r in RIVERS for p in r["points"]]
    kx = 0.9  # longitude degrees are shorter than latitude degrees at 25.5 N
    s = min((w - 2 * pad) / ((max(lons) - min(lons)) * kx), (h - 2 * pad) / (max(lats) - min(lats)))

    def xy(pt):
        return (pad + (pt[0] - min(lons)) * kx * s, pad + (max(lats) - pt[1]) * s)

    def smooth(points, closed=False):
        pts = [xy(p) for p in points]
        if closed:
            pts = pts[-1:] + pts + pts[:2]
        else:
            pts = pts[:1] + pts + pts[-1:]
        d = f"M{pts[1][0]:.1f},{pts[1][1]:.1f}"
        for i in range(1, len(pts) - 2):
            p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
            c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
            c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
            d += f" C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}"
        return d + (" Z" if closed else "")

    rivers = []
    for r in RIVERS:
        mid = xy(r["points"][len(r["points"]) // 2])
        rivers.append({"name": r["name"], "name_hi": r["name_hi"], "d": smooth(r["points"]),
                       "lx": round(mid[0] + 8), "ly": round(mid[1] - 8)})
    gogri = xy((86.62, 25.40))
    return {"w": w, "h": h, "boundary": smooth(BOUNDARY, closed=True), "rivers": rivers,
            "mx": round(gogri[0]), "my": round(gogri[1])}


@ensure_csrf_cookie
def landing(request):
    return render(request, "core/landing.html", {"profiles": profiles.all_profiles(), "map": _hero_map()})


@ensure_csrf_cookie
def console(request):
    return render(request, "core/console.html")


def field(request):
    return render(request, "core/field.html", {"sms_number": settings.CONTROL_ROOM_SMS_NUMBER})


def field_sw(request):
    path = settings.BASE_DIR / "core" / "static" / "field" / "sw.js"
    resp = HttpResponse(path.read_text(encoding="utf-8"), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/field/"
    resp["Cache-Control"] = "no-cache"
    return resp


def field_manifest(request):
    return JsonResponse({
        "name": "Aapda Setu Field", "short_name": "Aapda Setu", "start_url": "/field/", "scope": "/field/",
        "display": "standalone", "background_color": "#0C262E", "theme_color": "#0C262E",
        "icons": [{"src": "/static/field/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    })


def _print_guard(request):
    post = console_post(request)
    if not post:
        raise Http404
    return post


def print_pending(request):
    post = _print_guard(request)
    data = queries.dashboard()
    tasks = Task.objects.filter(status__in=["assigned", "accepted", "en_route", "reached"]).select_related("post", "request", "location", "resource").order_by("post__code")
    return render(request, "core/print_pending.html", {
        "data": data, "post": post, "now": timezone.localtime(),
        "tasks": [queries.ser_task(t) for t in tasks],
        "refresh": request.GET.get("auto"),
    })


def print_sitrep(request):
    _print_guard(request)
    day = _parse_day(request.GET.get("date"))
    return render(request, "core/print_sitrep.html", {"s": queries.sitrep(day), "now": timezone.localtime()})


def _parse_day(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        raise Http404


# ------------------------------------------------------------- console API


@require_POST
@api
def login(request):
    data = body_json(request)
    post, err = check_login(data.get("post"), data.get("pin"))
    if err:
        return JsonResponse({"error": err}, status=401)
    request.session.cycle_key()
    request.session["post_id"] = post.id
    return JsonResponse({"post": ser_post(post)})


@require_POST
def logout(request):
    request.session.flush()
    return JsonResponse({"ok": True})


@require_GET
def me(request):
    post = console_post(request)
    return JsonResponse({"post": ser_post(post) if post else None})


@require_GET
def login_options(request):
    """Posts listed on the login screen (codes only, no PINs)."""
    return JsonResponse({"posts": [{"code": p.code, "name": p.name, "level": p.level}
                                   for p in Post.objects.order_by("level", "code")]})


@require_GET
@console_required
def bootstrap(request):
    return JsonResponse({
        "post": ser_post(request.post),
        "profiles": profiles.public_bundle(),
        "active_hazard": queries.active_hazard(),
        "locations": [ser_location(l) for l in Location.objects.select_related("parent").order_by("code")],
        "posts": [ser_post(p) for p in Post.objects.select_related("area").order_by("code")],
        "boundary": BOUNDARY,
        "rivers": RIVERS,
        "sms_number": settings.CONTROL_ROOM_SMS_NUMBER,
    })


@require_GET
@console_required
def state(request):
    return JsonResponse(queries.dashboard())


@require_POST
@console_required
@api
def post_events(request):
    """The console writes through the same event interface as the phones."""
    data = body_json(request)
    events = data.get("events") or []
    if not isinstance(events, list) or len(events) > MAX_BATCH:
        raise BadRequest("events must be a list of at most 200")
    allowed, refused = [], []
    for e in events:
        if not isinstance(e, dict):
            raise BadRequest("Each event must be an object")
        e.pop("server_time", None)  # clients never set the server clock
        why = permission_error(request.post, e, "console")
        (refused.append({"id": e.get("id"), "reason": why}) if why else allowed.append(e))
    res = record(allowed, post=request.post, source="console")
    res["rejected"] += refused
    status = 200 if not res["rejected"] else (207 if res["accepted"] else 400)
    if res["rejected"] and not res["accepted"]:
        res["error"] = res["rejected"][0]["reason"]
    return JsonResponse(res, status=status)


@require_GET
@console_required
def request_detail(request, rid):
    r = Request.objects.select_related("location", "vulnerable_person").filter(id=rid).first()
    if not r:
        raise Http404
    data = queries.ser_request(r)
    data["timeline"] = queries.request_timeline(r)
    data["suggestions"] = queries.suggestions(r) if r.is_open else []
    data["duplicates"] = queries.duplicates(r.location.code, r.category, r.hazard, exclude=r.id) if r.is_open else []
    data["shelters"] = queries.nearest_shelters(r.location)
    data["attachments"] = [{"id": str(a.id), "kind": a.kind, "url": f"/api/media/{a.id}", "bytes": a.bytes,
                            "at": queries.iso(a.uploaded_at), "by": a.uploaded_by.code if a.uploaded_by_id else None}
                           for a in Attachment.objects.filter(Q(parent_id=r.id) | Q(parent_id__in=r.tasks.values("id")))]
    vp = r.vulnerable_person
    if vp:
        if may_see_vulnerable(request.post, vp):
            ViewLog.objects.create(post=request.post, person=vp, context=f"request {r.ref}")
            data["vulnerable_person"] = ser_vp(vp)
        else:
            data["vulnerable_person"] = {"restricted": True}
    return JsonResponse(data)


def ser_vp(v):
    return {"code": v.code, "name": v.name, "category": v.category, "age": v.age, "note": v.note,
            "contact": v.contact, "location": queries.loc_brief(v.location), "listed_by": v.listed_by}


@require_GET
@console_required
def requests_list(request):
    qs = Request.objects.select_related("location", "created_by", "merged_into").order_by("-created_at")
    status = request.GET.get("status")
    if status == "open":
        qs = qs.filter(status__in=["new", "in_progress"])
    elif status:
        qs = qs.filter(status=status)
    if request.GET.get("hazard"):
        qs = qs.filter(hazard=request.GET["hazard"])
    return JsonResponse({"requests": [queries.ser_request(r) for r in qs[:300]]})


@require_GET
@console_required
def tasks_list(request):
    qs = Task.objects.select_related("post", "resource", "request", "location").order_by("-created_at")
    if request.GET.get("open"):
        qs = qs.filter(status__in=["assigned", "accepted", "en_route", "reached"])
    if request.GET.get("department"):
        qs = qs.filter(department=request.GET["department"])
    if not request.post.is_control_room and request.post.level != "subdivision":
        qs = qs.filter(post=request.post)
    return JsonResponse({"tasks": [queries.ser_task(t) for t in qs[:400]]})


@require_GET
@console_required
def duplicates(request):
    return JsonResponse({"duplicates": queries.duplicates(
        request.GET.get("location", ""), request.GET.get("category"), request.GET.get("hazard"))})


@require_GET
@console_required
def triage(request):
    hazard = request.GET.get("hazard") or queries.active_hazard()
    cat = request.GET.get("category", "")
    vuln = [v for v in request.GET.get("vuln", "").split(",") if v]
    loc = Location.objects.filter(code=request.GET.get("location", "")).first()
    access = (loc.ancestor("village") or loc).access if loc else "road"
    priority, reason = profiles.triage(hazard, cat, vuln)
    return JsonResponse({"priority": priority, "reason": reason,
                         "tasks": profiles.suggested_task_kinds(hazard, cat, vuln, access),
                         "access": access,
                         "shelters": queries.nearest_shelters(loc) if loc else []})


@require_GET
@console_required
def registers(request):
    return JsonResponse({
        "locations": [ser_location(l) for l in Location.objects.select_related("parent").order_by("code")],
        "shelters": [ser_shelter(s) for s in Shelter.objects.select_related("location").order_by("code")],
        "resources": [ser_resource(r) for r in Resource.objects.select_related("location", "home_post", "assigned_task").order_by("kind", "code")],
    })


@require_GET
@console_required
def vulnerable(request):
    post = request.post
    if not may_see_vulnerable(post):
        return JsonResponse({"error": "Your post cannot see the vulnerable-person register", "restricted": True}, status=403)
    qs = VulnerablePerson.objects.select_related("location").order_by("location__code")
    if post.department == "health" and post.area_id:
        qs = [v for v in qs if v.location.ancestor("block") and v.location.ancestor("block").id == post.area_id]
    loc = request.GET.get("location")
    if loc:
        qs = [v for v in qs if v.location.code.startswith(loc[:4])]
    people = list(qs)
    ctx = request.GET.get("context", "register")[:60]
    ViewLog.objects.bulk_create([ViewLog(post=post, person=v, context=ctx) for v in people])
    logs = ViewLog.objects.select_related("post", "person").order_by("-at")[:40]
    return JsonResponse({
        "people": [ser_vp(v) for v in people],
        "view_log": [{"post": l.post.code, "person": l.person.code, "at": queries.iso(l.at), "context": l.context} for l in logs],
    })


@require_GET
@console_required
def event_log(request):
    qs = Event.objects.select_related("post").order_by("-seq")
    if request.GET.get("type"):
        qs = qs.filter(type__startswith=request.GET["type"])
    if request.GET.get("source"):
        qs = qs.filter(source=request.GET["source"])
    if request.GET.get("before"):
        qs = qs.filter(seq__lt=int(request.GET["before"]))
    limit = min(int(request.GET.get("limit", 100)), 500)
    return JsonResponse({"events": [queries.ser_event(e) for e in qs[:limit]], "total": Event.objects.count()})


@require_POST
@control_room_required
def rebuild_view(request):
    before = queries.dashboard()["kpis"]
    started = timezone.now()
    n = rebuild()
    after = queries.dashboard()["kpis"]
    return JsonResponse({"replayed": n, "ms": int((timezone.now() - started).total_seconds() * 1000),
                         "identical": before == after, "kpis": after})


@require_GET
@console_required
def sitrep(request):
    return JsonResponse(queries.sitrep(_parse_day(request.GET.get("date"))))


@require_GET
@console_required
def metrics(request):
    return JsonResponse(queries.metrics())


@require_GET
@console_required
def checklist(request):
    return JsonResponse({"items": queries.checklist(request.GET.get("hazard"))})


@require_GET
@console_required
def handover(request):
    data = queries.dashboard()
    tasks = Task.objects.filter(status__in=["assigned", "accepted", "en_route", "reached"]).select_related("post", "request", "location", "resource")
    last = Event.objects.filter(type="handover.acknowledged").select_related("post").order_by("-seq").first()
    return JsonResponse({"requests": data["requests"], "attention": data["attention"],
                         "tasks": [queries.ser_task(t) for t in tasks],
                         "last": queries.ser_event(last) if last else None})


@require_GET
@console_required
def devices(request):
    return JsonResponse({"devices": [{
        "device_id": d.device_id, "label": d.label, "post": d.post.code, "revoked": d.revoked,
        "registered_at": queries.iso(d.registered_at), "last_seen": queries.iso(d.last_seen),
        "battery": d.last_battery, "diagnostics": d.diagnostics,
    } for d in Device.objects.select_related("post").order_by("-last_seen")]})


@require_POST
@control_room_required
def device_revoke(request, device_id):
    d = Device.objects.filter(device_id=device_id).first()
    if not d:
        raise Http404
    d.revoked = not d.revoked
    d.save(update_fields=["revoked"])
    return JsonResponse({"device_id": d.device_id, "revoked": d.revoked})


@require_POST
@control_room_required
def daily_tasks(request):
    n = daily.generate(queries.active_hazard(), post=request.post)
    return JsonResponse({"created": n})


# ------------------------------------------------------------------- SMS


@csrf_exempt
@require_POST
@api
def sms_gateway(request):
    """Webhook for an SMS gateway: POST {"from": "+91...", "body": "KHG ..."} with X-Gateway-Key."""
    key = settings.SMS_GATEWAY_KEY
    if not key or request.headers.get("X-Gateway-Key") != key:
        return JsonResponse({"error": "Bad gateway key"}, status=403)
    data = body_json(request)
    msg = sms.receive(str(data.get("from", ""))[:20], str(data.get("body", ""))[:320], via="gateway")
    return JsonResponse({"ok": msg.parsed_ok, "result": msg.result})


@console_required
@api
def sms_inbox(request):
    if request.method == "POST":
        if not request.post.is_control_room:
            return JsonResponse({"error": "Only the control room logs SMS"}, status=403)
        data = body_json(request)
        body = str(data.get("body", "")).strip()
        if not body:
            raise BadRequest("Paste the SMS text")
        msg = sms.receive(str(data.get("from", "unknown"))[:20], body[:320], via="manual")
        return JsonResponse({"ok": msg.parsed_ok, "result": msg.result})
    return JsonResponse({"messages": [{
        "at": queries.iso(m.received_at), "sender": m.sender, "body": m.body, "via": m.via,
        "ok": m.parsed_ok, "result": m.result,
        "request_id": m.event.payload.get("request_id") if m.event_id and m.event.type == "request.created" else None,
    } for m in SmsMessage.objects.select_related("event").order_by("-received_at")[:100]]})


# ------------------------------------------------------------------ drill


@control_room_required
@api
def drill_view(request, action=None):
    if request.method == "POST":
        data = body_json(request)
        if action == "start":
            drill.start(speed=float(data.get("seconds_per_minute", 3)), post=request.post)
        elif action == "stop":
            drill.stop()
        else:
            raise BadRequest("Unknown drill action")
    return JsonResponse(drill.status())


# ------------------------------------------------------------------ field API


def field_snapshot(device):
    post = device.post
    area = post.area
    if area:
        codes = [area.code]
        locs = Location.objects.filter(Q(code__startswith=area.code) & ~Q(level__in=["district", "subdivision", "block"]))
        locs = list(Location.objects.filter(code=area.code)) + list(locs)
    else:
        locs = list(Location.objects.exclude(level__in=["district", "subdivision"]))
        codes = []
    since = timezone.now() - timedelta(hours=12)
    tasks = Task.objects.filter(post=post).filter(Q(status__in=["assigned", "accepted", "en_route", "reached"]) | Q(done_at__gte=since)) \
        .select_related("request", "request__location", "request__vulnerable_person", "location", "resource")
    out_tasks = []
    for t in tasks:
        d = queries.ser_task(t)
        if t.request_id:
            r = t.request
            d["request"] = {"ref": r.ref, "id": str(r.id), "category": r.category, "hazard": r.hazard,
                            "people_count": r.people_count, "vulnerability": r.vulnerability,
                            "caller_phone": r.caller_phone, "description": r.description[:300], "status": r.status,
                            "priority": r.priority}
            if r.vulnerable_person_id:
                vp = r.vulnerable_person
                ViewLog.objects.create(post=post, person=vp, context=f"field sync {t.ref}")
                d["request"]["vulnerable_person"] = {"name": vp.name, "category": vp.category, "age": vp.age, "note": vp.note}
            d["siblings"] = [{"ref": s.ref, "kind_name": profiles.task_kind(s.kind)["name"], "status": s.status, "post": s.post.code}
                             for s in r.tasks.exclude(id=t.id).select_related("post")]
        out_tasks.append(d)
    mine = Request.objects.filter(created_by=post, created_at__gte=timezone.now() - timedelta(hours=48)).select_related("location")
    shelters = Shelter.objects.select_related("location")
    if codes:
        shelters = [s for s in shelters if s.location.code.startswith(codes[0])]
    return {
        "post": ser_post(post),
        "active_hazard": queries.active_hazard(),
        "locations": [ser_location(l) for l in locs],
        "tasks": out_tasks,
        "my_requests": [{"id": str(r.id), "ref": r.ref, "status": r.status, "priority": r.priority,
                         "category": r.category, "hazard": r.hazard, "location": r.location.name,
                         "created_at": queries.iso(r.created_at), "tasks": r.tasks.count()} for r in mine],
        "shelters": [ser_shelter(s) for s in shelters],
        "checklist": [c for c in queries.checklist() if c["owner"] == post.code],
        "sms_number": settings.CONTROL_ROOM_SMS_NUMBER,
        "server_time": queries.iso(timezone.now()),
    }


@csrf_exempt
@require_POST
@api
def field_register(request):
    data = body_json(request)
    post, err = check_login(data.get("post"), data.get("pin"))
    if err:
        return JsonResponse({"error": err}, status=401)
    device_id = str(data.get("device_id", ""))[:64]
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise BadRequest("device_id must be a UUID created on the phone")
    device = Device.objects.filter(device_id=device_id).first()
    if device and device.revoked:
        return JsonResponse({"error": "This device has been revoked by the control room."}, status=403)
    if device:
        device.post = post
        device.token = new_token()
        device.label = str(data.get("label", device.label))[:80]
    else:
        device = Device(device_id=device_id, post=post, token=new_token(),
                        label=str(data.get("label") or "").strip()[:80] or f"{post.code} phone …{device_id[-4:]}")
    device.last_seen = timezone.now()
    device.save()
    return JsonResponse({"token": device.token, "snapshot": field_snapshot(device),
                         "profiles": profiles.public_bundle()})


@csrf_exempt
@require_POST
@device_required
@api
def field_sync(request):
    """Accept a batch of events from a phone's outbox, then send back its snapshot.

    Every event has an id made on the phone, so a batch resent after a dropped
    connection is answered with "duplicate" for what the server already has.
    """
    data = body_json(request)
    events = data.get("events") or []
    if not isinstance(events, list) or len(events) > MAX_BATCH:
        raise BadRequest("events must be a list of at most 200")
    device = request.device
    allowed, refused = [], []
    for e in events:
        if not isinstance(e, dict):
            raise BadRequest("Each event must be an object")
        e.pop("server_time", None)
        why = permission_error(device.post, e, "field")
        (refused.append({"id": e.get("id"), "reason": why}) if why else allowed.append(e))
    res = record(allowed, post=device.post, device_id=device.device_id, source="field")
    res["rejected"] += refused
    diag = data.get("diagnostics") if isinstance(data.get("diagnostics"), dict) else {}
    device.last_seen = timezone.now()
    if isinstance(diag.get("battery"), (int, float)):
        device.last_battery = float(diag["battery"])
    device.diagnostics = {k: diag[k] for k in list(diag)[:20]}
    device.save(update_fields=["last_seen", "last_battery", "diagnostics"])
    if events:
        SyncBatch.objects.create(device=device, received=len(events), accepted=len(res["accepted"]),
                                 duplicates=len(res["duplicate"]), rejected=len(res["rejected"]),
                                 gzip=request.headers.get("Content-Encoding") == "gzip", bytes=len(request.body),
                                 failed_attempts_reported=int(diag.get("failed_attempts", 0) or 0))
    res["snapshot"] = field_snapshot(device)
    res["server_time"] = queries.iso(timezone.now())
    return JsonResponse(res)


ALLOWED_MEDIA = {"photo": ("image/jpeg", "image/webp", "image/png"), "voice": ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg")}


@csrf_exempt
@require_POST
@device_required
def field_media(request):
    """Photos and voice notes, compressed on the phone and sent after text."""
    try:
        aid = uuid.UUID(request.POST.get("id", ""))
        parent_id = uuid.UUID(request.POST.get("parent_id", ""))
    except ValueError:
        return JsonResponse({"error": "Bad id"}, status=400)
    if Attachment.objects.filter(id=aid).exists():
        return JsonResponse({"duplicate": True})
    kind = request.POST.get("kind")
    f = request.FILES.get("file")
    if kind not in ALLOWED_MEDIA or not f:
        return JsonResponse({"error": "Need kind photo|voice and a file"}, status=400)
    if f.size > 3 * 1024 * 1024:
        return JsonResponse({"error": "File too large"}, status=400)
    ctype = (f.content_type or "").split(";")[0]
    if ctype not in ALLOWED_MEDIA[kind]:
        return JsonResponse({"error": f"Type {ctype} not allowed"}, status=400)
    parent_type = "task" if Task.objects.filter(id=parent_id).exists() else "request"
    if parent_type == "request" and not Request.objects.filter(id=parent_id).exists():
        return JsonResponse({"error": "Unknown request or task (sync text first)"}, status=409)
    ext = {"image/jpeg": "jpg", "image/webp": "webp", "image/png": "png"}.get(ctype, "webm" if "webm" in ctype else "ogg")
    f.name = f"{aid}.{ext}"
    Attachment.objects.create(id=aid, kind=kind, parent_type=parent_type, parent_id=parent_id, file=f,
                              bytes=f.size, uploaded_by=request.post)
    return JsonResponse({"ok": True})


@console_required
def media(request, aid):
    a = Attachment.objects.filter(id=aid).first()
    if not a:
        raise Http404
    return FileResponse(a.file.open("rb"))


# Schematic district outline and rivers for the offline console map (lon, lat).
BOUNDARY = [[86.30, 25.72], [86.42, 25.79], [86.58, 25.76], [86.70, 25.74], [86.84, 25.72], [86.87, 25.60],
            [86.82, 25.47], [86.80, 25.33], [86.70, 25.27], [86.60, 25.30], [86.52, 25.38], [86.40, 25.43],
            [86.31, 25.50], [86.27, 25.62]]
RIVERS = [
    {"name": "Ganga", "name_hi": "गंगा", "points": [[86.27, 25.40], [86.45, 25.37], [86.60, 25.29], [86.72, 25.25], [86.90, 25.24]]},
    {"name": "Kosi", "name_hi": "कोसी", "points": [[86.86, 25.78], [86.80, 25.62], [86.77, 25.48], [86.75, 25.34], [86.73, 25.26]]},
    {"name": "Budhi Gandak", "name_hi": "बूढ़ी गंडक", "points": [[86.27, 25.52], [86.40, 25.50], [86.52, 25.47], [86.62, 25.40], [86.68, 25.31]]},
    {"name": "Bagmati", "name_hi": "बागमती", "points": [[86.30, 25.76], [86.42, 25.66], [86.55, 25.62], [86.68, 25.61], [86.79, 25.58]]},
    {"name": "Kamla", "name_hi": "कमला", "points": [[86.52, 25.80], [86.58, 25.72], [86.66, 25.66], [86.74, 25.62]]},
]
