"""Load sample registers for Khagaria and a backdated drill-day history.

Location, shelter, boat and person lists here are SAMPLE DATA shaped like the
district's real lists. In week one they are replaced by the lists the district
shares (see docs/DATA.md). The history is written as ordinary events through
the projector, so every number on screen is computed from the log.

    python manage.py seed            # load if empty
    python manage.py seed --reset    # wipe everything and reload
"""
import random
import uuid
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core import daily, profiles
from core.models import (
    Attachment, ChecklistItem, Device, Event, Location, Post, Request, Resource, Setting, Shelter,
    SmsMessage, SyncBatch, Task, ViewLog, VulnerablePerson,
)
from core.projector import record

# block code, name, hindi, subdivision, lat, lon, panchayats [(name, hi, [(village, hi), ...])]
BLOCKS = [
    ("1", "Khagaria", "खगड़िया", "SD1", 25.502, 86.479, [
        ("Rasaunk", "रसौंक", [("Rasaunk", "रसौंक"), ("Kaithi", "कैथी")]),
        ("Sanhauli", "सन्हौली", [("Sanhauli", "सन्हौली"), ("Bachhauta", "बछौता")])]),
    ("2", "Mansi", "मानसी", "SD1", 25.487, 86.563, [
        ("Amni", "अमनी", [("Amni", "अमनी"), ("Ekaniya", "एकनिया")]),
        ("Thatha", "ठाठा", [("Thatha", "ठाठा"), ("Balha", "बलहा")])]),
    ("3", "Chautham", "चौथम", "SD1", 25.556, 86.656, [
        ("Malpa", "मलपा", [("Malpa", "मलपा"), ("Dhamara", "धमारा")]),
        ("Rohiyar", "रोहियार", [("Rohiyar", "रोहियार"), ("Bhurkura", "भुरकुरा")])]),
    ("4", "Alauli", "अलौली", "SD1", 25.676, 86.402, [
        ("Shumbha", "शुम्भा", [("Shumbha", "शुम्भा"), ("Haripur", "हरिपुर")]),
        ("Raun", "रौन", [("Raun", "रौन"), ("Chatar", "चातर")])]),
    ("5", "Gogri", "गोगरी", "SD2", 25.418, 86.628, [
        ("Jamalpur", "जमालपुर", [("Jamalpur", "जमालपुर"), ("Mahesh Khunt", "महेशखूंट")]),
        ("Pasraha", "पसराहा", [("Pasraha", "पसराहा"), ("Saharon", "सहरौं")])]),
    ("6", "Parbatta", "परबत्ता", "SD2", 25.345, 86.711, [
        ("Sorha", "सोरहा", [("Sorha", "सोरहा"), ("Jorawarpur", "जोरावरपुर")]),
        ("Kulharia", "कुल्हड़िया", [("Kulharia", "कुल्हड़िया"), ("Bhardiya", "भरदिया")])]),
    ("7", "Beldaur", "बेलदौर", "SD2", 25.668, 86.735, [
        ("Telihar", "तेलिहार", [("Telihar", "तेलिहार"), ("Balthi", "बलथी")]),
        ("Pachoth", "पचौत", [("Pachoth", "पचौत"), ("Kanjri", "कंजरी")])]),
]
TOLAS = [("Bandh tola", "बांध टोला"), ("Diara tola", "दियारा टोला"), ("Purvi tola", "पूर्वी टोला"), ("Paschimi tola", "पश्चिमी टोला")]
OFFSETS = [(0.025, -0.03), (0.03, 0.025), (-0.025, -0.025), (-0.03, 0.03)]

BOATMEN = ["Ramesh Sahni", "Bhola Mallah", "Sunil Sahni", "Rajkumar Nishad", "Mohan Sahni", "Dinesh Mukhiya",
           "Shankar Sahni", "Arjun Nishad", "Lalan Sahni", "Pappu Mallah", "Birju Sahni", "Kailash Nishad",
           "Sudhir Sahni", "Manoj Mallah", "Ganesh Sahni", "Umesh Nishad", "Raju Sahni", "Vinod Mallah",
           "Santosh Sahni", "Prakash Nishad", "Jitendra Sahni"]

