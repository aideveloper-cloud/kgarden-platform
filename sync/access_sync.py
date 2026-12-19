"""K Garden access sync: ERPNext people -> Keycloak accounts and team groups -> app accounts.

ERPNext owns people (User with kg_employee_code and kg_team). Keycloak owns sign-in and which
apps a team may open. This job makes Keycloak follow ERPNext, then makes sure every person
whose team uses OpenBoxes has an OpenBoxes account to sign in to (matched by employee code).

  * Keycloak user = employee code (lower case), email, names, enabled = ERPNext enabled.
    New people get a temporary password (must be changed at first sign-in), written to
    --password-file (mode 600) for HR to hand out; it is never printed.
  * Team group = kg_team; the person is taken out of the other team groups this job manages.
    People without a team are not synced: no team, no access.
  * Only Keycloak users this job created (attribute kg_source=erpnext) are changed or disabled;
    accounts made by hand in Keycloak are left alone.
  * OpenBoxes: created through its own user form (no API for users), with a random password
    nobody knows (sign-in goes through Keycloak), active = enabled.

Idempotent; --dry-run prints the plan only. Python 3.9+, standard library only.
Settings come from the environment, see sync/README.md.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

TEAMS = ["ทีมบัญชี", "ทีมก่อสร้าง", "ทีมคลัง", "ทีมผลิต", "ผู้ดูแลระบบ", "ทีมขาย"]
# KG App code (ERPNext) -> Keycloak client. Each client's protocol mappers turn the person's
# kg_<client>_* attributes into the kg_role / kg_scopes / kg_scope_refs claims (setup-teams.sh).
APP_CLIENTS = {"ERPNEXT": "erpnext", "CERP": "constructionerp", "OPENBOXES": "openboxes", "OPENMES": "openmes",
               "CRM": "crm",  # KGF-CRM: account made at its first sign-in from these claims (poc/crm)
               "MRP": "mrp",  # KGF-MRP (frePPLe): likewise (poc/mrp patch 0002)
               "HR": "hrm"}  # KGF-HR: signs in existing employees only; admin -> superuser (poc/hrm patch 0003)
# KG role -> OpenMES role (production moved from Carbon to OpenMES on 2026-11-30)
OPENMES_ROLES = {"operator": "Operator", "supervisor": "Supervisor", "admin": "Admin", "superadmin": "Admin"}
# KG role -> OpenBoxes role (ids seeded by OpenBoxes: 1 Admin, 2 Manager, 3 Browser, 4 Assistant)
OPENBOXES_ROLES = {"operator": "4", "supervisor": "2", "admin": "1", "superadmin": "1"}
# Teams whose people need an OpenBoxes / OpenMES account (same as their Keycloak group roles).
OPENBOXES_TEAMS = {"ทีมคลัง", "ผู้ดูแลระบบ"}
OPENMES_TEAMS = {"ทีมผลิต", "ผู้ดูแลระบบ"}
CERP_TEAMS = {"ทีมก่อสร้าง", "ผู้ดูแลระบบ"}
# KG role (ERPNext User form, app CERP) -> ConstructionERP role; same map as ConstructionERP's own kgarden_access.
CERP_ROLES = {"superadmin": "admin", "admin": "admin", "project_manager": "manager", "approver": "manager",
              "accountant": "editor", "purchaser": "editor", "viewer": "viewer"}
SOURCE = "erpnext"


# ---------------------------------------------------------------- model + plan (pure, tested)

@dataclass
class Person:
    code: str          # employee code, lower case = Keycloak username
    email: str
    first_name: str
    last_name: str
    enabled: bool
    team: str          # one of TEAMS
    access: dict = field(default_factory=dict)   # KG App code -> {role, scopes, scope_doctype, scope_refs}
    superadmin: bool = False


@dataclass
class Plan:
    create: list = field(default_factory=list)        # Person
    update: list = field(default_factory=list)        # (kc_id, Person, {field: new})
    disable: list = field(default_factory=list)       # (kc_id, username)
    join: list = field(default_factory=list)          # (username, team)
    leave: list = field(default_factory=list)         # (username, team)
    skipped: list = field(default_factory=list)       # (who, why)


def people_from_erpnext(rows: list) -> tuple:
    """ERPNext User rows -> (people, skipped). Needs an employee code and an email."""
    people, skipped, seen = [], [], set()
    for r in rows:
        code = (r.get("kg_employee_code") or "").strip().lower()
        if not code:
            continue
        if not re.fullmatch(r"[a-z0-9._-]{2,64}", code):
            skipped.append((r.get("name"), f"employee code {code!r} is not a valid username"))
            continue
        if code in seen:
            skipped.append((r.get("name"), f"employee code {code} used twice"))
            continue
        seen.add(code)
        team = r.get("kg_team") or ""
        if not team:
            continue   # no team = no access: such people are not synced (a managed account is disabled)
        if team not in TEAMS:
            skipped.append((r.get("name"), f"unknown team {team!r}"))
            continue
        people.append(Person(code, (r.get("name") or "").lower(), r.get("first_name") or "",
                             r.get("last_name") or "", bool(r.get("enabled")), team,
                             r.get("access") or {}, bool(r.get("kg_superadmin"))))
    return people, skipped


def kc_attributes(p: Person) -> dict:
    """The kg_* attributes Keycloak should hold for a person (besides kg_source)."""
    attrs = {"kg_superadmin": ["true" if p.superadmin else "false"]}
    for app, a in sorted(p.access.items()):
        client = APP_CLIENTS.get(app)
        if not client:
            continue
        attrs[f"kg_{client}_role"] = [a["role"]] if a.get("role") else []
        attrs[f"kg_{client}_scopes"] = sorted(a.get("scopes") or [])
        attrs[f"kg_{client}_scope_doctype"] = [a["scope_doctype"]] if a.get("scope_doctype") else []
        refs = a.get("scope_refs") or {}
        attrs[f"kg_{client}_scope_refs"] = [json.dumps(refs, sort_keys=True, ensure_ascii=False)] if refs else []
    return {k: v for k, v in attrs.items() if v}


def attribute_diff(current: dict, wanted: dict) -> dict:
    """New full attribute map if the kg_* attributes differ (other attributes are kept), else {}."""
    cur = {k: sorted(v) for k, v in (current or {}).items() if k.startswith("kg_") and k != "kg_source"}
    want = {k: sorted(v) for k, v in wanted.items()}
    if cur == want:
        return {}
    keep = {k: v for k, v in (current or {}).items() if not (k.startswith("kg_") and k != "kg_source")}
    return {**keep, **wanted}


def plan_keycloak(people: list, kc_users: list, members: dict) -> Plan:
    """kc_users: Keycloak users (dicts); members: team -> set of usernames."""
    plan = Plan()
    by_name = {u["username"]: u for u in kc_users}
    email_owner = {(u.get("email") or "").lower(): u["username"] for u in kc_users if u.get("email")}
    wanted = {p.code for p in people}
    for p in people:
        u = by_name.get(p.code)
        other = email_owner.get(p.email) if p.email else None
        if other and other != p.code:
            plan.skipped.append((p.code, f"email {p.email} already belongs to Keycloak account {other}"))
            continue
        if u is None:
            plan.create.append(p)
        elif (u.get("attributes") or {}).get("kg_source") != [SOURCE]:
            plan.skipped.append((p.code, "Keycloak account was made by hand; not managed"))
            continue
        else:
            want = {"email": p.email, "firstName": p.first_name, "lastName": p.last_name, "enabled": p.enabled}
            diff = {k: v for k, v in want.items() if (u.get(k) or ("" if k != "enabled" else False)) != v}
            attrs = attribute_diff(u.get("attributes") or {}, kc_attributes(p))
            if attrs:
                diff["attributes"] = attrs
            if diff:
                plan.update.append((u["id"], p, diff))
        for team in TEAMS:
            inside = p.code in members.get(team, set())
            if team == p.team and not inside:
                plan.join.append((p.code, team))
            elif team != p.team and inside:
                plan.leave.append((p.code, team))
    for u in kc_users:
        managed = (u.get("attributes") or {}).get("kg_source") == [SOURCE]
        if managed and u["username"] not in wanted and u.get("enabled"):
            plan.disable.append((u["id"], u["username"]))
    return plan


# ---------------------------------------------------------------- HTTP helpers

class Http:
    def __init__(self, base: str, headers: dict | None = None, cookies: bool = False):
        self.base = base.rstrip("/")
        self.headers = headers or {}
        policy = http.cookiejar.DefaultCookiePolicy()
        # Test stacks run on http://*.localhost, which browsers treat as secure; send Secure cookies there too.
        policy.return_ok_secure = lambda cookie, request: True
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar(policy))] if cookies else []
        self.opener = urllib.request.build_opener(*handlers)

    def call(self, method: str, path: str, body=None, form: dict | None = None, ok=(200, 201, 204, 302)):
        data, headers = None, dict(self.headers)
        if form is not None:
            data = urllib.parse.urlencode(form, doseq=True).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=30) as r:
                text = r.read().decode() or "null"
                status, final_url = r.status, r.geturl()
        except urllib.error.HTTPError as e:
            text, status, final_url = e.read().decode(), e.code, e.url
            if status not in ok:
                raise RuntimeError(f"{method} {path}: {status} {text[:200]}") from None
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = text
        return status, parsed, final_url


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if v is None:
        sys.exit(f"missing setting {name}")
    return v


# ---------------------------------------------------------------- sources and targets

def erpnext_people() -> tuple:
    """kgarden.access.people.people: people with an employee code and a team (KG Access Service account)."""
    h = Http(env("ERPNEXT_URL"), {"Authorization": f"token {env('ERPNEXT_API_KEY')}:{env('ERPNEXT_API_SECRET')}"})
    _, data, _ = h.call("GET", "/api/method/kgarden.access.people.people")
    return people_from_erpnext(data["message"])


class Keycloak:
    def __init__(self):
        base, self.realm = env("KEYCLOAK_URL"), env("KEYCLOAK_REALM", "kgarden")
        token = Http(base).call("POST", f"/realms/{self.realm}/protocol/openid-connect/token", form={
            "grant_type": "client_credentials", "client_id": env("KEYCLOAK_CLIENT_ID", "kg-access-sync"),
            "client_secret": env("KEYCLOAK_CLIENT_SECRET")})[1]["access_token"]
        self.h = Http(f"{base}/admin/realms/{self.realm}", {"Authorization": f"Bearer {token}"})

    def users(self) -> list:
        out, first = [], 0
        while True:
            _, page, _ = self.h.call("GET", f"/users?briefRepresentation=false&first={first}&max=200")
            out += page
            if len(page) < 200:
                return out
            first += 200

    def groups(self) -> dict:
        _, data, _ = self.h.call("GET", "/groups?max=500")
        return {g["name"]: g["id"] for g in data}

    def members(self, gid: str) -> set:
        _, data, _ = self.h.call("GET", f"/groups/{gid}/members?max=10000&briefRepresentation=true")
        return {u["username"] for u in data}

    def create(self, p: Person, temp_password: str) -> None:
        self.h.call("POST", "/users", {
            "username": p.code, "email": p.email or None, "emailVerified": bool(p.email),
            "firstName": p.first_name, "lastName": p.last_name, "enabled": p.enabled,
            "attributes": {"kg_source": [SOURCE], **kc_attributes(p)}, "requiredActions": ["UPDATE_PASSWORD"],
            "credentials": [{"type": "password", "value": temp_password, "temporary": True}]})

    def update(self, kc_id: str, diff: dict) -> None:
        _, u, _ = self.h.call("GET", f"/users/{kc_id}")
        u.update(diff)
        self.h.call("PUT", f"/users/{kc_id}", u)

    def user_id(self, username: str) -> str:
        _, data, _ = self.h.call("GET", "/users?exact=true&username=" + urllib.parse.quote(username))
        return data[0]["id"]

    def set_group(self, username: str, gid: str, member: bool) -> None:
        self.h.call("PUT" if member else "DELETE", f"/users/{self.user_id(username)}/groups/{gid}")


class OpenBoxes:
    """Drives OpenBoxes' own user form as a local admin (no user API in OpenBoxes 0.9)."""

    def __init__(self):
        self.h = Http(env("OPENBOXES_URL").rstrip("/") + "/openboxes", cookies=True)
        status, _, url = self.h.call("POST", "/auth/handleLogin", form={
            "username": env("OPENBOXES_USERNAME"), "password": env("OPENBOXES_PASSWORD")})
        if "auth/login" in url:
            sys.exit("OpenBoxes refused the sync account's local sign-in")
        # OpenBoxes sends every page to "choose location" until the session has one: take the first.
        _, page, _ = self.h.call("GET", "/dashboard/chooseLocation")
        m = re.search(r"chooseLocation/([0-9a-z]+)", page if isinstance(page, str) else "")
        if not m:
            sys.exit("OpenBoxes: no location to choose for the sync account")
        self.h.call("GET", f"/dashboard/chooseLocation/{m.group(1)}")

    def users(self) -> dict:
        _, data, _ = self.h.call("GET", "/api/users?max=10000")
        rows = data.get("data", data) if isinstance(data, dict) else data
        return {(r.get("username") or "").lower(): r for r in rows if isinstance(r, dict)}

    def create(self, p: Person) -> None:
        pw = secrets.token_hex(24)   # never used: sign-in is through Keycloak
        form = {"username": p.code, "email": p.email, "firstName": p.first_name or p.code,
                "lastName": p.last_name or "-", "password": pw, "passwordConfirm": pw,
                "locale": "th", "timezone": "Asia/Bangkok", "_active": ""}   # KGF-Warehouse is in Thai
        if p.enabled:
            form["active"] = "on"
        _, _, url = self.h.call("POST", "/user/save", form=form)
        m = re.search(r"/user/edit/([^/?#]+)", url)
        if not m:
            raise RuntimeError(f"OpenBoxes did not create {p.code} (ended at {url})")
        # UserController.save always stores a new user as inactive ("under review"); turn it on.
        self.set_active(m.group(1), p.enabled)

    def locations(self) -> dict:
        _, data, _ = self.h.call("GET", "/api/locations?max=10000")
        rows = data.get("data", []) if isinstance(data, dict) else []
        return {r.get("name"): r.get("id") for r in rows if isinstance(r, dict)}

    def set_access(self, user_id: str, role_id: str | None, location_ids: list) -> None:
        """No location scope = the role everywhere (global role); else the role at those locations."""
        form = {"id": user_id}
        if role_id and not location_ids:
            form["roles"] = [role_id]
        for loc in location_ids:
            form[f"locationRolePairs.{loc}"] = role_id
        if len(form) == 1:
            return   # OpenBoxes ignores an empty locationRolePairs, so a removal is not possible here
        _, _, url = self.h.call("POST", "/user/update", form=form)
        if "/user/edit/" not in url:
            raise RuntimeError(f"OpenBoxes did not update roles of {user_id} (ended at {url})")

    def set_active(self, user_id: str, active: bool) -> None:
        form = {"id": user_id, "_active": ""}
        if active:
            form["active"] = "on"
        _, _, url = self.h.call("POST", "/user/update", form=form)
        if "/user/edit/" not in url:
            raise RuntimeError(f"OpenBoxes did not update user {user_id} (ended at {url})")


