# Phase 0 test stack (ServerKG)

Trial installs for the platform plan (OpenBoxes, OpenMES, Keycloak): to measure
memory, try sign-in through Keycloak and the shop floor on a tablet, and map data. Test data only;
nothing is published to the internet. Started 2026-11-27.

| What | Where on ServerKG | Reach it from the LAN |
|---|---|---|
| Keycloak 26.4 (`start-dev`), DB `kgarden_keycloak` in `kgf-postgres` | `~/server/apps/kgarden-poc` (compose project `kgarden-poc`, Colima `default`) | `ssh -N -L 8020:127.0.0.1:8020 server@192.168.1.10` → http://localhost:8020 |
| OpenBoxes v0.9.9-hotfix1 + MariaDB 10.11 | same project; image `kgarden/openboxes` built for arm64 from the release WAR (upstream ships amd64 only) | `-L 8022:127.0.0.1:8022` → http://localhost:8022/openboxes |
| OpenMES 0.29.3 + K Garden patches (`poc/openmes`), PostgreSQL 17 | `~/server/apps/kgarden-openmes` (compose project `kgarden-openmes`, Colima `default`), 127.0.0.1:8026 | `ssh -N -L 8026:127.0.0.1:8026 server@192.168.1.10` → http://localhost:8026 |

**Production (2026-11-30): OpenMES replaced Carbon** (Carbon: too complex for K Garden's lines, API and
per-module rights Enterprise-only; it was removed from ServerKG, the dev Mac and this repository the same day).
`services/openmes-bridge` sends ERPNext items, default BOMs and open Work Orders to OpenMES and posts what the
floor made and used into OpenBoxes; `services/openboxes-bridge` turns each result into one ERPNext Manufacture.
See `poc/openmes/README.md` and the bridge's README.

**One K Garden sign-in (decided 2026-11-30):** one sign-in page for everyone, and the person's user decides
which modules they get, instead of a sign-in per system. People start at ERPNext's K Garden home page
`/kgarden-apps` (kgarden app): a guest goes straight to the Keycloak form, then sees only the modules their
User form grants (KG App access; ERPNext desk only with `KG App: ERPNEXT`). Every app uses the same Keycloak
address (dev: `http://kc.localhost:8020`; one cookie, so no second password): OpenBoxes `OIDC_ISSUER`,
ERPNext's Social Login Key `base_url`, OpenMES `KEYCLOAK_ISSUER`. Every team may sign in to
ERPNext (`setup-teams.sh`) for the home page; the team gate still refuses other teams' apps. OpenMES (shared
shop-floor tablets) always asks for the password (`prompt=login`). Signing out on the home
page ends the Keycloak session (next sign-in asks for the password); apps already open keep their own session
until they sign out (Keycloak back-channel logout per app: not done yet). Test: 14 checks in one browser
(home → OpenBoxes / production, refusals, sign-out) passed with the OpenBoxes and ERPNext suites.

One Keycloak for every app: `setup-realm.sh` and `setup-teams.sh` take `KC_CONTAINER` (default
`kgarden-poc-keycloak-1`) and run against another Keycloak with its own `.env`, e.g. the dev Mac's test Keycloak
(`KC_CONTAINER=kg-obtest-keycloak-1`); `setup-realm.sh` now also gives an existing realm the K Garden name, Thai
and sign-in rules. OpenMES on ServerKG uses the dev Mac's Keycloak, the one the OpenBoxes tests use: its backend
reaches it as `KEYCLOAK_INTERNAL_ISSUER=http://host.lima.internal:8025/realms/kgarden` through, from the Mac,
`ssh -N -R 127.0.0.1:8025:127.0.0.1:8020 server@192.168.1.10` (sign-in to OpenMES only works while the Mac and
this tunnel are up), and browsers through `http://kc.localhost:8020`.

Secrets: `~/server/apps/kgarden-poc/.env` and `~/server/apps/kgarden-openmes/.env` (mode 600).

Notes
- Colima did not forward host port 8021, so OpenBoxes uses 8022.
- OpenBoxes starts with its default `admin` / `password`: change it before anyone else uses it.
- Idle memory: Keycloak ~465 MB, OpenBoxes + MariaDB ~1.4 GB (2026-11-27), OpenMES ~550 MB (4 containers, 2026-11-30).

