#!/usr/bin/env python3
"""Production end to end: ERPNext Work Order -> OpenMES (ServerKG) -> floor run -> OpenBoxes -> ERPNext Manufacture,
through services/openmes-bridge and services/openboxes-bridge. Uses ~/.config/kgarden/test.env + bridge.env.
Leaves test data: Work Orders described "openmes-bridge (test" (restore_local.py removes them) and stock in the
post line's depot."""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.parse

from common import ERP, OM, Results, browser, call, load_env

load_env("test.env", "bridge.env")
REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "services" / "openmes-bridge"))
import openmes_bridge as mb   # noqa: E402

R = Results("Production flow")
DEPOT, WAREHOUSE = "โกดังเดชา / ผลิตเสา+ประตู", "โกดังเดชา / ผลิตเสา+ประตู - KG"
RUN = time.strftime("%m%d%H%M%S")
ERP_H = {"Authorization": f"token {os.environ['ERPNEXT_API_KEY']}:{os.environ['ERPNEXT_API_SECRET']}", "Accept": "application/json"}


def erp(method, path, body=None):
    st, _, raw = call(browser(), ERP + path, headers=ERP_H, method=method, json_body=body)
    return st, json.loads(raw) if raw.startswith("{") else raw


def bridge(cmd):
    out = subprocess.run([sys.executable, str(REPO / "services/openmes-bridge/openmes_bridge.py"), cmd],
                         capture_output=True, text=True, env=os.environ, timeout=300)
    return out.stdout + out.stderr


def mirror():
    out = subprocess.run([str(REPO / "services/openboxes-bridge/target/release/openboxes-bridge"), "stock"],
                         capture_output=True, text=True, env=os.environ, timeout=300)
    return out.stdout + out.stderr


def work_order(qty):
    st, r = erp("POST", "/api/resource/Work%20Order", {
        "production_item": "FG-POST", "bom_no": "BOM-FG-POST-001", "qty": qty, "company": os.environ["ERPNEXT_COMPANY"],
        "fg_warehouse": WAREHOUSE, "planned_start_date": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "description": f"ทดสอบ openmes-bridge (test {RUN}, delete with restore_local.py)", "docstatus": 1})
    if st != 200:
        sys.exit(f"Work Order not created: {st} {str(r)[:300]}")
    return r["data"]["name"]


def finish(order_no):
    """The supervisor completes the order (DONE) as it stands."""
    for _ in range(10):
        st, _, raw = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                          json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
        if st != 429:
            break
        time.sleep(10)
    h = {"Authorization": f"Bearer {json.loads(raw)['data']['token']}", "Accept": "application/json"}
    k = {"X-Api-Key": os.environ["OPENMES_API_KEY"], "Accept": "application/json"}
    wid = json.loads(call(browser(), OM + f"/api/v1/erp/work-orders/{urllib.parse.quote(order_no, safe='')}?by=order_no", headers=k)[2])["data"]["id"]
    # the order waits between batches (its batch ended 3 of 4); K Garden patch 0007 lets it be completed as it stands
    st, _, raw = call(browser(), OM + f"/api/v1/work-orders/{wid}/complete", headers=h, method="POST", json_body={})
    return st, raw[:200]


def floor(order_no, target, good, scrap, tablet=False):
    """The operator's tablet: accept, one batch, complete its steps, report scrap (admin token stands in).
    tablet=True does it as the tablet screen does: scrap reported on the order (no step) while the step runs,
    then Done without a quantity (OpenMES then counts the target less that scrap, K Garden patch 0008)."""
    for _ in range(10):   # OpenMES throttles sign-ins per address (shared with the other tests): wait it out
        st, _, raw = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                          json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
        if st != 429:
            break
        time.sleep(10)
    tok = json.loads(raw)["data"]["token"]
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    k = {"X-Api-Key": os.environ["OPENMES_API_KEY"], "Accept": "application/json"}
    j = lambda m, p, b=None, hh=h: json.loads(call(browser(), OM + p, headers=hh, method=m, json_body=b)[2] or "null")
    wo = j("GET", f"/api/v1/erp/work-orders/{urllib.parse.quote(order_no, safe='')}?by=order_no", hh=k)["data"]
    wid = wo["id"]
    if wo["status"] == "PENDING":
        j("POST", f"/api/v1/work-orders/{wid}/accept", {})
    batch = j("POST", f"/api/v1/work-orders/{wid}/batches", {"target_qty": target})["data"]
    steps = batch.get("steps") or j("GET", f"/api/v1/batches/{batch['id']}")["data"]["steps"]
    if tablet:
        reasons = j("GET", "/api/v1/scrap-reasons")
        reasons = reasons.get("data", reasons)
        for s in steps:
            j("POST", f"/api/v1/batch-steps/{s['id']}/start", {})
        j("POST", f"/api/v1/work-orders/{wid}/scrap-entries", {"quantity": scrap, "scrap_reason_id": reasons[0]["id"]})
        for s in steps:
            j("POST", f"/api/v1/batch-steps/{s['id']}/complete", {})
        return
    for s in steps:
        j("POST", f"/api/v1/batch-steps/{s['id']}/start", {})
        j("POST", f"/api/v1/batch-steps/{s['id']}/complete", {"produced_qty": good})
    if scrap:
        reasons = j("GET", "/api/v1/scrap-reasons")
        reasons = reasons.get("data", reasons)
        # as the operator screen does: on the order, no step (the good quantity entered already left it out)
        j("POST", f"/api/v1/work-orders/{wid}/scrap-entries", {"quantity": scrap, "scrap_reason_id": reasons[0]["id"]})