class OpenMes:
    """OpenMES accounts through its admin API, signed in as its local admin (password sign-in is allowed only
    for KG_LOCAL_LOGIN_USERS; everyone else signs in through Keycloak, matched by username = employee code)."""

    def __init__(self):
        base = env("OPENMES_URL").rstrip("/")
        _, data, _ = Http(base).call("POST", "/api/auth/login", {
            "username": env("OPENMES_ADMIN_USERNAME", "admin"), "password": env("OPENMES_ADMIN_PASSWORD")}, ok=(200,))
        token = (data or {}).get("data", {}).get("token") if isinstance(data, dict) else None
        if not token:
            sys.exit("OpenMES refused the sync account's sign-in")
        self.h = Http(base + "/api/v1", {"Authorization": f"Bearer {token}", "Accept": "application/json"})

    def users(self) -> dict:
        _, data, _ = self.h.call("GET", "/users?per_page=10000")
        rows = data.get("data", data) if isinstance(data, dict) else data
        return {(r.get("username") or "").lower(): r for r in rows if isinstance(r, dict)}

    def create(self, p: Person, role: str) -> None:
        body = {"name": " ".join(x for x in (p.first_name, p.last_name) if x) or p.code, "username": p.code,
                "email": p.email, "password": secrets.token_urlsafe(24) + "aA1!",   # never used: Keycloak signs in
                "role": role, "account_type": "user"}
        status, data, _ = self.h.call("POST", "/users", body, ok=(200, 201, 422))
        if status == 422 and "name" in str((data or {}).get("errors", {})):
            body["name"] = p.code   # OpenMES names take letters, digits and spaces only (no Thai vowel / tone marks)
            status, data, _ = self.h.call("POST", "/users", body, ok=(200, 201, 422))
        if status == 422:
            raise RuntimeError(f"OpenMES did not create {p.code}: {(data or {}).get('errors')}")

    def lines(self) -> list:
        _, data, _ = self.h.call("GET", "/lines?per_page=500")
        rows = data.get("data", data) if isinstance(data, dict) else data
        return [r for r in rows if isinstance(r, dict) and r.get("is_active", True)]

    def join_lines(self, user_id: int, line_ids: list) -> list:
        """Add the person to these lines (never removes anyone: Keycloak already refuses people who left).
        OpenMES' assignment call replaces a line's whole list, so it is read first. Returns the lines joined."""
        joined = []
        for lid in line_ids:
            _, line, _ = self.h.call("GET", f"/lines/{lid}")
            line = line.get("data", line) if isinstance(line, dict) else {}
            members = [u["id"] for u in line.get("users", [])]
            if user_id in members:
                continue
            self.h.call("POST", f"/lines/{lid}/users", {"user_ids": members + [user_id]})
            joined.append(line.get("code", lid))
        return joined