K Garden depots in OpenBoxes (idempotent; names = ERPNext warehouse without " - KG", number = WMS code):
`OPENBOXES_URL=... OPENBOXES_ADMIN_PASSWORD=... python3 poc/openboxes/setup-depots.py` creates โกดังพระนอน
(WH-PHRANON), โกดังเดชา / ผลิตตะแกรง (WH-DECHA-MESH), โกดังเดชา / ผลิตเสา+ประตู (WH-DECHA-POST) and โกดังโชคดี
(WH-CHOKDEE), and makes OpenBoxes' seed depot "Main Warehouse" inactive so nobody can choose it. ERPNext needs the same four warehouses; โกดังโชคดี - KG was missing on the local site (added 2026-11-30).

Remove everything
```bash
cd ~/server/apps/kgarden-poc && docker compose down -v      # Keycloak + OpenBoxes
docker exec kgf-postgres psql -U kgf -c 'DROP DATABASE kgarden_keycloak' -c 'DROP ROLE kgarden_keycloak'
cd ~/server/apps/kgarden-openmes && docker compose down -v   # OpenMES and its data
```

## Sign-in through Keycloak (tested 2026-11-27)

`poc/keycloak/setup-realm.sh` (run on ServerKG in `~/server/apps/kgarden-poc`) creates realm `kgarden`,
OIDC clients `erpnext` and `constructionerp` for the local dev copies, and test person `t0001`
(email test.warehouse@example.com). Client secrets and the test password go into that `.env` only.
Through `ssh -L 8020:127.0.0.1:8020`, the issuer is `http://localhost:8020/realms/kgarden`.

| App | Result | How |
|---|---|---|
| ERPNext (erp.localhost) | works | Social Login Key `keycloak` (Custom, base URL the realm, userinfo endpoint, sign-ups Deny); matched by email. Left disabled after the test. |
| ConstructionERP (local) | works | its own OIDC settings via env (`OIDC_ISSUER_URL`, `OIDC_CLIENT_ID/SECRET`, `OIDC_SCOPES="openid email profile"`, `KGARDEN_ACCESS_ENABLED=false`). In `vite dev` React StrictMode posts the callback twice; Keycloak then revokes the session, so test with one POST or a production build. Roles and project scopes still come from ERPNext's `kg_*` claims: Keycloak needs mappers for them. |
| OpenBoxes v0.9.9 | works with patch | out of the box it checks its own database only. `poc/openboxes/patches/0001-keycloak-login.patch` (AuthController): `/auth/login` goes to Keycloak, the callback matches username = employee code (else email). `0002-keycloak-login-hardening.patch` (AuthController, ApiController; 2026-11-30, from the REA review): email match only when `email_verified`, `nonce` checked, new session id at every sign-in, password sign-in (`?local=1` form and `/api/login`) only for `KG_LOCAL_LOGIN_USERS` (default `admin`; add the bridge's service account), sign-up off, a failed Keycloak sign-in shows a retry page instead of the password form; up to 5 sign-ins may be pending per session (two tabs), each usable once within 10 minutes; a sign-in OpenBoxes no longer knows (it restarted, or the Keycloak page sat too long) goes back to Keycloak once by itself (state `r.…`, so it cannot loop) and only then shows the Thai retry page; sign-out also ends the Keycloak session (`id_token_hint`) and comes back through `/auth/login?loggedOut=1` (the client's post logout redirect URI, set by `setup-realm.sh`) straight to Keycloak's sign-in form with `prompt=login` - before this, OpenBoxes signed the person straight back in; sign-ins and refusals are logged (`K Garden sign-in ...`). Tested 2026-11-30 on a local stack (Keycloak 26.4, MariaDB 10.11): 30 checks through the real sign-in and sign-out flow plus a real OpenBoxes restart in the middle of a sign-in passed, no errors in the logs. `0003-stock-changes-api.patch` (StockAdjustmentApiController, 2026-11-30): upstream `POST /api/stockAdjustments` is broken in 0.9.9; it now posts stock CHANGES for integrations (the OpenMES bridge): `{transactionType: CONSUMPTION|RECEIPT, comment: <unique reference>, entries: [{productId, lotNumber, quantity}]}` → one numbered Consumption / Adjustment-credit transaction, availability refreshed, consumption beyond on-hand refused (400), a repeated reference returns the first transaction (`duplicate: true`). `0004-kgf-landing.patch` (AuthController, DashboardController; 2026-12-01): the page asked for survives the warehouse chooser, and the chosen warehouse is remembered (`rememberLastLocation`). `0005-backchannel-logout.patch` (AuthController, SecurityInterceptor): Keycloak's back-channel logout ends the OpenBoxes session (see below). `build-war.sh` recompiles just these classes into the release WAR, then `brand-war.py` brands it. |
| OpenMES 0.29.3 | works with patch | see `poc/openmes/README.md`: `/login` goes straight to Keycloak (state, nonce, `prompt=login`), match by employee code, sign-out ends Keycloak, password / PIN only for `KG_LOCAL_LOGIN_USERS`; Thai operator screens. 15 sign-in checks passed. |

