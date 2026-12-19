#!/usr/bin/env bash
# Phase 0: realm "kgarden" in the test Keycloak, with OIDC clients for ERPNext and ConstructionERP
# (local dev copies on the dev Mac, reached through `ssh -L 8020:127.0.0.1:8020`) and one test person.
# Idempotent. Run on ServerKG in ~/server/apps/kgarden-poc. Writes client secrets and the test
# password into .env (mode 600); prints nothing secret.
set -euo pipefail
cd "$(dirname "$0")"
export PATH=/opt/homebrew/bin:$PATH DOCKER_CONTEXT=${DOCKER_CONTEXT:-colima}
set -a; . ./.env; set +a
kc() { docker exec -i "${KC_CONTAINER:-kgarden-poc-keycloak-1}" /opt/keycloak/bin/kcadm.sh "$@"; }  # KC_CONTAINER: another Keycloak (dev Mac test stack)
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
	kc create realms -s realm=kgarden -s enabled=true -s displayName="K Garden & Fence" \
		-s registrationAllowed=false -s loginWithEmailAllowed=false -s duplicateEmailsAllowed=false \
		-s resetPasswordAllowed=false -s 'passwordPolicy=length(8)' -s internationalizationEnabled=true \
		-s 'supportedLocales=["th"]' -s defaultLocale=th >/dev/null
	echo "realm kgarden created"
fi
# also for a realm someone else created first (the dev Mac test stack): same name, language and rules.
# Thai only: with English offered, Keycloak followed an English browser and showed English headings.
kc update realms/kgarden -s displayName="K Garden & Fence" -s loginTheme=kgarden -s registrationAllowed=false -s loginWithEmailAllowed=false \
	-s duplicateEmailsAllowed=false -s resetPasswordAllowed=false -s internationalizationEnabled=true \
	-s 'supportedLocales=["th"]' -s defaultLocale=th >/dev/null

