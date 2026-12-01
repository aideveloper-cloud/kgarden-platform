#!/usr/bin/env python3
"""Construction end to end: the warehouse issues material to a site in OpenBoxes (outbound stock movement from a
depot to the site location) -> stock mirror -> ERPNext Material Issue on the site's Project -> site-bridge ->
ConstructionERP site stock (INBOUND, ERPNext's cost). Uses the ConstructionERP copy (http://localhost:8027) and
~/.config/kgarden/test.env, bridge.env, sync.env. Leaves test data: a stock movement, a receipt of opening stock in
the post line's depot, Stock Entries (restore_local.py removes them) and site stock in the copy's test project."""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.parse

from common import CE, ERP, Results, browser, call, load_env

load_env("test.env", "bridge.env", "sync.env")
REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "services" / "openmes-bridge"))
import openmes_bridge as mb   # noqa: E402

R = Results("Construction: warehouse issue to a site")
DEPOT = "โกดังเดชา / ผลิตเสา+ประตู"
PROJECT = "ทดสอบเบิกของเข้าไซต์ (K Garden test)"   # in the copy; site-bridge sites made its ERPNext Project and site
ITEM, QTY = os.environ.get("SITE_TEST_ITEM", "RM-PIPE"), 3
RUN = time.strftime("%m%d%H%M%S")
ERP_H = {"Authorization": f"token {os.environ['ERPNEXT_API_KEY']}:{os.environ['ERPNEXT_API_SECRET']}", "Accept": "application/json"}


def erp(path):
    st, _, raw = call(browser(), ERP + path, headers=ERP_H)
    return json.loads(raw) if raw.startswith("{") else {}


def run(cmd):
    out = subprocess.run(cmd, capture_output=True, text=True, env=os.environ, timeout=300)
    return out.stdout + out.stderr


def site_bridge(cmd):
    return run([sys.executable, str(REPO / "services/site-bridge/site_bridge.py"), cmd])


def mirror():
    return run([str(REPO / "services/openboxes-bridge/target/release/openboxes-bridge"), "stock"])


class Cerp:
    def __init__(self):
        st, _, raw = call(browser(), CE + "/api/v1/users/auth/login/",
                          json_body={"email": os.environ.get("CERP_SYNC_CODE", "KGSYNC"), "password": os.environ["CERP_SYNC_PASSWORD"]})
        self.h = {"Authorization": f"Bearer {json.loads(raw)['access_token']}"}

    def get(self, path):
        st, _, raw = call(browser(), CE + "/api/v1" + path, headers=self.h)
        return json.loads(raw) if st == 200 else None


# 0. the site exists everywhere
out = site_bridge("sites")
R.check("site-bridge sites runs clean", "sites:" in out and "Traceback" not in out, out[-300:])
ce = Cerp()
project = next((p for p in ce.get("/projects/?limit=500") or [] if p["name"] == PROJECT), None)
if not project:
    sys.exit(f"test project {PROJECT!r} missing in the ConstructionERP copy")
pid = project["id"]
erp_project = (erp("/api/resource/Project?" + urllib.parse.urlencode({"filters": json.dumps([["kg_cerp_id", "=", pid]])})).get("data") or [{}])[0].get("name")
ob = mb.OpenBoxes()
st, r = ob.call("GET", "/api/generic/location?max=2000")
site = next((l for l in r["data"] if (l.get("description") or "") == "cerp:" + pid), None)
R.check("the project has an ERPNext Project and an OpenBoxes site (Ward)", erp_project and site and site["locationType"]["name"] == "Ward",
        (erp_project, site and site["name"]))


def site_stock():
    rows = ce.get(f"/site-inventory/projects/{pid}/movements?limit=1000") or []
    rows = rows if isinstance(rows, list) else rows.get("items", [])
    return [m for m in rows if m["movement_type"] == "INBOUND"]


def on_hand():
    soh = ce.get(f"/site-inventory/projects/{pid}/stock-on-hand") or {}
    return sum(float(r["on_hand"]) for r in soh.get("rows", []) if r["name"] == ITEM_NAME)


ITEM_NAME = (erp(f"/api/resource/Item/{ITEM}").get("data") or {}).get("item_name", ITEM)
before, soh_before = site_stock(), on_hand()

# 1. the warehouse issues QTY pipes to the site (as OpenBoxes' outbound screens do: create, items, pick, ship)
depot = ob.depot_id(DEPOT)
ob.change(depot, "RECEIPT", f"test-opening-site-{RUN}", [{"productId": ob.product_id(ITEM), "quantity": QTY}],
          mb.iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)))
