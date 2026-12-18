# OpenMES (Production, replaces Carbon — decided 2026-11-30)

Carbon was too complex for K Garden's lines and its API / per-module rights are Enterprise-only. OpenMES
(github.com/Mes-Open/OpenMes, AGPL-3.0, Laravel + PostgreSQL) is a small-plant MES: work orders, production
runs (batches) and their steps on tablets, good / scrap with reasons, materials, and an **ERP integration
API in the open core** (`/api/v1/erp/*`, `omk_` keys with scopes): import products, materials, BOMs,
routings and work orders; read results with `?include=consumption,scrap,costs`; webhooks.

Tested version: **v0.29.3** (published image tag `0.29.3`; our build `0.29.3-kg16` = patches 0001–0011 on ServerKG, `-kg15` kept to roll back to; `0.29.3-kg21` = patches 0001–0016 on KB-PC-07 (the 0016 string for the modules tab ships with the next build), `-kg20` back to `-kg13` kept).

## Patches (apply to a v0.29.3 checkout, build with the upstream compose file)

| Patch | What |
|---|---|
| `0001-keycloak-login.patch` | `KeycloakController`: `/login` goes straight to Keycloak (state + nonce, `prompt=login` by default for shared tablets, `ui_locales=th`); the callback matches username = employee code (else a **verified** email), never creates accounts, rotates the session, keeps the id_token; sign-out ends the Keycloak session (`id_token_hint`) and returns to `/login`. Password and PIN sign-in only for `KG_LOCAL_LOGIN_USERS` (default `admin`) via `/login?local=1`. Thai refusal pages; log lines `K Garden sign-in …`. |
| `0002-thai.patch` | `lang/th.json`: the 807 strings of the operator screens, sign-in, layouts and shared components (admin screens still English), `th` in `available_locales`, and one locale list (`AppServiceProvider` used its own). Thai is chosen in Settings → System → language (DB setting `language`), not by `APP_LOCALE`. |
| `0003-document-numbers.patch` | Automatic running numbers, ERPNext style `PREFIX-YYYY-#####`, restarting at 00001 each year: Work Orders made in OpenMES without a number `MO-` (a number typed in, and ERPNext orders from the bridge, keep theirs), batches `BT-`, scrap reports `SC-`, issues `IS-`. One counter per series, year and tenant in table `document_series` (`INSERT … ON CONFLICT … RETURNING`, safe with several workers); the number is set when the record is created and never changes. New column `document_no` on batches / scrap_entries / issues; the migration numbers existing rows in the order they were made. Prefixes in `config/kg_numbering.php` (env `KG_NUMBER_PREFIX_WORK_ORDER` …). Screens show the numbers (Thai: เลขที่เอกสาร); the Work Order form says อัตโนมัติ (เว้นว่างไว้). LOT numbers are automatic by default on new batches (operator form ticked, API unless `auto_lot=false`) from OpenMES' own LOT sequence, skipped quietly when no sequence is set. |
| `0004-kgf-branding.patch` | K Garden look (2026-12-01): shown as **KGF-Production**. KGF logo and mark replace `logo_open_mes*.png` (same file names, so every screen picks them up), KGF favicon / app icons, manifest name, accent colour KGF orange (`--om-accent` #d97f06 light / #f5a623 dark), larger logo on the sign-in page. Screen texts that say “OpenMES” show “KGF-Production” (one rule in `lib/i18n.js`; technical names such as the `X-OpenMES-Timestamp` header stay). The sign-in refusal page and the two-factor app entry also say KGF-Production. Server setting `APP_NAME=KGF-Production` in `.env` (tab title). |
| `0005-backchannel-logout.patch` | One sign-out for all K Garden apps: the sign-in remembers its Keycloak session (`sid`, in the cache); `POST /auth/keycloak/backchannel-logout` (no CSRF; a logout_token checked against Keycloak's keys, issuer, audience, age) deletes that OpenMES session. |
| `0006-thai-operator-screens.patch` | More Thai (2026-12-01): every string on the operator screens (queue, workstation, SN labels, packing station), the shared tables, filters and date pickers, and the supervisor screens - 272 more, `lang/th.json` now 1097. Operator tab titles go through the translation too. |
| `0007-complete-short-orders.patch` | An order whose batch ended short of plan (e.g. scrap: 3 of 4) waits between batches (PENDING) and could never be finished - another batch would exceed the plan and only running orders could be completed. Now an order that has produced something can be completed while it waits (API `POST /work-orders/{id}/complete` and the supervisor's Done button), so the ERPNext Work Order is closed too. The supervisor's action buttons go through the translation. |
| `0008-scrap-not-counted-as-made.patch` | Found in the hands-on test 2026-12-17: on the tablet the operator reports scrap on the order, then presses Done, which sends no quantity, and OpenMES counted the whole batch target as made (3 made with 1 scrapped → 3 posts in stock and in ERPNext). A batch finished without a quantity now counts its target less the scrap reported since the batch was made (order-level scrap is attributed to the completing step, so it counts once). Materials stay as allocated for the target: the scrapped piece used them. A quantity sent with the step (API) is kept as before. Scrap reported after Done: see 0009. |
| `0009-late-scrap-lowers-made.patch` | Scrap reported on an order (no step) while none of its batches is open — after Done (tablet with 0010, API, mobile) or between two batches, which 0008 never claimed — is taken off the good quantity of the order's last finished batch and of the order — when that batch's count was implied (target less its scrap); a good quantity the operator entered (3 of 4) already left the scrap out and stays — and bound to that batch's last step, so it can no longer be changed or deleted. Not in transfer flow. The openmes-bridge writes the extra goods off in OpenBoxes (`openmes-<order>-p<n>r<written off>-scrap`, a Material Issue in ERPNext). The ERPNext Work Order keeps its submitted Manufacture, so its produced quantity is not lowered; stock and cost are. |
| `0010-scrap-on-finished-orders.patch` | The tablet's order page shows the scrap Report button on a DONE order too (hidden only when CANCELLED), so a piece found bad after Done is reported where the operator works; 0009 takes it off the good quantity. The queue lists the 10 latest finished orders of the line. |
| `0011-thai-everywhere.patch` | Thai on every screen (2026-12-18): `lang/th.json` 1098 → 4478 strings (the admin screens, settings, reports and every server message), Laravel's own messages in `lang/th/` (form validation, sign-in, pagination, password reset). 120 server flash messages, 6 validation/abort messages and 38 texts written straight into pages did not go through the translation at all ("Step completed." on the tablet); they do now. Translations batch-made against the existing glossary (ใบสั่งผลิต, รอบผลิต, สถานีงาน…), placeholders checked. |
| `0012-stock-overview.patch` | Warehouses > ภาพรวมคลัง (`/admin/stock-overview`, access tab `materials`), the view the factory used in production-pos (pos.kgarden.co.th/dashboard): a card per warehouse (materials in stock, totals per unit, movements today), today's receipts/issues, out-of-stock materials and the latest 100 stock movements, filterable by warehouse. Read-only. Data: `import/pos-import.php` (2026-12-18). |
| `0013-thai-lookup-labels.patch` | 61 labels that pages keep in lookup tables and translate at render time had no Thai yet (found checking KB-PC-07 after kg17): report date presets (เมื่อวาน, เดือนนี้…), stock movement types and sources on the material page, machine-counter states, inspection results. The material page names history imported from production-pos (`นำเข้าจาก pos เดิม`). |
| `0014-thai-all-strings.patch` | Thai for every key in `lang/en.json` (2026-12-18): th.json 4,555 → 7,636 strings (settings, access rights, module descriptions, connectivity, workforce, reports); 4 labels that skipped `__()` (menu role, planner priority filter, supervisor Back, counter machine source); Thai baht in the currency list; automatic downtime reasons named in the app language. KB-PC-07 master data (reasons, issue types, material types, label templates, dashboard widgets) renamed in Thai in the database and its currency set to THB — data, not in the patch. |
| `0015-seeders-keep-renamed-data.patch` | The container seeds reference data on every start; line statuses and view templates were matched on their English name and material and issue types had name (and on/off) overwritten, so a Thai rename came back in English or as a second set after a restart. They now insert what is missing only. |
| `0016-thai-roles-maintenance.patch` | Role names (users list and form, access-rights headers), maintenance event types and schedule frequencies go through `__()`. |

Settings (backend env): `KEYCLOAK_ISSUER` (browser address of the realm), `KEYCLOAK_INTERNAL_ISSUER` (as the
server reaches it), `KEYCLOAK_CLIENT_ID=openmes`, `KEYCLOAK_CLIENT_SECRET`, `KEYCLOAK_PROMPT` (default
`login`), `KG_LOCAL_LOGIN_USERS`. Always set `OPENMES_TELEMETRY=false` (it reports to getopenmes.com by
default). Keycloak: client `openmes` (`setup-realm.sh`), team gate `gate-openmes` for ทีมผลิต and
ผู้ดูแลระบบ (`setup-teams.sh`).

Modules switched on for K Garden (Settings → Modules): reports, materials, quality, erp — the rest off.

## Tested 2026-11-30 (Mac test stack, Keycloak at kc.localhost:8020)

* ERP API, 9 checks: materials / product / BOM (FG-POST = 2 × RM-PIPE + 1 × RM-PLATE) / work order import,
  operator run of 5 → 4 good + 1 scrap with reason → `include=consumption,scrap` gives 10 pipes, 5 plates,
  scrap 1 with its reason.
* Sign-in, 15 checks: straight to Keycloak with state/nonce/prompt, Thai refusal without an account, sign-in
  with session rotation, Thai UI, sign-out ends Keycloak, other team refused by the gate, password and PIN off
  for non-listed accounts. Note `/login` is throttled to 10 a minute per address.

## On ServerKG (2026-11-30, replaces Carbon)

`~/server/apps/kgarden-openmes` (compose project `kgarden-openmes`, Colima `default`, 127.0.0.1:8026): the upstream
`docker-compose.yml` + `Caddyfile` + `compose.override.yml` (Keycloak settings), `.env` mode 600 (generated
passwords, `OPENMES_TELEMETRY=false`, `OPENMES_VERSION=0.29.3-kg1`, image built on the dev Mac and loaded with
`docker save | ssh … docker load`). Keycloak: browsers use `http://kc.localhost:8020`, the backend
`http://host.lima.internal:8025` (the Mac's `ssh -R 8025:127.0.0.1:8020` tunnel). From the Mac:
`ssh -N -L 8026:127.0.0.1:8026 server@192.168.1.10` → http://localhost:8026. After changing the plant language in
the database, restart the backend (Octane reads it once per worker). Modules: reports, materials, quality, erp;
line POST-LINE; ERP key for the bridge.

Checked there: sign-in 15/15, home page 14/14 (production tile → OpenMES; other teams refused), access sync
creates OpenMES accounts (t0002; a Thai name OpenMES refuses becomes the employee code), and Work Order
MFG-WO-2026-00046 (4 × FG-POST, 3 good + 1 scrap) → OpenBoxes → ERPNext Manufacture MAT-STE-2026-00407 (3 posts at
380.36 = all material used). Logs: no errors (Postgres reports `system_settings` missing 26 times on the very
first start, before the migrations create it).

## K Garden settings (2026-12-01)

* **One K Garden sign-in**: `KEYCLOAK_PROMPT=` (empty) in `.env`, so OpenMES does not ask for the password again
  when the person already signed in at the home page (the patch's default `login` asked every time; people found
  two password prompts too many). Signing out on a shared tablet still ends the Keycloak session.
* **Lines**: an operator without a line sees "ไม่ได้กำหนดไลน์ผลิต" and nothing to do. The access sync puts every
  OpenMES person on their lines (OPENMES scope rows → `OPENMES_LINES`, else every active line); with one line
  OpenMES opens its work order queue straight away.
* **LOT numbers**: one LOT sequence for all products, `LOT-2026-00001`, yearly reset:
  `tail -n +2 poc/openmes/lot-numbering.php | docker exec -i kgarden-openmes-backend php artisan tinker`
  (Settings → LOT sequences shows it; a product can get its own).
* **Document numbers (kg3/kg4, 2026-12-01)**: DB backed up first (`backups/openmes-before-kg3-…sql.gz`,
  `…-kg4-…`); existing rows numbered BT-2026-00001…00009, SC-2026-00001…00005. Test
  `scripts/platform/test_document_numbers.py` (8 checks: MO consecutive, typed number kept, BT, LOT, opt-out, SC,
  IS) passes; its Work Orders are cancelled at the end, their numbers stay used.
* **Thai lists**: statuses, downtime reasons, scrap reasons and issue types are seed data, not translations:
  `tail -n +2 poc/openmes/thai-master-data.php | docker exec -i kgarden-openmes-backend php artisan tinker`.

## Open

* ServerKG disk: on 2026-12-01 the Colima disk filled up (100%, image versions loaded for each deploy, 2-3 GB each): OpenMES' database and ERPNext's queue Redis could not write until old images were removed. Keep only the running and previous version of each image (`docker rmi` the rest) and watch `docker system df`.

* Done 2026-12-01: currency THB (system setting `default_currency` set with tinker); ERPNext Work Orders follow OpenMES (linked Manufacture, closed when DONE); bridges run every minute (services/scheduler).

* Bridges: ERPNext → OpenMES (items, BOM, work orders) and OpenMES → OpenBoxes (consumption + receipt), then
  the existing ERPNext Manufacture mirror. Installation currency THB (default PLN). The ERP read showed the
  order still `PENDING` after production — check.
* Accounts: the access sync should create OpenMES users (username = employee code) for ทีมผลิต.
* Thai for the admin / supervisor screens (≈2,100 more strings).

## production-pos import (KB-PC-07, 2026-12-18)

`import/pos-import.php` loads a one-off snapshot of production-pos (pos.kgarden.co.th, read through a signed-in browser) into
OpenMES: 4 warehouses (`WH-*`, kind raw material), 97 raw materials (`external_system` = `production-pos`, pos group / Spoolman /
standard weight in `extra_data`), per-warehouse balances (`warehouse_stocks`, total 35,460 = the pos ledger) and the 365 pos stock
ledger rows as `stock_movements` history (`source_type` = `pos_import`, `source_id` = pos ledger id). Re-runnable. The data file
(real stock) is not in the repo. The balances export of pos misses rows whose product moved warehouse (RM-W32-W, RM-W38-W at
WH-DECHA-MESH): take balances from the per-warehouse columns of the materials export. Run with
`php artisan tinker --execute="$(cat pos-import.php)"` and the data at `/tmp/pos-20261218.txt`.
