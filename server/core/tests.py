"""Tests for the guarantees the proposal makes.

Run: python manage.py test
"""
import gzip
import json
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core import daily, profiles, queries, sms
from core.models import (
    Attachment, Device, Event, Location, Post, Request, Resource, Task, ViewLog, VulnerablePerson,
)
from core.projector import ProjectionError, emit, rebuild, record


def eid():
    return str(uuid.uuid4())


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--no-history", verbosity=0)

    def setUp(self):
        cache.clear()
        self.op = Post.objects.get(code="CR-OP1")
        self.ft = Post.objects.get(code="FT-GOGRI-1")
        self.phc = Post.objects.get(code="PHC-GOGRI")

    # helpers -----------------------------------------------------------
    def new_request(self, category="stranded", location="5102", vuln=(), post=None, source="console", **kw):
        rid = eid()
        record([{"id": eid(), "type": "request.created", "payload": {
            "request_id": rid, "hazard": kw.pop("hazard", "flood"), "category": category, "location": location,
            "people_count": kw.pop("people", 1), "vulnerability": list(vuln), **kw}}],
            post=post or self.op, source=source)
        return Request.objects.get(id=rid)

    def new_task(self, req, kind="boat_rescue", post="FT-GOGRI-1", resource=None, server_time=None):
        tid = eid()
        e = {"id": eid(), "type": "task.created", "payload": {"task_id": tid, "request_id": str(req.id), "kind": kind,
                                                               "post": post, "resource": resource}}
        if server_time:
            e["server_time"] = server_time.isoformat()
        res = record([e], post=self.op)
        self.assertFalse(res["rejected"], res)
        return Task.objects.get(id=tid)

    def console(self, code="CR-OP1", pin="1234"):
        c = Client()
        r = c.post("/api/login", json.dumps({"post": code, "pin": pin}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        return c

    def phone(self, code="FT-GOGRI-1", pin="4444"):
        c = Client()
        device_id = str(uuid.uuid4())
        r = c.post("/api/field/register", json.dumps({"post": code, "pin": pin, "device_id": device_id}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        return c, r.json()["token"], device_id

    def sync(self, c, token, events, gz=False):
        body = json.dumps({"events": events, "diagnostics": {"battery": 0.7}}).encode()
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        if gz:
            body = gzip.compress(body)
            headers["HTTP_CONTENT_ENCODING"] = "gzip"
        return c.post("/api/field/sync", body, content_type="application/json", **headers)


class TriageTests(Base):
    def test_vulnerability_raises_priority_one_step(self):
        self.assertEqual(profiles.triage("flood", "stranded", [])[0], "urgent")
        self.assertEqual(profiles.triage("flood", "stranded", ["pregnant"])[0], "life_threatening")
        self.assertEqual(profiles.triage("flood", "food_water", ["infant"])[0], "urgent")
        self.assertEqual(profiles.triage("flood", "food_water", ["pregnant"])[0], "routine")  # not in bump list

    def test_pregnant_woman_stranded_splits_into_boat_medical_and_facility(self):
        kinds = profiles.suggested_task_kinds("flood", "stranded", ["pregnant"])
        self.assertEqual(kinds, ["boat_rescue", "medical_support", "health_facility"])

    def test_boat_added_when_village_cut_off(self):
        self.assertNotIn("boat_rescue", profiles.suggested_task_kinds("flood", "medical", [], "road"))
        self.assertEqual(profiles.suggested_task_kinds("flood", "medical", [], "cut_off")[0], "boat_rescue")

    def test_operator_override_is_recorded_with_reason(self):
        r = self.new_request("livestock", priority_override="urgent", override_reason="cattle on embankment near breach")
        self.assertEqual(r.priority, "urgent")
        self.assertEqual(r.priority_auto, "routine")
        self.assertIn("cattle on embankment", r.priority_reason)

    def test_every_profile_is_valid_configuration(self):
        common = profiles.common()
        for p in profiles.all_profiles():
            for c in p["categories"]:
                self.assertIn(c["base"], ("life_threatening", "urgent", "routine"), c)
                for k in c.get("tasks", []) + [k for ks in c.get("vuln_tasks", {}).values() for k in ks]:
                    self.assertIn(k, common["task_kinds"], f"{p['code']}:{c['code']} task {k}")
            for k in p["resource_kinds"]:
                self.assertIn(k, common["resource_kinds"])
            smscodes = [c["sms"] for c in p["categories"]]
            self.assertEqual(len(smscodes), len(set(smscodes)), f"duplicate SMS letters in {p['code']}")


class EventLogTests(Base):
    def test_events_are_append_only(self):
        r = self.new_request()
        ev = Event.objects.get(payload__request_id=str(r.id))
        ev.type = "tampered"
        with self.assertRaises(RuntimeError):
            ev.save()

    def test_resend_is_ignored(self):
        e = {"id": eid(), "type": "request.created", "payload": {"request_id": eid(), "category": "stranded", "location": "5102"}}
        self.assertEqual(len(record([e], post=self.op)["accepted"]), 1)
        again = record([e], post=self.op)
        self.assertEqual(again["duplicate"], [e["id"]])
        self.assertEqual(Request.objects.count(), 1)

    def test_rebuild_from_log_reproduces_every_projection(self):
        r = self.new_request(vuln=["pregnant"])
        t = self.new_task(r, resource="B-51")
        emit("task.status", {"task_id": str(t.id), "status": "accepted"}, post=self.ft, source="field")
        emit("location.access", {"location": "5102", "access": "cut_off"}, post=self.ft)
        emit("shelter.status", {"shelter": "SH-5-1", "occupancy": 77}, post=self.op)
        before = (list(Request.objects.values("ref", "status", "priority")), list(Task.objects.values("ref", "status", "resource__code")),
                  Location.objects.get(code="5102").access, Resource.objects.get(code="B-51").status)
        self.assertEqual(rebuild(), Event.objects.count())
        after = (list(Request.objects.values("ref", "status", "priority")), list(Task.objects.values("ref", "status", "resource__code")),
                 Location.objects.get(code="5102").access, Resource.objects.get(code="B-51").status)
        self.assertEqual(before, after)

    def test_invalid_event_is_rejected_and_not_stored(self):
        n = Event.objects.count()
        res = record([{"id": eid(), "type": "task.status", "payload": {"task_id": eid(), "status": "done"}}], post=self.ft)
        self.assertEqual(len(res["rejected"]), 1)
        self.assertEqual(Event.objects.count(), n)

    def test_unknown_event_type_rejected(self):
        res = record([{"id": eid(), "type": "drop.tables", "payload": {}}], post=self.op)
        self.assertIn("Unknown event type", res["rejected"][0]["reason"])


class LifecycleTests(Base):
    def test_resolution_needs_confirmation_and_releases_resources(self):
        r = self.new_request()
        t = self.new_task(r, resource="B-51")
        self.assertEqual(Resource.objects.get(code="B-51").status, "assigned")
        with self.assertRaises(ProjectionError):
            emit("request.resolved", {"request_id": str(r.id)}, post=self.op)
        emit("request.resolved", {"request_id": str(r.id), "confirmed_by": "beneficiary", "name": "Sunita"}, post=self.op)
        r.refresh_from_db(); t.refresh_from_db()
        self.assertEqual((r.status, r.confirmed_by_type, r.confirmed_by_name), ("resolved", "beneficiary", "Sunita"))
        self.assertEqual(t.status, "cancelled")
        self.assertEqual(Resource.objects.get(code="B-51").status, "available")

    def test_boat_released_when_task_done(self):
        r = self.new_request()
        t = self.new_task(r, resource="B-51")
        for s in ("accepted", "en_route", "reached", "done"):
            emit("task.status", {"task_id": str(t.id), "status": s}, post=self.ft)
        self.assertEqual(Resource.objects.get(code="B-51").status, "available")

    def test_boat_cannot_be_on_two_tasks(self):
        self.new_task(self.new_request(), resource="B-51")
        r2 = self.new_request(location="5101")
        res = record([{"id": eid(), "type": "task.created", "payload": {"task_id": eid(), "request_id": str(r2.id), "kind": "boat_rescue",
                                                                         "post": "FT-GOGRI-1", "resource": "B-51"}}], post=self.op)
        self.assertIn("already on task", res["rejected"][0]["reason"])

    def test_merge_moves_people_vulnerability_and_priority(self):
        a = self.new_request("shelter", people=10)
        b = self.new_request("shelter", people=25, vuln=["pregnant"])
        emit("request.merged", {"request_id": str(b.id), "into": str(a.id)}, post=self.op)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual(b.status, "merged")
        self.assertEqual(a.people_count, 25)
        self.assertIn("pregnant", a.vulnerability)
        self.assertEqual(a.priority, "life_threatening")

    def test_field_report_is_verified_by_its_post_and_keeps_both_clocks(self):
        phone_time = (timezone.now() - timedelta(hours=3)).isoformat()
        rid = eid()
        record([{"id": eid(), "type": "request.created", "device_seq": 1, "device_time": phone_time,
                 "payload": {"request_id": rid, "category": "medical", "location": "51021"}}], post=self.ft, device_id="d1", source="field")
        r = Request.objects.get(id=rid)
        self.assertEqual(r.verified_by, "FT-GOGRI-1")
        self.assertIsNotNone(r.device_time)
        self.assertGreater(r.created_at - r.device_time, timedelta(hours=2))


class ConflictTests(Base):
    def test_clashing_offline_updates_are_flagged_not_lost(self):
        t = self.new_task(self.new_request())
        record([{"id": eid(), "type": "task.status", "device_seq": 1, "payload": {"task_id": str(t.id), "status": "reached"}}], post=self.ft, device_id="phone-A", source="field")
        record([{"id": eid(), "type": "task.status", "device_seq": 1, "payload": {"task_id": str(t.id), "status": "accepted"}}], post=self.ft, device_id="phone-B", source="field")
        t.refresh_from_db()
        self.assertEqual(t.status, "reached")
        self.assertTrue(t.conflict)
        self.assertEqual(Event.objects.filter(type="task.status", payload__task_id=str(t.id)).count(), 2)
        self.assertEqual(queries.attention()[0]["kind"], "conflict")
        emit("task.conflict_resolved", {"task_id": str(t.id), "status": "en_route"}, post=self.op)
        t.refresh_from_db()
        self.assertEqual((t.status, t.conflict), ("en_route", False))

    def test_same_phone_may_correct_itself(self):
        t = self.new_task(self.new_request())
        record([{"id": eid(), "type": "task.status", "device_seq": 1, "payload": {"task_id": str(t.id), "status": "en_route"}},
                {"id": eid(), "type": "task.status", "device_seq": 2, "payload": {"task_id": str(t.id), "status": "accepted"}}],
               post=self.ft, device_id="phone-A", source="field")
        t.refresh_from_db()
        self.assertEqual((t.status, t.conflict), ("accepted", False))

    def test_batch_is_applied_in_phone_sequence_order(self):
        t = self.new_task(self.new_request())
        evs = [{"id": eid(), "type": "task.status", "device_seq": i, "payload": {"task_id": str(t.id), "status": s}}
               for i, s in [(3, "reached"), (1, "accepted"), (2, "en_route")]]
        record(evs, post=self.ft, device_id="phone-A", source="field")
        t.refresh_from_db()
        self.assertEqual((t.status, t.conflict), ("reached", False))


class EscalationTests(Base):
    def test_unaccepted_life_threatening_task_escalates_after_ten_minutes(self):
        r = self.new_request(vuln=["pregnant"])
        self.new_task(r, server_time=timezone.now() - timedelta(minutes=12))
        kinds = [a["kind"] for a in queries.attention()]
        self.assertIn("not_accepted", kinds)

    def test_request_without_task_escalates(self):
        rid = eid()
        record([{"id": eid(), "type": "request.created", "server_time": (timezone.now() - timedelta(minutes=20)).isoformat(),
                 "payload": {"request_id": rid, "category": "house_collapse", "location": "7201"}}], post=self.op)
        items = [a for a in queries.attention() if a["request_id"] == rid]
        self.assertEqual(items[0]["kind"], "unassigned")
        self.assertEqual(items[0]["priority"], "life_threatening")

    def test_daily_tasks_do_not_escalate_and_are_idempotent(self):
        n = daily.generate("cold_wave")
        self.assertGreater(n, 0)
        self.assertEqual(daily.generate("cold_wave"), 0)
        Task.objects.update(created_at=timezone.now() - timedelta(days=1))
        self.assertFalse([a for a in queries.attention() if a["kind"] == "not_accepted"])


class DuplicateTests(Base):
    def test_same_village_same_category_suggested(self):
        a = self.new_request("stranded", "71011")
        dups = queries.duplicates("71012", "stranded", "flood")
        self.assertEqual(dups[0]["id"], str(a.id))
        self.assertIn("same village", dups[0]["why"])

    def test_other_block_not_suggested(self):
        self.new_request("stranded", "1101")
        self.assertEqual(queries.duplicates("7101", "stranded", "flood"), [])


class SmsTests(Base):
    def test_new_request_by_sms(self):
        msg = sms.receive("9000000001", "KHG 5102 S 4 P")
        self.assertTrue(msg.parsed_ok, msg.result)
        r = Request.objects.get()
        self.assertEqual((r.category, r.people_count, r.vulnerability, r.priority, r.source),
                         ("stranded", 4, ["pregnant"], "life_threatening", "sms"))

    def test_done_and_access_by_sms(self):
        t = self.new_task(self.new_request())
        msg = sms.receive(self.ft.phone, f"khg d {t.ref} b")
        self.assertTrue(msg.parsed_ok, msg.result)
        t.refresh_from_db()
        self.assertEqual(t.status, "done")
        self.assertEqual(t.request.status, "resolved")
        sms.receive(self.ft.phone, "KHG A 5102 C")
        self.assertEqual(Location.objects.get(code="5102").access, "cut_off")

    def test_bad_sms_is_kept_with_reason(self):
        msg = sms.receive("9", "hello there")
        self.assertFalse(msg.parsed_ok)
        msg = sms.receive("9", "KHG 9999 S")
        self.assertIn("Unknown location", msg.result)

    @override_settings(SMS_GATEWAY_KEY="k1")
    def test_gateway_requires_key(self):
        c = Client()
        body = json.dumps({"from": "9", "body": "KHG 5102 S 2"})
        self.assertEqual(c.post("/api/sms/gateway", body, content_type="application/json").status_code, 403)
        r = c.post("/api/sms/gateway", body, content_type="application/json", HTTP_X_GATEWAY_KEY="k1")
        self.assertTrue(r.json()["ok"])


class FieldApiTests(Base):
    def test_offline_batch_syncs_once_even_if_resent_gzip(self):
        c, token, device_id = self.phone()
        rid = eid()
        events = [{"id": eid(), "type": "request.created", "device_seq": 1, "device_time": timezone.now().isoformat(),
                   "payload": {"request_id": rid, "category": "stranded", "location": "5102", "vulnerability": ["pregnant"]}},
                  {"id": eid(), "type": "location.access", "device_seq": 2, "payload": {"location": "5102", "access": "boat"}}]
        r1 = self.sync(c, token, events, gz=True)
        self.assertEqual(r1.status_code, 200, r1.content)
        self.assertEqual(len(r1.json()["accepted"]), 2)
        r2 = self.sync(c, token, events, gz=True)  # the reply was lost; the phone sends again
        self.assertEqual(len(r2.json()["duplicate"]), 2)
        self.assertEqual(Request.objects.filter(id=rid).count(), 1)
        m = queries.metrics()
        dev = next(d for d in m["sync"]["devices"] if d["device_id"] == device_id)
        self.assertEqual((dev["integrity"], dev["resends_ignored"]), (100.0, 2))

    def test_snapshot_holds_only_own_area_and_tasks(self):
        c, token, _ = self.phone()
        r = self.new_request(location="5102")
        self.new_task(r, post="FT-GOGRI-1")
        self.new_task(self.new_request(location="4101"), post="FT-ALAULI-1")
        snap = self.sync(c, token, []).json()["snapshot"]
        self.assertTrue(all(l["code"].startswith("5") for l in snap["locations"]))
        self.assertEqual([t["request_ref"] for t in snap["tasks"]], [r.ref])

    def test_field_cannot_assign_tasks_or_touch_others_tasks(self):
        c, token, _ = self.phone()
        r = self.new_request()
        other = self.new_task(r, kind="medical_support", post="PHC-GOGRI")
        res = self.sync(c, token, [
            {"id": eid(), "type": "task.created", "device_seq": 1, "payload": {"task_id": eid(), "request_id": str(r.id), "kind": "boat_rescue", "post": "FT-GOGRI-1"}},
            {"id": eid(), "type": "task.status", "device_seq": 2, "payload": {"task_id": str(other.id), "status": "done"}},
        ]).json()
        self.assertEqual(len(res["rejected"]), 2)
        other.refresh_from_db()
        self.assertEqual(other.status, "assigned")

    def test_revoked_phone_is_refused(self):
        c, token, device_id = self.phone()
        Device.objects.filter(device_id=device_id).update(revoked=True)
        self.assertEqual(self.sync(c, token, []).status_code, 403)
        self.assertEqual(self.sync(c, "bad-token", []).status_code, 401)

    def test_media_upload_after_text(self):
        c, token, _ = self.phone()
        r = self.new_request()
        jpg = SimpleUploadedFile("p.jpg", b"\xff\xd8\xff" + b"0" * 100, content_type="image/jpeg")
        aid = eid()
        res = c.post("/api/field/media", {"id": aid, "kind": "photo", "parent_id": str(r.id), "file": jpg}, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(Attachment.objects.filter(id=aid).exists())
        exe = SimpleUploadedFile("x.exe", b"MZ", content_type="application/x-msdownload")
        res = c.post("/api/field/media", {"id": eid(), "kind": "photo", "parent_id": str(r.id), "file": exe}, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(res.status_code, 400)
        res = c.post("/api/field/media", {"id": eid(), "kind": "photo", "parent_id": eid(),
                                          "file": SimpleUploadedFile("p.jpg", b"\xff\xd8", content_type="image/jpeg")}, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(res.status_code, 409)

    def test_bad_bodies_are_400(self):
        c, token, _ = self.phone()
        r = c.post("/api/field/sync", b"not json", content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(r.status_code, 400)
        r = c.post("/api/field/sync", b"garbage", content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_CONTENT_ENCODING="gzip")
        self.assertEqual(r.status_code, 400)


class ConsoleApiTests(Base):
    def test_login_lockout_after_repeated_wrong_pins(self):
        c = Client()
        for _ in range(5):
            self.assertEqual(c.post("/api/login", json.dumps({"post": "CR-OP1", "pin": "0000"}), content_type="application/json").status_code, 401)
        r = c.post("/api/login", json.dumps({"post": "CR-OP1", "pin": "1234"}), content_type="application/json")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Too many", r.json()["error"])

    def test_csrf_is_enforced_on_console_writes(self):
        c = Client(enforce_csrf_checks=True)
        c.get("/console/")
        token = c.cookies["csrftoken"].value
        r = c.post("/api/login", json.dumps({"post": "CR-OP1", "pin": "1234"}), content_type="application/json")
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/login", json.dumps({"post": "CR-OP1", "pin": "1234"}), content_type="application/json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)

    def test_unauthenticated_api_is_refused(self):
        for path in ("/api/state", "/api/bootstrap", "/api/registers", "/api/vulnerable"):
            self.assertEqual(Client().get(path).status_code, 401, path)
        self.assertEqual(Client().get("/print/pending").status_code, 404)

    def test_only_control_room_assigns(self):
        r = self.new_request()
        co = self.console("CO-GOGRI", "3333")
        res = co.post("/api/events", json.dumps({"events": [{"id": eid(), "type": "task.created", "payload": {
            "task_id": eid(), "request_id": str(r.id), "kind": "boat_rescue", "post": "CO-GOGRI"}}]}), content_type="application/json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("control room", res.json()["error"])
        op = self.console()
        res = op.post("/api/events", json.dumps({"events": [{"id": eid(), "type": "task.created", "payload": {
            "task_id": eid(), "request_id": str(r.id), "kind": "boat_rescue", "post": "CO-GOGRI"}}]}), content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)

    def test_clients_cannot_set_the_server_clock(self):
        op = self.console()
        rid = eid()
        past = (timezone.now() - timedelta(days=3)).isoformat()
        op.post("/api/events", json.dumps({"events": [{"id": eid(), "type": "request.created", "server_time": past,
                                                       "payload": {"request_id": rid, "category": "stranded", "location": "5102"}}]}), content_type="application/json")
        self.assertLess(timezone.now() - Request.objects.get(id=rid).created_at, timedelta(minutes=1))

    def test_vulnerable_register_is_restricted_and_logged(self):
        self.assertEqual(self.console("CO-GOGRI", "3333").get("/api/vulnerable").status_code, 403)
        phc = self.console("PHC-GOGRI", "5555")
        people = phc.get("/api/vulnerable").json()["people"]
        self.assertTrue(people)
        self.assertTrue(all(p["location"]["block_code"] == "5" for p in people))
        self.assertEqual(ViewLog.objects.filter(post__code="PHC-GOGRI").count(), len(people))

    def test_request_detail_hides_linked_person_from_unrelated_post(self):
        vp = VulnerablePerson.objects.filter(location__code__startswith="5").first()
        r = self.new_request(vulnerable_person=vp.code)
        d = self.console("CO-GOGRI", "3333").get(f"/api/requests/{r.id}").json()
        self.assertEqual(d["vulnerable_person"], {"restricted": True})
        d = self.console().get(f"/api/requests/{r.id}").json()
        self.assertEqual(d["vulnerable_person"]["name"], vp.name)

    def test_read_endpoints_and_pages(self):
        self.new_task(self.new_request(vuln=["pregnant"]))
        c = self.console()
        for path in ("/api/state", "/api/bootstrap", "/api/registers", "/api/sitrep", "/api/metrics", "/api/checklist",
                     "/api/handover", "/api/devices", "/api/sms", "/api/events/log", "/api/requests?status=open", "/api/tasks",
                     "/api/drill", "/api/triage?category=stranded&vuln=pregnant&location=5102", "/api/duplicates?location=5102",
                     "/print/pending", "/print/sitrep", "/", "/console/", "/field/", "/field/sw.js", "/field/manifest.webmanifest"):
            self.assertEqual(c.get(path).status_code, 200, path)

    def test_rebuild_endpoint_reports_identical(self):
        self.new_task(self.new_request())
        r = self.console().post("/api/rebuild")
        self.assertTrue(r.json()["identical"])


class CommandTests(Base):
    def test_import_registers_upserts_and_is_atomic(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("code,kind,name,owner,home_post,location,operator_name,operator_phone,verified\n")
            f.write("B-NEW1,country_boat,Private boat (Ramesh),private,CO-GOGRI,5101,Ramesh,9000,yes\n")
            f.write("B-51,country_boat,Renamed boat,government,CO-GOGRI,5101,X,1,no\n")
            path = f.name
        call_command("import_registers", "resources", path, verbosity=0)
        self.assertTrue(Resource.objects.get(code="B-NEW1").verified)
        self.assertEqual(Resource.objects.get(code="B-51").name, "Renamed boat")
        with open(path, "a", encoding="utf-8") as f:
            f.write("B-BAD,spaceship,Nope,,,,,,\n")
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("import_registers", "resources", path, verbosity=0)

    def test_set_pin(self):
        call_command("set_pin", "CR-OP1", "--pin", "8642", verbosity=0)
        self.assertTrue(Post.objects.get(code="CR-OP1").check_pin("8642"))
        self.assertFalse(Post.objects.get(code="CR-OP1").check_pin("1234"))
