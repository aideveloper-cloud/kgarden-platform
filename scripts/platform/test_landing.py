#!/usr/bin/env python3
"""After signing in everyone lands on the K Garden home page (/kgarden-apps; user decision 2026-12-02); a module
chosen there opens on the person's to-do page in it (/kgarden-open, kgarden access/desktop.py WORK_PAGES).
Local ERPNext (bench), Keycloak and the module copies."""
import subprocess
import pathlib

from common import CE, ERP, HOME, OB, Results, browser, call, go, load_env

load_env("test.env")
R = Results("Land on the home page; modules open on the work page")
BENCH = pathlib.Path.home() / "frappe-bench"


def bench(*args):
    out = subprocess.run(["bench", "--site", "erp.localhost", "execute", *args], cwd=BENCH, capture_output=True, text=True, timeout=120)
    return out.stdout.strip().splitlines()[-1] if out.stdout.strip() else ""


def user_of(code):
    return bench("frappe.db.get_value", "--args", f'["User", {{"username": "{code}"}}, "name"]').strip('"')


def set_landing(code, app):
    bench("frappe.db.set_value", "--args", f'["User", "{user_of(code)}", "kg_landing_app", "{app or ""}"]')


# Everyone lands on the K Garden home page (user decision 2026-12-02); a module there opens on the person's to-do page
# K1004: ConstructionERP purchaser -> home; KGF-Construction -> purchasing
b = browser()
shown, st, url, body = go(b, HOME, "k1004", stop_at=CE)
R.check("k1004 lands on the K Garden home page", shown and url == HOME, f"{st} {url}")
shown, st, url, _ = go(b, ERP + "/kgarden-open?app=CERP", stop_at=CE)
R.check("... KGF-Construction opens on k1004's to-do page: purchasing", url == CE + "/procurement", f"{st} {url}")

# the landing app on the User form no longer sends people past the home page
before = bench("frappe.db.get_value", "--args", f'["User", "{user_of("T0001")}", "kg_landing_app"]').strip('"')
try:
    set_landing("T0001", "ERPNEXT")
    b = browser()
    shown, st, url, body = go(b, HOME, "t0001", stop_at=OB)
    R.check("t0001 with a landing app still lands on the home page", url == HOME and 'class="mod"' in body, f"{st} {url}")
    st, _, body = call(b, HOME + "?all=1")
    R.check("the old ?all=1 address still shows the home page", st == 200 and 'class="mod"' in body, st)
    shown, st, url, _ = go(b, ERP + "/kgarden-open?app=OPENBOXES", stop_at=OB)
    R.check("KGF-Warehouse opens on t0001's to-do page: the receiving list", url == OB + "/stockMovement/list?direction=INBOUND", f"{st} {url}")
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
