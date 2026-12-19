#!/usr/bin/env python3
"""One K Garden sign-in: ERPNext home page (/kgarden-apps), Keycloak team gate, ERPNext desk rules.
Needs the test people of setup_local.py on the local ERPNext."""
import json
import re
import urllib.parse

from common import DENIED, ERP, HOME, KC, OB, OM, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env")
R = Results("Home page, team gate, ERPNext")


def tiles(body):
    """The modules on the home page (โมดูลของฉัน)."""
    return [t.strip() for t in re.findall(r'<a class="mod"[^>]*>.*?<b>(.*?)</b>', body, re.S)]


def departments(body):
    """The department overview cards on the home page (ภาพรวมแผนก)."""
    return [t.strip() for t in re.findall(r'<article class="dcard".*?<b>(.*?)</b>', body, re.S)]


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

# t0001 (ทีมคลัง + ทีมบัญชี): the home page (everyone lands there), OpenMES refused, sign-out
b = browser()
shown, st, url, body = go(b, HOME, "t0001", stop_at=OB)
R.check("guest at the home page -> Keycloak form -> the K Garden home page", shown and url == HOME, f"{st} {url}")
R.check("t0001's home lists exactly the modules ERPNext + KGF-Warehouse",
        tiles(body) == ["ERPNext บัญชี / จัดซื้อ", "KGF-Warehouse คลังสินค้า"], tiles(body))
# + the production status sheet (department การผลิต), which every warehouse person gets (kgarden.production_sheet.allowed)
R.check("... and the warehouse overview plus the production sheet", departments(body) == ["คลังสินค้า", "การผลิต"], departments(body))
R.check("... a module opens on the person's to-do page there", 'href="/kgarden-open?app=OPENBOXES"' in body)
R.check("ERPNext: t0001 is the signed-in user and opens the desk", erp_user(b) == "t0001@example.com" and call(b, ERP + "/desk")[0] == 200)
shown, st, url, body = go(b, OB + "/auth/login")
R.check("OpenBoxes opens with no second password", not shown and st == 200 and "/auth/login" not in url, f"{shown} {st} {url}")
shown, st, url, body = go(b, OM + "/login", "t0001")
R.check("OpenMES: no second password; the gate refuses t0001 (not production)", not shown and denied(st, body), f"{shown} {st} {url}")
st, _, page = call(b, HOME)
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
R.check("t0003 (one module) lands on the home page too", url == HOME, f"{st} {url}")
R.check("t0003 lists only KGF-Warehouse (+ the warehouse overview and production sheet) and gets no desk",
        tiles(body) == ["KGF-Warehouse คลังสินค้า"] and departments(body) == ["คลังสินค้า", "การผลิต"] and call(b, ERP + "/desk")[0] == 403,
        (tiles(body), departments(body)))
b = browser()
shown, st, url, body = go(b, HOME, "t0005")
R.check("t0005 (email not verified in Keycloak) is not signed in to ERPNext", erp_user(b) in (None, "Guest"), f"{st} {url}")

# t0002 (ทีมผลิต): the home page with only KGF-Production and no department figures; the module opens OpenMES
b = browser()
shown, st, url, body = go(b, HOME, "t0002", stop_at=OM)
R.check("t0002 lands on the home page", url == HOME, f"{st} {url}")
R.check("t0002 lists exactly KGF-Production and sees only the production department", tiles(body) == ["KGF-Production การผลิต"] and departments(body) == ["การผลิต"],
        (tiles(body), departments(body)))
st, _, raw = call(b, ERP + "/api/method/kgarden.kpi.warehouse.summary")
R.check("... and may not read the warehouse figures directly either", st == 403, st)
link = re.search(r'<a class="mod" href="([^"]+)"', body)
shown, st, url, body = go(b, urllib.parse.urljoin(ERP, link.group(1)) if link else HOME, stop_at=OM)
R.check("the production module opens OpenMES", url.startswith(OM), f"{link.group(1) if link else None} -> {url}")
shown, st, url, body = go(b, OM + "/login", "t0002")
R.check("OpenMES opens with no second password, on the operator screen", not shown and st == 200 and "/operator" in url, f"{shown} {st} {url}")

# a refused person can switch: t0002 (production) opens OpenBoxes, is refused in Thai with the way out, signs out at
# the home page, then t0001 (warehouse) signs in to OpenBoxes in the same browser
b = browser()
go(b, OM + "/login", "t0002")
shown, st, url, body = go(b, OB + "/auth/login")
R.check("OpenBoxes refuses t0002 in Thai and says how to switch", denied(st, body) and "ออกจากระบบที่หน้าแรก K Garden" in body
        and re.search(r'<html[^>]*lang="th"', body) and "English" not in body, f"{st} {url}")
shown, st, url, page = go(b, HOME)   # Keycloak signs t0002 in to ERPNext too, no form
csrf = re.search(r'name="csrf_token" value="([^"]+)"', page)
R.check("the home page signs t0002 in with no second password", not shown and url == HOME and bool(csrf), f"{st} {url}")
st, loc, _ = call(b, ERP + "/api/method/kgarden.access.home.logout", {"csrf_token": csrf.group(1) if csrf else ""}, method="POST")
confirm_keycloak_logout(b, loc)
shown, st, url, body = go(b, OB + "/auth/login", "t0001")
R.check("after signing out at the home page, t0001 signs in to OpenBoxes in the same browser", shown and st == 200 and "/auth/login" not in url, f"{shown} {st} {url}")

# ERPNext's own sign-in page sends people to the K Garden (Keycloak) sign-in, keeping where they were going:
# nobody types their Keycloak password into ERPNext's form. /login?local=1 keeps that form for admin accounts.
b = browser()
shown, st, url, body = go(b, ERP + "/desk/purchase-order")
R.check("signed out, an ERPNext desk page shows the K Garden sign-in, not ERPNext's form", shown and url.startswith(KC), f"{st} {url[:80]}")
shown, st, url, body = go(b, ERP + "/desk/purchase-order", "t0001")
R.check("... and after it, the page they wanted", url.startswith(ERP + "/desk/purchase-order") or url.startswith(ERP + "/desk/buying/purchase-order"), f"{st} {url}")
shown, st, url, body = go(browser(), ERP + "/login?redirect-to=https%3A%2F%2Fevil.example%2Fx", "t0001")
R.check("a sign-in pointing at another site stays on ERPNext", url.startswith(ERP), url)
st, loc, body = call(browser(), ERP + "/login?local=1")
R.check("/login?local=1 still has the employee-code form (admin, service accounts)", st == 200 and "login_email" in body, st)
R.done()