def late_scrap(order_no, qty):
    """Scrap reported on the order (no step) after its batch was finished (OpenMES patch 0009 takes it off)."""
    for _ in range(10):
        st, _, raw = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                          json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
        if st != 429:
            break
        time.sleep(10)
    h = {"Authorization": f"Bearer {json.loads(raw)['data']['token']}", "Accept": "application/json"}
    wid = om_order(order_no)["id"]
    reasons = json.loads(call(browser(), OM + "/api/v1/scrap-reasons", headers=h)[2])
    reasons = reasons.get("data", reasons)
    st, _, raw = call(browser(), OM + f"/api/v1/work-orders/{wid}/scrap-entries", headers=h, method="POST",
                      json_body={"quantity": qty, "scrap_reason_id": reasons[0]["id"]})
    return st


def om_order(order_no):
    k = {"X-Api-Key": os.environ["OPENMES_API_KEY"], "Accept": "application/json"}
    return json.loads(call(browser(), OM + f"/api/v1/erp/work-orders/{urllib.parse.quote(order_no, safe='')}?by=order_no", headers=k)[2])["data"]


def on_hand(ob):
    st, d = ob.call("GET", "/api/generic/productAvailability?max=2000")
    dep = ob.depot_id(DEPOT)
    return {c: sum(r["quantityOnHand"] for r in d["data"] if r["product"]["id"] == ob.product_id(c) and r["location"]["id"] == dep)
            for c in ("RM-PIPE", "RM-PLATE", "FG-POST")}


ob = mb.OpenBoxes()
out = bridge("masterdata")
R.check("masterdata: items + BOMs to OpenMES without errors", "BOMs:" in out and " 0 errors" in out.split("BOMs:")[1][:40], out[-300:])

# 1. a Work Order of 4 posts, enough material for one batch of 4
wo = work_order(4)
out = bridge("orders")
R.check(f"orders: {wo} reached OpenMES", "errors" in out and " 0 errors" in out.split("work orders:")[1][:80], out[-300:])
ob.change(ob.depot_id(DEPOT), "RECEIPT", f"test-opening-{RUN}", [{"productId": ob.product_id("RM-PIPE"), "quantity": 8},
                                                               {"productId": ob.product_id("RM-PLATE"), "quantity": 4}], mb.iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)))
before = on_hand(ob)
floor(wo, 4, 3, 1)
R.check("3 good entered, then 1 scrap reported: OpenMES keeps 3 made (not taken off twice)",
        float(om_order(wo).get("produced_qty") or 0) == 3, om_order(wo).get("produced_qty"))
out = bridge("results")
after = on_hand(ob)
R.check("results: OpenBoxes -8 pipes, -4 plates, +3 posts", (before["RM-PIPE"] - after["RM-PIPE"], before["RM-PLATE"] - after["RM-PLATE"],
        after["FG-POST"] - before["FG-POST"]) == (8, 4, 3), f"{before} -> {after}")
bridge("results")
real_state = os.environ["OPENMES_BRIDGE_STATE"]
lost = pathlib.Path(real_state).with_suffix(".test-lost.json")
os.environ["OPENMES_BRIDGE_STATE"] = str(lost)   # a run that lost its state
bridge("results")
os.environ["OPENMES_BRIDGE_STATE"] = real_state
lost.unlink(missing_ok=True)
R.check("a second run and a run without state post nothing again", on_hand(ob) == after, on_hand(ob))

