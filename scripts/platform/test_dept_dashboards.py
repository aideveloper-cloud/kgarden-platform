#!/usr/bin/env python3
"""Department dashboards for construction (/kpi/construction) and production (/kpi/production), on the K Garden
home page and in its sidebar, each only for the people of that department (decision 2026-12-02).
  - construction: people with KGF-Construction access, figures only for the projects of that access;
  - production: people with KGF-Production access;
  - everyone else: no card, no sidebar entry, the data refused, the page says "no access".
Local ERPNext (bench) and Keycloak."""
import json
import pathlib
import subprocess

from common import CE, ERP, HOME, KC, OB, Results, browser, call, go, load_env

load_env("test.env")
R = Results("Department dashboards: construction and production")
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


BUYER, ACCT, PROD = "test.purchase@example.com", "t0001@example.com", "t0002.production@kgarden.test"
DASHES = "from kgarden.access.desktop import my_dashboards\nout = [d['code'] for d in my_dashboards()]"
REFUSED = ("try:\n    frappe.get_attr({m!r})()\n    out = 'allowed'\n"
           "except frappe.PermissionError:\n    out = 'refused'\n")

# 1. who gets which department
R.check("k1004 (construction) gets the construction dashboard only", as_user(BUYER, DASHES) == ["KPI_CONSTRUCTION"], as_user(BUYER, DASHES))
# The production status sheet (KPI_PRODUCTION_SHEET, kgarden commit ab6cc62) goes to everyone with KGF-Production or
# KGF-Warehouse access (kgarden.production_sheet.allowed); construction people do not get it.
R.check("t0002 (production) gets the production dashboard and the production sheet only",
        as_user(PROD, DASHES) == ["KPI_PRODUCTION", "KPI_PRODUCTION_SHEET"], as_user(PROD, DASHES))
R.check("t0001 (warehouse) gets the warehouse dashboard and the production sheet, not construction or production",
        as_user(ACCT, DASHES) == ["KPI_WAREHOUSE", "KPI_PRODUCTION_SHEET"], as_user(ACCT, DASHES))
for user, method in ((ACCT, "kgarden.kpi.construction.get"), (PROD, "kgarden.kpi.construction.get"),
                     (ACCT, "kgarden.kpi.production.get"), (BUYER, "kgarden.kpi.production.summary")):
    R.check(f"{user.split('@')[0]}: {method.rsplit('.', 2)[-2]} data refused", as_user(user, REFUSED.format(m=method)) == "refused", method)

# 2. construction: only k1004's projects; everything for an admin, matching ERPNext
k = as_user(BUYER, "from kgarden.kpi.construction import get\nd = get(refresh=1)\nout = {'facts': d['facts'], 'groups': [g['name'] for g in d['groups']], 'po': len(d['tables'][0]['rows'])}")
scopes = as_user("Administrator", "from kgarden.access.user import app_access\nout = app_access('test.purchase@example.com', 'CERP')['scopes']")
R.check("k1004's construction dashboard covers their projects only", k["facts"][0] == f"{len(scopes)} โครงการ", k)
names = as_user("Administrator", f"out = frappe.get_all('Project', filters={{'name': ['in', {scopes!r}]}}, pluck='project_name')")
R.check("... its per-project rows are among those projects", set(k["groups"]) <= set(names), k["groups"])
a = as_user("Administrator", "from kgarden.kpi.construction import get\nd = get(refresh=1)\nout = [len(d['tables'][0]['rows']), d['kpis'][1]['value']]")
truth = as_user("Administrator", (
    "f = {'docstatus': 1, 'kg_cerp_po_number': ['is', 'set'], 'status': ['in', ['To Receive and Bill', 'To Receive']], 'schedule_date': ['<', frappe.utils.nowdate()]}\n"
    "g = {'docstatus': 1, 'kg_cerp_invoice_number': ['is', 'set'], 'outstanding_amount': ['>', 0], 'due_date': ['<', frappe.utils.nowdate()]}\n"
    "out = [frappe.db.count('Purchase Order', f), frappe.db.count('Purchase Invoice', g)]"))
R.check("admin: late construction POs and overdue invoices as in ERPNext", a == [min(truth[0], 50), truth[1]], f"{a} truth={truth}")

# 3. production: figures as in ERPNext
p = as_user(PROD, "from kgarden.kpi.production import get\nd = get(refresh=1)\nout = {'facts': d['facts'], 'kpis': {x['key']: x['value'] for x in d['kpis']}}")
running = as_user("Administrator", "out = frappe.db.count('Work Order', {'docstatus': 1, 'status': 'In Process'})")
R.check("t0002's production dashboard: orders in production as in ERPNext", p["facts"][0] == f"กำลังผลิต {running} ใบ", p)
R.check("... made-to-plan is a percentage", p["kpis"]["plan"] is None or 0 <= p["kpis"]["plan"] <= 100, p["kpis"])
s = as_user(PROD, "from kgarden.kpi.production import summary\nout = summary()")
R.check("... home card summary: health counts and up to 3 to-dos", s and s["measured"] == s["good"] + s["watch"] + s["bad"] and len(s["todo"]) <= 3, s)

# 4. the pages
b = browser()
go(b, HOME, "k1004", stop_at=CE)
st, _, body = call(b, ERP + "/kpi/construction")
R.check("k1004 opens /kpi/construction", st == 200 and "kgarden.kpi.construction.get" in body and "ไม่มีสิทธิ์" not in body, st)
R.check("... its sidebar has ก่อสร้าง and no other department", 'href="/kpi/construction"' in body and 'href="/kpi/production"' not in body and 'href="/kpi/warehouse"' not in body, st)
st, _, body = call(b, ERP + "/kpi/production")
R.check("k1004 on /kpi/production: no access, no data", st == 200 and "ไม่มีสิทธิ์ดู Dashboard การผลิต" in body and "kgarden.kpi.production.get" not in body, st)
st, _, body = call(b, HOME)
R.check("k1004's home page has the construction card", 'data-summary="kgarden.kpi.construction.summary"' in body and "kpi.production" not in body, st)
st, loc, _ = call(browser(), ERP + "/kpi/production")
R.check("not signed in: /kpi/production sends to the KGF sign-in", st == 302 and KC in loc, f"{st} {loc[:80]}")
R.done()
