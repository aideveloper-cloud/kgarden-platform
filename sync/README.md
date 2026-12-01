# Access sync (`access_sync.py`)

ERPNext owns people; Keycloak owns sign-in and which apps a team may open (see `poc/keycloak`).
This job makes Keycloak follow ERPNext and makes sure the apps that need their own account have one.

| ERPNext (User form) | Keycloak | Apps |
|---|---|---|
| รหัสพนักงาน `kg_employee_code` | username (lower case) | OpenBoxes username |
| ทีม `kg_team` | member of that team group only | OpenBoxes account if the team uses OpenBoxes |
| enabled | enabled | — |
| email, first/last name | email (verified), names | OpenBoxes email, names |
| app access rows (app, role, scope) | attributes `kg_<client>_role/_scopes/_scope_doctype/_scope_refs` → claims `kg_role`, `kg_scopes`, `kg_scope_doctype`, `kg_scope_refs` in that client's tokens | OpenBoxes role (operator → Assistant, supervisor → Manager, admin → Admin) at the mapped locations |

- Only people with both an employee code and a team are synced: no team, no access.
- New people get a temporary password (changed at first sign-in), appended to `--password-file`
  (mode 600) as `code<TAB>email<TAB>password` for HR to hand out. Never printed.
- Only Keycloak accounts this job created (attribute `kg_source=erpnext`) are changed or disabled;
  someone gone from the list is disabled, not deleted. An email already used by another Keycloak
  account is reported and skipped.
- OpenBoxes has no user API: the job uses OpenBoxes' own user form as a local admin, sets a random
  password nobody knows (sign-in is through Keycloak) and switches the account on (the form always
  creates it inactive). Accounts are not switched off when someone leaves the team: Keycloak already
  refuses them. Roles and locations inside OpenBoxes are still set by hand.
- Errors for one person do not stop the others; the exit code is 1 if anything failed.
- OpenMES (production; replaced Carbon on 2026-11-30): people of ทีมผลิต / ผู้ดูแลระบบ get an OpenMES
  account through its admin API (`POST /api/v1/users`), signed in as its local admin (`OPENMES_ADMIN_USERNAME`,
  `OPENMES_ADMIN_PASSWORD`; password sign-in is allowed only for `KG_LOCAL_LOGIN_USERS`). Username = employee
  code (OpenMES matches the Keycloak sign-in on it), a random password nobody knows, role from the person's
  OPENMES row on the User form (`OPENMES_ROLES`, default operator → Operator, supervisor → Supervisor,
  admin → Admin). No OPENMES role → reported, not created. OpenMES names take letters, digits and spaces only
  (no Thai vowel / tone marks): a Thai name it refuses is replaced by the employee code.

- ConstructionERP (construction, 2026-12-01; the copy in `poc/cerp`): people of ทีมก่อสร้าง / ผู้ดูแลระบบ with a
  CERP row on the User form get an account through its admin API (`POST /api/v1/users/`), signed in as its sync
  account (`CERP_URL`, `CERP_SYNC_CODE` default KGSYNC, `CERP_SYNC_PASSWORD`; password sign-in allowed for it by
  ConstructionERP's `KGARDEN_LOCAL_LOGIN`). Employee code (upper case there) = how ConstructionERP matches the
  Keycloak sign-in; random password nobody knows; role `CERP_ROLES` (superadmin/admin → admin,
  project_manager/approver → manager, accountant/purchaser → editor, viewer → viewer). The role follows the
  User form; an account whose person left those teams, lost the CERP row or was disabled is switched off
  (accounts with no person in ERPNext, such as KGSYNC, are left alone). Projects come at sign-in from the
  Keycloak claims. Tested: K1004 created as editor, a second run changes nothing.

## In-app permissions (role + scope)

They stay on the ERPNext User form (table "แอปที่เข้าใช้ได้": app, role, scope such as a warehouse
or a project; no scope row = everything). The team decides which apps a person may open; these rows
decide what they may do inside. A team app without a row = may sign in, has no role (sees nothing).

- Keycloak: every client has mappers (`poc/keycloak/setup-teams.sh`) giving the claims ConstructionERP
  already reads from ERPNext: `kg_app`, `kg_access`, `kg_role`, `kg_scopes`, `kg_scope_doctype`,
  `kg_scope_refs`, `kg_superadmin`, `kg_employee_code`. ConstructionERP with `KGARDEN_ACCESS_ENABLED`
  works unchanged: K1004 (purchaser, one project) got role `editor` and saw only that project.
- OpenBoxes: no scope → the role everywhere; scopes → the role at those locations only.
  `OPENBOXES_LOCATIONS` maps ERPNext warehouses to OpenBoxes location names (JSON); without an
  entry, the warehouse name minus its company suffix is tried. A warehouse with no location is an
  error. OpenBoxes ignores an empty location list, so taking every location away needs a person.

ERPNext side: `kgarden.access.people.people` (kgarden app), callable only by a `KG Access Service`
account; `kg.sync@example.com` is provisioned by `kg.sh provision` (`KG_SYNC_API_KEY/SECRET`).
Keycloak side: client `kg-access-sync` with a service account (`poc/keycloak/setup-realm.sh`).

```bash
export ERPNEXT_URL=http://erp.localhost:8000 ERPNEXT_API_KEY=... ERPNEXT_API_SECRET=...
export KEYCLOAK_URL=http://localhost:8020 KEYCLOAK_REALM=kgarden KEYCLOAK_CLIENT_ID=kg-access-sync KEYCLOAK_CLIENT_SECRET=...
export OPENBOXES_URL=http://localhost:8022 OPENBOXES_USERNAME=... OPENBOXES_PASSWORD=...   # optional
export OPENBOXES_LOCATIONS='{"คลังวัตถุดิบ - KG": "Main Warehouse"}'
export OPENMES_URL=http://localhost:8026 OPENMES_ADMIN_USERNAME=admin OPENMES_ADMIN_PASSWORD=...   # optional
export CERP_URL=http://localhost:8027 CERP_SYNC_CODE=KGSYNC CERP_SYNC_PASSWORD=...   # optional
python3 sync/access_sync.py --dry-run
python3 sync/access_sync.py --password-file ~/secure/new-passwords.tsv
python3 -m unittest discover -s sync      # plan logic
```

Tested 2026-11-27 on the Phase 0 stack: three people created and put in their team groups, OpenBoxes
account for the warehouse person, a second run changes nothing, a team change moves the groups, a
person disabled in ERPNext is disabled in Keycloak. K1002 signed in to OpenBoxes after changing the
temporary password.
