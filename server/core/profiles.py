"""Hazard profiles: categories, forms, resource types, SLAs and checklists as configuration.

A new disaster needs a new JSON file in core/profiles/, not new code.
"""
import json
from functools import lru_cache
from pathlib import Path

from .models import PRIORITIES, PRIORITY_RANK

PROFILE_DIR = Path(__file__).parent / "profiles"


@lru_cache(maxsize=1)
def common():
    return json.loads((PROFILE_DIR / "_common.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def profile(code):
    data = json.loads((PROFILE_DIR / f"{code}.json").read_text(encoding="utf-8"))
    data["category_map"] = {c["code"]: c for c in data["categories"]}
    return data


def all_profiles():
    codes = sorted(p.stem for p in PROFILE_DIR.glob("*.json") if not p.stem.startswith("_"))
    order = ["flood", "cold_wave", "fire", "lightning", "heatwave"]
    codes.sort(key=lambda c: order.index(c) if c in order else 99)
    return [profile(c) for c in codes]


def category(hazard, code):
    return profile(hazard)["category_map"].get(code)


def find_category(code):
    for p in all_profiles():
        if code in p["category_map"]:
            return p["code"], p["category_map"][code]
    return None, None


def triage(hazard, category_code, vulnerability):
    """Priority rule: category base, raised one step if a listed vulnerability is present."""
    cat = category(hazard, category_code)
    if not cat:
        return "urgent", "Unknown category: defaulted to urgent"
    base = cat["base"]
    hits = [v for v in (vulnerability or []) if v in cat.get("bump_on", [])]
    if hits and base != "life_threatening":
        raised = PRIORITIES[max(0, PRIORITY_RANK[base] - 1)]
        names = ", ".join(common()["vulnerability"][v]["name"].lower() for v in hits)
        return raised, f"{cat['name']} is {base.replace('_', '-')}; raised because of {names}"
    return base, f"{cat['name']} is {base.replace('_', '-')} by rule"


def suggested_task_kinds(hazard, category_code, vulnerability, access="road"):
    cat = category(hazard, category_code)
    if not cat:
        return ["verify"]
    kinds = list(cat.get("tasks", []))
    for v in vulnerability or []:
        for k in cat.get("vuln_tasks", {}).get(v, []):
            if k not in kinds:
                kinds.append(k)
    if cat.get("boat_if_cut_off") and access in ("boat", "cut_off") and "boat_rescue" not in kinds:
        kinds.insert(0, "boat_rescue")
    return kinds


def task_kind(code):
    return common()["task_kinds"].get(code, {"name": code, "name_hi": code, "dept": "circle"})


def resource_group(kind_code):
    return common()["resource_kinds"].get(kind_code, {}).get("group", kind_code)


def kinds_in_group(group):
    return [k for k, v in common()["resource_kinds"].items() if v["group"] == group]


def sla(hazard, priority):
    return profile(hazard)["sla_minutes"][priority]


def public_bundle():
    """Everything a client needs to render forms for every profile."""
    out = {"common": common(), "profiles": {}}
    for p in all_profiles():
        out["profiles"][p["code"]] = {k: v for k, v in p.items() if k != "category_map"}
    return out
