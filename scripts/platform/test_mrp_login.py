#!/usr/bin/env python3
"""KGF-MRP (frePPLe, http://localhost:8032, poc/mrp patch 0002) signs in through the one K Garden Keycloak: straight to
the Keycloak form, employee code match, account made at first sign-in from the claims (t0009 = super admin, k1003 =
planner from the ERPNext User form), no second password after the K Garden home page, team gate, state checked,
password sign-in only for KGF_LOCAL_LOGIN_USERS, sign-out ends Keycloak, Keycloak's back-channel logout ends the
KGF-MRP session, the bridge's API account still works.
Needs t0009 (ผู้ดูแลระบบ), k1003 (ทีมผลิต, MRP role planner) and k1004 (ทีมก่อสร้าง) in Keycloak; passwords in test.env
(KC_ADMIN_TEST_PASSWORD, KC_MRP_TEST_PASSWORD, KC_CERP_TEST_PASSWORD)."""

import base64
import os
import re
import subprocess
import time
import urllib.parse

import common
from common import DENIED, HOME, KC, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env", "bridge.env")
_pw = common.passwords
common.passwords = lambda: {**_pw(), "k1003": os.environ.get("KC_MRP_TEST_PASSWORD", "")}
MRP = os.environ.get("KG_MRP", "http://localhost:8032")
ERP = common.ERP
CALLBACK = MRP + "/kgf/sso/callback/"
R = Results("KGF-MRP sign-in")


def mrp_user(code):
    """(exists, is_superuser, has_usable_password, group names) of a KGF-MRP user, read in its container."""
    out = subprocess.run(
        ["docker", "exec", "kg-mrptest-web-1", "frepplectl", "shell", "-c",
         "from freppledb.common.models import User; u=User.objects.filter(username='%s').first();"
         "print('U', bool(u), bool(u and u.is_superuser), bool(u and u.has_usable_password()),"
         " '|'.join(sorted(g.name for g in u.groups.all())) if u else '-')" % code],
        capture_output=True, text=True, timeout=120).stdout
    m = re.search(r"U (\w+) (\w+) (\w+) (.*)", out)
    if not m:
        return False, False, False, ""
    return m.group(1) == "True", m.group(2) == "True", m.group(3) == "True", m.group(4).strip()


def drop_mrp_user(code):
    """Remove a KGF-MRP user from every scenario, so its next sign-in makes it new."""
    subprocess.run(
        ["docker", "exec", "kg-mrptest-web-1", "frepplectl", "shell", "-c",
         "from freppledb.common.models import User, Scenario\n"
         "for db in [s.name for s in Scenario.objects.using('default').filter(status='In use')] or ['default']:\n"
         "    User.objects.using(db).filter(username='%s').delete()" % code],
        capture_output=True, text=True, timeout=120)


def app_page(b):
    """A page only a signed-in user gets (frePPLe's own API, session auth)."""
    return call(b, MRP + "/api/input/item/?format=json", headers={"Accept": "application/json"})[0]


# 1. a guest goes straight to Keycloak, signs in, lands in KGF-MRP
drop_mrp_user("k1003")
R.check("k1003 starts with no KGF-MRP user (first sign-in makes it)", not mrp_user("k1003")[0])
b = browser()
shown, st, url, _ = go(browser(), MRP + "/")
R.check("opening KGF-MRP's front page as a guest shows the Keycloak form", shown and url.startswith(KC), url[:120])
st, loc, _ = call(b, MRP + "/data/login/")
R.check("/data/login/ goes to the K Garden sign-in, not frePPLe's password form", st == 302 and loc.endswith("/kgf/sso/login/"), loc)
st, loc, _ = call(b, MRP + "/kgf/sso/login/")
q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
R.check("Keycloak request: client mrp, state, nonce, PKCE S256",
        loc.startswith(KC + "/protocol/openid-connect/auth") and q.get("client_id") == ["mrp"] and q.get("state")
        and q.get("nonce") and q.get("code_challenge_method") == ["S256"], loc[:200])
shown, st, url, body = go(b, MRP + "/kgf/sso/login/", user="t0009")
R.check("t0009 signs in once and lands in KGF-MRP", shown and st == 200 and url.startswith(MRP + "/"), f"{st} {url[:120]}")
R.check("signed in: frePPLe data opens", app_page(b) == 200)
exists, superuser, usable, _ = mrp_user("t0009")
R.check("KGF-MRP user t0009 made from the claims: superuser, no KGF-MRP password", exists and superuser and not usable,
        (exists, superuser, usable))

# 2. production planner from the ERPNext User form, coming from the K Garden home page's tile
b2 = browser()
shown, st, url, body = go(b2, HOME, user="k1003")
R.check("k1003's home page lists KGF-MRP", "KGF-MRP" in body, url[:120])
shown, st, url, body = go(b2, ERP + "/kgarden-open?app=MRP")
R.check("k1003 (ทีมผลิต, MRP planner) opens the tile: KGF-MRP without a second password",
        not shown and st == 200 and url.startswith(MRP + "/"), f"{shown} {st} {url[:120]} {body[:150]}")
