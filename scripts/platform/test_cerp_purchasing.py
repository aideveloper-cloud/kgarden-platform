#!/usr/bin/env python3
"""Construction purchasing end to end through services/cerp-bridge (ConstructionERP copy http://localhost:8027 <->
local ERPNext, company K Garden):

  ERPNext supplier -> CERP contact (suppliers) | CERP project -> ERPNext Project (site-bridge sites)
  CERP PO with VAT, approved -> one submitted ERPNext PO (orders); again -> nothing twice;
  edit + re-approve -> old ERPNext PO cancelled, new one booked; issued -> unchanged
  CERP goods receipt confirmed -> Purchase Receipt (receipts)
  CERP payable invoice with retention approved -> Purchase Invoice against the PO, kg_retention_amount (invoices)
  accounting pays in ERPNext (Payment Entry with a WHT deduction, retention held) -> CERP payment with WHT (payments);
  retention released in ERPNext -> CERP invoice paid; again -> nothing added
  a PO whose vendor is a CERP-only contact is not booked (waits, logged once)

Uses ~/.config/kgarden/bridge.env + sync.env (the bridge's ERPNext key CERP_ERPNEXT_*, the CERP sync account) and
its own state file. Leaves test data (marked "ทดสอบ cerp-bridge (test <run>)"): a supplier + contact, a CERP project
(+ its ERPNext Project and OpenBoxes site), CERP POs / receipt / invoice / payment, ERPNext PO (one cancelled),
Purchase Receipt, Purchase Invoice and two Payment Entries."""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.parse

from common import STATE, Results, load_env

load_env("bridge.env", "sync.env")
REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "services" / "openmes-bridge"))
from openmes_bridge import http_json   # noqa: E402

R = Results("Construction purchasing: ConstructionERP <-> ERPNext (cerp-bridge)")
RUN = time.strftime("%m%d%H%M%S")
TAG = f"ทดสอบ cerp-bridge (test {RUN})"
TODAY = dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).strftime("%Y-%m-%d")
COMPANY, VAT, WHT = "K Garden", "VAT - KG", "ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG"
STATE.mkdir(parents=True, exist_ok=True)
BRIDGE_STATE = STATE / "cerp-bridge-test-state.json"
BRIDGE_STATE.unlink(missing_ok=True)
EH = {"Authorization": f"token {os.environ['CERP_ERPNEXT_API_KEY']}:{os.environ['CERP_ERPNEXT_API_SECRET']}"}
ERP = os.environ["ERPNEXT_URL"].rstrip("/")
CE = os.environ["CERP_URL"].rstrip("/") + "/api/v1"


# ---------------------------------------------------------------- helpers

def erp(method, path, body=None):
    st, r = http_json(method, ERP + path, body, headers=EH)
    if st != 200:
        raise SystemExit(f"ERPNext {method} {path}: {st} {str(r)[:400]}")
    return r.get("data", r.get("message")) if isinstance(r, dict) else r


def erp_list(doctype, filters, fields=("name", "docstatus")):
    q = urllib.parse.urlencode({"filters": json.dumps(filters), "fields": json.dumps(list(fields)), "limit_page_length": 0})
    return erp("GET", f"/api/resource/{urllib.parse.quote(doctype)}?{q}")


def erp_doc(doctype, name):
    return erp("GET", f"/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name, safe='')}")


def erp_submit(doctype, name):
    return erp("POST", "/api/method/frappe.client.submit", {"doc": erp_doc(doctype, name)})


for _ in range(4):   # CERP allows 10 sign-ins a minute; the bridge runs below sign in too
    st, r = http_json("POST", CE + "/users/auth/login/", {"email": os.environ.get("CERP_SYNC_CODE", "KGSYNC"),
                                                          "password": os.environ["CERP_SYNC_PASSWORD"]})
    if st != 429:
        break
    time.sleep(30)
CH = {"Authorization": f"Bearer {r['access_token']}"}


def ce(method, path, body=None):
    st, r = http_json(method, CE + path, body, headers=CH)
    if st not in (200, 201, 204):
        raise SystemExit(f"ConstructionERP {method} {path}: {st} {str(r)[:400]}")
    return r


def run(args):
    env = dict(os.environ, CERP_BRIDGE_STATE=str(BRIDGE_STATE))
    out = subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env, timeout=600)
    return out.returncode, out.stdout + out.stderr


def bridge(cmd):
    rc, out = run([str(REPO / "services/cerp-bridge/cerp_bridge.py"), cmd])
    return rc, out


