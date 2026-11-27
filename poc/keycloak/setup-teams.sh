#!/usr/bin/env bash
# Phase 0: one sign-in (employee code + password), and each person may open only their team's apps.
#   * every app is an OIDC client with a client role "access";
#   * every team is a group holding the "access" role of its apps;
#   * every client uses its own browser flow "gate-<client>": sign in (SSO cookie or the username +
#     password form), then deny unless the person has <client>.access. The check runs after the
#     cookie step too, so an open Keycloak session cannot be used to enter another team's app.
# Idempotent. Run on ServerKG in ~/server/apps/kgarden-poc after setup-realm.sh.
set -euo pipefail
cd "$(dirname "$0")"
export PATH=/opt/homebrew/bin:$PATH DOCKER_CONTEXT=${DOCKER_CONTEXT:-colima}
set -a; . ./.env; set +a
R=kgarden
kc() { docker exec -i kgarden-poc-keycloak-1 /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

# client -> display name (clients without a redirect yet are placeholders for OpenBoxes / Carbon)
CLIENTS="erpnext constructionerp openboxes carbon"
# team group -> its apps (confirmed by the business 2026-11-27).
TEAMS="ทีมบัญชี:erpnext ทีมก่อสร้าง:constructionerp ทีมคลัง:openboxes ทีมผลิต:carbon ผู้ดูแลระบบ:erpnext,constructionerp,openboxes,carbon"

cid() { kc get clients -r $R -q clientId="$1" --fields id --format csv --noquotes | head -1; }
fid() { kc get authentication/flows -r $R --fields id,alias --format csv --noquotes | awk -F, -v a="$1" '$2==a {print $1}'; }
exec_id() { # flow alias, provider or subflow display name -> execution id
	kc get "authentication/flows/$1/executions" -r $R --format json | python3 -c '
import json,sys
want=sys.argv[1]
for e in json.load(sys.stdin):
    if e.get("providerId")==want or e.get("displayName")==want:
        print(e["id"]); break' "$2"
}
set_req() { kc update "authentication/flows/$1/executions" -r $R -b "{\"id\":\"$2\",\"requirement\":\"$3\"}" >/dev/null; }

for c in $CLIENTS; do
	id=$(cid "$c")
	if [[ -z $id ]]; then
		kc create clients -r $R -s clientId="$c" -s enabled=true -s protocol=openid-connect -s publicClient=false \
			-s standardFlowEnabled=true -s directAccessGrantsEnabled=false -s 'redirectUris=[]' >/dev/null
		id=$(cid "$c")
	fi
	kc get "clients/$id/roles/access" -r $R >/dev/null 2>&1 || kc create "clients/$id/roles" -r $R -s name=access -s "description=may sign in to $c" >/dev/null

	f="gate-$c"
	if [[ -z $(fid "$f") ]]; then
		kc create authentication/flows -r $R -s alias="$f" -s providerId=basic-flow -s topLevel=true -s builtIn=false -s "description=sign in, then only people with $c.access" >/dev/null
		kc create "authentication/flows/$f/executions/flow" -r $R -s alias="$f-login" -s type=basic-flow -s provider=registration-page-form >/dev/null
		kc create "authentication/flows/$f/executions/flow" -r $R -s alias="$f-team" -s type=basic-flow -s provider=registration-page-form >/dev/null
		kc create "authentication/flows/$f-login/executions/execution" -r $R -s provider=auth-cookie >/dev/null
		kc create "authentication/flows/$f-login/executions/flow" -r $R -s alias="$f-form" -s type=basic-flow -s provider=registration-page-form >/dev/null
		kc create "authentication/flows/$f-form/executions/execution" -r $R -s provider=auth-username-password-form >/dev/null
		kc create "authentication/flows/$f-team/executions/execution" -r $R -s provider=conditional-user-role >/dev/null
		kc create "authentication/flows/$f-team/executions/execution" -r $R -s provider=deny-access-authenticator >/dev/null

		set_req "$f" "$(exec_id "$f" "$f-login")" REQUIRED
		set_req "$f" "$(exec_id "$f" "$f-team")" CONDITIONAL
		set_req "$f" "$(exec_id "$f" auth-cookie)" ALTERNATIVE
		set_req "$f" "$(exec_id "$f" "$f-form")" ALTERNATIVE
		set_req "$f" "$(exec_id "$f" auth-username-password-form)" REQUIRED
		set_req "$f" "$(exec_id "$f" conditional-user-role)" REQUIRED
		set_req "$f" "$(exec_id "$f" deny-access-authenticator)" REQUIRED
		kc create "authentication/executions/$(exec_id "$f" conditional-user-role)/config" -r $R -s alias="$f-not-$c" \
			-s "config={\"condUserRole\":\"$c.access\",\"negate\":\"true\"}" >/dev/null
		kc create "authentication/executions/$(exec_id "$f" deny-access-authenticator)/config" -r $R -s alias="$f-deny" \
			-s 'config={"denyErrorMessage":"รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้"}' >/dev/null
	fi
	kc update "clients/$id" -r $R -s "authenticationFlowBindingOverrides={\"browser\":\"$(fid "$f")\"}" >/dev/null
	echo "client $c: role access, flow $f"
done

for pair in $TEAMS; do
	team=${pair%%:*}; apps=${pair#*:}
	gid=$(kc get groups -r $R -q search="$team" --fields id,name --format csv --noquotes | awk -F, -v n="$team" '$2==n {print $1}')
	if [[ -z $gid ]]; then kc create groups -r $R -s name="$team" >/dev/null
		gid=$(kc get groups -r $R -q search="$team" --fields id,name --format csv --noquotes | awk -F, -v n="$team" '$2==n {print $1}'); fi
	for c in ${apps//,/ }; do
		kc add-roles -r $R --gid "$gid" --cclientid "$c" --rolename access >/dev/null
	done
	echo "team $team -> $apps"
done

# Test people's teams
join() { # username team
	local uid gid
	uid=$(kc get users -r $R -q username="$1" --fields id --format csv --noquotes)
	gid=$(kc get groups -r $R --fields id,name --format csv --noquotes | awk -F, -v n="$2" '$2==n {print $1}')
	[[ -n $uid && -n $gid ]] && kc update "users/$uid/groups/$gid" -r $R -s realm=$R -s userId="$uid" -s groupId="$gid" -n
	echo "$1 in $2"
}
join t0001 ทีมก่อสร้าง
join t0002 ทีมผลิต
join t0003 ทีมคลัง