class Cerp:
    """ConstructionERP accounts through its admin API, signed in as its sync account (employee code CERP_SYNC_CODE,
    allowed to use a password through ConstructionERP's KGARDEN_LOCAL_LOGIN). Everyone else signs in through
    Keycloak; ConstructionERP matches them by employee code (stored upper case there)."""

    def __init__(self):
        base = env("CERP_URL").rstrip("/")
        _, data, _ = Http(base).call("POST", "/api/v1/users/auth/login/", {
            "email": env("CERP_SYNC_CODE", "KGSYNC"), "password": env("CERP_SYNC_PASSWORD")}, ok=(200,))
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            sys.exit("ConstructionERP refused the sync account's sign-in")
        self.h = Http(base + "/api/v1/users", {"Authorization": f"Bearer {token}", "Accept": "application/json"})

    def users(self) -> dict:
        """employee code (lower case) -> account"""
        _, data, _ = self.h.call("GET", "/?limit=500")
        rows = data if isinstance(data, list) else (data or {}).get("items", [])
        return {(r.get("employee_code") or "").lower(): r for r in rows if isinstance(r, dict) and r.get("employee_code")}

    def create(self, p: Person, role: str) -> None:
        body = {"employee_code": p.code.upper(), "email": p.email or None, "role": role, "locale": "th",
                "full_name": " ".join(x for x in (p.first_name, p.last_name) if x) or p.code.upper(),
                "password": secrets.token_urlsafe(24) + "a1"}   # never used: Keycloak signs in
        self.h.call("POST", "/", body, ok=(200, 201))

    def update(self, user_id: str, changes: dict) -> None:
        self.h.call("PATCH", f"/{user_id}", changes, ok=(200,))


