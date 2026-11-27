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
- Carbon: people of a team that uses Carbon are invited through Carbon's own invite form (Carbon CE
  has no API: API keys are Enterprise). The sync signs in as its Carbon admin (`CARBON_ADMIN_EMAIL`):
  a magic link minted and verified with the stack's service-role key (`CARBON_SERVICE_ROLE_KEY`),
  turned into a Carbon session by Carbon's `/callback`; who already exists is read (only) through the
  REST API with the same key. The employee type follows the person's Carbon role on the User form
  (`CARBON_ROLE_TYPES`, default operator → พนักงานผลิต, supervisor → หัวหน้างานผลิต, admin → Admin).
  **Carbon CE has one employee type, Admin**; the others come with Enterprise (PERMISSIONS), which the
  plan now buys. A person with no Carbon role, or whose type does not exist yet, is reported and not
  invited, so nobody becomes Admin by accident. Tested: K1003 invited, then signed in through
  Keycloak; dry runs for no role / operator / admin give skip / skip (no type) / invite as Admin.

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
export CARBON_URL=http://erp.carbon.localhost:8086 CARBON_API_URL=http://api.carbon.localhost:8086 \
       CARBON_ADMIN_EMAIL=... CARBON_SERVICE_ROLE_KEY=...   # optional
python3 sync/access_sync.py --dry-run
python3 sync/access_sync.py --password-file ~/secure/new-passwords.tsv
python3 -m unittest discover -s sync      # plan logic
```

Tested 2026-11-27 on the Phase 0 stack: three people created and put in their team groups, OpenBoxes
account for the warehouse person, a second run changes nothing, a team change moves the groups, a
person disabled in ERPNext is disabled in Keycloak. K1002 signed in to OpenBoxes after changing the
temporary password.
