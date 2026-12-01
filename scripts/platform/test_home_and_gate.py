#!/usr/bin/env python3
"""One K Garden sign-in: ERPNext home page (/kgarden-apps), Keycloak team gate, ERPNext desk rules.
Needs the test people of setup_local.py on the local ERPNext."""
import json
import re

from common import DENIED, ERP, HOME, KC, OB, OM, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env")
R = Results("Home page, team gate, ERPNext")


def tiles(body):
    return [re.sub(r"<small>.*", "", t).strip() for t in re.findall(r'<a class="app"[^>]*>.*?<span>(.*?)</span>', body, re.S)]


def denied(st, body):
    return st in (401, 403) and DENIED in body


def erp_user(b):
    st, _, body = call(b, ERP + "/api/method/frappe.auth.get_logged_user", headers={"Accept": "application/json"})
    return json.loads(body).get("message") if st == 200 else None


# team gate: t0002 (ทีมผลิต) may open OpenMES and ERPNext (home page), not OpenBoxes
for client, redirect, ok in (("openmes", OM + "/login/keycloak/callback", True), ("erpnext", ERP + "/api/method/frappe.integrations.oauth2_logins.custom/keycloak", True),
                             ("openboxes", OB + "/auth/login", False)):
    b = browser()
    url = f"{KC}/protocol/openid-connect/auth?client_id={client}&response_type=code&scope=openid&state=gate-test&redirect_uri={redirect}"
    shown, st, final, body = go(b, url, "t0002", stop_at=redirect)   # do not hand the code to the app
    signed_in = final.startswith(redirect) and "code=" in final   # Keycloak issued a code for the app
    R.check(f"gate: t0002 {'may' if ok else 'may not'} open {client}", signed_in if ok else denied(st, body), f"{st} {final[:90]}")

# t0001 (ทีมคลัง + ทีมบัญชี, landing app คลัง): straight to the receiving list, OpenMES refused, sign-out
b = browser()
shown, st, url, body = go(b, HOME, "t0001", stop_at=OB)
R.check("guest at the home page -> Keycloak form -> straight to the work: OpenBoxes receiving (landing app)",
        shown and url == OB + "/stockMovement/list?direction=INBOUND", f"{st} {url}")
st, _, body = call(b, HOME + "?all=1")
R.check("t0001's app list (?all=1) shows exactly ERPNext + KGF-Warehouse", tiles(body) == ["ERPNext บัญชี / จัดซื้อ", "KGF-Warehouse คลังสินค้า"], tiles(body))
R.check("ERPNext: t0001 is the signed-in user and opens the desk", erp_user(b) == "t0001@example.com" and call(b, ERP + "/desk")[0] == 200)
shown, st, url, body = go(b, OB + "/auth/login")
R.check("OpenBoxes opens with no second password", not shown and st == 200 and "/auth/login" not in url, f"{shown} {st} {url}")
shown, st, url, body = go(b, OM + "/login", "t0001")
R.check("OpenMES: no second password; the gate refuses t0001 (not production)", not shown and denied(st, body), f"{shown} {st} {url}")
st, _, page = call(b, HOME + "?all=1")
csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
st, loc, _ = call(b, ERP + "/api/method/kgarden.access.home.logout", {"csrf_token": csrf}, method="POST")
R.check("home sign-out goes to Keycloak end-session", "/protocol/openid-connect/logout" in loc, loc[:100])
st, loc2 = confirm_keycloak_logout(b, loc)
R.check("Keycloak returns to the home page", loc2.startswith(HOME), loc2[:100])
shown, st, url, body = go(b, HOME)
R.check("home page after sign-out shows the Keycloak form", shown, f"{st} {url}")

# t0003 (no ERPNext role): home page only; t0005 (unverified email): ERPNext refuses
b = browser()
shown, st, url, body = go(b, HOME, "t0003", stop_at=OB)
R.check("t0003 (one app) lands straight on OpenBoxes receiving", url == OB + "/stockMovement/list?direction=INBOUND", f"{st} {url}")
st, _, body = call(b, HOME + "?all=1")
R.check("t0003 lists only KGF-Warehouse and gets no desk", tiles(body) == ["KGF-Warehouse คลังสินค้า"] and call(b, ERP + "/desk")[0] == 403, tiles(body))
b = browser()
shown, st, url, body = go(b, HOME, "t0005")
R.check("t0005 (email not verified in Keycloak) is not signed in to ERPNext", erp_user(b) in (None, "Guest"), f"{st} {url}")

# t0002 (ทีมผลิต): one app, so the home page sends them straight to OpenMES, which signs them in
b = browser()
shown, st, url, body = go(b, HOME, "t0002", stop_at=OM)
R.check("t0002 (one app) lands straight on OpenMES", url.rstrip("/") == OM, f"{st} {url}")
st, _, body = call(b, HOME + "?all=1")
R.check("t0002 lists exactly KGF-Production", tiles(body) == ["KGF-Production การผลิต"], tiles(body))
link = re.search(r'<a class="app" href="([^"]+)"', body)
R.check("the production tile opens OpenMES", bool(link) and link.group(1).startswith(OM), link.group(1) if link else None)
shown, st, url, body = go(b, OM + "/login", "t0002")
R.check("OpenMES opens with no second password, on the operator screen", not shown and st == 200 and "/operator" in url, f"{shown} {st} {url}")

# a refused person can switch: t0002 (production) opens OpenBoxes, is refused in Thai with the way out, signs out at
# the home page, then t0001 (warehouse) signs in to OpenBoxes in the same browser
b = browser()
go(b, OM + "/login", "t0002")
shown, st, url, body = go(b, OB + "/auth/login")
R.check("OpenBoxes refuses t0002 in Thai and says how to switch", denied(st, body) and "ออกจากระบบที่หน้าแรก K Garden" in body
        and re.search(r'<html[^>]*lang="th"', body) and "English" not in body, f"{st} {url}")
shown, st, url, page = go(b, HOME + "?all=1")   # Keycloak signs t0002 in to ERPNext too; ?all=1 survives
csrf = re.search(r'name="csrf_token" value="([^"]+)"', page)
R.check("?all=1 survives the sign-in (app list, not OpenMES)", url == HOME + "?all=1" and bool(csrf), f"{st} {url}")
st, loc, _ = call(b, ERP + "/api/method/kgarden.access.home.logout", {"csrf_token": csrf.group(1) if csrf else ""}, method="POST")
confirm_keycloak_logout(b, loc)
shown, st, url, body = go(b, OB + "/auth/login", "t0001")
R.check("after signing out at the home page, t0001 signs in to OpenBoxes in the same browser", shown and st == 200 and "/auth/login" not in url, f"{shown} {st} {url}")
R.done()
