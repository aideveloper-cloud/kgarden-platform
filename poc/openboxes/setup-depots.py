#!/usr/bin/env python3
"""K Garden warehouses as OpenBoxes depots (idempotent).

Names follow poc/mapping/README.md: the ERPNext warehouse name without " - KG"; locationNumber is the
production-pos (WMS) warehouse code. The bridge maps depot name -> ERPNext warehouse (BRIDGE_WAREHOUSES).
Depots are created through /api/locations, which also gives each depot its inventory (stock needs it).

  OPENBOXES_URL=http://localhost:8022/openboxes OPENBOXES_ADMIN_USER=admin OPENBOXES_ADMIN_PASSWORD=... \
      python3 poc/openboxes/setup-depots.py
"""
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

# (OpenBoxes depot name, WMS code)  ERPNext warehouse = name + " - KG"
DEPOTS = [
    ("โกดังพระนอน", "WH-PHRANON"),
    ("โกดังเดชา / ผลิตตะแกรง", "WH-DECHA-MESH"),
    ("โกดังเดชา / ผลิตเสา+ประตู", "WH-DECHA-POST"),
    ("โกดังโชคดี", "WH-CHOKDEE"),
]
# OpenBoxes seed depots that K Garden does not use: made inactive so nobody can choose them.
SEED_DEPOTS_OFF = ["Main Warehouse"]
DEPOT_TYPE = "2"      # LocationType "Depot" (OpenBoxes seed data)
ORGANIZATION = "1"    # "Main Organization" (OpenBoxes seed data)

base = os.environ["OPENBOXES_URL"].rstrip("/")
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(method, path, body=None):
    req = urllib.request.Request(base + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", "Accept": "application/json"}, method=method)
    try:
        raw = op.open(req).read()
        try:
            return json.loads(raw or b"{}")
        except ValueError:  # /api/login answers in plain text
            return {"text": raw.decode(errors="replace")}
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: {e.code} {e.read().decode()[:300]}")


call("POST", "/api/login", {"username": os.environ.get("OPENBOXES_ADMIN_USER", "admin"),
                            "password": os.environ["OPENBOXES_ADMIN_PASSWORD"]})
for name, code in DEPOTS:
    found = call("POST", "/api/generic/location/search",
                 {"searchAttributes": [{"property": "locationNumber", "value": code}]})["data"]
    body = {"name": name, "locationNumber": code, "locationType": {"id": DEPOT_TYPE},
            "organization": {"id": ORGANIZATION}, "active": True}
    if found:
        loc = found[0]
        if loc.get("name") != name or not loc.get("active"):
            call("POST", f"/api/locations/{loc['id']}", body)
            print(f"updated  {code}  {name}")
        else:
            print(f"exists   {code}  {name}")
    else:
        loc = call("POST", "/api/locations?useDefaultActivities=true", body)["data"]
        print(f"created  {code}  {name}  (id {loc.get('id')})")

for name in SEED_DEPOTS_OFF:
    for loc in call("POST", "/api/generic/location/search", {"searchAttributes": [{"property": "name", "value": name}]})["data"]:
        if loc.get("active"):
            call("POST", f"/api/locations/{loc['id']}", {"active": False})
            print(f"inactive {name} (OpenBoxes seed depot)")
        else:
            print(f"inactive {name} already")
