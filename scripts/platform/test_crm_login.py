#!/usr/bin/env python3
"""KGF-CRM (http://localhost:8031, poc/crm patch 0003) signs in through the one K Garden Keycloak: straight to the
Keycloak form, employee code match, account made at first sign-in from the claims (t0009 = super admin), no second
password after the K Garden home page, team gate, state checked, password sign-in only for KGF_LOCAL_LOGIN_USERS,
sign-out ends Keycloak, Keycloak's back-channel logout ends the KGF-CRM session.
Needs t0009 (ผู้ดูแลระบบ), k1004 (ทีมก่อสร้าง) and t0006 (ทีมขาย, setup_local.py + access_sync) in Keycloak,\nand their passwords in test.env."""
import os
import re
import subprocess
import urllib.parse

from common import DENIED, HOME, KC, Results, browser, call, confirm_keycloak_logout, go

from common import load_env

load_env("test.env")
CRM = os.environ.get("KG_CRM", "http://localhost:8031")
CALLBACK = CRM + "/kgf/sso/callback/"
R = Results("KGF-CRM sign-in")


def crm_user(code):
    """(exists, is_superuser, has_usable_password) of a KGF-CRM user, read in its container."""
    out = subprocess.run(
        ["docker", "exec", "kg-crmtest-web-1", "python", "manage.py", "shell", "-c",
         "from django.contrib.auth import get_user_model as g; u=g().objects.filter(username='%s').first();"
         "print('U', bool(u), bool(u and u.is_superuser), bool(u and u.has_usable_password()))" % code],
        capture_output=True, text=True, timeout=120).stdout
    m = re.search(r"U (\w+) (\w+) (\w+)", out)
    return tuple(x == "True" for x in m.groups()) if m else (False, False, False)


# 1. a guest goes straight to Keycloak, signs in, lands in KGF-CRM
b = browser()
st, loc, _ = call(b, CRM + "/login/")
R.check("/login/ goes to the K Garden sign-in, not a KGF-CRM password form", st == 302 and loc.endswith("/kgf/sso/login/"), loc)
st, loc, _ = call(b, CRM + "/kgf/sso/login/")
q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
R.check("Keycloak request: client crm, state, nonce, PKCE S256",
        loc.startswith(KC + "/protocol/openid-connect/auth") and q.get("client_id") == ["crm"] and q.get("state")
        and q.get("nonce") and q.get("code_challenge_method") == ["S256"], loc[:200])
shown, st, url, body = go(b, CRM + "/", user="t0009")
R.check("t0009 signs in once and lands on the KGF-CRM dashboard",
        shown and st == 200 and url.startswith(CRM + "/") and "KGF-CRM" in body, f"{st} {url[:120]}")
st, loc, _ = call(b, CRM + "/crm/accounts/accounts-view/?section=people")
R.check("signed in: accounts page opens", st == 200, f"{st} {loc}")
exists, superuser, usable = crm_user("t0009")
R.check("KGF-CRM user t0009 made from the claims: super admin, no KGF-CRM password", exists and superuser and not usable,
        (exists, superuser, usable))

# 2. single sign-on: signed in on the K Garden home page -> KGF-CRM without a second password
b2 = browser()
go(b2, HOME, user="t0009")
shown, st, url, body = go(b2, CRM + "/")
R.check("after the home page, KGF-CRM opens without the password form", not shown and st == 200 and "KGF-CRM" in body,
        f"{shown} {st} {url[:120]}")

# 3. team gate: construction team may not open KGF-CRM
b3 = browser()
shown, st, url, body = go(b3, CRM + "/", user="k1004")
R.check("k1004 (ทีมก่อสร้าง) refused by the team gate", DENIED in body and not url.startswith(CRM), url[:120])
R.check("no KGF-CRM user made for k1004", not crm_user("k1004")[0])

# 4. a callback with a foreign state is not accepted
b4 = browser()
call(b4, CRM + "/kgf/sso/login/")
st, loc, _ = call(b4, CALLBACK + "?state=forged&code=x")
R.check("callback with another state: back to the start, not signed in", st == 302 and loc.endswith("/kgf/sso/login/"), loc)

# 5. password sign-in only for the local accounts
b5 = browser()
st, _, body = call(b5, CRM + "/login/?local=1")
R.check("/login/?local=1 still shows the password form (admin)", st == 200 and "password" in body.lower())
st, loc, _ = call(b5, CRM + "/login/", {"username": "t0009", "password": "anything"})
R.check("password sign-in for an employee code is turned away to Keycloak", st == 302 and "/kgf/sso/login/" in loc, loc)
st, _, body = call(b5, CRM + "/api/core/token/", json_body={"username": "t0009", "password": "anything"})
R.check("API token by password refused for an employee code", st == 403, f"{st} {body[:120]}")

# 6. sign-out ends the Keycloak session
st, _, body = call(b, CRM + "/logout/")
m = re.search(r'url=([^"]+)"', body)
target = urllib.parse.unquote(m.group(1).replace("&amp;", "&")) if m else ""
R.check("sign-out page sends the browser to Keycloak's logout with the ID token",
        target.startswith(KC + "/protocol/openid-connect/logout") and "id_token_hint=" in target, target[:150])
st, loc, _ = call(b, m.group(1).replace("&amp;", "&") if m else KC)
shown, st, url, _ = go(b, CRM + "/")
R.check("after sign-out, KGF-CRM asks for the password again", shown, url[:120])

# 7. Keycloak back-channel logout: ending the Keycloak session elsewhere ends the KGF-CRM session
b6 = browser()
go(b6, CRM + "/", user="t0009")
st, _, _ = call(b6, CRM + "/crm/accounts/accounts-view/?section=people")
before = st
confirm_keycloak_logout(b6, KC + "/protocol/openid-connect/logout")
st, loc, _ = call(b6, CRM + "/crm/accounts/accounts-view/?section=people")
R.check("Keycloak session ended -> KGF-CRM session ended too (back-channel)", before == 200 and st == 302 and "login" in loc,
        f"{before} -> {st} {loc}")

# 8. sales team: t0006 (ทีมขาย, CRM role sales on the User form, synced by access_sync) -> Sales Representative
b7 = browser()
shown, st, url, body = go(b7, CRM + "/", user="t0006")
R.check("t0006 (ทีมขาย) passes the team gate and lands in KGF-CRM", shown and st == 200 and url.startswith(CRM + "/"), f"{st} {url[:120]}")
st, _, _ = call(b7, CRM + "/crm/opportunities/opportunities-view/?section=sales")
R.check("t0006 opens the deal pipeline", st == 200, st)
out = subprocess.run(
    ["docker", "exec", "kg-crmtest-web-1", "python", "manage.py", "shell", "-c",
     "from django.contrib.auth import get_user_model as g; u=g().objects.get(username='t0006');"
     "print('R', u.is_superuser, ' '.join((u.role.role_name if u.role else '-').split()), u.has_usable_password())"],
    capture_output=True, text=True, timeout=120).stdout
R.check("t0006 is a Sales Representative, not an admin, with no KGF-CRM password",
        "R False Sales Representative False" in out, out[-200:])
shown, st, url, body = go(browser(), HOME, user="t0006")
R.check("t0006's home page lists KGF-CRM", "KGF-CRM" in body, url[:120])

R.done()