# Keycloak 24+ drops user attributes the user profile does not declare; the sync marks the accounts it
# manages with kg_source=erpnext, so let admins (and the sync's service account) keep extra attributes.
kc get users/profile -r kgarden --format json | python3 -c '
import json,sys; p=json.load(sys.stdin); p["unmanagedAttributePolicy"]="ADMIN_EDIT"; print(json.dumps(p))' \
	| kc update users/profile -r kgarden -f - >/dev/null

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
setenv KC_CERP_CLIENT_SECRET "$(client constructionerp 'ConstructionERP (copy on ServerKG, test)' 'http://localhost:8027/auth/oidc/callback' 'http://127.0.0.1:5173/auth/oidc/callback' 'http://localhost:5173/auth/oidc/callback')"
setenv KC_OPENMES_CLIENT_SECRET "$(client openmes 'OpenMES (production, test)' 'http://localhost:8026/login/keycloak/callback')"
setenv KC_OPENBOXES_CLIENT_SECRET "$(client openboxes 'OpenBoxes (test)' 'http://localhost:8022/openboxes/auth/login')"
setenv KC_CRM_CLIENT_SECRET "$(client crm 'KGF-CRM (Horilla CRM, test)' "${KC_CRM_REDIRECT:-http://localhost:8031/kgf/sso/callback/}")"
setenv KC_MRP_CLIENT_SECRET "$(client mrp 'KGF-MRP (frePPLe, test)' "${KC_MRP_REDIRECT:-http://localhost:8032/kgf/sso/callback/}")"
# OpenBoxes sign-out (patch 0002) ends the Keycloak session and comes back to its signed-out page
ob=$(kc get clients -r kgarden -q clientId=openboxes --fields id --format csv --noquotes | head -1)
kc update "clients/$ob" -r kgarden -s 'attributes."post.logout.redirect.uris"=http://localhost:8022/openboxes/auth/login?loggedOut=1' >/dev/null
# OpenMES sign-out (patch 0001) ends the Keycloak session and comes back to its /login (-> the sign-in form)
om=$(kc get clients -r kgarden -q clientId=openmes --fields id --format csv --noquotes | head -1)
kc update "clients/$om" -r kgarden -s 'attributes."post.logout.redirect.uris"=http://localhost:8026/login' >/dev/null
# ConstructionERP sign-out (K Garden worktree feat/kg-keycloak) ends the Keycloak session and comes back to its /login
ce=$(kc get clients -r kgarden -q clientId=constructionerp --fields id --format csv --noquotes | head -1)
kc update "clients/$ce" -r kgarden -s 'attributes."post.logout.redirect.uris"=http://localhost:8027/login' >/dev/null
# KGF-CRM sign-out (poc/crm patch 0003) ends the Keycloak session and comes back to its /login/ (-> the sign-in form)
cr=$(kc get clients -r kgarden -q clientId=crm --fields id --format csv --noquotes | head -1)
kc update "clients/$cr" -r kgarden -s "attributes.\"post.logout.redirect.uris\"=${KC_CRM_LOGOUT_REDIRECT:-http://localhost:8031/login/}" >/dev/null
# KGF-MRP sign-out (poc/mrp patch 0002) ends the Keycloak session and comes back to / (-> the sign-in form)
mr=$(kc get clients -r kgarden -q clientId=mrp --fields id --format csv --noquotes | head -1)
kc update "clients/$mr" -r kgarden -s "attributes.\"post.logout.redirect.uris\"=${KC_MRP_LOGOUT_REDIRECT:-http://localhost:8032/}" >/dev/null
# ERPNext's K Garden home page signs out of Keycloak too and comes back to itself (-> the sign-in form)
er=$(kc get clients -r kgarden -q clientId=erpnext --fields id --format csv --noquotes | head -1)
kc update "clients/$er" -r kgarden -s 'attributes."post.logout.redirect.uris"=http://erp.localhost:8000/kgarden-apps' >/dev/null

# One sign-out for all of K Garden: when a Keycloak session ends (home page sign-out, any app's sign-out,
# an admin), Keycloak tells every app the person used, server to server (OpenID Connect back-channel logout,
# a signed logout_token with the session's sid), and each app ends its own session. The addresses are as
# Keycloak's container reaches the apps; the defaults suit the dev Mac test stack (KC_BACKCHANNEL_* to change).
backchannel() { # clientId url
	local uuid; uuid=$(kc get clients -r kgarden -q clientId="$1" --fields id --format csv --noquotes | head -1)
	kc update "clients/$uuid" -r kgarden -s frontchannelLogout=false \
		-s "attributes.\"backchannel.logout.url\"=$2" -s 'attributes."backchannel.logout.session.required"=true' \
		-s 'attributes."backchannel.logout.revoke.offline.tokens"=false' >/dev/null
}
backchannel erpnext "${KC_BACKCHANNEL_ERPNEXT:-http://host.docker.internal:8000/api/method/kgarden.access.backchannel.logout}"
backchannel openboxes "${KC_BACKCHANNEL_OPENBOXES:-http://openboxes:8080/openboxes/auth/backchannelLogout}"
backchannel openmes "${KC_BACKCHANNEL_OPENMES:-http://host.docker.internal:8026/auth/keycloak/backchannel-logout}"
backchannel constructionerp "${KC_BACKCHANNEL_CERP:-http://host.docker.internal:8027/api/v1/users/auth/oidc/backchannel-logout/}"
backchannel crm "${KC_BACKCHANNEL_CRM:-http://host.docker.internal:8031/kgf/sso/backchannel-logout/}"
backchannel mrp "${KC_BACKCHANNEL_MRP:-http://host.docker.internal:8032/kgf/sso/backchannel-logout/}"
echo "clients erpnext, constructionerp, openboxes, openmes, crm, mrp ready"

# Service account for sync/access_sync.py: manage users and group membership in this realm only.
sid=$(kc get clients -r kgarden -q clientId=kg-access-sync --fields id --format csv --noquotes | head -1)
if [[ -z $sid ]]; then
	kc create clients -r kgarden -s clientId=kg-access-sync -s name="ERPNext access sync" -s enabled=true \
		-s protocol=openid-connect -s publicClient=false -s serviceAccountsEnabled=true \
		-s standardFlowEnabled=false -s directAccessGrantsEnabled=false >/dev/null
	sid=$(kc get clients -r kgarden -q clientId=kg-access-sync --fields id --format csv --noquotes | head -1)
fi
kc add-roles -r kgarden --uusername service-account-kg-access-sync --cclientid realm-management \
	--rolename manage-users --rolename view-users --rolename query-users --rolename query-groups >/dev/null
setenv KC_SYNC_CLIENT_SECRET "$(kc get "clients/$sid/client-secret" -r kgarden --fields value --format csv --noquotes)"
echo "service account kg-access-sync ready"

# Test people: username = employee code, email = their user in the app.
person() { # code email first last
	if [[ -z $(kc get users -r kgarden -q username="$1" --fields id --format csv --noquotes) ]]; then
		kc create users -r kgarden -s username="$1" -s enabled=true -s emailVerified=true \
			-s email="$2" -s firstName="$3" -s lastName="$4" >/dev/null
	fi
}
# Everyone else comes from ERPNext through sync/access_sync.py. t0002 is the production test person (ทีมผลิต).
person t0002 t0002.production@kgarden.test Test Production
if [[ -z ${KC_TEST_USER_PASSWORD:-} ]]; then
	KC_TEST_USER_PASSWORD=$(openssl rand -hex 8)
	setenv KC_TEST_USER_PASSWORD "$KC_TEST_USER_PASSWORD"
fi
for u in t0002; do kc set-password -r kgarden --username $u --new-password "$KC_TEST_USER_PASSWORD" >/dev/null; done
chmod 600 .env
echo "test person t0002 ready; password in .env KC_TEST_USER_PASSWORD"
