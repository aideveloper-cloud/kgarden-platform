#!/usr/bin/env python3
"""Open ConstructionERP (KGF-Construction) from inside ERPNext without a second sign-in. Two ways in:
  - the K Garden home page (the desk's K Garden tile) -> KGF-Construction -> /kgarden-open?app=CERP -> the person's to-do page;
  - "เปิดใน KGF-Construction" on Project / Supplier / Purchase Order / Purchase Receipt / Purchase Invoice linked
    to ConstructionERP -> /kgarden-open?app=CERP&path=<that page>.
Only for people with ConstructionERP access. Local ERPNext (bench), Keycloak and the ConstructionERP copy."""
import json
import pathlib
import subprocess
import urllib.parse

from common import CE, ERP, HOME, OB, Results, browser, go, load_env

load_env("test.env")
R = Results("Open ConstructionERP (and the dashboards) from ERPNext")
BENCH = pathlib.Path.home() / "frappe-bench"
OPEN = ERP + "/kgarden-open?app=CERP"


def as_user(user, code):
    """Run python `code` in ERPNext as `user`; it sets `out`, returned as JSON."""
    script = (
        "import frappe, json\n"
        "frappe.init(site='erp.localhost', sites_path='.')\nfrappe.connect()\n"
        f"frappe.set_user({user!r})\nout = None\n{code}\nprint('OUT=' + json.dumps(out, default=str))\n"
    )
    p = subprocess.run([str(BENCH / "env/bin/python"), "-c", script], cwd=BENCH / "sites", capture_output=True, text=True, timeout=120)
    line = next((l for l in p.stdout.splitlines() if l.startswith("OUT=")), "OUT=null")
    return json.loads(line[4:])


BUYER, OTHER = "test.purchase@example.com", "t0001@example.com"   # k1004 (ConstructionERP purchaser), t0001 (no ConstructionERP)

# 1. signed in (k1004): /kgarden-open lands on their ConstructionERP to-do page, no second sign-in form
b = browser()
go(b, HOME, "k1004", stop_at=CE)
shown, st, url, _ = go(b, OPEN, stop_at=CE)
R.check("KGF-Construction from ERPNext lands on k1004's purchasing page", url == CE + "/procurement" and not shown, f"{st} {url}")
shown, st, url, _ = go(b, OPEN + "&path=" + urllib.parse.quote("/projects/abc-123", safe=""), stop_at=CE)
R.check("... a document button opens that page in ConstructionERP", url == CE + "/projects/abc-123", url)
shown, st, url, _ = go(b, OPEN + "&path=" + urllib.parse.quote("/finance?tab=invoices", safe=""), stop_at=CE)
R.check("... with its query (invoices tab)", url == CE + "/finance?tab=invoices", url)
for bad in ("//evil.example/x", "https://evil.example/x", "/\\evil.example"):
    shown, st, url, _ = go(b, OPEN + "&path=" + urllib.parse.quote(bad, safe=""), stop_at=CE)
    R.check(f"a path leaving ConstructionERP ({bad}) is ignored", url == CE + "/procurement", url)
shown, st, url, _ = go(b, ERP + "/kgarden-open?app=OPENMES", stop_at="http://localhost:8026")
R.check("an app k1004 may not open gives the home page", url == HOME, url)

# 2. not signed in: sign in at Keycloak first, then on to ConstructionERP
b = browser()
shown, st, url, _ = go(b, OPEN, "k1004", stop_at=CE)
R.check("not signed in: Keycloak sign-in, then ConstructionERP", shown and url == CE + "/procurement", f"{shown} {url}")

# 3. the tile, the icon and the buttons only for people with ConstructionERP access
desk = lambda u: as_user(u, "from frappe.boot import get_app_data\nout = next(([a['app_route'], a['on_apps_screen']] for a in get_app_data() if a['app_name'] == 'kgarden'), None)")
R.check("the desk's K Garden tile opens the K Garden home page, for k1004", desk(BUYER) == ["/kgarden-apps", True], desk(BUYER))
R.check("... and for t0001", desk(OTHER) == ["/kgarden-apps", True], desk(OTHER))
boot = lambda u: as_user(u, "from kgarden.access.desktop import boot_session\nb = frappe._dict()\nboot_session(b)\nout = b.kg_apps")
R.check("k1004's desk knows ConstructionERP (buttons shown)", (boot(BUYER) or {}).get("CERP") == "http://localhost:8027", boot(BUYER))
R.check("t0001's desk does not (no buttons)", "CERP" not in (boot(OTHER) or {}), boot(OTHER))
js = as_user("Administrator", "out = frappe.get_hooks('app_include_js')")
R.check("the button script is on every desk page", "/assets/kgarden/js/kg_open_in_app.js" in (js or []), js)
p = subprocess.run(["node", "--check", str(BENCH / "apps/kgarden/kgarden/public/js/kg_open_in_app.js")], capture_output=True, text=True)
R.check("the button script parses", p.returncode == 0, p.stderr[:200])

# 4. the warehouse dashboard (/kpi/warehouse) is on the home page that the desk's K Garden tile opens
b = browser()
go(b, HOME, "t0001", stop_at=OB)
shown, st, url, body = go(b, HOME)
R.check("t0001's home has the warehouse dashboard", 'href="/kpi/warehouse"' in body, url)
b = browser()
go(b, HOME, "k1004", stop_at=CE)
shown, st, url, body = go(b, HOME)
R.check("k1004's home has KGF-Construction but no warehouse dashboard", 'href="/kgarden-open?app=CERP"' in body and 'href="/kpi/warehouse"' not in body, url)
log = as_user(BUYER, "from kgarden.access.desktop import my_dashboards\nmy_dashboards()\nout = len(frappe.local.message_log or [])")
R.check("checking who may see a dashboard leaves no error message on the page", log == 0, log)
R.done()
