#!/usr/bin/env python3
"""The test super admin t0009 (admin.test@example.com, team ผู้ดูแลระบบ, KG Super Admin; scripts/platform/setup_local.py,
Keycloak account from sync/access_sync.py, password KC_ADMIN_TEST_PASSWORD) signs in once and sees everything on
the K Garden home page: every module, every department dashboard, every module in the combined overview."""
import re

from common import ERP, HOME, Results, browser, call, go, load_env

load_env("test.env")
R = Results("Super admin sees everything")
b = browser()
shown, st, url, body = go(b, HOME, "t0009")
R.check("t0009 signs in at the KGF sign-in and lands on the home page", shown and url == HOME and st == 200, f"{st} {url}")
mods = re.findall(r'<a class="mod" href="([^"]+)"', body)
R.check("... every module", sorted(mods) == sorted(["/desk", "/kgarden-open?app=OPENBOXES", "/kgarden-open?app=OPENMES", "/kgarden-open?app=CERP", "/kgarden-open?app=PLANNER",
                                             "/kgarden-open?app=CRM", "/kgarden-open?app=MRP"]), mods)
R.check("... no WMS (not part of the platform yet, switched off)", "app=WMS" not in body, "")
deps = re.findall(r'data-url="(/kpi/[a-z]+)"', body)
R.check("... every department dashboard", sorted(deps) == ["/kpi/construction", "/kpi/production", "/kpi/warehouse"], deps)
for d in deps:
    st, _, page = call(b, ERP + d)
    R.check(f"... {d} opens with data (no refusal)", st == 200 and "ไม่มีสิทธิ์" not in page, st)
import json
st, _, raw = call(b, ERP + "/api/method/kgarden.kpi.overview.get?refresh=1")
ov = json.loads(raw).get("message") or {}
R.check("... the combined overview covers every module", sorted(m["code"] for m in ov.get("modules", [])) == ["CERP", "ERPNEXT", "OPENBOXES", "OPENMES"],
        [m["code"] for m in ov.get("modules", [])])
erp = next((m for m in ov.get("modules", []) if m["code"] == "ERPNEXT"), {})
R.check("... ERPNext figures too (PO, payables, receivables)", {"PO รอรับของ", "เจ้าหนี้ค้างจ่าย", "ลูกหนี้ค้างรับ"} <= {x["label"] for x in erp.get("stats", [])},
        [x["label"] for x in erp.get("stats", [])])
R.check("... with no errors", not [e for m in ov.get("modules", []) for e in m["errors"]], [m["errors"] for m in ov.get("modules", [])])
# ERPNext's own lists open for the super admin (the home page's figures link there)
for dt in ("Purchase Order", "Purchase Invoice", "Sales Invoice", "Work Order", "Project"):
    st, _, _ = call(b, ERP + "/api/resource/" + dt.replace(" ", "%20") + "?limit_page_length=1")
    R.check(f"... ERPNext {dt} list opens", st == 200, st)

# ticking "ผู้ดูแลระบบสูงสุด" gives every ERPNext role; unticking takes them back (a throwaway user, rolled back)
import pathlib, subprocess
BENCH = pathlib.Path.home() / "frappe-bench"
code = (
    "import frappe, json\nfrappe.init(site='erp.localhost', sites_path='.')\nfrappe.connect()\nfrappe.set_user('Administrator')\n"
    "u = frappe.get_doc({'doctype': 'User', 'email': 'sa.roundtrip@example.com', 'first_name': 'SA', 'send_welcome_email': 0,"
    " 'kg_employee_code': 'SA0RT', 'kg_superadmin': 1}).insert(ignore_permissions=True)\n"
    "on = set(frappe.get_roles(u.name))\nu.reload(); u.kg_superadmin = 0\n"
    "u.append('kg_app_access', {'app': 'ERPNEXT', 'app_role': 'purchasing'}); u.save(ignore_permissions=True)\n"
    "off = set(frappe.get_roles(u.name))\nfrappe.db.rollback()\n"
    "print('OUT=' + json.dumps([sorted(on), sorted(off)]))\n")
p = subprocess.run([str(BENCH / "env/bin/python"), "-c", code], cwd=BENCH / "sites", capture_output=True, text=True, timeout=120)
on, off = json.loads(next((l[4:] for l in p.stdout.splitlines() if l.startswith("OUT=")), "[[], []]"))
R.check("ticking super admin gives the ERPNext roles (purchasing, accounting, projects ...)",
        {"Purchase Manager", "Accounts Manager", "Projects Manager", "Stock Manager", "System Manager"} <= set(on), on or p.stderr[-300:])
R.check("unticking takes them back, keeping only what the User form grants", not ({"Purchase Manager", "Accounts Manager", "Projects Manager", "System Manager", "KG Super Admin"} & set(off))
        and "Purchase User" in off, off)
R.done()
