#!/usr/bin/env python3
"""OpenBoxes sign-in through Keycloak (poc/openboxes patches 0001 + 0002), dev Mac test stack."""
import os
import urllib.parse

from common import OB, Results, browser, call, cookie, go, load_env

load_env("test.env")
R = Results("OpenBoxes sign-in")

# 1. the sign-in goes to Keycloak with state + nonce
b = browser()
st, loc, _ = call(b, OB + "/auth/login")
q = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
R.check("/auth/login goes to Keycloak (client openboxes)", "/protocol/openid-connect/auth" in loc and q.get("client_id") == ["openboxes"], loc[:120])
R.check("auth request has state + nonce", bool(q.get("state")) and bool(q.get("nonce")))

# 2. t0001 (OpenBoxes account t0001) signs in; new session id
b = browser()
call(b, OB + "/auth/login")
before = cookie(b, "JSESSIONID")
shown, st, url, body = go(b, OB + "/auth/login", "t0001")
R.check("t0001 signs in through Keycloak", shown and st == 200 and "/auth/login" not in url, f"{st} {url}")
R.check("session id rotated at sign-in", cookie(b, "JSESSIONID") not in ("", before))

# 3. sign-out ends the Keycloak session and the next sign-in asks for the password
st, loc, _ = call(b, OB + "/auth/logout")
R.check("sign-out goes to Keycloak end-session with id_token_hint", "/protocol/openid-connect/logout" in loc and "id_token_hint=" in loc, loc[:120])
shown, st, url, body = go(b, loc)
R.check("after sign-out the Keycloak form is shown again (prompt=login)", shown, f"{st} {url}")
st, loc, _ = call(b, OB + "/dashboard/index")
R.check("dashboard needs a sign-in after sign-out", st in (301, 302, 303) and "auth/login" in loc, f"{st} {loc}")

# 4. refusals
shown, st, url, body = go(browser(), OB + "/auth/login", "t0005")
R.check("unverified Keycloak email is refused (no match by email)", st in (401, 403) and "password" not in body.lower(), f"{st} {url}")
shown, st, url, body = go(browser(), OB + "/auth/login", "t0003")
R.check("person without an OpenBoxes account is refused", st in (401, 403), f"{st} {url}")

# 5. password sign-in only for the allow-list (admin, bridge account)
b = browser()
call(b, OB + "/auth/login?local=1")
call(b, OB + "/auth/handleLogin", {"username": "t0001", "password": os.environ["T_PW"]}, method="POST")
st, loc, _ = call(b, OB + "/dashboard/index")
R.check("password form refused for t0001", st in (301, 302, 303) and "auth/login" in loc, f"{st} {loc}")
b = browser()
call(b, OB + "/auth/login?local=1")
call(b, OB + "/auth/handleLogin", {"username": "admin", "password": os.environ["OB_ADMIN_PW"]}, method="POST")
st, loc, _ = call(b, OB + "/dashboard/index")
R.check("password form works for admin (allow-listed)", st == 200 or "chooseLocation" in loc, f"{st} {loc}")
st, _, _ = call(browser(), OB + "/api/login", headers={"Accept": "application/json"}, json_body={"username": "t0001", "password": os.environ["T_PW"]})
R.check("/api/login t0001 -> 401", st == 401, st)
st, _, _ = call(browser(), OB + "/api/login", headers={"Accept": "application/json"}, json_body={"username": "admin", "password": os.environ["OB_ADMIN_PW"]})
R.check("/api/login admin -> 200", st == 200, st)

# 6. no sign-up
st, loc, body = call(browser(), OB + "/auth/signup")
R.check("sign-up page refused", st != 200 or "signup" not in body.lower(), st)
R.done()
