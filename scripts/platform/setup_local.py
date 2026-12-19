"""Prepare the LOCAL ERPNext (erp.localhost) for the platform tests. Run with the bench's Python from sites/:

    cd ~/frappe-bench/sites && ../env/bin/python -I ~/Desktop/kgarden-platform/scripts/platform/setup_local.py

* Social Login Key "keycloak" -> the one Keycloak address (http://kc.localhost:8020), secret = the Keycloak
  erpnext client's (read from ~/.config/kgarden/test.env KC_ERPNEXT_SECRET when present), enabled;
* KG App addresses: OPENBOXES http://localhost:8022/openboxes, OPENMES http://localhost:8026, CERP http://localhost:8027
  (the ConstructionERP copy on ServerKG);
* test people (User form app access) matching the Keycloak test realm;
* site config kg_openboxes (the warehouse dashboard's OpenBoxes account) from bridge.env.
What it changes first is saved once to ~/.local/state/kgarden/erpnext-before-tests.json; restore_local.py
puts it back and removes the test data. Idempotent.
"""

import json
import os
import pathlib

import frappe

STATE = pathlib.Path.home() / ".local" / "state" / "kgarden"
BACKUP = STATE / "erpnext-before-tests.json"
CONFIG = pathlib.Path.home() / ".config" / "kgarden"

PEOPLE = [  # (email, employee code, [(app, role)]) - the Keycloak test realm has the same people
    ("t0001@example.com", "t0001", [("ERPNEXT", "accounting"), ("OPENBOXES", "operator")]),
    ("t0002@example.com", "t0005", [("ERPNEXT", "accounting")]),            # Keycloak t0005: email NOT verified
    ("nobody@example.com", "t0003", [("OPENBOXES", "operator")]),           # no ERPNext role: home page only
    ("t0002.production@kgarden.test", "t0002", [("OPENMES", "operator")]),  # production team
    ("admin.test@example.com", "t0009", "superadmin"),                     # sees everything (KC_ADMIN_TEST_PASSWORD)
    ("sales.test@example.com", "t0006", [("CRM", "sales")], "ทีมขาย"),     # KGF-CRM sales (KC_SALES_TEST_PASSWORD)
]


def env_file(name):
    out = {}
    path = CONFIG / name
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip().strip('"')
    return out


def main():
    frappe.init(site="erp.localhost", sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    STATE.mkdir(parents=True, exist_ok=True)
    key = frappe.get_doc("Social Login Key", "keycloak")
    if not BACKUP.exists():
        from frappe.utils.password import get_decrypted_password
        before = {
            "social_login": {"base_url": key.base_url, "enable": key.enable_social_login,
                             "secret": get_decrypted_password("Social Login Key", "keycloak", "client_secret", raise_exception=False)},
            "kg_app_urls": {a: frappe.db.get_value("KG App", a, "base_url") for a in ("OPENBOXES", "OPENMES", "CERP")},
            "kg_openboxes": frappe.conf.get("kg_openboxes"),
        }
        fd = os.open(BACKUP, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(before, f)
    test = env_file("test.env")
    key.base_url = "http://kc.localhost:8020/realms/kgarden"
    if test.get("KC_ERPNEXT_SECRET"):
        key.client_secret = test["KC_ERPNEXT_SECRET"]
    key.enable_social_login = 1
    key.save()
    frappe.db.set_value("KG App", "OPENBOXES", "base_url", "http://localhost:8022/openboxes")
    frappe.db.set_value("KG App", "OPENMES", "base_url", "http://localhost:8026")
    frappe.db.set_value("KG App", "CERP", "base_url", "http://localhost:8027")
    bridge = env_file("bridge.env")
    if bridge.get("OPENBOXES_PASSWORD"):
        from frappe.installer import update_site_config
        update_site_config("kg_openboxes", {"url": bridge["OPENBOXES_URL"], "username": bridge["OPENBOXES_USERNAME"],
                                            "password": bridge["OPENBOXES_PASSWORD"]})
    for email, code, apps, *team in PEOPLE:
        u = frappe.get_doc("User", email) if frappe.db.exists("User", email) else frappe.new_doc("User")
        if u.is_new():
            u.email, u.first_name, u.send_welcome_email = email, "Test " + code, 0
        u.kg_employee_code = code
        u.set("kg_app_access", [])
        if team:   # synced to Keycloak by sync/access_sync.py (only people with a team are)
            u.kg_team = team[0]
            u.last_name = u.last_name or "Sales"   # Keycloak asks for a last name before sign-in
        if apps == "superadmin":   # every app as admin, team ผู้ดูแลระบบ (Keycloak: every app's group)
            u.kg_superadmin, u.kg_team, u.last_name = 1, "ผู้ดูแลระบบ", "Admin"
            apps = []
        for app, role in apps:
            u.append("kg_app_access", {"app": app, "app_role": role})
        u.save(ignore_permissions=True)
        print(email, code, u.user_type, sorted(r.role for r in u.roles if r.role.startswith("KG App")))
    frappe.db.commit()


if __name__ == "__main__":
    main()