def plan_cerp(people: list, accounts: dict, roles: dict) -> tuple:
    """(create [(Person, role)], update [(account id, code, {changes})], skipped [(code, why)]).
    Accounts are matched by employee code. A person in a ConstructionERP team gets the role from the User form;
    an account whose person left those teams, lost the CERP row or was disabled in ERPNext is switched off.
    Accounts without a person in ERPNext (the sync account, admins made by hand) are left alone."""
    create, update, skipped = [], [], []
    for p in people:
        acct = accounts.get(p.code)
        role = roles.get((p.access.get("CERP") or {}).get("role") or "")
        if p.superadmin:
            role = roles.get("superadmin", role)
        wanted = p.enabled and p.team in CERP_TEAMS and bool(role)
        if acct is None:
            if wanted:
                create.append((p, role))
            elif p.enabled and p.team in CERP_TEAMS:
                skipped.append((p.code, "no ConstructionERP role on the User form"))
            continue
        changes = {}
        if wanted:
            if acct.get("role") != role:
                changes["role"] = role
            if not acct.get("is_active"):
                changes["is_active"] = True
        elif acct.get("is_active"):
            changes["is_active"] = False
        if changes:
            update.append((acct["id"], p.code, changes))
    return create, update, skipped


# ---------------------------------------------------------------- run