def booked_pos(po_id):
    return erp_list("Purchase Order", [["kg_idempotency_key", "like", f"cerp-po-{po_id}-%"]],
                    ("name", "docstatus", "grand_total", "kg_idempotency_key"))


def live(docs):
    return [d for d in docs if d["docstatus"] == 1]


def payments(inv_id):
    return ce("GET", f"/finance/payments/?invoice_id={inv_id}&limit=100")["items"]


# ---------------------------------------------------------------- 1. suppliers: ERPNext is the master

tax = "09" + RUN[-11:].rjust(11, "0")
sup = erp("POST", "/api/resource/Supplier", {"supplier_name": f"ผู้ขาย {TAG}", "supplier_group": "Local",
                                             "supplier_type": "Company", "country": "Thailand", "tax_id": tax})
rc, out = bridge("suppliers")
sup = erp_doc("Supplier", sup["name"])
contact = ce("GET", f"/contacts/{sup['kg_cerp_id']}") if sup.get("kg_cerp_id") else {}
R.check("suppliers: the ERPNext supplier appears in CERP as a supplier contact, linked both ways",
        rc == 0 and contact.get("contact_type") == "supplier" and contact.get("vat_number") == tax
        and contact.get("company_name") == sup["supplier_name"]
        and (contact.get("metadata") or {}).get("erpnext_supplier") == sup["name"], out[-600:])
erp("PUT", f"/api/resource/Supplier/{urllib.parse.quote(sup['name'])}", {"supplier_name": f"ผู้ขาย (แก้ชื่อ) {TAG}"})
rc, out = bridge("suppliers")
contact = ce("GET", f"/contacts/{sup['kg_cerp_id']}")
R.check("suppliers: a name changed in ERPNext is updated on the same CERP contact (no second contact)",
        contact.get("company_name") == f"ผู้ขาย (แก้ชื่อ) {TAG}"
        and len([c for c in ce("GET", "/contacts/?limit=500")["items"] if c.get("vat_number") == tax]) == 1, out[-400:])

# ---------------------------------------------------------------- 2. project in CERP -> ERPNext Project

project = ce("POST", "/projects/", {"name": f"โครงการ {TAG}", "description": TAG, "region": "TH", "currency": "THB"})
rc, out = run([str(REPO / "services/site-bridge/site_bridge.py"), "sites"])
erp_project = (erp_list("Project", [["kg_cerp_id", "=", project["id"]]], ("name", "company")) or [{}])[0]
R.check("site-bridge sites: the CERP project has an ERPNext Project in K Garden",
        erp_project.get("company") == COMPANY, f"{erp_project} {out[-300:]}")

# ---------------------------------------------------------------- 3. POs: booked once, version model, waiting vendor

lines = [{"description": f"ปูนซีเมนต์ {TAG}", "quantity": "10", "unit": "ถุง", "unit_rate": "150", "amount": "1500",
          "cost_category": "material"},
         {"description": f"ค่าแรงช่าง {TAG}", "quantity": "2", "unit": "วัน", "unit_rate": "500", "amount": "1000",
          "cost_category": "labor"}]
po = ce("POST", "/procurement/", {"project_id": project["id"], "vendor_contact_id": contact["id"], "issue_date": TODAY,
                                  "delivery_date": TODAY, "currency_code": "THB", "vat_mode": "exclusive", "vat_rate": "7",
                                  "notes": TAG, "items": lines})
po = ce("POST", f"/procurement/{po['id']}/approve/")
other = ce("POST", "/contacts/", {"contact_type": "supplier", "company_name": f"ผู้ขายเฉพาะ CERP {TAG}",
                                  "vat_number": "08" + RUN[-11:].rjust(11, "0")})
po_b = ce("POST", "/procurement/", {"project_id": project["id"], "vendor_contact_id": other["id"], "issue_date": TODAY,
                                    "currency_code": "THB", "vat_mode": "none", "notes": TAG,
                                    "items": [{"description": f"ทราย {TAG}", "quantity": "1", "unit_rate": "900",
                                               "amount": "900", "cost_category": "material"}]})
po_b = ce("POST", f"/procurement/{po_b['id']}/approve/")

rc, out = bridge("orders")
docs = booked_pos(po["id"])
first = live(docs)[0]["name"] if live(docs) else None
d = erp_doc("Purchase Order", first) if first else {}
R.check(f"orders: CERP {po['po_number']} (approved, VAT 7% exclusive) -> one submitted ERPNext PO in K Garden",
        len(docs) == 1 and d.get("docstatus") == 1 and d.get("company") == COMPANY and d.get("supplier") == sup["name"]
        and d.get("project") == erp_project.get("name") and d.get("kg_cerp_po_number") == po["po_number"]
        and str(d.get("kg_idempotency_key", "")).startswith(f"cerp-po-{po['id']}-"), f"{docs} {out[-500:]}")
