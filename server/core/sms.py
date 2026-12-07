"""Coded SMS fallback. SMS often gets through when mobile data does not.

Formats (case-insensitive, words separated by spaces):

    KHG <location code> <category letter> [people] [vulnerability letters]
        New request. Example: "KHG 5102 S 4 P" = people stranded at village 5102,
        4 people, a pregnant woman among them.
    KHG D <task ref> [B|F]
        Task done. B = beneficiary confirmed help, F = field officer confirmed.
        Example: "KHG D T-0012 B"
    KHG A <location code> <R|B|C>
        Access status: R = by road, B = by boat only, C = cut off.

Every message is parsed into the same event log as the app and the console.
"""
import uuid

from django.utils import timezone

from . import profiles
from .models import Location, Post, SmsMessage, Task
from .projector import record
from .queries import active_hazard

ACCESS = {"R": "road", "B": "boat", "C": "cut_off"}


def _vuln_map():
    return {v["sms"]: k for k, v in profiles.common()["vulnerability"].items()}


def parse(body):
    """Return (event_dict, human_summary) or raise ValueError with a reason an operator can read."""
    words = body.strip().upper().replace(",", " ").split()
    if len(words) < 3 or words[0] != "KHG":
        raise ValueError("Message must start with KHG and have at least three parts")
    if words[1] == "D":
        ref = words[2] if words[2].startswith("T-") else f"T-{words[2].lstrip('T').zfill(4)}"
        task = Task.objects.filter(ref=ref).first()
        if not task:
            raise ValueError(f"No task {ref}")
        events = [{"id": str(uuid.uuid4()), "type": "task.status", "payload": {"task_id": str(task.id), "status": "done", "note": "by SMS"}}]
        confirm = words[3] if len(words) > 3 else ""
        if confirm in ("B", "F") and task.request_id:
            events.append({"id": str(uuid.uuid4()), "type": "request.resolved",
                           "payload": {"request_id": str(task.request_id),
                                       "confirmed_by": "beneficiary" if confirm == "B" else "field_officer",
                                       "name": "confirmed by SMS"}})
        return events, f"Task {ref} done" + (" and request resolved" if len(events) > 1 else "")
    if words[1] == "A":
        loc = Location.objects.filter(code=words[2]).first()
        if not loc:
            raise ValueError(f"Unknown location code {words[2]}")
        if len(words) < 4 or words[3] not in ACCESS:
            raise ValueError("Access must be R, B or C")
        return [{"id": str(uuid.uuid4()), "type": "location.access",
                 "payload": {"location": loc.code, "access": ACCESS[words[3]]}}], f"{loc.name} is now {ACCESS[words[3]].replace('_', ' ')}"
    loc = Location.objects.filter(code=words[1]).first()
    if not loc:
        raise ValueError(f"Unknown location code {words[1]}")
    letter = words[2]
    hazard = active_hazard()
    cat = next((c for c in profiles.profile(hazard)["categories"] if c["sms"] == letter), None)
    if not cat:
        for p in profiles.all_profiles():
            cat = next((c for c in p["categories"] if c["sms"] == letter), None)
            if cat:
                hazard = p["code"]
                break
    if not cat:
        raise ValueError(f"Unknown category letter {letter}")
    people, vuln = 1, []
    vm = _vuln_map()
    for w in words[3:]:
        if w.isdigit():
            people = int(w)
        else:
            vuln += [vm[ch] for ch in w if ch in vm]
    payload = {"request_id": str(uuid.uuid4()), "hazard": hazard, "category": cat["code"], "location": loc.code,
               "people_count": people, "vulnerability": sorted(set(vuln)), "description": f"Coded SMS: {body.strip()}"}
    return [{"id": str(uuid.uuid4()), "type": "request.created", "payload": payload}], \
        f"New request: {cat['name']} at {loc.name}, {people} people"


def receive(sender, body, via="gateway", post=None):
    msg = SmsMessage(sender=sender[:20], body=body[:320], via=via, received_at=timezone.now())
    sender_post = post or Post.objects.filter(phone=sender).first()
    try:
        events, summary = parse(body)
        for e in events:
            if e["type"] == "request.created":
                e["payload"]["caller_phone"] = sender
        res = record(events, post=sender_post, source="sms")
        if res["rejected"]:
            raise ValueError(res["rejected"][0]["reason"])
        msg.parsed_ok = True
        msg.result = summary
        from .models import Event
        msg.event = Event.objects.filter(id=events[0]["id"]).first()
    except ValueError as exc:
        msg.result = str(exc)
    msg.save()
    return msg
