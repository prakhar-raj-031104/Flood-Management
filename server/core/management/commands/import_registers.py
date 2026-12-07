"""Load the district's real lists from CSV, replacing the sample data.

    python manage.py import_registers locations  villages.csv
    python manage.py import_registers shelters   shelters.csv
    python manage.py import_registers resources  boats.csv
    python manage.py import_registers vulnerable health_list.csv
    python manage.py import_registers posts      posts.csv

Rows are matched on "code" and updated in place, so a file can be loaded again
after corrections. Columns are listed in docs/DATA.md. The whole file is loaded
in one transaction: one bad row and nothing changes.
"""
import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import profiles
from core.models import Location, Post, Resource, Shelter, VulnerablePerson

SPECS = {
    "locations": ["code", "name", "name_hi", "level", "parent", "lat", "lon", "population"],
    "shelters": ["code", "name", "name_hi", "kind", "location", "capacity", "has_kitchen", "accessible", "hazards"],
    "resources": ["code", "kind", "name", "quantity", "owner", "home_post", "location", "operator_name", "operator_phone", "verified"],
    "vulnerable": ["code", "location", "category", "name", "age", "note", "contact"],
    "posts": ["code", "name", "name_hi", "level", "department", "area", "parent", "phone", "holder", "pin"],
}
REQUIRED = {"locations": ["code", "name", "level"], "shelters": ["code", "name", "kind", "location"],
            "resources": ["code", "kind", "name"], "vulnerable": ["code", "location", "category", "name"],
            "posts": ["code", "name", "level", "department"]}


def _bool(v):
    return str(v).strip().lower() in ("1", "yes", "y", "true", "haan", "हाँ")


def _num(v, cast=int):
    v = str(v or "").strip()
    return cast(v) if v else None


class Command(BaseCommand):
    help = "Import district registers from CSV"

    def add_arguments(self, parser):
        parser.add_argument("kind", choices=list(SPECS))
        parser.add_argument("file")

    def handle(self, *args, **opts):
        kind = opts["kind"]
        try:
            with open(opts["file"], newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
        except OSError as exc:
            raise CommandError(str(exc))
        if not rows:
            raise CommandError("The file has no rows")
        missing = [c for c in REQUIRED[kind] if c not in rows[0]]
        if missing:
            raise CommandError(f"Missing columns: {', '.join(missing)}. Expected: {', '.join(SPECS[kind])}")
        created = updated = 0
        with transaction.atomic():
            for n, row in enumerate(rows, start=2):
                row = {k: (v or "").strip() for k, v in row.items() if k}
                for c in REQUIRED[kind]:
                    if not row.get(c):
                        raise CommandError(f"Line {n}: '{c}' is empty")
                try:
                    obj, new = getattr(self, f"row_{kind}")(row)
                except (ValueError, Location.DoesNotExist, Post.DoesNotExist) as exc:
                    raise CommandError(f"Line {n}: {exc}")
                created += new
                updated += not new
        self.stdout.write(self.style.SUCCESS(f"{kind}: {created} created, {updated} updated"))

    def _loc(self, code):
        if not code:
            return None
        try:
            return Location.objects.get(code=code)
        except Location.DoesNotExist:
            raise ValueError(f"unknown location code {code}")

    def row_locations(self, r):
        if r["level"] not in Location.LEVELS:
            raise ValueError(f"level must be one of {Location.LEVELS}")
        return Location.objects.update_or_create(code=r["code"], defaults={
            "name": r["name"], "name_hi": r.get("name_hi", ""), "level": r["level"], "parent": self._loc(r.get("parent")),
            "lat": _num(r.get("lat"), float), "lon": _num(r.get("lon"), float), "population": _num(r.get("population")) or 0})

    def row_shelters(self, r):
        return Shelter.objects.update_or_create(code=r["code"], defaults={
            "name": r["name"], "name_hi": r.get("name_hi", ""), "kind": r["kind"], "location": self._loc(r["location"]),
            "capacity": _num(r.get("capacity")) or 0, "has_kitchen": _bool(r.get("has_kitchen")),
            "accessible": _bool(r.get("accessible", "yes")),
            "hazards": [h.strip() for h in r.get("hazards", "flood").split(";") if h.strip()]})

    def row_resources(self, r):
        if r["kind"] not in profiles.common()["resource_kinds"]:
            raise ValueError(f"unknown resource kind {r['kind']}")
        home = Post.objects.get(code=r["home_post"]) if r.get("home_post") else None
        return Resource.objects.update_or_create(code=r["code"], defaults={
            "kind": r["kind"], "name": r["name"], "quantity": _num(r.get("quantity")) or 1, "owner": r.get("owner") or "government",
            "home_post": home, "location": self._loc(r.get("location")), "operator_name": r.get("operator_name", ""),
            "operator_phone": r.get("operator_phone", ""), "verified": _bool(r.get("verified"))})

    def row_vulnerable(self, r):
        if r["category"] not in profiles.common()["vulnerability"]:
            raise ValueError(f"category must be one of {list(profiles.common()['vulnerability'])}")
        return VulnerablePerson.objects.update_or_create(code=r["code"], defaults={
            "location": self._loc(r["location"]), "category": r["category"], "name": r["name"],
            "age": _num(r.get("age")), "note": r.get("note", "")[:140], "contact": r.get("contact", "")})

    def row_posts(self, r):
        if r["level"] not in dict(Post.LEVELS):
            raise ValueError(f"level must be one of {list(dict(Post.LEVELS))}")
        code = r["code"].upper()
        post = Post.objects.filter(code=code).first()
        new = post is None
        if new and not r.get("pin"):
            raise ValueError("a new post needs a pin")
        post = post or Post(code=code)
        post.name, post.name_hi, post.level, post.department = r["name"], r.get("name_hi", ""), r["level"], r["department"]
        post.area = self._loc(r.get("area"))
        post.parent = Post.objects.get(code=r["parent"].upper()) if r.get("parent") else None
        post.phone, post.holder = r.get("phone", ""), r.get("holder", "")
        if r.get("pin"):
            if not (r["pin"].isdigit() and 4 <= len(r["pin"]) <= 8):
                raise ValueError("pin must be 4 to 8 digits")
            post.set_pin(r["pin"])
        post.save()
        return post, new