def run(dry_run: bool, password_file: str) -> int:
    people, skipped = erpnext_people()
    kc = Keycloak()
    groups = kc.groups()
    missing = [t for t in TEAMS if t not in groups]
    if missing:
        sys.exit(f"Keycloak groups missing: {missing} (run poc/keycloak/setup-teams.sh)")
    members = {t: kc.members(groups[t]) for t in TEAMS}
    plan = plan_keycloak(people, kc.users(), members)
    plan.skipped = skipped + plan.skipped

    print(f"ERPNext people with an employee code: {len(people)}")
    for p in plan.create:
        print(f"  create   {p.code} ({p.team or 'no team'}){'' if p.enabled else ' disabled'}")
    for _, p, diff in plan.update:
        print(f"  update   {p.code}: {', '.join(diff)}")
    for _, name in plan.disable:
        print(f"  disable  {name} (no longer in ERPNext)")
    for name, team in plan.join:
        print(f"  join     {name} -> {team}")
    for name, team in plan.leave:
        print(f"  leave    {name} -x {team}")
    for who, why in plan.skipped:
        print(f"  skip     {who}: {why}")

    ob_people = [p for p in people if p.team in OPENBOXES_TEAMS and p.enabled]
    ob = None
    if ob_people and os.environ.get("OPENBOXES_URL"):
        ob = OpenBoxes()
        existing = ob.users()
        ob_new = [p for p in ob_people if p.code not in existing]
        for p in ob_new:
            print(f"  openboxes create {p.code}")
    else:
        ob_new = []
    om_people = [p for p in people if p.team in OPENMES_TEAMS and p.enabled and p.email]
    om = None
    om_new = []
    if om_people and os.environ.get("OPENMES_URL"):
        om = OpenMes()
        known = om.users()
        roles = {**OPENMES_ROLES, **json.loads(os.environ.get("OPENMES_ROLES", "{}"))}
        for p in om_people:
            if p.code in known:
                continue
            role = (p.access.get("OPENMES") or {}).get("role")
            if not role or role not in roles:
                print(f"  skip     openmes {p.code}: no OpenMES role on the User form")
                continue
            print(f"  openmes create {p.code} as {roles[role]}")
            om_new.append((p, roles[role]))
    cerp, cerp_new, cerp_update = None, [], []
    if os.environ.get("CERP_URL") and any(p.team in CERP_TEAMS or "CERP" in p.access for p in people):
        cerp = Cerp()
        cerp_new, cerp_update, cerp_skipped = plan_cerp(people, cerp.users(),
                                                        {**CERP_ROLES, **json.loads(os.environ.get("CERP_ROLES", "{}"))})
        for p, role in cerp_new:
            print(f"  cerp create {p.code} as {role}")
        for _, code, changes in cerp_update:
            print(f"  cerp update {code}: {', '.join(f'{k}={v}' for k, v in changes.items())}")
        for code, why in cerp_skipped:
            print(f"  skip     cerp {code}: {why}")
    if dry_run:
        print("dry run: nothing changed")
        return 0

    errors, issued = [], 0
    created = set()

    def attempt(what, fn, *args):
        try:
            fn(*args)
            return True
        except Exception as e:   # one person's problem must not stop the others
            errors.append(f"{what}: {e}")
            return False

    def create(p):
        pw = secrets.token_urlsafe(9)
        kc.create(p, pw)
        # written at once, so a later failure cannot lose a password already set in Keycloak
        fd = os.open(password_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(f"{p.code}\t{p.email}\t{pw}\n")

    for p in plan.create:
        if attempt(f"create {p.code}", create, p):
            created.add(p.code)
            issued += 1
    for kc_id, p, diff in plan.update:
        attempt(f"update {p.code}", kc.update, kc_id, diff)
    for kc_id, name in plan.disable:
        attempt(f"disable {name}", kc.update, kc_id, {"enabled": False})
    new_codes = {p.code for p in plan.create}
    for name, team in plan.join:
        if name in new_codes and name not in created:
            continue
        attempt(f"join {name} {team}", kc.set_group, name, groups[team], True)
    for name, team in plan.leave:
        attempt(f"leave {name} {team}", kc.set_group, name, groups[team], False)
    for p in ob_new:
        attempt(f"openboxes create {p.code}", ob.create, p)
    for p, role in om_new:
        attempt(f"openmes create {p.code}", om.create, p, role)
    for p, role in cerp_new:
        attempt(f"cerp create {p.code}", cerp.create, p, role)
    for acct_id, code, changes in cerp_update:
        attempt(f"cerp update {code}", cerp.update, acct_id, changes)
    if om is not None:
        # Lines: the person's OPENMES scope rows (ERPNext warehouses) through OPENMES_LINES ("warehouse=line code;…"),
        # else every active line. Without a line, OpenMES shows an operator nothing to work on.
        line_map = dict(x.split("=", 1) for x in os.environ.get("OPENMES_LINES", "").split(";") if "=" in x)
        all_lines = om.lines()
        by_code = {l["code"]: l["id"] for l in all_lines}
        accounts = om.users()
        for p in om_people:
            acct = accounts.get(p.code)
            if not acct:
                continue
            scopes = (p.access.get("OPENMES") or {}).get("scopes") or []
            wanted = [by_code[line_map[w].strip()] for w in scopes if line_map.get(w, "").strip() in by_code] if scopes else list(by_code.values())
            got = []
            attempt(f"openmes lines {p.code}", lambda: got.extend(om.join_lines(acct["id"], wanted)))
            if got:
                print(f"  openmes {p.code} joined line(s) {', '.join(map(str, got))}")
    if ob is not None:
        # Roles and locations follow the User form's app access rows for OPENBOXES.
        accounts, locations = ob.users(), ob.locations()
        loc_map = json.loads(os.environ.get("OPENBOXES_LOCATIONS", "{}"))   # ERPNext warehouse -> OpenBoxes location name
        for p in ob_people:
            a = p.access.get("OPENBOXES") or {}
            role = OPENBOXES_ROLES.get(a.get("role") or "")
            acct = accounts.get(p.code)
            if not acct or not role:
                continue
            loc_ids, unknown = [], []
            for wh in a.get("scopes") or []:
                name = loc_map.get(wh, re.sub(r" - [A-Z]+$", "", wh))
                (loc_ids.append(locations[name]) if name in locations else unknown.append(wh))
            for wh in unknown:
                errors.append(f"openboxes {p.code}: no OpenBoxes location for warehouse {wh}")
            attempt(f"openboxes access {p.code}", ob.set_access, acct["id"], role, loc_ids)
    if issued:
        print(f"temporary passwords for {issued} new people appended to {password_file}")
    for e in errors:
        print(f"  ERROR    {e}")
    print("done" if not errors else f"done with {len(errors)} error(s)")
    return 1 if errors else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--password-file", default="new-passwords.tsv")
    a = ap.parse_args()
    sys.exit(run(a.dry_run, a.password_file))


if __name__ == "__main__":
    main()
