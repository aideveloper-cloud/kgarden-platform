# KGF-CRM (Horilla CRM) — CRM module, added 2026-12-19

Source: github.com/aideveloper-cloud/crm (a copy of Horilla CRM v1.20.0, github.com/horilla/horilla-crm), Django 6.1 +
PostgreSQL + Redis (+ Celery), **LGPL-2.1**. Leads, accounts, contacts, opportunities (pipeline), campaigns,
forecasts, activities / calendar, booking pages, calls, dashboards and reports. Same Horilla platform as KGF-HR
(`../hrm`). Working copy: `~/Desktop/phase0/crm`, branch `kg/branding`, tested on upstream commit `6254a8a7`.

Shown to people as **KGF-CRM**, following KGF-Warehouse / KGF-Production / KGF-Construction / KGF-HR.

## Patches (apply to a 6254a8a7 checkout: `git apply --binary poc/crm/patches/*.patch`)

| Patch | What |
|---|---|
| `0001-kgf-branding.patch` | K Garden look. Horilla CRM keeps its name in one place, `horilla_crm/__branding__.py` (title, sign-in welcome / tag line, sign-up line, page header, logo and favicon paths): all say **KGF-CRM**; the sign-in tag line is "K Garden & Fence: please sign in". KGF logo / mark / favicons replace Horilla's files under the same names (`static/assets/img/logo.svg`, `horilla-logo*.png`, `static/assets/icons/logo.png`, `static/favicon.ico`, `static/favicons/*`, the demo company icons under `media/`). New default theme **KGF Orange Theme (Default)** in `horilla/contrib/theme/utils.py` (created on the first migrate; Coral Red stays as a choice), and Horilla's coral written straight into ~115 pages, stylesheets, icons and e-mails (`#E54F38` and its shades) is KGF orange `#D97F06` and its shades (same mapping as KGF-HR). API docs title "KGF-CRM API" (Horilla's terms / support links removed). Booking demo texts and the duplicate-merge fallback title no longer say Horilla. Settings → Modules & Versions shows the credit "KGF-CRM · Based on Horilla CRM, licensed under LGPL-2.1". |
| `0002-kgf-crm-erpnext-link.patch` | Apply after 0001. App `kgf_crm` (in `INSTALLED_APPS`, URLs under `/kgf/`): our own link tables `ErpCustomerLink` (account ↔ ERPNext Customer) and `ErpContactLink` (contact ↔ ERPNext Contact), and three endpoints for `services/crm-bridge`, all behind `Authorization: Bearer $KGF_EXPORT_TOKEN` (setting / env `KGF_EXPORT_TOKEN`; empty = closed): `GET /kgf/api/erpnext/won-accounts/`, `POST /kgf/api/erpnext/links/`, `POST /kgf/api/erpnext/customers/` (`dry_run` supported; links by account id, then ERPNext name, then exact account name; same-name Customers held). Setting `KGF_CRM_ACCOUNT_OWNER` (user name) owns accounts made from ERPNext. Tests: `python manage.py test kgf_crm` (7). |
| `0003-keycloak-sign-in.patch` | Apply after 0002. K Garden one sign-in (`kgf_crm/keycloak.py`, middleware after Django's auth): `/login/` and `/m/login/` go straight to Keycloak client `crm` (state, nonce, PKCE S256); the callback checks the ID token (realm keys, audience, issuer, expiry, nonce) and `kg_access`, finds the user by employee code (`kg_employee_code`) or makes it, role from the claim `kg_role` (ERPNext User form, app CRM): `sales` → Sales Representative, `sales_manager` → Sales Manager, `admin` / super admin → superuser (`KGF_CRM_ROLES` JSON overrides). No role: refused in Thai and the account loses its role. Keycloak people get no KGF-CRM password; password sign-in (`/login/?local=1`, `/api/core/token/`) only for `KGF_LOCAL_LOGIN_USERS` (default `admin`). Sign-out ends Keycloak; `/kgf/sso/backchannel-logout/` ends the sessions of a Keycloak session (table `KeycloakSession`). Off while `KGF_KEYCLOAK_ISSUER` is empty. |
| `0004-thai-language.patch` | Apply after 0003 (`git apply --binary`). Thai screens: the Thai catalogues (`locale/th/LC_MESSAGES/django.po`, 30 apps, regenerated with `makemessages -l th`) filled for 5,845 of 5,884 texts (empty on purpose: brand names, example URLs, one-letter buttons); every entry keeps the English placeholders, tags and edge spaces (checked, and `msgfmt -c` clean). `kgf_crm/language.py`: when the person has not picked a language (no `django_language` cookie), Thai comes before what the browser asks for, so office browsers set to English still get Thai; `KGF_DEFAULT_LANGUAGE` (default `th`, empty = browser decides). The header language menu offers ไทย and English only (`ALLOWED_LANGUAGES`, flag `static/assets/img/thailand.svg`). Not translated: data in the database (stage and lead-status names, role names, which the sign-in matches), mail and other text made outside a web request (still `LANGUAGE_CODE` en-us), hard-coded template text. |
| `0005-kgf-brand-style-a.patch` | Apply after 0004 (`git apply --binary`). KGF brand style A (`brand/README.md`, decided 2026-12-21), shared brand only: `kgf_crm/static/kgf_crm/kgf-brand.css`, loaded after Horilla's CSS through the `head_end` slot (`kgf_crm/registration.py`, desktop layout and sign-in page). The left sidebar is charcoal `#1f1f1f` with a 3 px `#f5a623` line on top and the KGF reverse mark (`static/assets/img/kgf-mark-reverse.png`); the active menu item is `#f5a623` with charcoal text. Prompt for headings and menus, Sarabun for body text (Google Fonts, like the Keycloak theme). Orange text (`text-primary-600/700`) is `#a35f00`. Buttons keep the theme's `#d97f06` with white bold text. The white top header and Horilla's screen layouts stay as they are. |

Not renamed on purpose (would break migrations, the REST API and upstream merges): Python packages and app labels
(`horilla*`), URL / API paths, database tables, code comments, `docs/` (Horilla's own manuals and brochures, not
served by the app), the Windows installer. No telemetry or version check in this product (checked 2026-12-19).

Thai: listed in `LANGUAGES` but the CRM's Thai files have no translations (0 of 226 strings in leads, for
example), so the language stays English for now.

Licence: LGPL-2.1 — keep `LICENSE` and the source notices; changed source must be available to the people we give
the program to (same internal-git plan as the other modules, see `../README.md` "K Garden branding").

## Mac test stack

```bash
cd ~/Desktop/phase0/crm
docker compose -p kg-crmtest -f docker-compose.yml -f ~/Desktop/kgarden-platform/poc/crm/compose.mac.yaml \
  up -d --build web db redis
# -> http://localhost:8031 ; templates show after a reload, Python code after `docker restart kg-crmtest-web-1`
```

`~/Desktop/phase0/crm-bridge.env` (mode 600, outside git; read into the web container) holds `KGF_EXPORT_TOKEN`;
`~/Desktop/phase0/crm-admin.env` (mode 600, not given to the container) the test admin's password (user `admin`). The test database has the company "K Garden and Fence Co., Ltd.", the
default opportunity stages and invented TEST accounts / deals (made from the Django shell, not the set-up wizard).

Upstream bug: **Load Demo Data fails on PostgreSQL** (`users.json`: a 16-character demo phone number in a
15-character column; SQLite does not check), and a failed demo load **empties the whole database** (`flush`,
colour themes included: they are only made on the first migrate). Use Initialize Database or the shell; after a
failed load recreate the volumes (`down -v`). `DB_INIT_PASSWORD` in the upstream compose file is a development
value: change it on every real install.

## Checked 2026-12-19 (Mac test stack)

Sign-in page: KGF logo, "Welcome to KGF-CRM", KGF orange, tab title "KGF-CRM - Login". Fresh database: 14 colour
themes, default "KGF Orange Theme (Default)". After sign-in: dashboard,
opportunities, accounts, leads, contacts have no "Horilla" in their page text; Settings → Modules & Versions shows
the LGPL credit. ERPNext link: see `services/crm-bridge/README.md`.

## K Garden sign-in (Keycloak, checked 2026-12-19)

Keycloak: `poc/keycloak/setup-realm.sh` makes client `crm` (redirect `http://localhost:8031/kgf/sso/callback/`,
sign-out return `/login/`, back-channel `http://host.docker.internal:8031/kgf/sso/backchannel-logout/`; override with
`KC_CRM_REDIRECT`, `KC_CRM_LOGOUT_REDIRECT`, `KC_BACKCHANNEL_CRM`) and puts its secret in that `.env` as
`KC_CRM_CLIENT_SECRET`; `setup-teams.sh` adds the gate `gate-crm` and the `kg_*` claims. KGF-CRM reads (Mac test:
`~/Desktop/phase0/crm-bridge.env`, mode 600): `KGF_KEYCLOAK_ISSUER=http://kc.localhost:8020/realms/kgarden` (browser),
`KGF_KEYCLOAK_INTERNAL_ISSUER=http://host.docker.internal:8020/realms/kgarden` (container), `KGF_KEYCLOAK_CLIENT_ID=crm`,
`KGF_KEYCLOAK_CLIENT_SECRET`, `KGF_LOCAL_LOGIN_USERS=admin`, optional `KGF_CRM_COMPANY`, `KGF_CRM_ROLES`.

`scripts/platform/test_crm_login.py`: 15/15 (straight to Keycloak, state / nonce / PKCE, t0009 made as super admin
without a KGF-CRM password, no second password after the home page, k1004 refused by the gate and no account made,
forged state, password sign-in only for `admin`, API token refused, sign-out ends Keycloak, back-channel logout ends
the KGF-CRM session). `python manage.py test kgf_crm`: 14/14 (7 on the claims → user rules). `admin` still signs in
with `/login/?local=1`. Sales path checked once by hand: t0002 given client role `crm.access` and `kg_crm_role=sales` for the test (taken away after) → KGF-CRM user with role Sales Representative, not superuser, no password, deal pipeline and accounts open. Roles must exist in KGF-CRM by name (`Sales Representative`, `Sales Manager`, spacing ignored); the test database had none, so both were made by hand with view/add/change rights on deals and leads and view on accounts and contacts. A missing role is refused with its own message and nothing is changed. The phone layout (`/m/`) is not installed in this build; its sign-out rule (`/m/logout/` → Keycloak) is untested. Password routes closed to everyone but `KGF_LOCAL_LOGIN_USERS`: `/login/` POST, `/admin/login/` POST, `/api/token/` and `/api/core/token/`. Keycloak people have no usable password anyway.

Keycloak note: `kcadm update users/<id>` with only `attributes` wipes email and names in Keycloak 26 (the person is then asked to fill in their profile); send email, firstName and lastName with it.

## Open

- Sales team **ทีมขาย** (decided 2026-12-19): Keycloak `ทีมขาย:crm,erpnext` (KGF-CRM plus the ERPNext home page),
  `sync/access_sync.py` TEAMS, ERPNext User form "ทีม" choice and `TEAM_APPS` `{"ทีมขาย": ["CRM"]}` (kgarden app).
  Test person t0006 (sales.test@example.com, CRM role sales; `setup_local.py`, password `KC_SALES_TEST_PASSWORD`):
  `test_crm_login.py` 19/19 with it (gate, Sales Representative, deal pipeline, home page tile). Who of the real sales
  staff goes in the team is set on their ERPNext User form.
- Tile on /kgarden-apps is there (KG App `CRM`, opens the deal pipeline), but nobody has the app in their User form
  yet. The access sync now writes `kg_crm_role` from it (APP_CLIENTS `CRM`).
- Bridge not in the every-minute scheduler yet (needs the user's choice, as for KGF-HR).
- The module detail pop-ups in Modules & Versions still show upstream changelog texts that name Horilla.
- Deploy to KB-PC-07; Thai translation.
