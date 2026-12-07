"""Data model.

Three kinds of table live here:

* Registers: reference data loaded from the district's lists (posts, locations,
  shelters, resources, vulnerable persons, checklist items).
* The event log: every change in the system is an Event, appended and never
  overwritten. Event ids are created by the client, so a resend is always safe.
* Projections: Request and Task, plus the "live" columns of the registers
  (access status, occupancy, resource assignment). They are computed from the
  log by core.projector and can be thrown away and rebuilt at any time.
"""
import hashlib
import uuid

from django.db import models
from django.utils import timezone

PRIORITIES = ["life_threatening", "urgent", "routine"]
PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}

TASK_FLOW = ["assigned", "accepted", "en_route", "reached", "done"]
TASK_RANK = {s: i for i, s in enumerate(TASK_FLOW)}


def hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode()).hexdigest()


class Post(models.Model):
    """An account belongs to a post in the alert chain, not to a person."""

    LEVELS = [
        ("control_room", "Control room"),
        ("subdivision", "Subdivision"),
        ("block", "Block"),
        ("circle", "Circle"),
        ("department", "Department desk"),
        ("field", "Field team"),
    ]
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=120)
    name_hi = models.CharField(max_length=120, blank=True)
    level = models.CharField(max_length=20, choices=LEVELS)
    department = models.CharField(max_length=20)
    area = models.ForeignKey("Location", null=True, blank=True, on_delete=models.SET_NULL)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)
    phone = models.CharField(max_length=20, blank=True)
    holder = models.CharField(max_length=80, blank=True, help_text="Current officer on this post")
    pin_hash = models.CharField(max_length=64)

    def set_pin(self, pin):
        self.pin_hash = hash_pin(pin, self.code)

    def check_pin(self, pin):
        return self.pin_hash == hash_pin(pin, self.code)

    @property
    def is_control_room(self):
        return self.level == "control_room"

    def __str__(self):
        return self.code


class Device(models.Model):
    """A registered phone. Revoking it stops sync immediately (lost phones)."""

    device_id = models.CharField(max_length=64, unique=True)
    token = models.CharField(max_length=64, unique=True)
    post = models.ForeignKey(Post, on_delete=models.CASCADE)
    label = models.CharField(max_length=80, blank=True)
    registered_at = models.DateTimeField(default=timezone.now)
    revoked = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_battery = models.FloatField(null=True, blank=True)
    diagnostics = models.JSONField(default=dict, blank=True)


class Location(models.Model):
    LEVELS = ["district", "subdivision", "block", "panchayat", "village", "tola"]
    ACCESS = [("road", "By road"), ("boat", "By boat only"), ("cut_off", "Cut off")]
    code = models.CharField(max_length=16, unique=True)
    name = models.CharField(max_length=80)
    name_hi = models.CharField(max_length=80, blank=True)
    level = models.CharField(max_length=12)
    parent = models.ForeignKey("self", null=True, blank=True, related_name="children", on_delete=models.CASCADE)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    population = models.IntegerField(default=0)
    # projection
    access = models.CharField(max_length=10, choices=ACCESS, default="road")
    access_updated_at = models.DateTimeField(null=True, blank=True)
    access_updated_by = models.CharField(max_length=32, blank=True)

    def ancestor(self, level):
        node = self
        while node is not None and node.level != level:
            node = node.parent
        return node

    def path(self):
        parts, node = [], self
        while node is not None and node.level != "district":
            parts.append(node)
            node = node.parent
        return list(reversed(parts))

    def label(self):
        return " › ".join(p.name for p in self.path() if p.level != "subdivision")

    def label_hi(self):
        return " › ".join((p.name_hi or p.name) for p in self.path() if p.level != "subdivision")

    def point(self):
        node = self
        while node is not None and node.lat is None:
            node = node.parent
        return (node.lat, node.lon) if node else (None, None)