R.check("the PO lines are the CON cost items with description, qty and rate",
        [(i["item_code"], i["qty"], i["rate"], i["uom"]) for i in d.get("items", [])]
        == [("CON-MATERIAL", 10, 150, "ถุง"), ("CON-LABOR", 2, 500, "วัน")]
        and d["items"][0]["description"] == lines[0]["description"], [(i["item_code"], i["qty"], i["rate"], i["uom"]) for i in d.get("items", [])])
taxes = d.get("taxes", [])
R.check(f"VAT row on {VAT} (7%) and totals equal CERP ({po['amount_subtotal']} + {po['tax_amount']} = {po['amount_total']})",
        len(taxes) == 1 and taxes[0]["account_head"] == VAT and taxes[0]["rate"] == 7
        and abs(d["net_total"] - float(po["amount_subtotal"])) < 0.01 and abs(d["total_taxes_and_charges"] - float(po["tax_amount"])) < 0.01
        and abs(d["grand_total"] - float(po["amount_total"])) < 0.01, (taxes, d.get("grand_total")))
R.check(f"orders: {po_b['po_number']} (vendor is a CERP-only contact) is not booked and says why",
        not booked_pos(po_b["id"]) and f"PO {po_b['po_number']} waits" in out and "not linked to an ERPNext supplier" in out,
        out[-500:])

rc, out = bridge("orders")
R.check("orders again: nothing booked twice, the waiting PO is not logged again",
        [x["name"] for x in booked_pos(po["id"])] == [first] and not booked_pos(po_b["id"])
        and po_b["po_number"] not in out and rc == 0, out[-400:])

# a PO approved, booked, then cancelled in CERP -> its ERPNext PO is cancelled
po_c = ce("POST", "/procurement/", {"project_id": project["id"], "vendor_contact_id": contact["id"], "issue_date": TODAY,
                                    "currency_code": "THB", "vat_mode": "inclusive", "vat_rate": "7", "notes": TAG,
                                    "items": [{"description": f"เช่าเครื่องผสมปูน {TAG}", "quantity": "1", "unit_rate": "1070",
                                               "amount": "1070", "cost_category": "equipment"}]})
po_c = ce("POST", f"/procurement/{po_c['id']}/approve/")
bridge("orders")
c_booked = live(booked_pos(po_c["id"]))
c_doc = erp_doc("Purchase Order", c_booked[0]["name"]) if c_booked else {}
ce("POST", f"/procurement/{po_c['id']}/cancel/", {"reason": TAG})
rc, out = bridge("orders")
R.check(f"VAT-inclusive {po_c['po_number']} booked (CON-EQUIPMENT, 1070 incl. VAT), then cancelled in CERP -> ERPNext PO cancelled",
        len(c_booked) == 1 and c_doc["items"][0]["item_code"] == "CON-EQUIPMENT" and abs(c_doc["grand_total"] - 1070) < 0.01
        and c_doc["taxes"][0]["included_in_print_rate"] == 1 and not live(booked_pos(po_c["id"])),
        f"{c_booked} {booked_pos(po_c['id'])} {out[-300:]}")

# edit after approval: back to draft, change the cement to 12 bags, approve again
ce("PATCH", f"/procurement/{po['id']}", {"status": "draft"})
lines[0].update(quantity="12", amount="1800")
ce("PATCH", f"/procurement/{po['id']}", {"items": lines})
po = ce("POST", f"/procurement/{po['id']}/approve/")
rc, out = bridge("orders")
docs = booked_pos(po["id"])
new = live(docs)
R.check(f"edit + re-approve in CERP (total {po['amount_total']}): old ERPNext PO cancelled, one new PO booked",
        erp_doc("Purchase Order", first)["docstatus"] == 2 and len(new) == 1 and new[0]["name"] != first
        and abs(new[0]["grand_total"] - float(po["amount_total"])) < 0.01, f"{docs} {out[-400:]}")
erp_po = new[0]["name"] if new else None
po = ce("POST", f"/procurement/{po['id']}/issue/")
rc, out = bridge("orders")
R.check("issued in CERP: the same ERPNext PO stays (status is not content)",
        [x["name"] for x in live(booked_pos(po["id"]))] == [erp_po], out[-300:])

