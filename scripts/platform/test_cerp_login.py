#!/usr/bin/env python3
"""ConstructionERP (the copy on ServerKG, http://localhost:8027) signs in through the one K Garden Keycloak:
employee code match, role and project from the User form (through the access sync and Keycloak claims), state +
nonce, no second password prompt, team gate, password sign-in only for the sync account, sign-out ends Keycloak.
Needs k1004 (ทีมก่อสร้าง, purchaser) synced by sync/access_sync.py and KC_CERP_TEST_PASSWORD in test.env."""
import json
import os
import urllib.parse
import uuid

from common import CE, DENIED, Results, browser, call, confirm_keycloak_logout, go, load_env

load_env("test.env", "sync.env")
R = Results("ConstructionERP sign-in (copy)")
CALLBACK = CE + "/auth/oidc/callback"

st, _, raw = call(browser(), CE + "/api/v1/users/auth/oidc/config/")
cfg = json.loads(raw)
R.check("config: K Garden mode, Keycloak addresses for the browser, no forced password",
        cfg.get("kgarden") and cfg.get("prompt") == "" and cfg.get("client_id") == "constructionerp"
        and cfg.get("authorization_endpoint", "").startswith("http://kc.localhost:8020/realms/kgarden/"), cfg)


def auth_url(state, nonce):
    q = {"client_id": cfg["client_id"], "response_type": "code", "scope": cfg["scopes"], "redirect_uri": CALLBACK,
         "state": state, "nonce": nonce, "ui_locales": "th"}
    return cfg["authorization_endpoint"] + "?" + urllib.parse.urlencode(q)


def sign_in(b, user, state, nonce):
    """Keycloak as the browser does it; returns (form shown, final URL, its query)."""
    shown, st, url, body = go(b, auth_url(state, nonce), user=user, stop_at=CALLBACK)
    return shown, url, body, urllib.parse.parse_qs(urllib.parse.urlparse(url).query)


def callback(code, nonce):
    st, _, raw = call(browser(), CE + "/api/v1/users/auth/oidc/callback/",
                      json_body={"code": code, "nonce": nonce, "redirect_uri": CALLBACK})
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw


# 1. k1004 signs in
b = browser()
state, nonce = str(uuid.uuid4()), str(uuid.uuid4())
shown, url, body, q = sign_in(b, "k1004", state, nonce)
R.check("Keycloak sign-in form, then back to ConstructionERP with a code and our state",
        shown and url.startswith(CALLBACK) and q.get("state") == [state] and q.get("code"), url[:200])
code = (q.get("code") or [""])[0]
st, tok = callback(code, nonce)
R.check("callback: ConstructionERP tokens plus the id_token for sign-out",
        st == 200 and tok.get("access_token") and tok.get("id_token"), f"{st} {str(tok)[:200]}")
access = tok.get("access_token", "") if isinstance(tok, dict) else ""
st, _, raw = call(browser(), CE + "/api/v1/users/me/", headers={"Authorization": f"Bearer {access}"})
me = json.loads(raw) if st == 200 else {}
R.check("signed in as employee K1004, role editor (purchaser on the User form)",
        me.get("employee_code") == "K1004" and me.get("role") == "editor", f"{st} {raw[:200]}")
st, _, raw = call(browser(), CE + "/api/v1/projects/?limit=5", headers={"Authorization": f"Bearer {access}"})
R.check("straight into the app: no 'set your own password' step (project list answers)", st == 200, f"{st} {raw[:150]}")
st, _ = callback(code, nonce)
R.check("the same code cannot be used twice", st == 401, st)

# 2. a second sign-in in the same browser: no password prompt (one K Garden sign-in), nonce must match
state2, nonce2 = str(uuid.uuid4()), str(uuid.uuid4())
shown2, url2, _, q2 = sign_in(b, "k1004", state2, nonce2)
R.check("already signed in to K Garden: no second password prompt", not shown2 and q2.get("code"), url2[:200])
st, _ = callback((q2.get("code") or [""])[0], "not-the-nonce")
R.check("an answer for another sign-in (wrong nonce) is refused", st == 401, st)

# 3. sign-out ends the Keycloak session and comes back to /login
logout = cfg["end_session_endpoint"] + "?" + urllib.parse.urlencode(
    {"id_token_hint": tok.get("id_token", ""), "post_logout_redirect_uri": CE + "/login"})
st, loc = confirm_keycloak_logout(b, logout)
R.check("sign-out ends Keycloak and returns to ConstructionERP /login", st in (302, 303) and loc == CE + "/login", f"{st} {loc}")
shown3, _, _, _ = sign_in(b, None, str(uuid.uuid4()), str(uuid.uuid4()))
R.check("after sign-out the K Garden sign-in form is shown again", shown3)

# 4. other teams are refused at Keycloak; password sign-in only for the sync account
_, _, body4, q4 = sign_in(browser(), "t0002", str(uuid.uuid4()), str(uuid.uuid4()))
R.check("production team (t0002) refused by the team gate, in Thai", DENIED in body4 and not q4.get("code"), body4[:120])
st, _, raw = call(browser(), CE + "/api/v1/users/auth/login/", json_body={"email": "K1004", "password": os.environ["KC_CERP_TEST_PASSWORD"]})
R.check("password sign-in refused for a K Garden person", st in (401, 403), f"{st} {raw[:150]}")
st, _, raw = call(browser(), CE + "/api/v1/users/auth/login/", json_body={"email": os.environ.get("CERP_SYNC_CODE", "KGSYNC"),
                                                                          "password": os.environ["CERP_SYNC_PASSWORD"]})
R.check("password sign-in still works for the sync account (KGARDEN_LOCAL_LOGIN)", st == 200, st)
R.done()