ob.call("PUT", f"/api/chooseLocation/{depot}")
st, me = ob.call("GET", "/api/getAppContext")
today = dt.date.today().strftime("%m/%d/%Y")
st, sm = ob.call("POST", "/api/stockMovements", {"description": f"ทดสอบเบิกเข้าไซต์ {RUN}", "origin": {"id": depot},
                 "destination": {"id": site["id"]}, "requestedBy": {"id": me["data"]["user"]["id"]}, "dateRequested": today})
smid = sm["data"]["id"]
steps = [ob.call("POST", f"/api/stockMovements/{smid}/updateItems",
                 {"id": smid, "lineItems": [{"product": {"id": ob.product_id(ITEM)}, "quantityRequested": QTY, "sortOrder": 100}]})[0]]
for body in ({"status": "PICKING", "createPicklist": True}, {"status": "PICKED"}):
    steps.append(ob.call("POST", f"/api/stockMovements/{smid}/status", body)[0])
steps.append(ob.call("POST", f"/api/stockMovements/{smid}/updateShipment",
                     {"id": smid, "dateShipped": today + " 10:00 +0700", "shipmentType": {"id": "1"}})[0])
steps.append(ob.call("POST", f"/api/stockMovements/{smid}/status", {"status": "DISPATCHED"})[0])
R.check(f"OpenBoxes: stock movement {sm['data'].get('identifier')} dispatched to the site", all(s == 200 for s in steps), steps)

# 2. the mirror books it as a Material Issue on the project, not a transfer
out = mirror()
txns = [t for t in ob.call("GET", "/api/generic/transaction?max=20&sort=dateCreated&order=desc")[1]["data"]
        if (t.get("requisition") or {}).get("id") == smid]
key = f"openboxes-txn-{txns[0]['id']}" if txns else "?"
se = (erp("/api/resource/Stock%20Entry?" + urllib.parse.urlencode({"filters": json.dumps([["kg_idempotency_key", "=", key]]),
                                                                  "fields": json.dumps(["name", "stock_entry_type", "project", "docstatus"])})).get("data") or [{}])[0]
R.check("ERPNext: one submitted Material Issue on the site's Project", se.get("stock_entry_type") == "Material Issue"
        and se.get("project") == erp_project and se.get("docstatus") == 1, f"{se} {out[-300:]}")
rows = erp(f"/api/resource/Stock%20Entry/{urllib.parse.quote(se.get('name', 'x'))}").get("data", {}).get("items", [])
R.check(f"the issue carries {QTY} x {ITEM} from the depot's warehouse, at cost, on the project",
        len(rows) == 1 and rows[0]["item_code"] == ITEM and rows[0]["qty"] == QTY and rows[0]["s_warehouse"] and rows[0]["valuation_rate"] > 0
        and rows[0].get("project") == erp_project, [(r["item_code"], r["qty"], r["s_warehouse"], r["valuation_rate"]) for r in rows])

# 3. site-bridge puts it in the project's site stock in ConstructionERP
out = site_bridge("issues")
after = site_stock()
new = [m for m in after if m["id"] not in {b["id"] for b in before}]
R.check("ConstructionERP: one INBOUND movement on the project with ERPNext's quantity and cost",
        len(new) == 1 and float(new[0]["quantity"]) == QTY and rows and abs(float(new[0]["unit_cost"]) - rows[0]["valuation_rate"]) < 0.01
        and se.get("name", "?") in (new[0].get("note") or ""), f"{new} {out[-300:]}")
items = ce.get(f"/site-inventory/projects/{pid}/items") or []
items = items if isinstance(items, list) else items.get("items", [])
item = next((i for i in items if i.get("sku") == ITEM), {})
R.check("the site item has a standard cost, so the site's stock value is not 0", float(item.get("standard_unit_cost") or 0) > 0, item)
R.check(f"the site's stock on hand rose by {QTY}", abs(on_hand() - soh_before - QTY) < 1e-6, (soh_before, on_hand()))

# 4. running everything again changes nothing
mirror()
site_bridge("issues")
again = (erp("/api/resource/Stock%20Entry?" + urllib.parse.urlencode({"filters": json.dumps([["kg_idempotency_key", "like", key + "%"]])})).get("data") or [])
R.check("mirror and site-bridge again: no second Stock Entry, no second site movement", len(again) == 1 and len(site_stock()) == len(after),
        (len(again), len(site_stock()), len(after)))
R.done()