class Shelter(models.Model):
    code = models.CharField(max_length=16, unique=True)
    name = models.CharField(max_length=120)
    name_hi = models.CharField(max_length=120, blank=True)
    kind = models.CharField(max_length=20)  # relief_camp, night_shelter, health_facility
    hazards = models.JSONField(default=list)
    location = models.ForeignKey(Location, on_delete=models.CASCADE)
    capacity = models.IntegerField(default=0)
    has_kitchen = models.BooleanField(default=False)
    accessible = models.BooleanField(default=True, help_text="Reachable for stretcher or wheelchair")
    # projection
    active = models.BooleanField(default=False)
    occupancy = models.IntegerField(default=0)
    meals_today = models.IntegerField(default=0)
    meals_date = models.DateField(null=True, blank=True)


class Resource(models.Model):
    code = models.CharField(max_length=16, unique=True)
    kind = models.CharField(max_length=24)
    name = models.CharField(max_length=120)
    quantity = models.IntegerField(default=1)
    owner = models.CharField(max_length=20, default="government")  # government / private
    home_post = models.ForeignKey(Post, null=True, blank=True, on_delete=models.SET_NULL)
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.SET_NULL)
    operator_name = models.CharField(max_length=80, blank=True)
    operator_phone = models.CharField(max_length=20, blank=True)
    verified = models.BooleanField(default=False)
    # projection
    status = models.CharField(max_length=16, default="available")  # available, assigned, out_of_service
    assigned_task = models.ForeignKey("Task", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")


class VulnerablePerson(models.Model):
    """Sensitive health data. Minimum fields, visible only to permitted posts, every view logged."""

    code = models.CharField(max_length=16, unique=True)
    location = models.ForeignKey(Location, on_delete=models.CASCADE)
    category = models.CharField(max_length=16)  # pregnant, elderly, disabled, sick, infant
    name = models.CharField(max_length=80)
    age = models.IntegerField(null=True, blank=True)
    note = models.CharField(max_length=140, blank=True)
    contact = models.CharField(max_length=20, blank=True)
    listed_by = models.CharField(max_length=40, default="Health department")


class ViewLog(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE)
    person = models.ForeignKey(VulnerablePerson, on_delete=models.CASCADE)
    at = models.DateTimeField(default=timezone.now)
    context = models.CharField(max_length=80)


class Event(models.Model):
    """The append-only log. Never updated, never deleted."""

    id = models.UUIDField(primary_key=True)
    type = models.CharField(max_length=40, db_index=True)
    payload = models.JSONField(default=dict)
    post = models.ForeignKey(Post, null=True, blank=True, on_delete=models.SET_NULL)
    device_id = models.CharField(max_length=64, blank=True)
    device_seq = models.IntegerField(null=True, blank=True)
    device_time = models.DateTimeField(null=True, blank=True)
    server_time = models.DateTimeField(default=timezone.now, db_index=True)
    source = models.CharField(max_length=10, default="console")  # console, field, sms, drill, system
    seq = models.BigIntegerField(unique=True, help_text="Server receipt order")

    class Meta:
        ordering = ["seq"]

    def save(self, *args, **kwargs):
        if self._state.adding is False:
            raise RuntimeError("Events are append-only")
        super().save(*args, **kwargs)


class Request(models.Model):
    """Projection. One request from a citizen; closes only on confirmed help."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    ref = models.CharField(max_length=16, unique=True)
    hazard = models.CharField(max_length=16)
    category = models.CharField(max_length=32)
    phase = models.CharField(max_length=16, default="response")
    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    caller_name = models.CharField(max_length=80, blank=True)
    caller_phone = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True)
    people_count = models.IntegerField(default=1)
    vulnerability = models.JSONField(default=list)
    vulnerable_person = models.ForeignKey(VulnerablePerson, null=True, blank=True, on_delete=models.SET_NULL)
    source = models.CharField(max_length=10)
    priority = models.CharField(max_length=20)
    priority_auto = models.CharField(max_length=20)
    priority_reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=16, default="new")  # new, verified, in_progress, resolved, merged
    verified_by = models.CharField(max_length=32, blank=True)
    verified_method = models.CharField(max_length=20, blank=True)
    merged_into = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="merged")
    created_by = models.ForeignKey(Post, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField()
    device_time = models.DateTimeField(null=True, blank=True)
    first_task_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    confirmed_by_type = models.CharField(max_length=20, blank=True)
    confirmed_by_name = models.CharField(max_length=80, blank=True)
    confirmed_via = models.CharField(max_length=32, blank=True)
    intake_seconds = models.IntegerField(null=True, blank=True)
    updated_at = models.DateTimeField()

    @property
    def is_open(self):
        return self.status in ("new", "verified", "in_progress")


class Task(models.Model):
    """Projection. One action, by one post, in one department."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    ref = models.CharField(max_length=16, unique=True)
    request = models.ForeignKey(Request, null=True, blank=True, on_delete=models.CASCADE, related_name="tasks")
    kind = models.CharField(max_length=32)
    department = models.CharField(max_length=20)
    post = models.ForeignKey(Post, on_delete=models.PROTECT)
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=200, blank=True)
    priority = models.CharField(max_length=20, default="urgent")
    status = models.CharField(max_length=16, default="assigned")
    status_device = models.CharField(max_length=64, blank=True)
    resource = models.ForeignKey(Resource, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField()
    last_move_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    conflict = models.BooleanField(default=False)
    conflict_note = models.CharField(max_length=300, blank=True)
    daily_for = models.DateField(null=True, blank=True)

    @property
    def is_open(self):
        return self.status not in ("done", "cancelled")


class ChecklistItem(models.Model):
    code = models.CharField(max_length=24, unique=True)
    hazard = models.CharField(max_length=16)
    phase = models.CharField(max_length=16, default="preparedness")
    text = models.CharField(max_length=200)
    text_hi = models.CharField(max_length=200, blank=True)
    owner = models.ForeignKey(Post, on_delete=models.CASCADE)
    due_date = models.DateField()
    # projection
    done = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    done_by = models.CharField(max_length=32, blank=True)


class Attachment(models.Model):
    """Photos and voice notes, uploaded after text and only on a good link."""

    id = models.UUIDField(primary_key=True)
    kind = models.CharField(max_length=10)  # photo, voice
    parent_type = models.CharField(max_length=10)  # request, task
    parent_id = models.UUIDField()
    file = models.FileField(upload_to="attachments/")
    bytes = models.IntegerField(default=0)
    uploaded_by = models.ForeignKey(Post, null=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(default=timezone.now)


class SmsMessage(models.Model):
    received_at = models.DateTimeField(default=timezone.now)
    sender = models.CharField(max_length=20)
    body = models.CharField(max_length=320)
    via = models.CharField(max_length=10, default="gateway")  # gateway, manual
    parsed_ok = models.BooleanField(default=False)
    result = models.CharField(max_length=300, blank=True)
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.SET_NULL)


class SyncBatch(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE)
    at = models.DateTimeField(default=timezone.now)
    received = models.IntegerField(default=0)
    accepted = models.IntegerField(default=0)
    duplicates = models.IntegerField(default=0)
    rejected = models.IntegerField(default=0)
    gzip = models.BooleanField(default=False)
    bytes = models.IntegerField(default=0)
    failed_attempts_reported = models.IntegerField(default=0)


class Setting(models.Model):
    key = models.CharField(max_length=40, primary_key=True)
    value = models.JSONField()

    @classmethod
    def get(cls, key, default=None):
        row = cls.objects.filter(key=key).first()
        return row.value if row else default

    @classmethod
    def put(cls, key, value):
        cls.objects.update_or_create(key=key, defaults={"value": value})
