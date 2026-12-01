#!/usr/bin/env python3
"""ConstructionERP company asset register (module kg_assets, copy at http://localhost:8027): the data brought
from the earlier asset app is complete, photos are served to signed-in people only, and an item can be added,
checked (status, re-check, note, photo) and removed. Uses ~/.config/kgarden/sync.env (the KGSYNC admin)."""
import base64
import json
import os
import subprocess
import sys
import uuid

from common import CE, Results, browser, call, load_env

load_env("sync.env")
R = Results("ConstructionERP company assets (copy)")
API = CE + "/api/v1/kg-assets"

st, _, _ = call(browser(), API + "/")
R.check("the register is not open without signing in", st in (401, 403), st)
st, _, raw = call(browser(), CE + "/api/v1/users/auth/login/",
                  json_body={"email": os.environ.get("CERP_SYNC_CODE", "KGSYNC"), "password": os.environ["CERP_SYNC_PASSWORD"]})
H = {"Authorization": "Bearer " + json.loads(raw)["access_token"]}


def api(method, path, body=None, headers=None):
    st, _, raw = call(browser(), API + path, headers={**H, **(headers or {})}, method=method, json_body=body)
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw


st, rows = api("GET", "/")
by = lambda k: [r for r in rows if r["kind"] == k and (r.get("source_ref") or "").startswith("thaieurosteel:")]
phones, vehicles, items = by("phone"), by("vehicle"), by("item")
R.check("imported: 42 phone lines, 16 vehicles, 116 tools / consumables", (len(phones), len(vehicles), len(items)) == (42, 16, 116),
        (len(phones), len(vehicles), len(items)))
R.check("phone packages total 15,610 baht a month (as in the earlier app)",
        abs(sum(float(p["attributes"].get("monthly_fee") or 0) for p in phones) - 15610) < 0.01)
R.check("vehicles: all 16 with a user, 1 with a spare key",
        sum(1 for v in vehicles if v["attributes"].get("user")) == 16 and sum(1 for v in vehicles if v["attributes"].get("spare_key")) == 1)
counts = {s: sum(1 for i in items if i["check_status"] == s) for s in ("checked_complete", "checked_incomplete", "not_checked")}
R.check("items: 82 tools / 34 consumables; checked 34 complete, 13 incomplete, 69 not; 2 re-check; 22 notes",
        sum(1 for i in items if i["category"] == "tool") == 82 and counts == {"checked_complete": 34, "checked_incomplete": 13, "not_checked": 69}
        and sum(1 for i in items if i["recheck"]) == 2 and sum(1 for i in items if i["note"]) == 22, counts)
R.check("every item has its photo", all(i["has_photo"] for i in items), sum(1 for i in items if i["has_photo"]))
st, _, img = call(browser(), f"{API}/{items[0]['id']}/photo", headers=H)
st2, _, _ = call(browser(), f"{API}/{items[0]['id']}/photo")
R.check("a photo is served to a signed-in person only", st == 200 and len(img) > 1000 and st2 in (401, 403), (st, len(img), st2))

# add, check, photo, remove
st, a = api("POST", "/", {"kind": "item", "name": f"ทดสอบ {uuid.uuid4().hex[:6]}", "category": "tool", "quantity": 2})
R.check("an item can be added (not checked yet)", st == 201 and a["check_status"] == "not_checked", f"{st} {str(a)[:150]}")
st, b = api("PATCH", f"/{a['id']}", {"check_status": "checked_incomplete", "recheck": True, "note": "ขาด 1"})
R.check("checking it: incomplete, needs re-check, note", st == 200 and b["check_status"] == "checked_incomplete" and b["recheck"] and b["note"] == "ขาด 1", b)
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
boundary = uuid.uuid4().hex
body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"t.png\"\r\nContent-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
import urllib.request  # noqa: E402  (multipart: not covered by common.call)
req = urllib.request.Request(f"{API}/{a['id']}/photo", data=body, method="PUT",
                             headers={**H, "Content-Type": f"multipart/form-data; boundary={boundary}"})
with urllib.request.urlopen(req, timeout=60) as r:
    up = json.loads(r.read())
R.check("a photo can be added to it", up.get("has_photo") is True, up)
st, _ = api("DELETE", f"/{a['id']}")
_, left = api("GET", "/")
R.check("and it can be removed", st == 204 and all(r["id"] != a["id"] for r in left), st)

# importing again changes nothing
out = subprocess.run([sys.executable, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "poc/cerp/import-assets.py")],
                     capture_output=True, text=True, timeout=300)
R.check("importing again adds nothing", "created 0," in out.stdout and "errors 0" in out.stdout, out.stdout[-200:] + out.stderr[-200:])
R.done()
