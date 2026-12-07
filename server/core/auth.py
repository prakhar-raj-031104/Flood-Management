"""Authentication and permissions.

Accounts belong to posts. The console uses a session after a post code and PIN;
field phones register once online and then sync with a revocable device token.
Repeated wrong PINs lock the post for a few minutes.
"""
import functools
import secrets

from django.core.cache import cache
from django.http import JsonResponse

from .models import Device, Post, Request, Task

MAX_FAILS = 5
LOCK_SECONDS = 300


def _fail_key(code):
    return f"pinfail:{code.upper()}"


def check_login(code, pin):
    """Return (post, error)."""
    code = (code or "").strip().upper()
    if cache.get(_fail_key(code), 0) >= MAX_FAILS:
        return None, "Too many wrong PINs. Try again in 5 minutes."
    post = Post.objects.filter(code=code).first()
    if not post or not post.check_pin(str(pin or "")):
        try:
            cache.incr(_fail_key(code))
        except ValueError:
            cache.set(_fail_key(code), 1, LOCK_SECONDS)
        return None, "Wrong post code or PIN"
    cache.delete(_fail_key(code))
    return post, None


def new_token():
    return secrets.token_hex(24)


def console_post(request):
    pid = request.session.get("post_id")
    return Post.objects.filter(id=pid).first() if pid else None


def console_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        post = console_post(request)
        if not post:
            return JsonResponse({"error": "Login required"}, status=401)
        request.post = post
        return view(request, *args, **kwargs)
    return wrapper


def control_room_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        post = console_post(request)
        if not post:
            return JsonResponse({"error": "Login required"}, status=401)
        if not post.is_control_room:
            return JsonResponse({"error": "Only the control room can do this"}, status=403)
        request.post = post
        return view(request, *args, **kwargs)
    return wrapper


def device_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        device = Device.objects.select_related("post").filter(token=token).first() if token else None
        if not device:
            return JsonResponse({"error": "Unknown device. Log in again while online."}, status=401)
        if device.revoked:
            return JsonResponse({"error": "This device has been revoked by the control room."}, status=403)
        request.device = device
        request.post = device.post
        return view(request, *args, **kwargs)
    return wrapper


# ------------------------------------------------------------- event rights

CONTROL_ONLY = {
    "task.created", "task.reassigned", "task.cancelled", "task.resource_attached", "task.resource_released",
    "request.merged", "request.priority_set", "profile.activated", "resource.status", "request.reopened",
}
FIELD_ALLOWED = {
    "request.created", "task.status", "request.resolved", "location.access",
    "shelter.status", "shelter.meals", "request.note", "checklist.done",
}


def _owns_task(post, task_id):
    return Task.objects.filter(id=task_id, post=post).exists()


def _involved_in_request(post, request_id):
    return Task.objects.filter(request_id=request_id, post=post).exists() or \
        Request.objects.filter(id=request_id, created_by=post).exists()


def permission_error(post, event, source):
    """Return a reason string if this post may not send this event, else None.

    Only the control room assigns tasks; field and department posts update the
    tasks they own and can report new requests and conditions.
    """
    etype = event.get("type")
    payload = event.get("payload") or {}
    if post.is_control_room and source == "console":
        return None
    if etype in CONTROL_ONLY:
        return "Only the control room can do this"
    if source == "field" and etype not in FIELD_ALLOWED:
        return f"{etype} is not allowed from a field phone"
    try:
        if etype in ("task.status", "task.conflict_resolved") and not _owns_task(post, payload.get("task_id")):
            return "This task is not assigned to your post"
        if etype == "request.resolved" and not _involved_in_request(post, payload.get("request_id")):
            return "You hold no task on this request"
    except Exception:
        return "Bad id"
    if etype == "checklist.done":
        from .models import ChecklistItem
        if not ChecklistItem.objects.filter(code=payload.get("item"), owner=post).exists():
            return "This checklist item belongs to another post"
    return None


def may_see_vulnerable(post, person=None):
    if post.is_control_room or post.department == "health":
        return True
    if person is None:
        return False
    return Task.objects.filter(post=post, request__vulnerable_person=person).exists()
