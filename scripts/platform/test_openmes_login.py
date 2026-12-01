#!/usr/bin/env python3
"""OpenMES sign-in through Keycloak (poc/openmes patches 0001 + 0002) on ServerKG, through the 8026 tunnel.
OpenMES throttles /login to 10 a minute per address: wait a minute between runs."""
import json
import os
import pathlib
import secrets
import sys
import urllib.parse

from common import DENIED, OM, Results, browser, call, cookie, go, inertia_props, load_env

load_env("test.env")
R = Results("OpenMES sign-in")


def admin_token():
    st, _, body = call(browser(), OM + "/api/auth/login", headers={"Accept": "application/json"},
                       json_body={"username": "admin", "password": os.environ["OPENMES_ADMIN_PASSWORD"]})
    return json.loads(body)["data"]["token"] if st == 200 else None


def api(tok, method, path, body=None):
    st, _, raw = call(browser(), OM + "/api/v1" + path, headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"},
                      method=method, json_body=body)
    try:
        return st, json.loads(raw) if raw else None
    except ValueError:
        return st, raw


# 0. PIN first: Laravel counts /login and /login/pin together per address, and the PIN route allows only 5 a minute
b = browser()
call(b, OM + "/login?local=1")
st, loc, _ = call(b, OM + "/login/pin", {"username": "t0002", "pin": "1234"}, {"X-XSRF-TOKEN": cookie(b, "XSRF-TOKEN")}, "POST")
R.check("PIN sign-in refused for t0002", st in (302, 303, 422) and "/operator" not in loc, f"{st} {loc}")

# 1. /login goes straight to Keycloak
b = browser()
st, loc, _ = call(b, OM + "/login")
R.check("/login goes to the Keycloak sign-in", "/login/keycloak" in loc, f"{st} {loc}")
st, loc, _ = call(b, OM + "/login/keycloak")
q = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
R.check("auth request: client openmes, state, nonce, no forced password (one K Garden sign-in)",
        q.get("client_id") == ["openmes"] and q.get("state") and q.get("nonce") and "prompt" not in q, loc[:150])

# 2. no account -> Thai refusal; with an account -> signed in, new session, Thai, operator screen
tok = admin_token()
R.check("admin password sign-in works (allow-listed)", bool(tok))
st, users = api(tok, "GET", "/users?per_page=500")
t2 = next((u for u in users.get("data", []) if u["username"].lower() == "t0002"), None)
if t2:
    api(tok, "DELETE", f"/users/{t2['id']}")
shown, st, url, body = go(browser(), OM + "/login", "t0002")
R.check("t0002 without an OpenMES account: Thai refusal page (403)", st == 403 and "ยังไม่มีบัญชีในระบบผลิต" in body, f"{st} {url}")
st, r = api(tok, "POST", "/users", {"name": "Test Production", "username": "t0002", "email": "t0002.openmes@kgarden.test",
                                     "password": "Kg" + secrets.token_hex(8) + "!", "role": "Operator", "account_type": "user"})
R.check("OpenMES account t0002 (Operator) created", st in (200, 201), f"{st} {str(r)[:150]}")
# lines the way the access sync gives them (sync/access_sync.py OpenMes.join_lines): without one, nothing to do
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "sync"))
os.environ.setdefault("OPENMES_URL", OM)
import access_sync   # noqa: E402
om = access_sync.OpenMes()
joined = om.join_lines(om.users()["t0002"]["id"], [l["id"] for l in om.lines()])
R.check("access sync puts t0002 on the production line(s)", bool(joined), joined)
b = browser()
call(b, OM + "/login")
before = {c.name: c.value for c in b[1]}
shown, st, url, body = go(b, OM + "/admin/dashboard", "t0002")   # a tab left on an admin page
after = {c.name: c.value for c in b[1]}
R.check("t0002 signs in; a remembered admin page is dropped -> operator screen", shown and st == 200 and "/operator" in url, f"{st} {url}")
R.check("the operator lands on the line's work order queue", "/operator/queue" in url and (inertia_props(body).get("line") or {}).get("code") == "POST-LINE", url)
sess = [k for k in after if "session" in k.lower()]
R.check("session id rotated at sign-in", sess and before.get(sess[0]) != after.get(sess[0]), sess)
props = inertia_props(body)
R.check("UI language is Thai", props.get("locale") == "th" and "th" in (props.get("locales") or {}), props.get("locale"))
st, _, body = call(b, OM + "/admin/dashboard")
R.check("the admin page itself still refuses an operator (403, Thai)", st == 403 and inertia_props(body).get("locale") == "th", st)

# 3. sign-out ends the Keycloak session
st, loc, _ = call(b, OM + "/logout", {}, {"X-XSRF-TOKEN": cookie(b, "XSRF-TOKEN")}, "POST")
R.check("sign-out goes to Keycloak end-session with id_token_hint", "/protocol/openid-connect/logout" in loc and "id_token_hint=" in loc, f"{st} {loc[:120]}")
st, loc2, _ = call(b, loc)
R.check("Keycloak returns to OpenMES /login", st in (302, 303) and loc2.startswith(OM + "/login"), f"{st} {loc2[:120]}")
shown, st, url, body = go(b, OM + "/login")
R.check("next sign-in in this browser asks for the password", shown, f"{st} {url}")

# 4. another team is refused by the gate; password / PIN only for the allow-list
shown, st, url, body = go(browser(), OM + "/login", "t0001")
R.check("t0001 (warehouse) refused by Keycloak's team gate", st in (401, 403) and DENIED in body, f"{st} {url}")
b = browser()
call(b, OM + "/login?local=1")
st, loc, _ = call(b, OM + "/login", {"username": "t0002", "password": "whatever"}, {"X-XSRF-TOKEN": cookie(b, "XSRF-TOKEN")}, "POST")
errs = inertia_props(call(b, OM + "/login?local=1")[2]).get("errors", {})
R.check("password sign-in refused for t0002, Thai message", st in (302, 303) and "รหัสพนักงาน" in json.dumps(errs, ensure_ascii=False), f"{st} {errs}")
R.done()
