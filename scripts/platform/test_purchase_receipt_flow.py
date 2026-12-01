#!/usr/bin/env python3
"""Purchasing end to end: a priced ERPNext Purchase Order -> openboxes-bridge orders -> an inbound movement waiting in
OpenBoxes -> the warehouse receives part of it (OpenBoxes' receiving steps) -> openboxes-bridge stock -> an ERPNext
Purchase Receipt against the PO, at the PO price, for what was received -> the stock has a cost.
Uses ~/.config/kgarden/test.env + bridge.env and the local bench (the PO is made as Administrator, like purchasing
would). Leaves test data: the PO (remarks "openboxes-bridge (test"), its receipt, the received stock."""
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse

from common import ERP, Results, browser, call, load_env

load_env("test.env", "bridge.env")
REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "services" / "openmes-bridge"))
import openmes_bridge as mb   # noqa: E402

R = Results("Purchasing: PO -> receive in OpenBoxes -> Purchase Receipt at PO price")
DEPOT, WAREHOUSE = "โกดังเดชา / ผลิตเสา+ประตู", "โกดังเดชา / ผลิตเสา+ประตู - KG"
SUPPLIER, ITEM, ORDERED, RECEIVED, RATE = "บริษัท ไทยวัสดุก่อสร้าง จำกัด", "RM-PLATE", 5, 4, 250.0
RUN = time.strftime("%m%d%H%M%S")
TODAY = dt.date.today().isoformat()
ERP_H = {"Authorization": f"token {os.environ['ERPNEXT_API_KEY']}:{os.environ['ERPNEXT_API_SECRET']}", "Accept": "application/json"}
BENCH = pathlib.Path.home() / "frappe-bench"


def erp(path):
    st, _, raw = call(browser(), ERP + path, headers=ERP_H)
    return json.loads(raw) if raw.startswith("{") else {}


def bench(code):
    out = subprocess.run([str(BENCH / "env/bin/python"), "-I", "-c",
                          "import frappe; frappe.init(site='erp.localhost', sites_path='.'); frappe.connect(); "
                          "frappe.set_user('Administrator')\n" + code], cwd=BENCH / "sites", capture_output=True, text=True, timeout=120)
    return out.stdout.strip().splitlines()[-1] if out.stdout.strip() else out.stderr[-400:]


def bridge(cmd):
    env = dict(os.environ, BRIDGE_PO_SINCE=TODAY)
    out = subprocess.run([str(REPO / "services/openboxes-bridge/target/release/openboxes-bridge"), cmd], capture_output=True, text=True, env=env, timeout=300)
    return re.sub(r"\x1b\[[0-9;]*m", "", out.stdout + out.stderr)


def valuation():
    return float(bench(f"print(frappe.db.get_value('Bin', {{'item_code': '{ITEM}', 'warehouse': '{WAREHOUSE}'}}, 'valuation_rate') or 0)") or 0)


# 1. purchasing orders 5 plates at 250 into the post line's warehouse
po = bench(f"""
po = frappe.get_doc({{'doctype': 'Purchase Order', 'supplier': {SUPPLIER!r}, 'company': {os.environ['ERPNEXT_COMPANY']!r},
  'transaction_date': {TODAY!r}, 'schedule_date': {TODAY!r}, 'set_warehouse': {WAREHOUSE!r},
  'remarks' if frappe.get_meta('Purchase Order').has_field('remarks') else 'terms': 'openboxes-bridge (test {RUN})',
  'items': [{{'item_code': {ITEM!r}, 'qty': {ORDERED}, 'rate': {RATE}, 'warehouse': {WAREHOUSE!r}, 'schedule_date': {TODAY!r}}}]}})
po.insert(); po.submit(); frappe.db.commit(); print(po.name)""")
R.check(f"ERPNext: Purchase Order {po} submitted ({ORDERED} x {ITEM} at {RATE})", po.startswith("PUR-ORD-"), po)
before = valuation()

# 2. the bridge sends it to OpenBoxes, where it waits to be received
out = bridge("orders")
ob = mb.OpenBoxes()
found = ob.call("POST", "/api/generic/requisition/search",
                {"searchAttributes": [{"property": "description", "operator": "eq", "value": f"erpnext-po:{po}"}]})[1].get("data", [])
