#!/usr/bin/env bash
# Phase 0: realm "kgarden" in the test Keycloak, with OIDC clients for ERPNext and ConstructionERP
# (local dev copies on the dev Mac, reached through `ssh -L 8020:127.0.0.1:8020`) and one test person.
# Idempotent. Run on ServerKG in ~/server/apps/kgarden-poc. Writes client secrets and the test
# password into .env (mode 600); prints nothing secret.
set -euo pipefail
cd "$(dirname "$0")"
export PATH=/opt/homebrew/bin:$PATH DOCKER_CONTEXT=${DOCKER_CONTEXT:-colima}
set -a; . ./.env; set +a
kc() { docker exec -i kgarden-poc-keycloak-1 /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

setenv() { # key value -> .env
	python3 - "$1" "$2" <<'PY'
import re, sys
k, v = sys.argv[1], sys.argv[2]
s = open(".env").read()
line = f"{k}={v}"
s, n = re.subn(rf"^{k}=.*$", lambda m: line, s, flags=re.M)
if not n:
    s += ("" if s.endswith("\n") else "\n") + line + "\n"
new = s
with open(".env", "w") as f:
    f.write(new)
PY
}

if ! kc get realms/kgarden >/dev/null 2>&1; then
	kc create realms -s realm=kgarden -s enabled=true -s displayName="K Garden" \
		-s registrationAllowed=false -s loginWithEmailAllowed=false -s duplicateEmailsAllowed=false \
		-s resetPasswordAllowed=false -s 'passwordPolicy=length(8)' -s internationalizationEnabled=true \
		-s 'supportedLocales=["th","en"]' -s defaultLocale=th >/dev/null
	echo "realm kgarden created"
fi

client() { # clientId name redirect-uri... ; prints its secret
	local id=$1 name=$2; shift 2
	local uris; uris=$(printf '"%s",' "$@"); uris="[${uris%,}]"
	local uuid; uuid=$(kc get clients -r kgarden -q clientId="$id" --fields id --format csv --noquotes | head -1)
	if [[ -z $uuid ]]; then
		kc create clients -r kgarden -s clientId="$id" -s name="$name" -s enabled=true -s protocol=openid-connect \
			-s publicClient=false -s standardFlowEnabled=true -s directAccessGrantsEnabled=false \
			-s "redirectUris=$uris" -s 'webOrigins=["+"]' >/dev/null
		uuid=$(kc get clients -r kgarden -q clientId="$id" --fields id --format csv --noquotes | head -1)
	else
		kc update "clients/$uuid" -r kgarden -s "redirectUris=$uris" >/dev/null
	fi
	kc get "clients/$uuid/client-secret" -r kgarden --fields value --format csv --noquotes
}
setenv KC_ERPNEXT_CLIENT_SECRET "$(client erpnext 'ERPNext (local dev)' 'http://erp.localhost:8000/api/method/frappe.integrations.oauth2_logins.custom/keycloak')"
setenv KC_CERP_CLIENT_SECRET "$(client constructionerp 'ConstructionERP (local dev)' 'http://127.0.0.1:5173/auth/oidc/callback' 'http://localhost:5173/auth/oidc/callback')"
setenv KC_CARBON_CLIENT_SECRET "$(client carbon 'Carbon CE (test)' 'https://api.carbon.localhost/auth/v1/callback')"
setenv KC_OPENBOXES_CLIENT_SECRET "$(client openboxes 'OpenBoxes (test)' 'http://localhost:8022/openboxes/auth/login')"
echo "clients erpnext, constructionerp, carbon, openboxes ready"

# Test people: username = employee code, email = their user in the app.
person() { # code email first last
	if [[ -z $(kc get users -r kgarden -q username="$1" --fields id --format csv --noquotes) ]]; then
		kc create users -r kgarden -s username="$1" -s enabled=true -s emailVerified=true \
			-s email="$2" -s firstName="$3" -s lastName="$4" >/dev/null
	fi
}
person t0001 test.warehouse@example.com Test Warehouse
person t0002 admin@example.com Test Production   # Carbon's first user (seeded admin)
person t0003 test.store@example.com Test Store
if [[ -z ${KC_TEST_USER_PASSWORD:-} ]]; then
	KC_TEST_USER_PASSWORD=$(openssl rand -hex 8)
	setenv KC_TEST_USER_PASSWORD "$KC_TEST_USER_PASSWORD"
fi
for u in t0001 t0002 t0003; do kc set-password -r kgarden --username $u --new-password "$KC_TEST_USER_PASSWORD" >/dev/null; done
chmod 600 .env
echo "test people t0001, t0002, t0003 ready; password in .env KC_TEST_USER_PASSWORD"