PIN_NOTE = """Demo PINs (change before any real use):
  Every demo post uses PIN 123 (DEMO_PIN) so testers need to remember one number.
  Change them with `python manage.py set_pin <POST>` before real use."""
DEMO_PIN = "123"


class Command(BaseCommand):
    help = "Load sample Khagaria registers and a drill-day event history"

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete all data first")
        parser.add_argument("--no-history", action="store_true", help="Registers only, no events")

    def handle(self, *args, **opts):
        if opts["reset"]:
            self.wipe()
        elif Post.objects.exists():
            self.stdout.write("Data already present. Use --reset to reload.")
            return
        random.seed(7)
        with transaction.atomic():
            self.registers()
        if not opts["no_history"]:
            self.history()
        if opts["verbosity"] == 0:
            return
        self.stdout.write(self.style.SUCCESS(
            f"Seeded {Location.objects.count()} locations, {Post.objects.count()} posts, "
            f"{Resource.objects.count()} resources, {Shelter.objects.count()} shelters, "
            f"{Event.objects.count()} events, {Request.objects.count()} requests."))
        self.stdout.write(PIN_NOTE)

    def wipe(self):
        for m in (Attachment, SmsMessage, SyncBatch, ViewLog, Resource, Task, Request, Event, ChecklistItem,
                  VulnerablePerson, Shelter, Device, Post, Location, Setting):
            if m is Resource:
                Resource.objects.update(assigned_task=None)
            m.objects.all().delete()

    # ------------------------------------------------------------ registers

    def registers(self):
        L = Location.objects.create
        district = L(code="KHG", name="Khagaria", name_hi="खगड़िया", level="district", lat=25.50, lon=86.55)
        sds = {
            "SD1": L(code="SD1", name="Khagaria Sadar", name_hi="खगड़िया सदर", level="subdivision", parent=district),
            "SD2": L(code="SD2", name="Gogri", name_hi="गोगरी", level="subdivision", parent=district),
        }
        self.villages = []
        blocks = {}
        for code, name, hi, sd, lat, lon, pans in BLOCKS:
            b = L(code=code, name=name, name_hi=hi, level="block", parent=sds[sd], lat=lat, lon=lon)
            blocks[code] = b
            for pi, (pname, phi, villages) in enumerate(pans, start=1):
                p = L(code=f"{code}{pi}", name=pname, name_hi=phi, level="panchayat", parent=b,
                      lat=lat + (0.02 if pi == 1 else -0.02), lon=lon + (-0.015 if pi == 1 else 0.015))
                for vi, (vname, vhi) in enumerate(villages, start=1):
                    dlat, dlon = OFFSETS[(pi - 1) * 2 + vi - 1]
                    v = L(code=f"{code}{pi}{vi:02d}", name=vname, name_hi=vhi, level="village", parent=p,
                          lat=round(lat + dlat, 4), lon=round(lon + dlon, 4), population=random.randint(1800, 6500))
                    self.villages.append(v)
                    for ti in (1, 2):
                        tname, thi = TOLAS[(vi + ti + pi) % 4]
                        L(code=f"{v.code}{ti}", name=tname, name_hi=thi, level="tola", parent=v,
                          lat=round(v.lat + 0.006 * (1 if ti == 1 else -1), 4), lon=round(v.lon + 0.006, 4),
                          population=random.randint(300, 1200))
        self.blocks = blocks

        def post(code, name, hi, level, dept, pin, area=None, parent=None, phone="", holder=""):
            p = Post(code=code, name=name, name_hi=hi, level=level, department=dept, area=area, parent=parent,
                     phone=phone, holder=holder)
            p.set_pin(DEMO_PIN)  # one easy PIN for testing; rotate with set_pin before real use
            p.save()
            return p

        head = post("CR-HEAD", "Control room in-charge (DEOC)", "नियंत्रण कक्ष प्रभारी", "control_room", "control", "1111", holder="ADM (Disaster Management)")
        post("CR-OP1", "Control room operator, desk 1", "नियंत्रण कक्ष ऑपरेटर, डेस्क 1", "control_room", "control", "1234", parent=head)
        post("CR-OP2", "Control room operator, desk 2", "नियंत्रण कक्ष ऑपरेटर, डेस्क 2", "control_room", "control", "1234", parent=head)
        sdo = {
            "SD1": post("SDO-SADAR", "SDO Khagaria Sadar", "एसडीओ खगड़िया सदर", "subdivision", "control", "2222", parent=head),
            "SD2": post("SDO-GOGRI", "SDO Gogri", "एसडीओ गोगरी", "subdivision", "control", "2222", parent=head),
        }
        for i, (code, name, hi, sd, *_rest) in enumerate(BLOCKS, start=1):
            b = blocks[code]
            co = post(f"CO-{name.upper()}", f"Circle Officer {name}", f"अंचलाधिकारी {hi}", "circle", "circle", "3333",
                      area=b, parent=sdo[sd], phone=f"90000102{i:02d}")
            post(f"PHC-{name.upper()}", f"Medical Officer, PHC {name}", f"चिकित्सा पदाधिकारी, पीएचसी {hi}", "department",
                 "health", "5555", area=b, phone=f"90000103{i:02d}")
            if name in ("Gogri", "Alauli"):
                post(f"FT-{name.upper()}-1", f"Field team 1, {name} circle", f"फील्ड टीम 1, {hi} अंचल", "field", "circle",
                     "4444", area=b, parent=co, phone=f"90000104{i:02d}")
        for code, name, hi, dept in [
            ("SDRF-1", "SDRF team commander", "एसडीआरएफ दल प्रमुख", "sdrf"),
            ("PHED-EE", "Executive Engineer, PHED", "कार्यपालक अभियंता, पीएचईडी", "phed"),
            ("RWD-EE", "Executive Engineer, Rural Works", "कार्यपालक अभियंता, ग्रामीण कार्य", "rwd"),
            ("BCD-EE", "Executive Engineer, Building", "कार्यपालक अभियंता, भवन", "building"),
            ("WRD-EE", "Executive Engineer, Flood Control", "कार्यपालक अभियंता, बाढ़ नियंत्रण", "wrd"),
            ("POLICE-DCR", "Police control room", "पुलिस नियंत्रण कक्ष", "police"),
            ("DAHO", "District Animal Husbandry Officer", "ज़िला पशुपालन पदाधिकारी", "animal"),
            ("ICDS-DPO", "DPO, ICDS", "डीपीओ, आईसीडीएस", "icds"),
            ("FIRE-DFO", "District Fire Officer", "ज़िला अग्निशमन पदाधिकारी", "fire"),
        ]:
            post(code, name, hi, "department", dept, "6666", parent=head)
        post("CIVIL-SURGEON", "Civil Surgeon (district health desk)", "सिविल सर्जन", "department", "health", "5555", parent=head)

        # Shelters: relief camps in schools, health facilities, night shelters for cold wave.
        n = 0
        for code, name, hi, *_ in BLOCKS:
            vs = [v for v in self.villages if v.code.startswith(code)]
            for j, (v, kind_name) in enumerate([(vs[0], "Middle School"), (vs[3], "High School")], start=1):
                n += 1
                Shelter.objects.create(code=f"SH-{code}-{j}", name=f"{kind_name}, {v.name}", name_hi=f"{'मध्य विद्यालय' if j == 1 else 'उच्च विद्यालय'}, {v.name_hi}",
                                       kind="relief_camp", hazards=["flood"], location=v, capacity=random.choice([150, 200, 250, 300, 400]),
                                       has_kitchen=j == 1)
            Shelter.objects.create(code=f"HF-{code}", name=f"PHC {name}", name_hi=f"पीएचसी {hi}", kind="health_facility",
                                   hazards=["flood", "cold_wave", "heatwave", "lightning", "fire"], location=vs[0], capacity=20, accessible=True)
        Shelter.objects.create(code="HF-SADAR", name="Sadar Hospital Khagaria", name_hi="सदर अस्पताल खगड़िया", kind="health_facility",
                               hazards=["flood", "cold_wave", "heatwave", "lightning", "fire"], location=Location.objects.get(code="1101"), capacity=150)
        for code, vcode, name, hi, cap in [("NS-1", "1102", "Night shelter, Khagaria railway station", "रैन बसेरा, खगड़िया स्टेशन", 60),
                                           ("NS-2", "5101", "Night shelter, Gogri bus stand", "रैन बसेरा, गोगरी बस स्टैंड", 40),
                                           ("NS-3", "2101", "Night shelter, Mansi junction", "रैन बसेरा, मानसी जंक्शन", 30)]:
            Shelter.objects.create(code=code, name=name, name_hi=hi, kind="night_shelter", hazards=["cold_wave"],
                                   location=Location.objects.get(code=vcode), capacity=cap, has_kitchen=False)

        # Resources
        k = 0
        for i, (code, name, *_r) in enumerate(BLOCKS, start=1):
            co = Post.objects.get(code=f"CO-{name.upper()}")
            vs = [v for v in self.villages if v.code.startswith(code)]
            for j in range(3):
                k += 1
                private = j == 2
                Resource.objects.create(code=f"B-{code}{j + 1}", kind="country_boat", name=f"Country boat {code}{j + 1} ({BOATMEN[k - 1]})",
                                        owner="private" if private else "government", home_post=co, location=vs[j],
                                        operator_name=BOATMEN[k - 1], operator_phone=f"90010{k:05d}", verified=j != 2 or i % 2 == 0)
            if name in ("Gogri", "Beldaur", "Alauli", "Parbatta"):
                Resource.objects.create(code=f"MB-{code}", kind="motor_boat", name=f"Motor boat {name}", home_post=co, location=vs[1],
                                        operator_name="Boat in-charge", operator_phone=f"90020{i:05d}", verified=True)
            phc = Post.objects.get(code=f"PHC-{name.upper()}")
            for j in (1, 2):
                Resource.objects.create(code=f"MT-{code}{j}", kind="medical_team", name=f"Medical team {j}, PHC {name}", home_post=phc,
                                        location=vs[0], operator_name=f"Dr. on duty, PHC {name}", operator_phone=f"90030{i}{j:04d}", verified=True)
            Resource.objects.create(code=f"LJ-{code}", kind="life_jacket", name=f"Life jackets, {name} circle store", quantity=random.choice([80, 120, 200]),
                                    home_post=co, location=vs[0], verified=True)
            Resource.objects.create(code=f"PL-{code}", kind="polythene", name=f"Polythene sheets, {name} circle store", quantity=random.choice([300, 500, 800]),
                                    home_post=co, location=vs[0], verified=True)
            for j, v in enumerate(vs[:2], start=1):
                Resource.objects.create(code=f"BF-{code}{j}", kind="bonfire_point", name=f"Bonfire point, {v.name} {'chowk' if j == 1 else 'bus stop'}",
                                        home_post=co, location=v, verified=True)
            Resource.objects.create(code=f"BL-{code}", kind="blanket_stock", name=f"Blankets, {name} circle store", quantity=random.choice([400, 600, 900]),
                                    home_post=co, location=vs[0], verified=True)
        sdrf = Post.objects.get(code="SDRF-1")
        for j, v in enumerate([Location.objects.get(code="5101"), Location.objects.get(code="7101")], start=1):
            Resource.objects.create(code=f"SDRF-{j}", kind="sdrf_team", name=f"SDRF team {j} with motor boat", home_post=sdrf, location=v,
                                    operator_name=f"Team leader {j}", operator_phone=f"9004000{j:03d}", verified=True)
        for j, vcode in enumerate(["1101", "5101", "3101"], start=1):
            Resource.objects.create(code=f"V-{j}", kind="vehicle", name=f"Relief truck {j}", home_post=Post.objects.get(code="CR-HEAD"),
                                    location=Location.objects.get(code=vcode), operator_name=f"Driver {j}", operator_phone=f"9005000{j:03d}", verified=True)
        phed = Post.objects.get(code="PHED-EE")
        for j, vcode in enumerate(["1101", "5101"], start=1):
            Resource.objects.create(code=f"WT-{j}", kind="water_tanker", name=f"Water tanker {j}", home_post=phed,
                                    location=Location.objects.get(code=vcode), operator_name=f"Tanker driver {j}", operator_phone=f"9006000{j:03d}", verified=True)

        # Vulnerable persons: minimum fields, listed by the health department.
        people = [("pregnant", "Sunita Devi", 24, "Due in 3 weeks"), ("elderly", "Ram Prasad Yadav", 81, "Cannot walk far"),
                  ("disabled", "Pinki Kumari", 16, "Wheelchair user"), ("pregnant", "Rekha Devi", 27, "High-risk, due this month"),
                  ("sick", "Mahendra Paswan", 58, "Dialysis twice a week"), ("elderly", "Kaushalya Devi", 76, "Lives alone"),
                  ("pregnant", "Puja Kumari", 22, "Due in 6 weeks"), ("infant", "Baby of Anita Devi", 0, "Born 3 weeks ago"),
                  ("disabled", "Suresh Mandal", 44, "Visually impaired"), ("elderly", "Bhagwati Devi", 84, "Bedridden")]
        for i, v in enumerate(self.villages):
            cat, nm, age, note = people[i % len(people)]
            VulnerablePerson.objects.create(code=f"VP-{i + 1:03d}", location=v.children.first() or v, category=cat, name=nm,
                                            age=age, note=note, contact=f"9100{i:06d}")

        # Preparedness checklists from every profile.
        today = timezone.localdate()
        for prof in profiles.all_profiles():
            for item in prof.get("checklist", []):
                owner_dept = item["owner"]
                owners = list(Post.objects.filter(level="circle")) if owner_dept == "circle" else \
                    list(Post.objects.filter(department="health", area__isnull=False)) if owner_dept == "health" else \
                    [Post.objects.filter(department=owner_dept).first() or Post.objects.get(code="CR-HEAD")]
                if owner_dept == "control":
                    owners = [Post.objects.get(code="CR-HEAD")]
                for o in owners:
                    suffix = o.area.code if o.area_id else ""
                    ChecklistItem.objects.create(code=f"{item['code']}{('-' + suffix) if suffix else ''}", hazard=prof["code"],
                                                 text=item["text"], text_hi=item.get("text_hi", ""), owner=o,
                                                 due_date=today + timedelta(days=item.get("due_days", 14) - 10))
        Setting.put("active_hazard", "flood")

    # ------------------------------------------------------------ history

    def history(self):
        now = timezone.now()
        posts = {p.code: p for p in Post.objects.all()}
        seqs = {}

        def at(minutes_ago):
            return (now - timedelta(minutes=minutes_ago)).isoformat()

        def ev(minutes_ago, etype, payload, post="CR-OP1", source="console", device=""):
            e = {"id": str(uuid.uuid4()), "type": etype, "payload": payload, "server_time": at(minutes_ago)}
            if device:
                seqs[device] = seqs.get(device, 0) + 1
                e["device_seq"] = seqs[device]
                e["device_time"] = at(minutes_ago + random.randint(0, 3))
            res = record([e], post=posts.get(post), device_id=device, source=source)
            if res["rejected"]:
                raise RuntimeError(f"seed event rejected: {etype} {res['rejected']}")
            return e["id"]

        def req(minutes_ago, category, location, people, vuln=(), post="CR-OP1", source="console", device="", hazard="flood", **kw):
            rid = str(uuid.uuid4())
            payload = {"request_id": rid, "hazard": hazard, "category": category, "location": location, "people_count": people,
                       "vulnerability": list(vuln), "intake_seconds": random.randint(32, 70) if source == "console" else None, **kw}
            ev(minutes_ago, "request.created", payload, post=post, source=source, device=device)
            return rid

        def task(minutes_ago, rid, kind, post, resource=None, **kw):
            tid = str(uuid.uuid4())
            ev(minutes_ago, "task.created", {"task_id": tid, "request_id": rid, "kind": kind, "post": post, "resource": resource, **kw}, post="CR-OP1")
            return tid

        def status(minutes_ago, tid, st, post, device="", note=""):
            ev(minutes_ago, "task.status", {"task_id": tid, "status": st, "note": note}, post=post,
               source="field" if device else "console", device=device)

        alauli_phone = "8f0c6d2e-1111-4a5b-9c3d-000000000001"
        gogri_phone = "8f0c6d2e-2222-4a5b-9c3d-000000000002"
        gogri_phone_b = "8f0c6d2e-2222-4a5b-9c3d-000000000003"
        for did, p, label in [(alauli_phone, "FT-ALAULI-1", "Redmi 9A · Alauli field team"),
                              (gogri_phone, "FT-GOGRI-1", "Samsung M02 · Gogri field team"),
                              (gogri_phone_b, "WRD-EE", "Nokia C12 · Flood control JE"),
                              ("8f0c6d2e-2222-4a5b-9c3d-000000000009", "WRD-EE", "Lava Z1 · Flood control JE (spare)")]:
            Device.objects.create(device_id=did, token=uuid.uuid4().hex, post=posts[p], label=label, last_seen=now - timedelta(minutes=random.randint(3, 40)),
                                  last_battery=random.choice([0.62, 0.48, 0.81]),
                                  diagnostics={"android": "10 (Go edition)" if "Redmi" in label else "11", "signal": "weak", "app_kb": 96})

        # Preparedness done before the season (oldest events first, so log order follows time).
        for c in ChecklistItem.objects.filter(hazard="flood")[:14]:
            ev(500, "checklist.done", {"item": c.code}, post=c.owner.code)
        for c in ChecklistItem.objects.filter(hazard="cold_wave")[:10]:
            ev(480, "checklist.done", {"item": c.code}, post=c.owner.code)
        ev(420, "handover.acknowledged", {"note": "Night shift to morning shift. River above danger mark at Baltara gauge.", "open_count": 0}, post="CR-HEAD")
        # Access status reported by field teams.
        for m, loc, acc, p, d in [(400, "4101", "cut_off", "FT-ALAULI-1", alauli_phone), (398, "4102", "boat", "FT-ALAULI-1", alauli_phone),
                                  (390, "4201", "boat", "FT-ALAULI-1", alauli_phone), (380, "5102", "boat", "FT-GOGRI-1", gogri_phone),
                                  (360, "7101", "cut_off", "CO-BELDAUR", ""), (355, "7201", "boat", "CO-BELDAUR", ""),
                                  (340, "6101", "boat", "CO-PARBATTA", ""), (330, "3201", "boat", "CO-CHAUTHAM", "")]:
            ev(m, "location.access", {"location": loc, "access": acc}, post=p, source="field" if d else "console", device=d)
        for m, sh, occ in [(350, "SH-4-1", 180), (340, "SH-4-2", 95), (300, "SH-7-1", 160), (280, "SH-5-1", 120), (260, "SH-6-1", 70)]:
            ev(m, "shelter.status", {"shelter": sh, "occupancy": occ}, post="CR-OP2")
        for m, sh, meals in [(240, "SH-4-1", 360), (230, "SH-7-1", 320), (200, "SH-5-1", 240), (120, "SH-4-1", 350)]:
            ev(m, "shelter.meals", {"shelter": sh, "meals": meals, "date": timezone.localdate().isoformat()}, post="CR-OP2")

        # R1 stranded with elderly, Alauli: complete chain, closed by field officer.
        r1 = req(290, "stranded", "41012", 14, ["elderly"], caller_name="Ward member Shumbha", caller_phone="9000001001",
                 description="14 people on a raised platform in Diara tola, one elderly woman")
        ev(287, "request.verified", {"request_id": r1, "method": "field"}, post="FT-ALAULI-1", source="field", device=alauli_phone)
        t = task(285, r1, "boat_rescue", "FT-ALAULI-1", "MB-4")
        status(282, t, "accepted", "FT-ALAULI-1", alauli_phone)
        status(270, t, "en_route", "FT-ALAULI-1", alauli_phone)
        status(245, t, "reached", "FT-ALAULI-1", alauli_phone)
        status(225, t, "done", "FT-ALAULI-1", alauli_phone, "14 shifted to Middle School Shumbha")
        ev(224, "request.resolved", {"request_id": r1, "confirmed_by": "field_officer", "name": "FT Alauli"}, post="FT-ALAULI-1", source="field", device=alauli_phone)

        # R2 snake bite at cut-off Telihar: boat + medical, closed on beneficiary confirmation.
        r2 = req(250, "medical", "7101", 1, ["sick"], caller_name="Sanjay Kumar", caller_phone="9000001002", description="Snake bite, man aged 35")
        ev(248, "request.verified", {"request_id": r2, "method": "call_back"}, post="CR-OP1")
        tb = task(246, r2, "boat_rescue", "CO-BELDAUR", "B-71")
        tm = task(246, r2, "medical_support", "PHC-BELDAUR", "MT-71")
        for m, s in [(243, "accepted"), (236, "en_route"), (212, "reached"), (190, "done")]:
            status(m, tb, s, "CO-BELDAUR")
        for m, s in [(240, "accepted"), (230, "en_route"), (205, "reached"), (185, "done")]:
            status(m, tm, s, "PHC-BELDAUR")
        ev(180, "request.resolved", {"request_id": r2, "confirmed_by": "beneficiary", "name": "Sanjay Kumar (call back)"}, post="CR-OP1")

        # R3 food and water for 40 with infants: one task moving, PHED task never accepted.
        r3 = req(200, "food_water", "4201", 40, ["infant"], caller_name="Mukhiya Raun", caller_phone="9000001003",
                 description="40 families without dry ration since yesterday")
        ev(195, "request.verified", {"request_id": r3, "method": "call_back"}, post="CR-OP2")
        t3a = task(190, r3, "relief_distribution", "CO-ALAULI", "V-1")
        status(170, t3a, "accepted", "CO-ALAULI")
        status(120, t3a, "en_route", "CO-ALAULI")
        task(188, r3, "drinking_water", "PHED-EE", "WT-1")

        # R4 embankment seepage: police alert done, flood-control task with a clash between two phones.
        r4 = req(160, "embankment", "5102", 250, [], caller_name="Chowkidar", caller_phone="9000001004", description="Seepage at chainage 12, Mahesh Khunt")
        ev(158, "request.verified", {"request_id": r4, "method": "call_back"}, post="CR-OP1")
        t4a = task(156, r4, "embankment_watch", "WRD-EE")
        t4b = task(156, r4, "evacuation_alert", "POLICE-DCR")
        status(150, t4b, "accepted", "POLICE-DCR")
        status(130, t4b, "done", "POLICE-DCR", note="Announcement made, 60 families moved")
        status(148, t4a, "accepted", "WRD-EE", gogri_phone_b)
        status(140, t4a, "en_route", "WRD-EE", gogri_phone_b)
        status(118, t4a, "reached", "WRD-EE", gogri_phone_b, "Sandbag work started")
        status(60, t4a, "en_route", "WRD-EE", "8f0c6d2e-2222-4a5b-9c3d-000000000009", "update from a second phone, sent after long offline spell")

        # R5 stranded with disabled person: boat accepted but not moving.
        r5 = req(100, "stranded", "4102", 6, ["disabled"], caller_name="Pinki's father", caller_phone="9000001005",
                 description="Family of 6 with a wheelchair user, water in the house", vulnerable_person="VP-003")
        ev(98, "request.verified", {"request_id": r5, "method": "call_back"}, post="CR-OP1")
        t5 = task(95, r5, "boat_rescue", "FT-ALAULI-1", "B-41")
        task(95, r5, "medical_support", "PHC-ALAULI")
        status(88, t5, "accepted", "FT-ALAULI-1", alauli_phone)

        # R6 shelter needed and R7 a duplicate call, merged.
        r6 = req(62, "shelter", "6101", 25, [], caller_name="Ramdeo Singh", caller_phone="9000001006", description="25 people, houses under water")
        r7 = req(48, "shelter", "61012", 18, ["infant"], caller_name="Neighbour of Ramdeo", caller_phone="9000001007", description="Same tola, families need a camp")
        ev(46, "request.merged", {"request_id": r7, "into": r6}, post="CR-OP1")

        # R8 livestock, R9 diarrhoea cases, R10 damaged handpump from a field phone.
        req(36, "livestock", "6201", 1, [], caller_name="Farmer", caller_phone="9000001008", description="20 goats stranded on the embankment")
        r9 = req(28, "disease", "7102", 12, ["infant"], caller_name="ASHA Balthi", caller_phone="9000001009", description="12 diarrhoea cases, 4 children")
        ev(26, "request.verified", {"request_id": r9, "method": "call_back"}, post="CR-OP2")
        task(22, r9, "health_camp", "PHC-BELDAUR", "MT-72")
        task(22, r9, "handpump_repair", "PHED-EE")
        req(16, "damage_handpump", "51011", 1, [], post="FT-GOGRI-1", source="field", device=gogri_phone,
            description="India Mark II handpump submerged, water muddy")
        # R11 house collapse not yet assigned: should top the screen.
        req(9, "house_collapse", "7201", 3, ["elderly"], caller_name="Panchayat secretary", caller_phone="9000001011",
            description="Mud house collapsed, three people inside")

        # Cold-wave pilot running in parallel (December).
        r13 = req(75, "homeless", "1102", 2, ["elderly"], hazard="cold_wave", caller_name="RPF constable", caller_phone="9000001013",
                  description="Elderly couple sleeping on the platform")
        t13 = task(72, r13, "shelter_allocation", "CO-KHAGARIA")
        status(65, t13, "accepted", "CO-KHAGARIA")
        status(40, t13, "done", "CO-KHAGARIA", note="Shifted to night shelter, blankets given")
        ev(38, "request.resolved", {"request_id": r13, "confirmed_by": "field_officer", "name": "CO Khagaria"}, post="CO-KHAGARIA")
        r14 = req(20, "hypothermia", "2102", 1, ["elderly"], hazard="cold_wave", caller_name="Son", caller_phone="9000001014",
                  description="Old man shivering, not responding well")
        t14 = task(18, r14, "medical_support", "PHC-MANSI", "MT-21")
        status(15, t14, "accepted", "PHC-MANSI")
        for code, occ in [("NS-1", 38), ("NS-2", 21), ("NS-3", 9)]:
            ev(70, "shelter.status", {"shelter": code, "occupancy": occ}, post="CR-OP2")
        daily.generate("cold_wave", post=posts["CR-HEAD"], server_time=at(300))
        for t in Task.objects.filter(kind="bonfire")[:9]:
            status(30, str(t.id), "done", t.post.code, note="Lit at 6 pm")

        # Sync history for the metrics screen.
        for d in Device.objects.all():
            n = Event.objects.filter(device_id=d.device_id).count()
            if n:
                SyncBatch.objects.create(device=d, received=n + 2, accepted=n, duplicates=2, gzip=True, bytes=640 * n, failed_attempts_reported=3)