sm = ob.call("GET", f"/api/stockMovements/{found[0]['id']}")[1]["data"] if found else {}
R.check("OpenBoxes: one inbound movement from the supplier, shipped, waiting to be received",
        len(found) == 1 and sm.get("shipmentStatus") == "SHIPPED" and not sm.get("isReceived"), f"{len(found)} {sm.get('shipmentStatus')} {out[-300:]}")
bridge("orders")
again = ob.call("POST", "/api/generic/requisition/search",
                {"searchAttributes": [{"property": "description", "operator": "eq", "value": f"erpnext-po:{po}"}]})[1].get("data", [])
R.check("sending again makes no second movement", len(again) == 1, len(again))

# 3. the warehouse counts 4 and receives them (OpenBoxes' receiving steps: start, line into the receiving bin, complete)
depot = ob.depot_id(DEPOT)
ob.call("PUT", f"/api/chooseLocation/{depot}")
shipment = sm["associations"]["shipment"]["id"]
rec = ob.call("POST", f"/api/receipts/v2/shipment/{shipment}/start")[1]["data"]
line = rec["receiptItems"][0]
bin_id = ob.call("GET", f"/api/internalLocations/receiving?location.id={depot}&shipmentNumber={sm['identifier']}")[1]["data"][0]["id"]
st1, _ = ob.call("POST", f"/api/receipts/v2/{rec['id']}/items/batch", {"itemsToSave": [{
    "receiptItem": {"id": line["id"]}, "shipmentItem": {"id": line["shipmentItemId"]}, "quantityReceiving": RECEIVED,
    "binLocation": {"id": bin_id}, "rowId": line["id"]}], "itemsToDelete": []})
st2, r2 = ob.call("POST", f"/api/receipts/v2/{rec['id']}/complete", {
    "dateDelivered": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "itemsToComplete": [{"receiptItem": {"id": line["id"]}, "cancelRemainingQuantity": False}]})
R.check(f"OpenBoxes: the warehouse received {RECEIVED} of {ORDERED}", st1 == 200 and st2 == 200, f"{st1} {st2} {str(r2)[:200]}")

# 4. the mirror books a Purchase Receipt against the PO at the PO price
out = bridge("stock")
prs = erp("/api/resource/Purchase%20Receipt?" + urllib.parse.urlencode({
    "filters": json.dumps([["Purchase Receipt Item", "purchase_order", "=", po], ["docstatus", "=", 1]]),
    "fields": json.dumps(["name", "kg_idempotency_key"])})).get("data", [])
pr = erp(f"/api/resource/Purchase%20Receipt/{urllib.parse.quote(prs[0]['name'])}").get("data", {}) if prs else {}
rows = pr.get("items", [])
R.check("ERPNext: one submitted Purchase Receipt against the PO", len(prs) == 1 and (prs[0].get("kg_idempotency_key") or "").startswith("openboxes-txn-"),
        f"{prs} {out[-300:]}")
R.check(f"it receives {RECEIVED} x {ITEM} at {RATE} into {WAREHOUSE}, linked to the PO line",
        len(rows) == 1 and rows[0]["item_code"] == ITEM and rows[0]["qty"] == RECEIVED and rows[0]["rate"] == RATE
        and rows[0]["warehouse"] == WAREHOUSE and rows[0].get("purchase_order_item"),
        [(r["item_code"], r["qty"], r["rate"], r["warehouse"], bool(r.get("purchase_order_item"))) for r in rows])
per = float(bench(f"print(frappe.db.get_value('Purchase Order', {po!r}, 'per_received'))") or 0)
R.check(f"the PO shows {RECEIVED * 100 // ORDERED}% received (one plate still to come)", abs(per - RECEIVED * 100 / ORDERED) < 0.01, per)
after = valuation()
R.check(f"{ITEM} now has a cost in that warehouse (valuation {before} -> {after})", after > before, (before, after))

# 5. nothing twice
bridge("stock")
prs2 = erp("/api/resource/Purchase%20Receipt?" + urllib.parse.urlencode({
    "filters": json.dumps([["Purchase Receipt Item", "purchase_order", "=", po]])})).get("data", [])
R.check("mirroring again adds no second receipt", len(prs2) == 1, prs2)
R.done()
