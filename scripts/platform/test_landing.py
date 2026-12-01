#!/usr/bin/env python3
"""After signing in at the K Garden home page people land straight on their work ("หน้างานที่ต้องทำ"), not the
app list: the landing app from the User form (หน้าแรกหลังเข้าระบบ, kg_landing_app) or their only app, on that app's
to-do page for their role (kgarden access/desktop.py WORK_PAGES). Several apps and no landing app: the app list.
/kgarden-apps?all=1 always shows the list. Local ERPNext (bench), Keycloak and the module copies."""
import subprocess
import pathlib

from common import CE, ERP, HOME, OB, Results, browser, call, go, load_env

load_env("test.env")
R = Results("Land on the work page after sign-in")
BENCH = pathlib.Path.home() / "frappe-bench"


def bench(*args):
    out = subprocess.run(["bench", "--site", "erp.localhost", "execute", *args], cwd=BENCH, capture_output=True, text=True, timeout=120)
    return out.stdout.strip().splitlines()[-1] if out.stdout.strip() else ""


def user_of(code):
    return bench("frappe.db.get_value", "--args", f'["User", {{"username": "{code}"}}, "name"]').strip('"')


def set_landing(code, app):
    bench("frappe.db.set_value", "--args", f'["User", "{user_of(code)}", "kg_landing_app", "{app or ""}"]')


# K1004: ConstructionERP purchaser -> purchasing
b = browser()
shown, st, url, _ = go(b, HOME, "k1004", stop_at=CE)
R.check("k1004 (ConstructionERP, จัดซื้อ) lands on ConstructionERP purchasing", shown and url == CE + "/procurement", f"{st} {url}")

# T0001: ERPNext + warehouse. Without a landing app: the list; with ERPNext as landing app: the desk
before = bench("frappe.db.get_value", "--args", f'["User", "{user_of("T0001")}", "kg_landing_app"]').strip('"')
try:
    set_landing("T0001", None)
    b = browser()
    shown, st, url, body = go(b, HOME, "t0001", stop_at=OB)
    R.check("t0001 with two apps and no landing app gets the app list", url == HOME and 'class="app"' in body, f"{st} {url}")
    set_landing("T0001", "ERPNEXT")
    st, loc, _ = call(b, HOME)
    R.check("landing app ERPNext -> the desk", st == 302 and loc.endswith("/desk"), f"{st} {loc}")
    set_landing("T0001", "WMS")   # an app t0001 may not open is ignored
    st, loc, body = call(b, HOME)
    R.check("a landing app the person may not open is ignored (app list)", st == 200 and 'class="app"' in body, f"{st} {loc}")
    st, _, body = call(b, HOME + "?all=1")
    R.check("?all=1 always shows the app list", st == 200 and 'class="app"' in body, st)
finally:
    set_landing("T0001", before or None)

# OpenBoxes remembers the warehouse a person chose (patch 0004): a new sign-in goes straight to the receiving list
b = browser()
shown, st, url, body = go(b, OB + "/stockMovement/list?direction=INBOUND", "t0001")
R.check("OpenBoxes: next sign-in skips the warehouse chooser and opens the receiving list",
        st == 200 and "chooseLocation" not in url and "stockMovement/list" in url, f"{st} {url}")
R.check("OpenBoxes tab title says KGF-Warehouse", "<title>KGF-Warehouse" in body or "KGF-Warehouse</title>" in body,
        (body.split("<title>")[1][:40] if "<title>" in body else "no title"))

# the module pages the home page sends people to exist (a guest is sent to sign in, not a 404)
for name, url in (("OpenBoxes receiving", OB + "/stockMovement/list?direction=INBOUND"),
                  ("ConstructionERP approvals", CE + "/approvals"), ("ConstructionERP purchasing", CE + "/procurement")):
    st, _, _ = call(browser(), url)
    R.check(f"{name} page answers", st in (200, 302), st)
R.done()
