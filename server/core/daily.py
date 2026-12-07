"""Daily recurring tasks defined by a hazard profile (cold wave: bonfires, night shelter checks)."""
import uuid

from django.utils import timezone

from . import profiles
from .models import Resource, Shelter, Task
from .projector import record
from .queries import resolve_post


def generate(hazard, day=None, post=None, server_time=None):
    day = day or timezone.localdate()
    prof = profiles.profile(hazard)
    events = []
    for spec in prof.get("daily_tasks", []):
        kind = profiles.task_kind(spec["kind"])
        targets = []
        if spec.get("for_each_resource"):
            targets = [(r.location, r.code, r.name) for r in Resource.objects.filter(kind=spec["for_each_resource"]).select_related("location")]
        elif spec.get("for_each_shelter"):
            targets = [(s.location, None, s.name) for s in Shelter.objects.filter(kind=spec["for_each_shelter"]).select_related("location")]
        for loc, res_code, label in targets:
            if Task.objects.filter(kind=spec["kind"], daily_for=day, location=loc, note__startswith=label).exists():
                continue
            owner = resolve_post(kind["dept"], loc)
            if owner and owner.level == "field":  # daily duties sit with the circle office itself
                owner = owner.parent or owner
            payload = {"task_id": str(uuid.uuid4()), "request_id": None, "kind": spec["kind"], "post": owner.code,
                       "location": loc.code, "note": f"{label}: {spec.get('note', '')}", "priority": spec.get("priority", "routine"),
                       "daily_for": day.isoformat()}
            e = {"id": str(uuid.uuid4()), "type": "task.created", "payload": payload}
            if server_time:
                e["server_time"] = server_time
            events.append(e)
    res = record(events, post=post, source="system")
    return len(res["accepted"])