# ---------------------------------------------------------------- 4. goods receipt -> Purchase Receipt

items = sorted(po["items"], key=lambda i: (i["sort_order"], i["id"]))
gr = ce("POST", "/procurement/goods-receipts/", {
    "po_id": po["id"], "receipt_date": TODAY, "delivery_note_number": f"DN-{RUN}", "notes": TAG,
    "items": [{"po_item_id": items[0]["id"], "quantity_ordered": "12", "quantity_received": "12"},
              {"po_item_id": items[1]["id"], "quantity_ordered": "2", "quantity_received": "2"}]})
ce("POST", f"/procurement/goods-receipts/{gr['id']}/confirm/")
rc, out = bridge("receipts")
prs = erp_list("Purchase Receipt", [["kg_idempotency_key", "=", f"cerp-receipt-{gr['id']}"]])
pr = erp_doc("Purchase Receipt", prs[0]["name"]) if prs else {}
R.check("receipts: confirmed goods receipt -> one submitted Purchase Receipt against the booked PO, 12 + 2",
        len(prs) == 1 and pr.get("docstatus") == 1 and {i["purchase_order"] for i in pr["items"]} == {erp_po}
        and sorted((i["item_code"], i["qty"]) for i in pr["items"]) == [("CON-LABOR", 2), ("CON-MATERIAL", 12)],
        f"{prs} {out[-400:]}")
rc, out = bridge("receipts")
R.check("receipts again: no second Purchase Receipt",
        len(erp_list("Purchase Receipt", [["kg_idempotency_key", "=", f"cerp-receipt-{gr['id']}"]])) == 1, out[-300:])

# ---------------------------------------------------------------- 5. supplier invoice with retention -> Purchase Invoice

inv = ce("POST", "/finance/", {
    "project_id": project["id"], "contact_id": contact["id"], "invoice_direction": "payable",
    "invoice_number": f"INV-{RUN}", "invoice_date": TODAY, "due_date": TODAY, "currency_code": "THB",
    "amount_subtotal": "2800", "tax_amount": "196", "retention_amount": "140", "amount_total": "2996",
    "purchase_order_id": po["id"], "notes": TAG,
    "line_items": [{k: l[k] for k in ("description", "quantity", "unit", "unit_rate", "amount", "cost_category")} for l in lines]})
inv = ce("POST", f"/finance/{inv['id']}/approve/")
rc, out = bridge("invoices")
pis = erp_list("Purchase Invoice", [["kg_idempotency_key", "=", f"cerp-invoice-{inv['id']}"]])
pi = erp_doc("Purchase Invoice", pis[0]["name"]) if pis else {}
R.check("invoices: approved payable invoice -> one submitted Purchase Invoice billed against the PO",
        len(pis) == 1 and pi.get("docstatus") == 1 and {i.get("purchase_order") for i in pi["items"]} == {erp_po}
        and all(i.get("po_detail") for i in pi["items"]) and pi.get("bill_no") == inv["invoice_number"]
        and pi.get("kg_cerp_invoice_number") == inv["invoice_number"] and pi.get("project") == erp_project.get("name")
        and pi.get("company") == COMPANY, f"{pis} {out[-500:]}")
R.check("the Purchase Invoice carries CERP's total 2996 with VAT on VAT - KG and retention 140 on kg_retention_amount",
        abs(pi.get("grand_total", 0) - 2996) < 0.01 and any(t["account_head"] == VAT for t in pi.get("taxes", []))
        and pi.get("kg_retention_amount") == 140 and abs(pi.get("outstanding_amount", 0) - 2996) < 0.01,
        (pi.get("grand_total"), pi.get("kg_retention_amount"), pi.get("outstanding_amount")))
rc, out = bridge("invoices")
R.check("invoices again: no second Purchase Invoice",
        len(erp_list("Purchase Invoice", [["kg_idempotency_key", "like", f"cerp-invoice-{inv['id']}%"]])) == 1, out[-300:])

# ---------------------------------------------------------------- 6. accounting pays in ERPNext -> CERP

cc = erp_doc("Company", COMPANY)["cost_center"]
pe = erp("POST", "/api/method/erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry",
         {"dt": "Purchase Invoice", "dn": pi["name"]})
