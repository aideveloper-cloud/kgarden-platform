#!/usr/bin/env python3
"""One sign-out for all of K Garden (Keycloak back-channel logout): when a person signs out at the home page -
or in any app - Keycloak tells every app they used, and each app ends its own session. So a shared device is
not left signed in to OpenBoxes / OpenMES / ConstructionERP / ERPNext as the previous person. Each app refuses
a logout_token that is not signed by Keycloak."""
import json
import time
import re
import urllib.parse
import uuid

from common import CE, ERP, HOME, KC, OB, OM, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env")
R = Results("One sign-out for all apps")


def erp_user(b):
    st, _, raw = call(b, ERP + "/api/method/frappe.auth.get_logged_user")
    return json.loads(raw).get("message") if st == 200 else None


def home_sign_out(b):
    shown, st, url, page = go(b, HOME)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page)
    st, loc, _ = call(b, ERP + "/api/method/kgarden.access.home.logout", {"csrf_token": csrf.group(1) if csrf else ""}, method="POST")
    confirm_keycloak_logout(b, loc)


def signed_in_openboxes(b):
    st, loc, _ = call(b, OB + "/stockMovement/list?direction=INBOUND")
    return st == 200


def signed_in_openmes(b):
    st, loc, _ = call(b, OM + "/operator/queue")   # an operator's work queue; signed out -> sent to /login
    return st == 200


# 1. t0001: home page -> OpenBoxes; sign out at the home page -> OpenBoxes is signed out too
b = browser()
go(b, HOME, "t0001")
go(b, ERP + "/kgarden-open?app=OPENBOXES")   # open the module from the home page
R.check("t0001 is signed in to ERPNext and OpenBoxes", erp_user(b) == "t0001@example.com" and signed_in_openboxes(b))
home_sign_out(b)
R.check("after signing out at the home page, OpenBoxes is signed out too", not signed_in_openboxes(b))
R.check("... and ERPNext", erp_user(b) in (None, "Guest"))

# 2. t0002: home page -> OpenMES; sign out at the home page -> OpenMES is signed out too
b = browser()
go(b, HOME, "t0002")
go(b, ERP + "/kgarden-open?app=OPENMES")
R.check("t0002 is signed in to OpenMES", signed_in_openmes(b))
home_sign_out(b)
R.check("after signing out at the home page, OpenMES is signed out too", not signed_in_openmes(b))

# 3. sign out in an app (OpenMES) -> the home page (ERPNext) is signed out too
b = browser()
go(b, HOME, "t0002")
go(b, ERP + "/kgarden-open?app=OPENMES")
R.check("t0002 is signed in to ERPNext and OpenMES", erp_user(b) not in (None, "Guest") and signed_in_openmes(b), erp_user(b))
st, _, page = call(b, OM + "/operator/queue")
token = re.search(r'name="csrf-token" content="([^"]+)"', page) or re.search(r'"csrf_token":"([^"]+)"', page)
for _ in range(8):   # OpenMES throttles sign-in/out per address (shared with the other tests): wait it out
    st, loc, _ = call(b, OM + "/logout", {"_token": token.group(1) if token else ""}, method="POST")
    if st != 429:
        break
    time.sleep(10)
go(b, urllib.parse.urljoin(OM, loc or "/"), stop_at=OM + "/login")   # OpenMES ends the Keycloak session
for _ in range(5):   # Keycloak's back-channel call to ERPNext: give it a moment
    if erp_user(b) in (None, "Guest"):
        break
    time.sleep(1)
R.check("after signing out in OpenMES, ERPNext is signed out too", erp_user(b) in (None, "Guest"), (erp_user(b), st, (loc or "")[:90]))

# 4. k1004: ConstructionERP; sign out at the home page -> its ConstructionERP tokens stop working
b = browser()
cfg = json.loads(call(browser(), CE + "/api/v1/users/auth/oidc/config/")[2])
state, nonce = str(uuid.uuid4()), str(uuid.uuid4())
callback = CE + "/auth/oidc/callback"
q = {"client_id": cfg["client_id"], "response_type": "code", "scope": cfg["scopes"], "redirect_uri": callback,
     "state": state, "nonce": nonce}
shown, st, url, _ = go(b, cfg["authorization_endpoint"] + "?" + urllib.parse.urlencode(q), user="k1004", stop_at=callback)
code = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("code", [""])[0]
st, _, raw = call(browser(), CE + "/api/v1/users/auth/oidc/callback/", json_body={"code": code, "nonce": nonce, "redirect_uri": callback})
tok = json.loads(raw) if st == 200 else {}
me = lambda: call(browser(), CE + "/api/v1/users/me/", headers={"Authorization": "Bearer " + tok.get("access_token", "")})[0]
R.check("k1004 is signed in to ConstructionERP", st == 200 and me() == 200, st)
home_sign_out(b)
R.check("after signing out at the home page, k1004's ConstructionERP token is refused", me() == 401, me())
st, _, _ = call(browser(), CE + "/api/v1/users/auth/refresh/", json_body={"refresh_token": tok.get("refresh_token", "")})
R.check("... and so is its refresh token", st in (401, 403), st)

# 5. a logout_token that Keycloak did not sign is refused everywhere
fake = "eyJhbGciOiJSUzI1NiIsImtpZCI6IngifQ.eyJzaWQiOiJ4IiwiZXZlbnRzIjp7fX0.c2ln"
for name, url in (("ERPNext", ERP + "/api/method/kgarden.access.backchannel.logout"),
                  ("OpenBoxes", OB + "/auth/backchannelLogout"),
                  ("OpenMES", OM + "/auth/keycloak/backchannel-logout"),
                  ("ConstructionERP", CE + "/api/v1/users/auth/oidc/backchannel-logout/")):
    st, _, _ = call(browser(), url, {"logout_token": fake}, method="POST")
    R.check(f"{name} refuses a logout token Keycloak did not sign", st == 400, st)
R.done()
