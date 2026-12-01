#!/usr/bin/env python3
"""OpenMES document numbers (K Garden patch 0003) on ServerKG, through the API as the admin:
a Work Order made in OpenMES without a number gets MO-YYYY-#####, batches BT-, scrap SC-, issues IS-, and a batch
gets the next LOT-YYYY-##### unless it opts out. Leaves test Work Orders described "ทดสอบเลขเอกสาร (test",
cancelled at the end."""
import json
import os
import re
import time

from common import OM, Results, browser, call, load_env

load_env("test.env", "bridge.env")
R = Results("OpenMES document numbers")
YEAR = time.strftime("%Y")
RUN = time.strftime("%m%d%H%M%S")


def login():
    for _ in range(10):   # sign-ins are throttled per address, shared with the other tests
        st, _, raw = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                          json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
        if st != 429:
            return json.loads(raw)["data"]["token"]
        time.sleep(10)
    raise SystemExit("OpenMES sign-in still throttled")


H = {"Authorization": f"Bearer {login()}", "Accept": "application/json"}


def api(method, path, body=None):
    st, _, raw = call(browser(), OM + path, headers=H, method=method, json_body=body)
    try:
        d = json.loads(raw)
    except ValueError:
        d = raw
    return st, d


def data(d):
    d = d.get("data", d) if isinstance(d, dict) else d
    return d.get("data", d) if isinstance(d, dict) and isinstance(d.get("data"), list) else d


def num(series):
    return re.compile(rf"^{series}-{YEAR}-\d{{5}}$")


# a line and product the floor already uses (from the ERPNext orders)
st, d = api("GET", "/api/v1/work-orders?per_page=100")
known = next((w for w in data(d) if w.get("line_id") and w.get("product_type_id")), None)
if not known:
    raise SystemExit(f"no Work Order with a line and product to copy: {st} {str(d)[:200]}")
base = {"line_id": known["line_id"], "product_type_id": known["product_type_id"], "planned_qty": 2,
        "description": f"ทดสอบเลขเอกสาร (test {RUN})"}

st, d = api("POST", "/api/v1/work-orders", base)
wo1 = data(d) if st in (200, 201) else {}
R.check("a Work Order made without a number gets MO-YYYY-#####", num("MO").match(wo1.get("order_no") or ""), f"{st} {str(d)[:200]}")
st, d = api("POST", "/api/v1/work-orders", base)
wo2 = data(d) if st in (200, 201) else {}
n1, n2 = (int((w.get("order_no") or "0-0-0").rsplit("-", 1)[1]) for w in (wo1, wo2))
R.check("the next one is one higher", n2 == n1 + 1, (wo1.get("order_no"), wo2.get("order_no")))
st, d = api("POST", "/api/v1/work-orders", {**base, "order_no": f"KGTEST-{RUN}"})
wo3 = data(d) if st in (200, 201) else {}
R.check("a number typed in is kept", wo3.get("order_no") == f"KGTEST-{RUN}", f"{st} {str(d)[:200]}")

wid = wo1.get("id")
api("POST", f"/api/v1/work-orders/{wid}/accept", {})
st, d = api("POST", f"/api/v1/work-orders/{wid}/batches", {"target_qty": 1})
b1 = data(d) if st in (200, 201) else {}
R.check("a batch gets BT-YYYY-#####", num("BT").match(b1.get("document_no") or ""), f"{st} {str(d)[:200]}")
R.check("and the next LOT-YYYY-#####", num("LOT").match(b1.get("lot_number") or ""), b1.get("lot_number"))
st, d = api("POST", f"/api/v1/work-orders/{wid}/batches", {"target_qty": 1, "auto_lot": False})
b2 = data(d) if st in (200, 201) else {}
R.check("a batch that opts out of LOT gets none, still a BT number", num("BT").match(b2.get("document_no") or "") and not b2.get("lot_number"),
        f"{st} {str(d)[:200]}")

steps = b1.get("steps") or data(api("GET", f"/api/v1/batches/{b1.get('id')}")[1]).get("steps", [])
reasons = data(api("GET", "/api/v1/scrap-reasons")[1])
st, d = api("POST", f"/api/v1/work-orders/{wid}/scrap-entries",
            {"quantity": 1, "scrap_reason_id": reasons[0]["id"], "batch_step_id": steps[0]["id"]})
R.check("a scrap report gets SC-YYYY-#####", num("SC").match((data(d) or {}).get("document_no") or ""), f"{st} {str(d)[:200]}")
types = data(api("GET", "/api/v1/issue-types")[1])
st, d = api("POST", "/api/v1/issues", {"work_order_id": wid, "issue_type_id": types[0]["id"], "title": f"ทดสอบเลขเอกสาร {RUN}"})
R.check("an issue gets IS-YYYY-#####", num("IS").match((data(d) or {}).get("document_no") or ""), f"{st} {str(d)[:200]}")

for w in (wo1, wo2, wo3):   # tidy up: the test orders are cancelled, their numbers stay used
    if w.get("id"):
        api("POST", f"/api/v1/work-orders/{w['id']}/cancel", {"reason": "test"})
R.done()
