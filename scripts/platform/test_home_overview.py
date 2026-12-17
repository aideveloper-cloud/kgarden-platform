#!/usr/bin/env python3
"""The K Garden home page's combined overview ("ภาพรวมทั้งหมด", kgarden.kpi.overview): every module a person may
open, summed only over what they may see there, plus one "do first" list across them (decision 2026-12-02).
  - k1004 (ERPNext purchasing + KGF-Construction purchaser on two projects): ERPNext + KGF-Construction, construction
    figures only for those projects;
  - t0001 (ERPNext accounting + KGF-Warehouse): no purchase-order figures (ERPNext gives accounting no PO list);
  - t0002 (production): KGF-Production only; t0003 (warehouse floor): KGF-Warehouse only;
  - nobody signed in: refused.
Local ERPNext (bench), OpenBoxes and Keycloak."""
import json
import pathlib
import subprocess
import urllib.request

from common import CE, ERP, HOME, Results, browser, go, load_env

load_env("test.env")
R = Results("K Garden home: combined overview of every module")
BENCH = pathlib.Path.home() / "frappe-bench"


def as_user(user, code):
    """Run python `code` in ERPNext as `user`; it sets `out`, returned as JSON."""
    script = (
        "import frappe, json\n"
        "frappe.init(site='erp.localhost', sites_path='.')\nfrappe.connect()\n"
        f"frappe.set_user({user!r})\nout = None\n{code}\nprint('OUT=' + json.dumps(out, default=str))\n"
    )
    p = subprocess.run([str(BENCH / "env/bin/python"), "-c", script], cwd=BENCH / "sites", capture_output=True, text=True, timeout=300)
    line = next((l for l in p.stdout.splitlines() if l.startswith("OUT=")), "OUT=null")
    return json.loads(line[4:])


OVERVIEW = ("from kgarden.kpi.overview import compute\nd = compute(frappe.session.user)\n"
            "out = {'mods': {m['code']: {s['label']: s['value'] for s in m['stats']} for m in d['modules']},"
            " 'errors': [e for m in d['modules'] for e in m['errors']], 'todo': d['todo'],"
            " 'log': len(frappe.local.message_log or [])}")
BUYER, ACCT, PROD, FLOOR = "test.purchase@example.com", "t0001@example.com", "t0002.production@kgarden.test", "nobody@example.com"

# 1. k1004: ERPNext + KGF-Construction, construction only for their projects
k = as_user(BUYER, OVERVIEW)
R.check("k1004 sees ERPNext and KGF-Construction only", sorted(k["mods"]) == ["CERP", "ERPNEXT"], list(k["mods"]))
truth = as_user("Administrator", (
    "from kgarden.access.user import app_access\nscopes = app_access('test.purchase@example.com', 'CERP')['scopes']\n"
    "f = {'docstatus': 1, 'kg_cerp_po_number': ['is', 'set'], 'status': ['in', ['To Receive and Bill', 'To Receive']]}\n"
    "out = [frappe.db.count('Purchase Order', f | {'project': ['in', scopes]}), frappe.db.count('Purchase Order', f), len(scopes)]"))
R.check("... construction POs to receive = only those of k1004's projects", k["mods"]["CERP"]["PO รอรับของ"] == truth[0], f"{k['mods']['CERP']} truth={truth}")
R.check("... (other projects' POs exist and are left out)", truth[1] > truth[0], truth)
R.check("... and says how many projects they see", k["mods"]["CERP"].get("โครงการที่ดูได้") == truth[2], k["mods"]["CERP"])
R.check("... ERPNext figures follow their ERPNext rights (PO list, payables)", {"PO รอรับของ", "เจ้าหนี้ค้างจ่าย"} <= set(k["mods"]["ERPNEXT"]), k["mods"]["ERPNEXT"])
R.check("... no errors, nothing left in the page's messages", not k["errors"] and k["log"] == 0, k)

# 2. t0001: ERPNext (accounting) + KGF-Warehouse
t = as_user(ACCT, OVERVIEW)
R.check("t0001 sees ERPNext and KGF-Warehouse only", sorted(t["mods"]) == ["ERPNEXT", "OPENBOXES"], list(t["mods"]))
R.check("... no purchase-order figure (accounting may not list POs)", "PO รอรับของ" not in t["mods"]["ERPNEXT"], t["mods"]["ERPNEXT"])
R.check("... warehouse: waiting to be received, stock value", {"รอรับเข้าคลัง", "มูลค่าสต็อก"} <= set(t["mods"]["OPENBOXES"]), t["mods"]["OPENBOXES"])
R.check("... the do-first list spans both modules", {x["module"] for x in t["todo"]} == {"ERPNext", "KGF-Warehouse"}, [x["module"] for x in t["todo"]])
R.check("... most urgent first", [x["status"] for x in t["todo"]] == sorted((x["status"] for x in t["todo"]), key={"bad": 0, "watch": 1}.get), [x["status"] for x in t["todo"]])
R.check("... no errors", not t["errors"], t["errors"])

# 3. production and the warehouse floor: their one module
p = as_user(PROD, OVERVIEW)
truth = as_user("Administrator", "out = frappe.db.count('Work Order', {'docstatus': 1, 'status': 'In Process'})")
R.check("t0002 sees KGF-Production only", list(p["mods"]) == ["OPENMES"], list(p["mods"]))
R.check("... work orders in production as in ERPNext", p["mods"]["OPENMES"]["กำลังผลิต"] == truth, f"{p['mods']} truth={truth}")
f = as_user(FLOOR, OVERVIEW)
R.check("t0003 sees KGF-Warehouse only (no ERPNext figures)", list(f["mods"]) == ["OPENBOXES"], list(f["mods"]))

# 4. not signed in: refused
try:
    with urllib.request.urlopen(ERP + "/api/method/kgarden.kpi.overview.get", timeout=30) as r:
        code = r.status
except urllib.error.HTTPError as e:
    code = e.code
R.check("not signed in: the overview is refused", code in (401, 403), code)

# 5. on the home page
b = browser()
go(b, HOME, "k1004", stop_at=CE)
shown, st, url, body = go(b, HOME)
R.check("k1004's home page has the combined overview", 'id="overview"' in body and "kgarden.kpi.overview.get" in body, url)
R.done()
