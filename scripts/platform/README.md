# K Garden platform tests (dev Mac + ServerKG)

End-to-end checks of the platform as the people use it: one sign-in (Keycloak), the ERPNext home page, the team
gate, OpenBoxes (warehouse), OpenMES (production, on ServerKG) and the production stock flow through both bridges.
Rebuilt on 2026-12-01 here in the repository (the first versions lived in a temporary folder and were lost).

| Script | Checks |
|---|---|
| `test_openboxes_login.py` | OpenBoxes → Keycloak (state, nonce), sign-in + new session, sign-out ends Keycloak, refusals (unverified email, no account), password / `/api/login` only for the allow-list, no sign-up |
| `test_home_and_gate.py` | team gate per app, everyone lands on the K Garden home page, which lists only that person's modules and department overviews (warehouse figures refused to others), single sign-on into OpenBoxes and OpenMES, home sign-out, ERPNext desk rules, a refused person switching code (Thai refusal page), ERPNext's /login going straight to the K Garden sign-in (/login?local=1 keeps the employee-code form for admin accounts) |
| `test_landing.py` | everyone lands on the home page (the User form's landing app no longer skips it); a module chosen there opens on the person's to-do page (k1004 → ConstructionERP purchasing, t0001 → OpenBoxes receiving); OpenBoxes remembers the warehouse |
| `test_openmes_login.py` | OpenMES → Keycloak (state, nonce, no second password), Thai refusal without an account, line assignment by the access sync → work order queue, sign-in from a tab left on an admin page lands on the operator screen, Thai UI, sign-out, gate, password / PIN off |
| `test_production_flow.py` | ERPNext Work Order → OpenMES → batch (good + scrap) → OpenBoxes (−materials, +goods) → one ERPNext Manufacture at material cost; no double posts (also without state); the ERPNext Work Order linked and closed when OpenMES finishes it short; the tablet way (scrap on the order, Done without a quantity) counts only the good ones; scrap reported after Done (before or after the bridge ran) takes the goods off once (OpenBoxes write-off, ERPNext Material Issue); OpenMES material stock equals OpenBoxes on hand at the line; material shortage refused and waits. Run it with the scheduler held (`run_all.sh` does): OpenMES allows 30 order calls a minute |
| `test_document_numbers.py` | OpenMES running numbers: Work Order made without a number → MO-YYYY-##### (next one +1), a typed number kept, batch BT- with the next LOT-, opt-out batch without LOT, scrap SC-, issue IS-; test orders cancelled |
| `test_cerp_login.py` | ConstructionERP copy (http://localhost:8027): K Garden sign-in by employee code (K1004 → editor), state + nonce, code replay refused, no second password prompt, sign-out ends Keycloak, production team refused, password sign-in only for the sync account |
| `test_site_issue_flow.py` | Construction: OpenBoxes outbound movement depot → site → one ERPNext Material Issue on the site's Project at cost → one INBOUND in ConstructionERP site stock; nothing twice |
| `test_purchase_receipt_flow.py` | Purchasing: priced ERPNext PO → `openboxes-bridge orders` → inbound waiting in OpenBoxes (no second one) → warehouse receives 4 of 5 → one Purchase Receipt against the PO at the PO price → PO 80% received, item has a cost; nothing twice |
| `test_open_from_erpnext.py` | ConstructionERP from inside ERPNext: the home page's KGF-Construction (`/kgarden-open?app=CERP`) lands on the person's ConstructionERP to-do page without a second sign-in; "เปิดใน KGF-Construction" on linked Project / Supplier / PO / PR / PI opens that page; paths leaving ConstructionERP ignored; buttons only for people with ConstructionERP access; the desk's K Garden tile opens the home page, which has the warehouse dashboard for warehouse people only (17 checks) |
| `test_home_overview.py` | the home page's combined overview ("ภาพรวมทั้งหมด"): every module a person may open, each limited to what they may see there (construction by project, warehouse by depot, ERPNext by list rights), one do-first list across them; refused when not signed in (17 checks) |
| `test_dept_dashboards.py` | construction (/kpi/construction) and production (/kpi/production) dashboards: only for that department (card, sidebar, data, page), construction limited to the person's projects, figures as in ERPNext (18 checks) |
| `test_admin_sees_all.py` | the test super admin t0009 sees every module, every department dashboard and every module in the overview (8 checks) |
| `test_cerp_purchasing.py` | Construction purchasing (cerp-bridge): ERPNext supplier → ConstructionERP contact; approved CERP PO (VAT) → one ERPNext PO in K Garden on the project; CERP-only vendor waits; edit + re-approve → old PO cancelled, new booked; goods receipt → Purchase Receipt; payable invoice with retention → Purchase Invoice; ERPNext Payment Entry with WHT → CERP payment, invoice paid when outstanding 0; nothing twice (23 checks) |
| `test_crm_login.py` | KGF-CRM (http://localhost:8031, poc/crm patch 0003) → Keycloak client `crm` (state, nonce, PKCE), t0009 made as super admin without a password, no second password after the home page, k1004 refused by the team gate, forged state, password sign-in and API token only for `admin`, sign-out ends Keycloak, back-channel logout, sales person t0006 (ทีมขาย) as Sales Representative (19 checks) |
| `test_mrp_login.py` | KGF-MRP (frePPLe, http://localhost:8032, poc/mrp patch 0002) → Keycloak client `mrp` (state, nonce, PKCE), t0009 made as superuser and k1003 as planner without a password, no second password after the home page, a second sign-in keeps the first session, k1004 refused by the team gate, forged state, password / basic auth only for `admin` and `erpnext.bridge`, sign-out ends Keycloak, back-channel logout (27 checks: also a brand-new k1003, the tile, the menu sign-out, planner kept out of the user admin; k1003 password `KC_MRP_TEST_PASSWORD` in test.env) |
| `run_all.sh` | all of them, spaced for OpenMES' sign-in throttle |
| `setup_local.py` / `restore_local.py` | prepare / clean the local ERPNext (test people, Social Login Key, app addresses; bridge Stock Entries and test Work Orders) |

## What must be running

* dev Mac: Colima `default` with `erpnext-postgres`, `kg-obtest-keycloak-1` (http://kc.localhost:8020),
  `kg-obtest-openboxes-1` + db (http://localhost:8022/openboxes);
  `kg-obtest-keycloak-1` now runs on Postgres (2026-12-19, after its built-in H2 file was lost to a `docker system
  prune` once and corrupted once, killed while the VM was out of memory): `docker compose -p kg-obtest -f
  poc/keycloak/compose.mac.yaml --env-file poc/keycloak/.env up -d` (kg-keycloak-db, volume kg-keycloak-pg; Keycloak
  mem_limit 1g). To rebuild it from nothing: setup-realm.sh, put each client secret back from poc/keycloak/.env
  (kcadm update clients/<id> -s secret=...), setup-teams.sh, the access sync, then by hand t0001 (ทีมคลัง + ทีมบัญชี),
  t0003 (nobody@example.com, ทีมคลัง), t0005 (t0002@example.com, email NOT verified, ทีมคลัง) with T_PW, and the test
  passwords from test.env (t0009, k1004, k1003, t0006);
  KGF-MRP `kg-mrptest-*` (http://localhost:8032); bench Redis (`redis-server config/redis_cache.conf`,
  `redis_queue.conf`) and `bench serve --port 8000` in `~/frappe-bench`.
* ServerKG: OpenMES in `~/server/apps/kgarden-openmes`.
* tunnels from the Mac: `ssh -N -L 8026:127.0.0.1:8026 server@192.168.1.10` (OpenMES) and
  `ssh -N -R 127.0.0.1:8025:127.0.0.1:8020 server@192.168.1.10` (OpenMES' backend → the Mac's Keycloak).
* `services/openboxes-bridge`: `cargo build --release`.

## Secrets (never in this repository)

`~/.config/kgarden/` (mode 700; files 600):
* `test.env`: `KC_ADMIN_PW` (test Keycloak admin), `T_PW` (t0001 / t0003 / t0005), `OB_ADMIN_PW` (OpenBoxes admin),
  `KC_TEST_USER_PASSWORD` (t0002), `KC_SALES_TEST_PASSWORD` (t0006, ทีมขาย), `OPENMES_ADMIN_PASSWORD` (OpenMES admin on ServerKG); optional `KC_ERPNEXT_SECRET`.
* `sync.env`: the access sync's ERPNext key (kg.sync@example.com) and ConstructionERP's sync account (`CERP_URL`, `CERP_SYNC_CODE`, `CERP_SYNC_PASSWORD`); `test.env` also holds `KC_CERP_TEST_PASSWORD` (k1004) and `KC_ADMIN_TEST_PASSWORD` (t0009, the test super admin: setup_local.py + sync/access_sync.py, then a permanent password set in Keycloak).
* `bridge.env`: the settings of both bridges (`ERPNEXT_*` for the user kg.bridge@kgarden.test, `OPENBOXES_*` for the
  account erpnext.bridge, `BRIDGE_WAREHOUSES`, `OPENMES_URL` / `OPENMES_API_KEY` (an `omk_` ERP key), `OPENMES_LINES`,
  state files under `~/.local/state/kgarden/`).
Scripts read them with `common.load_env` and never print them.

```bash
cd ~/frappe-bench/sites && ../env/bin/python -I ~/Desktop/kgarden-platform/scripts/platform/setup_local.py
~/Desktop/kgarden-platform/scripts/platform/run_all.sh
cd ~/frappe-bench/sites && ../env/bin/python -I ~/Desktop/kgarden-platform/scripts/platform/restore_local.py   # when done
```