exists, superuser, usable, groups = mrp_user("k1003")
R.check("k1003 is a planner (group KGF-MRP ผู้วางแผน), not a superuser, no KGF-MRP password",
        exists and not superuser and not usable and groups == "KGF-MRP ผู้วางแผน", (exists, superuser, usable, groups))
R.check("k1003 can read the plan's items", app_page(b2) == 200)
st, _, _ = call(b2, MRP + "/data/common/user/")
R.check("k1003 (planner) may not open the user admin", st in (302, 403), st)

# 3. single sign-on: signed in on the K Garden home page -> KGF-MRP without a second password
b3 = browser()
go(b3, HOME, user="t0009")
shown, st, url, body = go(b3, MRP + "/kgf/sso/login/")
R.check("after the home page, KGF-MRP opens without the password form", not shown and st == 200 and url.startswith(MRP),
        f"{shown} {st} {url[:120]}")
shown, st, url, body = go(b3, HOME)
R.check("t0009's home page lists KGF-MRP", "KGF-MRP" in body, url[:120])
R.check("signing in again elsewhere keeps t0009's first session", app_page(b) == 200)

# 4. team gate: construction team may not open KGF-MRP
b4 = browser()
shown, st, url, body = go(b4, MRP + "/kgf/sso/login/", user="k1004")
R.check("k1004 (ทีมก่อสร้าง) refused by the team gate", DENIED in body and not url.startswith(MRP), url[:120])
R.check("no KGF-MRP user made for k1004", not mrp_user("k1004")[0])

# 5. a callback with a foreign state is not accepted
b5 = browser()
call(b5, MRP + "/kgf/sso/login/")
st, loc, _ = call(b5, CALLBACK + "?state=forged&code=x")
R.check("callback with another state: back to the start, not signed in", st == 302 and loc.endswith("/kgf/sso/login/"), loc)

# 6. password sign-in only for the local accounts; the bridge's API account still works
b6 = browser()
st, _, body = call(b6, MRP + "/data/login/?local=1")
R.check("/data/login/?local=1 still serves frePPLe's own sign-in page (admin)", st == 200)
st, _, body = call(b6, MRP + "/data/login/", {"username": "t0009", "password": "anything"},
                   headers={"X-Requested-With": "XMLHttpRequest"})
R.check("password sign-in for an employee code is refused (403, go to Keycloak)", st == 403 and "kgf/sso/login" in body, f"{st} {body[:120]}")
tok = base64.b64encode(f"t0009:anything".encode()).decode()
st, _, _ = call(browser(), MRP + "/api/input/item/?format=json", headers={"Authorization": "Basic " + tok})
R.check("API basic auth with an employee code refused", st in (401, 403), st)
tok = base64.b64encode(f"{os.environ['MRP_USER']}:{os.environ['MRP_PASSWORD']}".encode()).decode()
st, _, _ = call(browser(), MRP + "/api/input/item/?format=json", headers={"Authorization": "Basic " + tok})
R.check("the bridge's API account (erpnext.bridge) still works", st == 200, st)

# 7. sign-out ends the Keycloak session: frePPLe's own menu (form POST /data/logout/) and /kgf/sso/logout/
call(b2, MRP + "/")
st, loc, _ = call(b2, MRP + "/data/logout/", {"csrfmiddlewaretoken": common.cookie(b2, "csrftoken")},
                  headers={"Referer": MRP + "/"})
R.check("frePPLe's sign-out (menu) goes to Keycloak's logout with the ID token",
        st == 302 and loc.startswith(KC + "/protocol/openid-connect/logout") and "id_token_hint=" in loc, f"{st} {loc[:150]}")
call(b2, loc)
shown, st, url, _ = go(b2, MRP + "/")
R.check("after the menu sign-out, KGF-MRP asks for the password again", shown, url[:120])
st, loc, _ = call(b, MRP + "/kgf/sso/logout/")
R.check("sign-out sends the browser to Keycloak's logout with the ID token",
        loc.startswith(KC + "/protocol/openid-connect/logout") and "id_token_hint=" in loc, loc[:150])
call(b, loc)
shown, st, url, _ = go(b, MRP + "/kgf/sso/login/")
R.check("after sign-out, KGF-MRP asks for the password again", shown, url[:120])

# 8. Keycloak back-channel logout: ending the Keycloak session elsewhere ends the KGF-MRP session
b7 = browser()
go(b7, MRP + "/kgf/sso/login/", user="t0009")
before = app_page(b7)
confirm_keycloak_logout(b7, KC + "/protocol/openid-connect/logout")
time.sleep(31)  # sessions look up ended Keycloak sessions every 30 s
st, loc, _ = call(b7, MRP + "/api/input/item/?format=json", headers={"Accept": "application/json"})
R.check("Keycloak session ended -> KGF-MRP session ended too (back-channel)", before == 200 and st in (302, 401, 403),
        f"{before} -> {st} {loc}")

R.done()