# 2. ERPNext: one Manufacture, goods valued from the materials
out = mirror()
ref = f"openmes-{wo}-p3"
st, r = erp("GET", "/api/resource/Stock%20Entry?" + urllib.parse.urlencode({
    "filters": json.dumps([["remarks", "like", f"%{ref}"]]), "fields": json.dumps(["name", "stock_entry_type", "docstatus"])}))
rows = r.get("data", []) if isinstance(r, dict) else []
R.check("ERPNext: exactly one submitted Manufacture for the result", len(rows) == 1 and rows[0]["stock_entry_type"] == "Manufacture" and rows[0]["docstatus"] == 1, rows)
if rows:
    st, se = erp("GET", f"/api/resource/Stock%20Entry/{rows[0]['name']}")
    items = se["data"]["items"]
    fg = [i for i in items if i.get("is_finished_item")]
    raw_cost = sum(i["amount"] for i in items if not i.get("is_finished_item"))
    R.check("the 3 posts carry all material cost", fg and fg[0]["qty"] == 3 and abs(fg[0]["amount"] - raw_cost) < 0.01,
            f"{[(i['item_code'], i['qty'], i['amount']) for i in items]}")
mirror()
st, r = erp("GET", "/api/resource/Stock%20Entry?" + urllib.parse.urlencode({"filters": json.dumps([["remarks", "like", f"%{ref}%"]])}))
R.check("mirroring again adds nothing", len(r.get("data", [])) == len(rows), r)

# 2b. the ERPNext Work Order follows: the Manufacture is linked, the order shows what was made
wo_doc = lambda: erp("GET", f"/api/resource/Work%20Order/{urllib.parse.quote(wo)}")[1]["data"]
if rows:
    linked = erp("GET", f"/api/resource/Stock%20Entry/{rows[0]['name']}")[1]["data"].get("work_order")
    R.check("the Manufacture is linked to its Work Order", linked == wo, linked)
w = wo_doc()
R.check("ERPNext Work Order: 3 of 4 produced, In Process", w["produced_qty"] == 3 and w["status"] == "In Process", (w["produced_qty"], w["status"]))
bridge("results")
R.check("not finished in OpenMES yet: the Work Order stays open", wo_doc()["status"] == "In Process", wo_doc()["status"])
st, msg = finish(wo)   # the supervisor completes the order with 3 of 4 made
R.check("OpenMES: the order is completed (DONE)", st in (200, 201), (st, msg))
out = bridge("results")
R.check("finished in OpenMES (3 of 4): the ERPNext Work Order is closed", wo_doc()["status"] == "Closed", (wo_doc()["status"], out[-200:]))

# 2c. the tablet: 1 of 3 scrapped, reported on the order, then Done without a quantity -> 2 good, not 3
wo3 = work_order(3)
bridge("orders")
ob.change(ob.depot_id(DEPOT), "RECEIPT", f"test-opening-{RUN}-tablet", [{"productId": ob.product_id("RM-PIPE"), "quantity": 6},
                                                                      {"productId": ob.product_id("RM-PLATE"), "quantity": 3}], mb.iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)))
before = on_hand(ob)
floor(wo3, 3, None, 1, tablet=True)
k = {"X-Api-Key": os.environ["OPENMES_API_KEY"], "Accept": "application/json"}
made = json.loads(call(browser(), OM + f"/api/v1/erp/work-orders/{urllib.parse.quote(wo3, safe='')}?by=order_no", headers=k)[2])["data"]
R.check("tablet: 1 of 3 scrapped -> OpenMES counts 2 made, not 3", float(made.get("produced_qty") or 0) == 2, made.get("produced_qty"))
bridge("results")
after = on_hand(ob)
R.check("tablet: OpenBoxes -6 pipes, -3 plates (the scrapped post used them), +2 posts",
        (before["RM-PIPE"] - after["RM-PIPE"], before["RM-PLATE"] - after["RM-PLATE"], after["FG-POST"] - before["FG-POST"]) == (6, 3, 2), f"{before} -> {after}")
mirror()
w3 = erp("GET", f"/api/resource/Work%20Order/{urllib.parse.quote(wo3)}")[1]["data"]
R.check("tablet: the ERPNext Work Order shows 2 produced", w3["produced_qty"] == 2, (w3["produced_qty"], w3["status"]))

