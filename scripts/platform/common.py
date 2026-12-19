"""Shared helpers for the K Garden platform tests (dev Mac stack + ServerKG through the tunnels).

Secrets are never in this repository: they are read from ~/.config/kgarden/test.env and bridge.env (mode 600),
which scripts/platform/README.md says how to make. Nothing here prints a secret.
"""

import html
import http.cookiejar
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

CONFIG = pathlib.Path(os.environ.get("KG_CONFIG_DIR", pathlib.Path.home() / ".config" / "kgarden"))
STATE = pathlib.Path(os.environ.get("KG_STATE_DIR", pathlib.Path.home() / ".local" / "state" / "kgarden"))

ERP = os.environ.get("KG_ERPNEXT", "http://erp.localhost:8000")
HOME = ERP + "/kgarden-apps"
KC = os.environ.get("KG_KEYCLOAK", "http://kc.localhost:8020/realms/kgarden")
OB = os.environ.get("KG_OPENBOXES", "http://localhost:8022/openboxes")
OM = os.environ.get("KG_OPENMES", "http://localhost:8026")
CE = os.environ.get("KG_CERP", "http://localhost:8027")   # ConstructionERP copy on ServerKG (ssh -L 8027)
DENIED = "รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้"   # the Keycloak team gate's message


def load_env(*names):
    """Load KEY=VALUE files from the config dir into os.environ (quotes stripped). Missing file -> exit with help."""
    for name in names:
        path = CONFIG / name
        if not path.exists():
            sys.exit(f"missing {path}: see scripts/platform/README.md")
        for line in path.read_text().splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


def passwords():
    return {"t0001": os.environ["T_PW"], "t0003": os.environ["T_PW"], "t0005": os.environ["T_PW"],
            "t0002": os.environ["KC_TEST_USER_PASSWORD"], "k1004": os.environ.get("KC_CERP_TEST_PASSWORD", ""),
            "t0009": os.environ.get("KC_ADMIN_TEST_PASSWORD", ""),
            "t0006": os.environ.get("KC_SALES_TEST_PASSWORD", "")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def browser():
    """One browser: a cookie jar, redirects not followed (the tests follow them)."""
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect), jar


def call(b, url, data=None, headers=None, method=None, json_body=None):
    op, jar = b
    h = dict(headers or {})
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        h["Content-Type"] = "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    try:
        r = op.open(urllib.request.Request(url, body, h, method=method), timeout=60)
    except urllib.error.HTTPError as e:
        r = e
    for c in jar:
        c.secure = False   # http://*.localhost test stacks
    return r.getcode(), r.headers.get("Location", ""), r.read().decode("utf-8", "replace")


def cookie(b, name):
    return next((urllib.parse.unquote(c.value) for c in b[1] if c.name == name), "")


def go(b, url, user=None, stop_at=None):
    """Follow redirects like a browser. On the Keycloak sign-in form, sign in as `user` (or stop there).
    `stop_at`: do not follow a redirect into this URL prefix (the app), return it as the final URL.
    Returns (form_shown, status, final_url, body)."""
    shown, st, body = False, None, ""
    pw = passwords() if user else {}
    for _ in range(15):
        st, loc, body = call(b, url)
        if st in (301, 302, 303, 307) and loc:
            if "#" in loc and "access_token=" in loc:
                return shown, st, loc, body
            url = urllib.parse.urljoin(url, loc)
            if stop_at and url.startswith(stop_at):
                return shown, st, url, body
            continue
        if st == 200 and "kc-form-login" in body:
            shown = True
            if user is None:
                return shown, st, url, body
            m = re.search(r'id="kc-form-login"[^>]*action="([^"]+)"', body)
            st, loc, body = call(b, html.unescape(m.group(1)), {"username": user, "password": pw[user], "credentialId": ""})
            if st in (301, 302, 303) and loc:
                url = urllib.parse.urljoin(url, loc)
                if stop_at and url.startswith(stop_at):
                    return shown, st, url, body
                continue
        return shown, st, url, body
    return shown, st, url, body


def confirm_keycloak_logout(b, url):
    """Keycloak's 'log out?' page (no id_token_hint) -> press the button. Returns (status, Location)."""
    st, loc, body = call(b, url)
    if st == 200 and "confirmLogout" in body:
        m = re.search(r'<form[^>]*action="([^"]+)"', body)
        fields = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', body))
        fields.setdefault("confirmLogout", "")
        st, loc, body = call(b, urllib.parse.urljoin(url, html.unescape(m.group(1))), fields)
    return st, loc


def inertia_props(body):
    m = re.search(r'<script data-page="app" type="application/json">(.*?)</script>', body, re.S)
    return json.loads(m.group(1)).get("props", {}) if m else {}


class Results:
    def __init__(self, title):
        self.title, self.ok = title, []
        print(f"== {title}")

    def check(self, name, ok, detail=""):
        self.ok.append(bool(ok))
        print(("PASS " if ok else "FAIL ") + name + (f"  [{str(detail)[:250]}]" if not ok else ""))

    def done(self):
        print(f"{sum(self.ok)}/{len(self.ok)} passed\n")
        sys.exit(0 if all(self.ok) else 1)
