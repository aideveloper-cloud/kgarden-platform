#!/usr/bin/env python3
"""Bring K Garden's earlier asset app (thaieurosteel.vercel.app) into ConstructionERP's company asset register
(module kg_assets). Reads the export made on 2026-12-01 from that app's screens, kept privately (mode 600) in
~/.local/state/kgarden/asset-import: staff_phones.json, vehicles.json, materials.json and photos/<id>.jpg.

    python3 poc/cerp/import-assets.py            # CERP_URL, CERP_SYNC_CODE, CERP_SYNC_PASSWORD from ~/.config/kgarden/sync.env

Idempotent: every row carries source_ref "thaieurosteel:<kind>:<key>"; rows already there are not made again,
a missing photo is added. Prints counts only (the data holds staff names and phone numbers).
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import uuid

SRC = pathlib.Path(os.environ.get("KG_ASSET_IMPORT", pathlib.Path.home() / ".local/state/kgarden/asset-import"))
for line in (pathlib.Path.home() / ".config/kgarden/sync.env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"'))
BASE = os.environ["CERP_URL"].rstrip("/") + "/api/v1"


def call(method, path, body=None, token=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode() or "null"
            return r.status, json.loads(text)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


st, r = call("POST", "/users/auth/login/", {"email": os.environ.get("CERP_SYNC_CODE", "KGSYNC"), "password": os.environ["CERP_SYNC_PASSWORD"]})
if st != 200:
    sys.exit(f"ConstructionERP sign-in refused: {st}")
TOKEN = r["access_token"]


def phones():
    for p in json.load(open(SRC / "staff_phones.json")):
        yield {"kind": "phone", "name": p["holder"], "category": p["department"] or None, "code": p["phone"],
               "attributes": {"network": p["network"] or None, "monthly_fee": p["monthly_fee"], "source_updated": p["updated"]},
               "source_ref": f"thaieurosteel:phone:{p['phone']}"}, None


def vehicles():
    for n, v in enumerate(json.load(open(SRC / "vehicles.json"))):
        key = v["plate"] or v["chassis_no"] or f"{v['model']}#{n}"
        yield {"kind": "vehicle", "name": v["model"], "category": v["vehicle_type"], "code": v["plate"],
               "attributes": {"color": v["color"], "chassis_no": v["chassis_no"], "user": v["user"], "spare_key": v["spare_key"],
                              "fleet_card": v["fleet_card"], "gps": v["gps"], "source_updated": v["updated"]},
               "source_ref": f"thaieurosteel:vehicle:{key}"}, None


def items():
    for i in json.load(open(SRC / "materials.json")):
        yield {"kind": "item", "name": i["name"], "category": i["category"], "description": i["description"],
               "quantity": i["quantity"], "check_status": i["check_status"], "recheck": i["recheck"], "note": i["note"],
               "attributes": {"source_updated": i["updated"] + " น."}, "source_ref": f"thaieurosteel:item:{i['photo_id']}"}, i["photo_id"]


def upload(asset_id, photo_id):
    path = SRC / "photos" / f"{photo_id}.jpg"
    if not path.exists():
        return False
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{photo_id}.jpg\"\r\n"
            f"Content-Type: image/jpeg\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    st, r = call("PUT", f"/kg-assets/{asset_id}/photo", token=TOKEN, raw=body, ctype=f"multipart/form-data; boundary={boundary}")
    if st != 200:
        raise RuntimeError(f"photo {photo_id}: {st} {r}")
    return True


st, existing = call("GET", "/kg-assets/", token=TOKEN)
if st != 200:
    sys.exit(f"ConstructionERP has no asset register yet ({st}): deploy the kg_assets module first")
by_ref = {a["source_ref"]: a for a in existing if a.get("source_ref")}
made = photos = skipped = errors = 0
for source in (phones, vehicles, items):
    for body, photo_id in source():
        a = by_ref.get(body["source_ref"])
        try:
            if a is None:
                st, a = call("POST", "/kg-assets/", body, token=TOKEN)
                if st != 201:
                    raise RuntimeError(f"{body['kind']}: {st} {a}")
                made += 1
            else:
                skipped += 1
            if photo_id and not a.get("has_photo") and upload(a["id"], photo_id):
                photos += 1
        except Exception as e:   # one row's problem must not stop the others
            errors += 1
            print("ERROR", str(e)[:200])
st, after = call("GET", "/kg-assets/", token=TOKEN)
kinds = {k: sum(1 for a in after if a["kind"] == k) for k in ("phone", "vehicle", "item")}
print(f"created {made}, already there {skipped}, photos added {photos}, errors {errors}; register now {kinds}, "
      f"with photo {sum(1 for a in after if a['has_photo'])}")
sys.exit(1 if errors else 0)
