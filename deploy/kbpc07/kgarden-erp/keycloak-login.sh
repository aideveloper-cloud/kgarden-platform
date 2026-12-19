#!/usr/bin/env bash
# KB-PC-07: ERPNext signs in through this machine's Keycloak (Social Login Key "keycloak", realm kgarden).
# Same settings as the dev bench (erp.localhost). Run after kgarden-keycloak/setup-realm.sh has written KC_ERPNEXT_CLIENT_SECRET into .env. Idempotent.
# Note: ERPNext fetches the token server-side at the same base URL as the browser (KEYCLOAK_URL), so this
# container must reach http://192.168.1.30:<port>; check `docker compose exec backend curl -sI $KEYCLOAK_URL`.
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
[[ -n ${KC_ERPNEXT_CLIENT_SECRET:-} && ${KEYCLOAK_URL:-} != *80XX* ]] || { echo "run setup-realm.sh / set KEYCLOAK_URL first"; exit 1; }
docker compose exec -T -w /home/frappe/frappe-bench/sites \
	-e KC_BASE="${KEYCLOAK_URL%/}/realms/kgarden" -e KC_SECRET="$KC_ERPNEXT_CLIENT_SECRET" -e SITE="$ERP_SITE" \
	backend ../env/bin/python - <<'PY'
import os, frappe
frappe.init(site=os.environ["SITE"], sites_path=".")
frappe.connect()
name = "keycloak"
doc = frappe.get_doc("Social Login Key", name) if frappe.db.exists("Social Login Key", name) else frappe.new_doc("Social Login Key")
doc.update({
    "provider_name": "Keycloak", "social_login_provider": "Custom", "enable_social_login": 1,
    "client_id": "erpnext", "client_secret": os.environ["KC_SECRET"],
    "custom_base_url": 1, "base_url": os.environ["KC_BASE"],
    "authorize_url": "/protocol/openid-connect/auth",
    "access_token_url": "/protocol/openid-connect/token",
    "api_endpoint": "/protocol/openid-connect/userinfo",
    "redirect_url": "/api/method/frappe.integrations.oauth2_logins.custom/keycloak",
    "auth_url_data": '{"response_type": "code", "scope": "openid email profile"}',
    "user_id_property": "sub", "sign_ups": "Deny",
})
doc.save(ignore_permissions=True) if not doc.is_new() else doc.insert(ignore_permissions=True)
frappe.db.commit()
print("Social Login Key", doc.name, "ready")
PY
