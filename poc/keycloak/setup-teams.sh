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
kc() { docker exec -i "${KC_CONTAINER:-kgarden-poc-keycloak-1}" /opt/keycloak/bin/kcadm.sh "$@"; }  # KC_CONTAINER: another Keycloak (dev Mac test stack)
kc config credentials --server http://localhost:8080 --realm master --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

# the K Garden apps that sign in through Keycloak
CLIENTS="erpnext constructionerp openboxes openmes crm mrp hrm"
# team group -> its apps (confirmed by the business 2026-11-27).
# Every team also gets erpnext: ERPNext hosts the K Garden home page (/kgarden-apps), the one place everyone
# signs in and sees the apps their user may open. The ERPNext desk itself still needs the KG App: ERPNEXT role
# from the User form (a person without it is a Website User: home page only).
# KGF-HR (hrm) is for every employee (decided 2026-12-19): their own leave / attendance; rights are set in KGF-HR.
TEAMS="ทีมบัญชี:erpnext,hrm ทีมก่อสร้าง:constructionerp,erpnext,hrm ทีมคลัง:openboxes,erpnext,hrm ทีมผลิต:openmes,mrp,erpnext,hrm ผู้ดูแลระบบ:erpnext,constructionerp,openboxes,openmes,crm,mrp,hrm ทีมขาย:crm,erpnext,hrm"

# The person's role and scope in this app, as the kg_* claims ConstructionERP already reads from ERPNext:
# kg_app, kg_access, kg_role, kg_scopes, kg_scope_doctype, kg_scope_refs, kg_superadmin, kg_employee_code.
# sync/access_sync.py writes the kg_<client>_* attributes from ERPNext's User form.
app_code() { case $1 in erpnext) echo ERPNEXT;; constructionerp) echo CERP;; openboxes) echo OPENBOXES;; openmes) echo OPENMES;; crm) echo CRM;; mrp) echo MRP;; hrm) echo HR;; esac; }
mapper() { # client-uuid name protocolMapper config-json
	# read the names first: `kc get | grep -q` under pipefail fails when grep quits early (SIGPIPE) and the
	# mapper is then created twice ("Protocol mapper exists with same name")
	local names; names=$(kc get "clients/$1/protocol-mappers/models" -r $R --fields name --format csv --noquotes)
	grep -qx "$2" <<<"$names" && return
	kc create "clients/$1/protocol-mappers/models" -r $R -s name="$2" -s protocol=openid-connect \
		-s protocolMapper="$3" -s "config=$4" >/dev/null
}
claims() { # client uuid
	local c=$1 id=$2 on='"id.token.claim":"true","access.token.claim":"true","userinfo.token.claim":"true"'
	mapper "$id" kg_app oidc-hardcoded-claim-mapper "{\"claim.name\":\"kg_app\",\"claim.value\":\"$(app_code "$c")\",\"jsonType.label\":\"String\",$on}"
	mapper "$id" kg_access oidc-hardcoded-claim-mapper "{\"claim.name\":\"kg_access\",\"claim.value\":\"true\",\"jsonType.label\":\"boolean\",$on}"
	mapper "$id" kg_employee_code oidc-usermodel-property-mapper "{\"user.attribute\":\"username\",\"claim.name\":\"kg_employee_code\",\"jsonType.label\":\"String\",$on}"
	mapper "$id" kg_superadmin oidc-usermodel-attribute-mapper "{\"user.attribute\":\"kg_superadmin\",\"claim.name\":\"kg_superadmin\",\"jsonType.label\":\"boolean\",$on}"
	mapper "$id" kg_role oidc-usermodel-attribute-mapper "{\"user.attribute\":\"kg_${c}_role\",\"claim.name\":\"kg_role\",\"jsonType.label\":\"String\",$on}"
	mapper "$id" kg_scopes oidc-usermodel-attribute-mapper "{\"user.attribute\":\"kg_${c}_scopes\",\"claim.name\":\"kg_scopes\",\"jsonType.label\":\"String\",\"multivalued\":\"true\",$on}"
	mapper "$id" kg_scope_doctype oidc-usermodel-attribute-mapper "{\"user.attribute\":\"kg_${c}_scope_doctype\",\"claim.name\":\"kg_scope_doctype\",\"jsonType.label\":\"String\",$on}"
	mapper "$id" kg_scope_refs oidc-usermodel-attribute-mapper "{\"user.attribute\":\"kg_${c}_scope_refs\",\"claim.name\":\"kg_scope_refs\",\"jsonType.label\":\"JSON\",$on}"
}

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
			-s 'config={"denyErrorMessage":"รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้ ถ้าต้องการใช้รหัสพนักงานอื่น ให้ออกจากระบบที่หน้าแรก K Garden แล้วเข้าสู่ระบบใหม่"}' >/dev/null
	fi
	# explicit step order: Keycloak 26 gives executions added this way priority 0 and then orders ties by their random
	# id, so gate-mrp came out password-form-first on 2026-12-19 and an open Keycloak session still got the form.
	# login (cookie, then form) before team; inside team the role condition before deny. Also repairs older flows.
	for pair in "$f:$f-login:10" "$f:$f-team:20" "$f-login:auth-cookie:10" "$f-login:$f-form:20" \
		"$f-team:conditional-user-role:10" "$f-team:deny-access-authenticator:20"; do
		IFS=: read -r flow step prio <<<"$pair"
		# PUT needs the whole execution (a bare id + priority fails with "Name is null")
		kc get "authentication/flows/$flow/executions" -r $R --format json | python3 -c '
import json,sys
want,prio=sys.argv[1],int(sys.argv[2])
for e in json.load(sys.stdin):
    if e.get("level")==0 and (e.get("providerId")==want or e.get("displayName")==want):
        e["priority"]=prio; print(json.dumps(e)); break' "$step" "$prio" |
			kc update "authentication/flows/$flow/executions" -r $R -f - >/dev/null
	done
	# the refusal says how to switch person: Keycloak keeps the refused person's session, so the same browser
	# is refused again until that person signs out (also updates flows made before this text)
	deny_cfg=$(kc get "authentication/flows/$f/executions" -r $R --format json | python3 -c '
import json,sys
for e in json.load(sys.stdin):
    if e.get("providerId")=="deny-access-authenticator": print(e.get("authenticationConfig","")); break')
	[[ -n $deny_cfg ]] && kc update "authentication/config/$deny_cfg" -r $R -s alias="$f-deny" \
		-s 'config={"denyErrorMessage":"รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้ ถ้าต้องการใช้รหัสพนักงานอื่น ให้ออกจากระบบที่หน้าแรก K Garden แล้วเข้าสู่ระบบใหม่"}' >/dev/null
	kc update "clients/$id" -r $R -s "authenticationFlowBindingOverrides={\"browser\":\"$(fid "$f")\"}" >/dev/null
	claims "$c" "$id"
	echo "client $c: role access, flow $f, kg_* claims"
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
join t0002 ทีมผลิต
