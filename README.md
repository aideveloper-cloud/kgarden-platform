# K Garden Platform

Deployment and end-to-end tests for the K Garden stack around ERPNext (with the `kgarden` Frappe app).

```
deploy/   The K Garden ERPNext stack on ServerKG (compose, kg.sh, image build); see deploy/README.md
scripts/  End-to-end tests of sign-in and app access against a LOCAL ERPNext (never production)
services/openboxes-bridge/  Rust: ERPNext items -> OpenBoxes, OpenBoxes stock -> ERPNext (mirrored ledger)
```

**Retired 2026-11-27:** the Go MES (`services/mes`), the floor tablet UI (`apps/floor`) and the Go
bridges (`services/wms-bridge`, `services/cerp-bridge`) with their tests. The platform plan moves to
OpenBoxes (warehouse), OpenMES (production) and Keycloak (sign-in), with new bridges in Rust and
Python. The old code is in this repository's history (last commit with it: `0a2c8dc`); use it as the
reference behaviour when porting the ConstructionERP bridge.

## App access, managed in ERPNext (`kgarden` app, `kgarden.access`)

People and their access to every K Garden app are managed in one place: the User form in ERPNext
(Roles & Permissions tab, "K Garden: สิทธิ์เข้าใช้แอป"). Decided 2026-11-18.

- **KG App** lists the apps (ERPNEXT desk, WMS, CERP) with their roles and scope
  (WMS: Warehouse, CERP: Project). Each app has an access role `KG App: <code>`.
- A user's table **แอปที่เข้าใช้ได้** grants app + role (+ scope). Not in the table = cannot use the app.
  **ผู้ดูแลระบบสูงสุด** (`KG Super Admin`) opens every app as admin. Only a super admin may change
  these fields; everything is logged in the user's activity.
- Saving the user syncs Frappe roles: the access role of each granted app, the ERPNext roles of the
  desk app's role (no desk app = Website User, no desk), KG Super Admin + System Manager for a super admin.
- **Sign-in (OpenID Connect):** each app has an OAuth Client in ERPNext allowing only its access role
  and KG Super Admin, so ERPNext itself refuses to sign anyone else in (a Thai "ไม่มีสิทธิ์เข้าใช้" page).
  The userinfo (`frappe.integrations.oauth2.openid_profile`) adds `kg_app`, `kg_role`, `kg_scopes`,
  `kg_scope_doctype`, `kg_superadmin`, `kg_employee_code` for the app asking.
- **Losing access** (row removed, user disabled) revokes that app's OAuth tokens at once; apps poll
  `kgarden.access.api.access_changes` to end their own sessions.
- **Shared tablets (WMS POS):** employee code + PIN (`set_pin` by a super admin, stored as a hash in
  KG User PIN) checked by `kgarden.access.api.verify_pin` with the app's service account
  (role `KG Access Service`); rate-limited per employee code.
- Integration accounts (`integration@`, `cerp.integration@`) are not managed by this form.
- **WMS (production-pos, branch `feat/kgarden-access`, `KGARDEN_ACCESS_ENABLED`)**: POS tablets unlock
  with employee code + PIN at a chosen warehouse (verify_pin with the warehouse as scope, service account
  `wms.access@example.com`), the cut/receipt operator is that person; the dashboard has
  "เข้าสู่ระบบด้วย K Garden"; password login only for `KGARDEN_LOCAL_LOGIN` (break-glass);
  `php artisan kgarden:sync-access` (every minute) strips rights and ends sessions of people who lost
  WMS access. ERPNext role → WMS role: superadmin → super-admin, admin/supervisor → warehouse-admin,
  operator → warehouse-pos; scopes (ERPNext warehouses) → user_outlets. While the flag is off the WMS
  works exactly as before (warehouse PINs, local passwords).
- **ConstructionERP (branch `feat/th-kgarden-access`, `KGARDEN_ACCESS_ENABLED` + its OIDC settings)**:
  its existing OIDC sign-in now works with ERPNext (authorization endpoint from discovery, `state`,
  client secret posted, empty `sub` falls back to the email) and fixes a returning-user refusal.
  ERPNext role → local role: superadmin/admin → admin, project_manager/approver → manager,
  accountant/purchaser → editor, viewer → viewer (`KGARDEN_ROLE_MAP` overrides). Project scope →
  membership of a "K Garden access" team per project (no scope = every project). The retired cerp-bridge
  copied ConstructionERP projects into ERPNext so any project could be granted; its successor must too. Password login only for
  `KGARDEN_LOCAL_LOGIN`. A poller (`KGARDEN_ACCESS_POLL_SECONDS`) ends sessions on lost access or a new
  role (`password_changed_at`).

```bash
ERPNEXT_ADMIN_PASSWORD=... scripts/e2e_access.sh     # 25 checks through the real sign-in flow (local site only)
ERPNEXT_ADMIN_PASSWORD=... WMS_URL=http://127.0.0.1:8300 WMS_APP_DIR=... scripts/e2e_wms_auth.sh   # 14 checks
ERPNEXT_ADMIN_PASSWORD=... CERP_URL=http://127.0.0.1:8200 scripts/e2e_cerp_auth.sh   # 11 checks
```

## Local development

Needs the local bench (`erp.localhost`, PostgreSQL container on port 15432) with the `kgarden` app.
Copy `.env.example` to `.env` and fill it in. Never point the scripts at production.
