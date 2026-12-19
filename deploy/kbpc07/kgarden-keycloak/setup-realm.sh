#!/usr/bin/env bash
# KB-PC-07: realm "kgarden" with the clients of the K Garden systems on this machine (fresh install).
# Same realm as poc/keycloak/setup-realm.sh, but every address comes from .env (ERP_URL, OPENBOXES_URL,
# OPENMES_URL, CERP_URL, after kgf-app route), the back-channel logout goes container to container over the
# proxy network, there are no test people, and each client secret is written into that system's own .env.
# Then run setup-teams.sh (teams, gates, kg_* claims):  KC_CONTAINER=kgarden-keycloak DOCKER_CONTEXT=default ./setup-teams.sh
# Idempotent. Prints nothing secret.
set -euo pipefail
cd "$(dirname "$0")"
apps=$(cd .. && pwd)
set -a; . ./.env; set +a
for v in KEYCLOAK_URL ERP_URL OPENBOXES_URL OPENMES_URL CERP_URL; do
	[[ ${!v} == http* && ${!v} != *80XX* ]] || { echo "set $v in .env first (after kgf-app route)"; exit 1; }
done
ERP_URL=${ERP_URL%/}; OPENMES_URL=${OPENMES_URL%/}; CERP_URL=${CERP_URL%/}; OPENBOXES_URL=${OPENBOXES_URL%/}/
kc() { docker exec -i kgarden-keycloak /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

setenv() { # file key value  (value never printed)
	python3 - "$1" "$2" "$3" <<'PY'
import os, re, sys
path, k, v = sys.argv[1:4]
s = open(path).read()
line = f"{k}={v}"
s, n = re.subn(rf"^{k}=.*$", lambda m: line, s, flags=re.M)
if not n:
    s += ("" if s.endswith("\n") else "\n") + line + "\n"
fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
with os.fdopen(fd, "w") as f:
    f.write(s)
os.chmod(path, 0o600)
PY
	echo "  $2 -> $(basename "$(dirname "$1")")/.env"
}

if ! kc get realms/kgarden >/dev/null 2>&1; then
	kc create realms -s realm=kgarden -s enabled=true >/dev/null
	echo "realm kgarden created"
fi
# sslRequired=external: plain HTTP is accepted from private addresses (the office LAN) only.
kc update realms/kgarden -s displayName="K Garden & Fence" -s loginTheme=kgarden -s registrationAllowed=false \
	-s loginWithEmailAllowed=false -s duplicateEmailsAllowed=false -s resetPasswordAllowed=false \
	-s 'passwordPolicy=length(8)' -s internationalizationEnabled=true -s 'supportedLocales=["th"]' -s defaultLocale=th \
	-s sslRequired=external >/dev/null

# Keycloak 24+ drops undeclared user attributes; the access sync writes kg_* attributes.
kc get users/profile -r kgarden --format json | python3 -c '
import json,sys; p=json.load(sys.stdin); p["unmanagedAttributePolicy"]="ADMIN_EDIT"; print(json.dumps(p))' \
	| kc update users/profile -r kgarden -f - >/dev/null

client() { # clientId name post-logout-uri backchannel-url redirect-uri... ; prints its secret
	local id=$1 name=$2 logout=$3 back=$4; shift 4
	local uris; uris=$(printf '"%s",' "$@"); uris="[${uris%,}]"
	local uuid; uuid=$(kc get clients -r kgarden -q clientId="$id" --fields id --format csv --noquotes | head -1)
	if [[ -z $uuid ]]; then
		kc create clients -r kgarden -s clientId="$id" -s name="$name" -s enabled=true -s protocol=openid-connect \
			-s publicClient=false -s standardFlowEnabled=true -s directAccessGrantsEnabled=false \
			-s "redirectUris=$uris" -s 'webOrigins=["+"]' >/dev/null
		uuid=$(kc get clients -r kgarden -q clientId="$id" --fields id --format csv --noquotes | head -1)
	fi
	kc update "clients/$uuid" -r kgarden -s name="$name" -s "redirectUris=$uris" \
		-s "attributes.\"post.logout.redirect.uris\"=$logout" -s frontchannelLogout=false \
		-s "attributes.\"backchannel.logout.url\"=$back" -s 'attributes."backchannel.logout.session.required"=true' \
		-s 'attributes."backchannel.logout.revoke.offline.tokens"=false' >/dev/null
	kc get "clients/$uuid/client-secret" -r kgarden --fields value --format csv --noquotes
}

setenv "$apps/kgarden-erp/.env" KC_ERPNEXT_CLIENT_SECRET "$(client erpnext 'ERPNext (KB-PC-07)' "$ERP_URL/kgarden-apps" \
	http://kgarden-erp:8080/api/method/kgarden.access.backchannel.logout \
	"$ERP_URL/api/method/frappe.integrations.oauth2_logins.custom/keycloak")"
setenv "$apps/kgarden-cerp/.env" OIDC_CLIENT_SECRET "$(client constructionerp 'ConstructionERP (KB-PC-07)' "$CERP_URL/login" \
	http://kgarden-cerp:8080/api/v1/users/auth/oidc/backchannel-logout/ "$CERP_URL/auth/oidc/callback")"
setenv "$apps/kgarden-openmes/.env" KEYCLOAK_CLIENT_SECRET "$(client openmes 'OpenMES (KB-PC-07)' "$OPENMES_URL/login" \
	http://kgarden-openmes/auth/keycloak/backchannel-logout "$OPENMES_URL/login/keycloak/callback")"
setenv "$apps/kgarden-openboxes/.env" KC_OPENBOXES_CLIENT_SECRET "$(client openboxes 'OpenBoxes (KB-PC-07)' "${OPENBOXES_URL}auth/login?loggedOut=1" \
	http://kgarden-openboxes:8080/openboxes/auth/backchannelLogout "${OPENBOXES_URL}auth/login")"
echo "clients erpnext, constructionerp, openmes, openboxes ready"
# KGF-CRM / KGF-MRP / KGF-HR (added 2026-12-19): only once their address is in .env (CRM_URL, MRP_URL, HR_URL).
# All three use the same K Garden sign-in (kgf_crm / kgf_sso / kgf_hr keycloak middleware): /kgf/sso/callback/.
if [[ ${CRM_URL:-} == http* && ${CRM_URL} != *80XX* ]]; then CRM_URL=${CRM_URL%/}
	setenv "$apps/kgarden-crm/.env" KGF_KEYCLOAK_CLIENT_SECRET "$(client crm 'KGF-CRM (KB-PC-07)' "$CRM_URL/login/" \
		http://kgarden-crm:8000/kgf/sso/backchannel-logout/ "$CRM_URL/kgf/sso/callback/")"
	echo "client crm ready"
fi
if [[ ${MRP_URL:-} == http* && ${MRP_URL} != *80XX* ]]; then MRP_URL=${MRP_URL%/}
	setenv "$apps/kgarden-mrp/.env" KGF_KEYCLOAK_CLIENT_SECRET "$(client mrp 'KGF-MRP (KB-PC-07)' "$MRP_URL/" \
		http://kgarden-mrp/kgf/sso/backchannel-logout/ "$MRP_URL/kgf/sso/callback/")"
	echo "client mrp ready"
fi
if [[ ${HR_URL:-} == http* && ${HR_URL} != *80XX* ]]; then HR_URL=${HR_URL%/}
	setenv "$apps/kgarden-hr/.env" KGF_KEYCLOAK_CLIENT_SECRET "$(client hrm 'KGF-HR (KB-PC-07)' "$HR_URL/login/" \
		http://kgarden-hr:8000/kgf/sso/backchannel-logout/ "$HR_URL/kgf/sso/callback/")"
	echo "client hrm ready"
fi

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
setenv "$PWD/.env" KC_SYNC_CLIENT_SECRET "$(kc get "clients/$sid/client-secret" -r kgarden --fields value --format csv --noquotes)"
echo "service account kg-access-sync ready. Next: setup-teams.sh, then kgf-app up for erp/openmes/openboxes/cerp"