wht, held = 84.0, 140.0                       # WHT 3% of 2800; retention 5% held back
settle = 2996 - held                          # cash + WHT settle the invoice, retention stays owed
pe["references"][0]["allocated_amount"] = settle
pe.update({"paid_amount": settle - wht, "received_amount": settle - wht, "posting_date": TODAY, "reference_date": TODAY,
           "reference_no": f"TEST-{RUN}", "remarks": TAG, "kg_retention_held": held, "kg_wht_type": "service",
           "kg_wht_rate": 3, "kg_wht_certificate_no": f"WHT-{RUN}",
           "deductions": [{"account": WHT, "cost_center": cc, "amount": -wht, "description": "หัก ณ ที่จ่าย 3%"}]})
pe = erp("POST", "/api/resource/Payment%20Entry", {k: v for k, v in pe.items() if not k.startswith("__")})
erp_submit("Payment Entry", pe["name"])
rc, out = bridge("payments")
pays = payments(inv["id"])
p = next((x for x in pays if x.get("idempotency_key") == f"erpnext:{pe['name']}:{pi['name']}"), {})
R.check(f"payments: ERPNext {pe['name']} -> one CERP payment: cash 2772, WHT 84 (service 3%, certificate), retention held 140",
        len(pays) == 1 and float(p.get("amount", 0)) == 2772 and float(p.get("wht_amount", 0)) == 84
        and p.get("wht_type") == "service" and float(p.get("wht_rate") or 0) == 3
        and p.get("wht_certificate_no") == f"WHT-{RUN}" and float(p.get("withholding_amount", 0)) == 140
        and p.get("reference") == pe["name"] and p.get("payment_date") == TODAY, f"{pays} {out[-500:]}")
R.check("retention still owed in ERPNext (outstanding 140): the CERP invoice is not marked paid yet",
        abs(erp_doc("Purchase Invoice", pi["name"])["outstanding_amount"] - held) < 0.01
        and ce("GET", f"/finance/{inv['id']}")["status"] == "approved", out[-300:])

pe2 = erp("POST", "/api/method/erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry",
          {"dt": "Purchase Invoice", "dn": pi["name"]})
pe2.update({"posting_date": TODAY, "reference_date": TODAY, "reference_no": f"TEST-{RUN}-RET",
            "remarks": f"คืนเงินประกันผลงาน {TAG}"})
pe2 = erp("POST", "/api/resource/Payment%20Entry", {k: v for k, v in pe2.items() if not k.startswith("__")})
erp_submit("Payment Entry", pe2["name"])
rc, out = bridge("payments")
R.check(f"retention released in ERPNext ({pe2['name']}, outstanding 0) -> CERP invoice paid, no extra CERP payment",
        ce("GET", f"/finance/{inv['id']}")["status"] == "paid" and len(payments(inv["id"])) == 1, out[-500:])

# ---------------------------------------------------------------- 7. everything again: nothing added, nothing half-made

before = {dt_: len(erp_list(dt_, [["kg_idempotency_key", "like", f"cerp-%{k}%"]]))
          for dt_, k in (("Purchase Order", po["id"]), ("Purchase Receipt", gr["id"]), ("Purchase Invoice", inv["id"]))}
BRIDGE_STATE.unlink(missing_ok=True)          # also without its state file
rc, out = bridge("all")
after = {dt_: len(erp_list(dt_, [["kg_idempotency_key", "like", f"cerp-%{k}%"]]))
         for dt_, k in (("Purchase Order", po["id"]), ("Purchase Receipt", gr["id"]), ("Purchase Invoice", inv["id"]))}
R.check("all again without state: no new ERPNext document, no new CERP payment, still paid",
        before == after and len(payments(inv["id"])) == 1 and ce("GET", f"/finance/{inv['id']}")["status"] == "paid"
        and not booked_pos(po_b["id"]), f"{before} {after} {out[-600:]}")
R.check("all runs without errors (waiting documents are not errors)", rc == 0 and "failed" not in out, out[-600:])
drafts = [x for dt_ in ("Purchase Order", "Purchase Receipt", "Purchase Invoice")
          for x in erp_list(dt_, [["kg_idempotency_key", "like", "cerp-%"], ["docstatus", "=", 0]])]
R.check("no half-posted (draft) bridge documents left in ERPNext", not drafts, drafts)

# ---------------------------------------------------------------- 8. supplier disabled in ERPNext -> CERP contact inactive

erp("PUT", f"/api/resource/Supplier/{urllib.parse.quote(sup['name'])}", {"disabled": 1})
rc, out = bridge("suppliers")
R.check("suppliers: disabled in ERPNext -> the CERP contact is inactive",
        ce("GET", f"/contacts/{contact['id']}").get("is_active") is False, out[-300:])
R.done()
