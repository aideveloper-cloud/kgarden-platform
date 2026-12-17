#!/usr/bin/env python3
"""KGF-Planner (Open Planner Studio) inside ERPNext: /kgarden-planner behind the one K Garden sign-in, only for
people with KG App access to PLANNER (or the super admin), the bundle served from ERPNext's own /assets.
Needs the test people of setup_local.py and the platform bundle at ~/frappe-bench/sites/assets/kgarden-planner
(open-planner-studio: npm run build:platform -- --base /assets/kgarden-planner/). Gives t0001 the PLANNER role
for the test and takes it away afterwards."""
import pathlib
import re
import subprocess

from common import ERP, HOME, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env")
R = Results("KGF-Planner in ERPNext")
PLANNER = ERP + "/kgarden-planner"
BUNDLE = ERP + "/assets/kgarden-planner/index.html"
SITES = pathlib.Path.home() / "frappe-bench" / "sites"

GRANT = """
import sys, frappe
frappe.init(site="erp.localhost"); frappe.connect()
u = frappe.get_doc("User", "t0001@example.com")
u.set("kg_app_access", [r for r in u.kg_app_access if r.app != "PLANNER"])
if sys.argv[1] == "on":
    u.append("kg_app_access", {"app": "PLANNER", "app_role": "planner"})
u.save(ignore_permissions=True); frappe.db.commit()
"""


def planner_access(state):
    subprocess.run([str(SITES.parent / "env" / "bin" / "python"), "-I", "-c", GRANT, state], cwd=SITES, check=True, timeout=120)


def tiles(body):
    return [t.strip() for t in re.findall(r'<a class="mod"[^>]*>.*?<b>(.*?)</b>', body, re.S)]


def sign_out(b):
    st, _, page = call(b, HOME)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page)
    st, loc, _ = call(b, ERP + "/api/method/kgarden.access.home.logout", {"csrf_token": csrf.group(1) if csrf else ""}, method="POST")
    confirm_keycloak_logout(b, loc)


st, _, index = call(browser(), BUNDLE)
R.check("the planner bundle is served from ERPNext's /assets", st == 200 and "/assets/kgarden-planner/" in index, st)
script = re.search(r'src="(/assets/kgarden-planner/[^"]+\.js)"', index)
R.check("... with its own scripts under the same path", bool(script) and call(browser(), ERP + script.group(1))[0] == 200,
        script.group(1) if script else "no script")

planner_access("on")
try:
    b = browser()
    shown, st, url, body = go(b, PLANNER, "t0001")
    R.check("guest at /kgarden-planner -> Keycloak form -> the planner page", shown and url == PLANNER and st == 200, f"{st} {url}")
    R.check("... which loads the bundle in a frame", '<iframe src="/assets/kgarden-planner/index.html"' in body)
    R.check("... and tells the planner the language (Thai) through window.openaecHost",
            re.search(r'window\.openaecHost = \{ taal: "th"', body) is not None)
    st, _, home = call(b, HOME)
    R.check("t0001's home page lists KGF-Planner", "KGF-Planner วางแผนโครงการ" in tiles(home), tiles(home))
    R.check("... opening it through /kgarden-open", 'href="/kgarden-open?app=PLANNER"' in home)
    st, loc, _ = call(b, ERP + "/kgarden-open?app=PLANNER")
    R.check("/kgarden-open?app=PLANNER lands on /kgarden-planner", st == 302 and loc.endswith("/kgarden-planner"), f"{st} {loc}")
    sign_out(b)
    shown, st, url, _ = go(b, PLANNER)
    R.check("after sign-out /kgarden-planner asks for the password again", shown, f"{st} {url}")
finally:
    planner_access("off")

b = browser()
shown, st, url, body = go(b, PLANNER, "t0001")
R.check("without PLANNER access t0001 is sent to the home page", url == HOME, f"{st} {url}")
R.check("... which has no KGF-Planner tile", "KGF-Planner วางแผนโครงการ" not in tiles(body), tiles(body))
sign_out(b)

b = browser()
shown, st, url, body = go(b, PLANNER, "t0002")
R.check("production (t0002) is sent to the home page", url == HOME, f"{st} {url}")
sign_out(b)

b = browser()
shown, st, url, body = go(b, PLANNER, "t0009")
R.check("the super admin (t0009) opens the planner", url == PLANNER and st == 200 and "<iframe" in body, f"{st} {url}")
sign_out(b)

R.done()