# 2d. scrap reported after the batch was finished and already in ERPNext: 1 of the 2 good posts -> written off
st = late_scrap(wo3, 1)
R.check("late scrap: OpenMES takes it off what the order made (2 -> 1)", st == 201 and float(om_order(wo3).get("produced_qty") or 0) == 1,
        (st, om_order(wo3).get("produced_qty")))
before = on_hand(ob)
bridge("results")
after = on_hand(ob)
R.check("late scrap: OpenBoxes writes 1 post off, materials untouched",
        (before["RM-PIPE"] - after["RM-PIPE"], before["RM-PLATE"] - after["RM-PLATE"], after["FG-POST"] - before["FG-POST"]) == (0, 0, -1), f"{before} -> {after}")
bridge("results")
os.environ["OPENMES_BRIDGE_STATE"] = str(lost)
bridge("results")
os.environ["OPENMES_BRIDGE_STATE"] = real_state
lost.unlink(missing_ok=True)
R.check("late scrap: more runs, with or without state, write nothing off again", on_hand(ob) == after, on_hand(ob))
mirror()
mirror()
ref = f"openmes-{wo3}-p1r1-scrap"
st, r = erp("GET", "/api/resource/Stock%20Entry?" + urllib.parse.urlencode({
    "filters": json.dumps([["remarks", "like", f"%{ref}%"], ["docstatus", "=", 1]]), "fields": json.dumps(["name", "stock_entry_type"])}))
rows = r.get("data", []) if isinstance(r, dict) else []
R.check("late scrap: ERPNext gets exactly one Material Issue of the post", len(rows) == 1 and rows[0]["stock_entry_type"] == "Material Issue", rows)
w3 = erp("GET", f"/api/resource/Work%20Order/{urllib.parse.quote(wo3)}")[1]["data"]
R.check("late scrap: the ERPNext Work Order keeps its submitted Manufacture (2 produced)", w3["produced_qty"] == 2, (w3["produced_qty"], w3["status"]))

# 2e. scrap reported after the batch was finished but before the bridge ran: stock only ever sees the good post
wo4 = work_order(2)
bridge("orders")
ob.change(ob.depot_id(DEPOT), "RECEIPT", f"test-opening-{RUN}-late", [{"productId": ob.product_id("RM-PIPE"), "quantity": 4},
                                                                    {"productId": ob.product_id("RM-PLATE"), "quantity": 2}], mb.iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)))
before = on_hand(ob)
floor(wo4, 2, 2, 0)
st = late_scrap(wo4, 1)
R.check("late scrap before the bridge: OpenMES counts 1 made", st == 201 and float(om_order(wo4).get("produced_qty") or 0) == 1, om_order(wo4).get("produced_qty"))
bridge("results")
after = on_hand(ob)
R.check("late scrap before the bridge: OpenBoxes -4 pipes, -2 plates, +1 post",
        (before["RM-PIPE"] - after["RM-PIPE"], before["RM-PLATE"] - after["RM-PLATE"], after["FG-POST"] - before["FG-POST"]) == (4, 2, 1), f"{before} -> {after}")

# 2f. OpenMES material stock follows OpenBoxes (its "not enough material" warning tells the truth)
bridge("results")   # posts what is due, then sends the line depots' on-hand to OpenMES
for _ in range(10):
    st, _, raw = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                      json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
    if st != 429:
        break
    time.sleep(10)
h = {"Authorization": f"Bearer {json.loads(raw)['data']['token']}", "Accept": "application/json"}
mats = json.loads(call(browser(), OM + "/api/v1/materials?search=RM-P&per_page=50", headers=h)[2])
mats = {m["code"]: float(m.get("stock_quantity") or 0) for m in (mats.get("data", mats) if isinstance(mats, dict) else mats)}
have = on_hand(ob)
R.check("OpenMES material stock = OpenBoxes on hand at the line (pipes, plates)",
        (mats.get("RM-PIPE"), mats.get("RM-PLATE")) == (float(have["RM-PIPE"]), float(have["RM-PLATE"])), (mats, have))

# 3. shortage: a second order uses more than is on hand -> refused, nothing half-posted, retried later
wo2 = work_order(50)
bridge("orders")
short_before = on_hand(ob)
floor(wo2, 50, 50, 0)
out = bridge("results")
R.check("not enough material: OpenBoxes refuses, nothing posted, the order waits", on_hand(ob) == short_before and "not settled" in out, out[-300:])
R.done()
