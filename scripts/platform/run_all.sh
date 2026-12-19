#!/usr/bin/env bash
# All K Garden platform tests, spaced a minute apart where OpenMES' sign-in throttle (10 a minute per address,
# shared by /login, /login/pin and /api/auth/login) would otherwise trip. Needs the services and tunnels of
# README.md running and ~/.config/kgarden/{test,bridge}.env.
set -uo pipefail
cd "$(dirname "$0")"
# no scheduled bridge round (services/scheduler) may run while the tests drive the bridges themselves
if [ -z "${KG_BRIDGES_HELD:-}" ]; then
	KG_BRIDGES_HELD=1 exec python3 ../../services/scheduler/kg_bridges.py --hold bash "$0" "$@"
fi
fail=0
run() { python3 "$1" || fail=1; }
run test_openboxes_login.py
run test_home_and_gate.py
run test_landing.py
run test_signout.py
echo "(waiting 65 s for OpenMES' sign-in throttle)"; sleep 65
run test_openmes_login.py
echo "(waiting 65 s for OpenMES' sign-in throttle)"; sleep 65
run test_production_flow.py
run test_document_numbers.py
run test_cerp_login.py
run test_open_from_erpnext.py
run test_home_overview.py
run test_dept_dashboards.py
run test_admin_sees_all.py
run test_kg_assets.py
run test_site_issue_flow.py
run test_cerp_purchasing.py
run test_crm_login.py
run test_mrp_login.py
run test_purchase_receipt_flow.py
[ $fail = 0 ] && echo "ALL PASSED" || echo "SOME FAILED"
exit $fail