## K Garden branding (2026-12-01)

Users see K Garden names and the KGF logo everywhere, not the open-source projects' names:

| Where | Shown as | How |
|---|---|---|
| Sign-in page (Keycloak) | KGF logo, KGF orange, realm name "K Garden & Fence" | login theme `keycloak/themes/kgarden` (Keycloak's own theme + `css/kgarden.css`), mounted by `compose.yaml`; `setup-realm.sh` sets `loginTheme=kgarden`. On the dev Mac test Keycloak it was copied into the running container (that container keeps its data inside it: do not recreate it). |
| Home page tiles (ERPNext) | KGF-Construction ก่อสร้าง, KGF-Warehouse คลังสินค้า, KGF-Production การผลิต | kgarden app `access/setup.py` + patch `kgf_module_names` (app codes, roles, OAuth clients unchanged) |
| Warehouse (OpenBoxes) | KGF-Warehouse | `openboxes/brand-war.py` (run by `build-war.sh`): KGF mark as header logo and favicon, "OpenBoxes" → "KGF-Warehouse" in the screen texts, "Powered by" → K Garden & Fence; `compose.yaml` sets the logo label. |
| Production (OpenMES) | KGF-Production | `openmes/patches/0004-kgf-branding.patch`, `.env` `APP_NAME=KGF-Production` |
| Construction (ConstructionERP) | KGF-Construction | `cerp/patches/0003-kgf-rebrand.patch` |

The licences are kept: OpenConstructionERP and OpenMES are AGPL-3.0, OpenBoxes EPL-1.0, Keycloak Apache-2.0.
Source notices stay in the code, and ConstructionERP's About page credits it. AGPL-3.0 also says people who use a
changed version over the network must be able to get its source: before go-live, put our changed source somewhere
staff can download it (e.g. an internal git server) and link it from the About pages.

## Warehouse in Thai (2026-12-01)

OpenBoxes ships no Thai, so KGF-Warehouse was in English. `openboxes/i18n/messages_th.properties` holds every
screen text in Thai: the 5,011 texts of the release's `messages.properties` plus ~660 texts that exist only as
defaults in the pages and code (menus, older screens). `brand-war.py` adds it to the WAR and makes Thai the
default language (`application.yml` `defaultLocale: 'th'`, `th` first in `supportedLocales`). OpenBoxes reads the
default language from the base `messages.properties` (the React screens' `/api/localizations`), so the base file
becomes the Thai one and the English texts move to `messages_en.properties`: English stays a choice in a person's
profile. Accounts without a language (and new ones: `sync/access_sync.py` now creates them with `th`) see Thai.
Accounts the sync made before this were saved as English; switch them once, on the OpenBoxes database:
`UPDATE user SET locale = 'th' WHERE locale IS NULL OR locale = 'en';`
Still English: names in the data (location types, categories), a few texts written straight into the page code
("Loading ..."), and dates keep the configured formats. A new OpenBoxes version may add texts: compare its
`messages.properties` keys with the Thai file before upgrading.

## Straight to the work after sign-in (2026-12-01)

The home page (/kgarden-apps) no longer stops at the app list: after signing in, people land on the to-do page of
their **landing app** — "หน้าแรกหลังเข้าระบบ" on the User form (field `kg_landing_app`) — or of their only app.
People with several apps and no landing app see the list; `/kgarden-apps?all=1` always shows it (to switch app).
To-do pages per app and role (kgarden `access/desktop.py` `WORK_PAGES`): ConstructionERP approvals (purchaser →
procurement, accountant → finance, viewer → dashboard); OpenBoxes the receiving list
(`/stockMovement/list?direction=INBOUND`); OpenMES operators their line queue, supervisors and admins the work
orders; ERPNext the desk. Each app keeps the page through its own sign-in: ConstructionERP
`cerp/patches/0004-return-to-page.patch`, OpenBoxes `openboxes/patches/0004-kgf-landing.patch` (also remembers the
warehouse a person picked, so the warehouse chooser shows once), OpenMES already did. Test:
`scripts/platform/test_landing.py`.

## One sign-out for all apps (2026-12-01)

Signing out at the home page - or in any app - ends the person's session in every app, so a shared device is not
left signed in as the previous person. Keycloak back-channel logout (OpenID Connect Back-Channel Logout 1.0):
when a Keycloak session ends, Keycloak POSTs a signed `logout_token` (with the session's `sid`) to each app the
person used, server to server; each app checks the signature against Keycloak's keys, the issuer, audience and
age, and ends the sessions opened from that `sid`.

| App | Back-channel address (as Keycloak reaches it) | What it ends |
|---|---|---|
| ERPNext | `/api/method/kgarden.access.backchannel.logout` (kgarden `access/backchannel.py`; sign-in hook `on_session_creation` notes `session_state`) | the ERPNext sessions |
| OpenBoxes | `/openboxes/auth/backchannelLogout` (`openboxes/patches/0005-backchannel-logout.patch`) | the server session |
| OpenMES | `/auth/keycloak/backchannel-logout` (`openmes/patches/0005-backchannel-logout.patch`) | the session row |
| ConstructionERP | `/api/v1/users/auth/oidc/backchannel-logout/` (`cerp/patches/0005-backchannel-logout.patch`, column `oe_users_session.oidc_sid`) | the session: its access and refresh tokens are refused |

`keycloak/setup-realm.sh` sets each client's back-channel address (`KC_BACKCHANNEL_*`; defaults for the dev Mac
test stack, where Keycloak reaches the Mac's ports as `host.docker.internal`). On ServerKG use the apps' addresses
on the Docker network. Test: `scripts/platform/test_signout.py`.

## One sign-in, each person only their team's apps (tested 2026-11-27)

`poc/keycloak/setup-teams.sh` (after setup-realm.sh):
- every app is a client with a client role `access` (erpnext, constructionerp, openboxes, openmes);
- every team is a group holding the `access` role of its apps. Mapping confirmed 2026-11-27: ทีมบัญชี → ERPNext, ทีมก่อสร้าง → ConstructionERP, ทีมคลัง → OpenBoxes,
  ทีมผลิต → OpenMES (Carbon until 2026-11-30), ผู้ดูแลระบบ → all; every team also → ERPNext (home page);
- every client has its own browser flow `gate-<client>`: sign in (SSO cookie or employee code +
  password), then "Condition - user role" (`<client>.access`, negated) + "Deny access". Because the
  check comes after the cookie step, an open Keycloak session does not open another team's app.

Test: t0001 in ทีมก่อสร้าง signed in to ConstructionERP; ERPNext then answered 401 "รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้"
with the session still open.

Test people (password in `~/server/apps/kgarden-poc/.env` KC_TEST_USER_PASSWORD): t0001 ทีมก่อสร้าง,
t0002 ทีมผลิต (OpenMES account `t0002`), t0003 ทีมคลัง (OpenBoxes account `t0003`, no password).
Checked 2026-11-27 (with Carbon, since replaced by OpenMES): t0002 → production signed in, t0001 → denied; t0003 → OpenBoxes signed in
("Logged in as Test Store"), t0001 → OpenBoxes denied.
