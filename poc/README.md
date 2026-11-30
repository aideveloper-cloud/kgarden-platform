# Phase 0 test stack (ServerKG)

Trial installs for the platform plan (OpenBoxes, Carbon Community Edition, Keycloak): to measure
memory, try sign-in through Keycloak and the shop floor on a tablet, and map data. Test data only;
nothing is published to the internet. Started 2026-11-27.

| What | Where on ServerKG | Reach it from the LAN |
|---|---|---|
| Keycloak 26.4 (`start-dev`), DB `kgarden_keycloak` in `kgf-postgres` | `~/server/apps/kgarden-poc` (compose project `kgarden-poc`, Colima `default`) | `ssh -N -L 8020:127.0.0.1:8020 server@192.168.1.10` → http://localhost:8020 |
| OpenBoxes v0.9.9-hotfix1 + MariaDB 10.11 | same project; image `kgarden/openboxes` built for arm64 from the release WAR (upstream ships amd64 only) | `-L 8022:127.0.0.1:8022` → http://localhost:8022/openboxes |
| Carbon CE (commit b6b5cb4) | its own Colima VM `carbon` (4 CPU, 6 GiB), Docker Swarm, `~/server/apps/carbon-poc/carbon/contrib/deploying/simple-docker-caddy` | `ssh -N -L 8086:127.0.0.1:8086 -L 8033:127.0.0.1:8033 server@192.168.1.10` → http://erp.carbon.localhost:8086, email at http://localhost:8033 |

Secrets: `~/server/apps/kgarden-poc/.env` and Carbon's `.env` + Swarm secrets (all mode 600 / in the VM).

Notes
- Carbon needs Docker Swarm, so it runs in a separate Colima VM: Swarm is never enabled on the
  Docker that runs the live apps. `colima start carbon` switches the default Docker context; switch it
  back with `docker context use colima`. Commands for Carbon use `DOCKER_CONTEXT=colima-carbon`.
- Carbon images are built on the dev Mac (needs ~8 GB) in a Colima VM `build`, then
  `docker save | ssh ... docker load`. `poc/carbon/patch-stack.py` adapts the upstream stack file and
  Caddyfile (internal TLS, Mailpit for magic-link email, no published Swarm ports); no Carbon app code
  changes. `poc/carbon/run-edge.sh` then publishes Caddy (443) and Mailpit (8033) on 127.0.0.1 only:
  Swarm publishes on 0.0.0.0, which Colima would forward to the whole LAN. Run it after every deploy.
- Colima did not forward host port 8021, so OpenBoxes uses 8022.
- OpenBoxes starts with its default `admin` / `password`: change it before anyone else uses it.
- Idle memory on 2026-11-27: Keycloak ~465 MB, OpenBoxes + MariaDB ~1.4 GB, Carbon ~1.8 GB (17 services).

K Garden depots in OpenBoxes (idempotent; names = ERPNext warehouse without " - KG", number = WMS code):
`OPENBOXES_URL=... OPENBOXES_ADMIN_PASSWORD=... python3 poc/openboxes/setup-depots.py` creates โกดังพระนอน
(WH-PHRANON), โกดังเดชา / ผลิตตะแกรง (WH-DECHA-MESH), โกดังเดชา / ผลิตเสา+ประตู (WH-DECHA-POST) and โกดังโชคดี
(WH-CHOKDEE), and makes OpenBoxes' seed depot "Main Warehouse" inactive so nobody can choose it. ERPNext needs the same four warehouses; โกดังโชคดี - KG was missing on the local site (added 2026-11-30).

Remove everything
```bash
cd ~/server/apps/kgarden-poc && docker compose down -v      # Keycloak + OpenBoxes
docker exec kgf-postgres psql -U kgf -c 'DROP DATABASE kgarden_keycloak' -c 'DROP ROLE kgarden_keycloak'
colima delete carbon                                          # Carbon, its VM and data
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
| OpenBoxes v0.9.9 | works with patch | out of the box it checks its own database only. `poc/openboxes/patches/0001-keycloak-login.patch` (AuthController): `/auth/login` goes to Keycloak, the callback matches username = employee code (else email). `0002-keycloak-login-hardening.patch` (AuthController, ApiController; 2026-11-30, from the REA review): email match only when `email_verified`, `nonce` checked, new session id at every sign-in, password sign-in (`?local=1` form and `/api/login`) only for `KG_LOCAL_LOGIN_USERS` (default `admin`; add the bridge's service account), sign-up off, a failed Keycloak sign-in shows a retry page instead of the password form; up to 5 sign-ins may be pending per session (two tabs), each usable once within 10 minutes; a sign-in OpenBoxes no longer knows (it restarted, or the Keycloak page sat too long) goes back to Keycloak once by itself (state `r.…`, so it cannot loop) and only then shows the Thai retry page; sign-out also ends the Keycloak session (`id_token_hint`) and comes back through `/auth/login?loggedOut=1` (the client's post logout redirect URI, set by `setup-realm.sh`) straight to Keycloak's sign-in form with `prompt=login` - before this, OpenBoxes signed the person straight back in; sign-ins and refusals are logged (`K Garden sign-in ...`). Tested 2026-11-30 on a local stack (Keycloak 26.4, MariaDB 10.11): 30 checks through the real sign-in and sign-out flow plus a real OpenBoxes restart in the middle of a sign-in passed, no errors in the logs. `build-war.sh` recompiles just these classes into the release WAR. |
| Carbon CE | works with patch | `poc/carbon/patches/0001-keycloak-login.patch` adds a "เข้าสู่ระบบด้วยรหัสพนักงาน" button (ERP + MES, provider `keycloak`); `patch-stack.py` enables GoTrue's Keycloak provider, served to both browser and GoTrue as https://kc.carbon.localhost by Caddy, and gives GoTrue/erp/mes Caddy's root CA as the Swarm secret `caddy_root_ca`. Sign-ups stay off: the person must already exist in Carbon (matched by email). |

## One sign-in, each person only their team's apps (tested 2026-11-27)

`poc/keycloak/setup-teams.sh` (after setup-realm.sh):
- every app is a client with a client role `access` (erpnext, constructionerp, openboxes, carbon);
- every team is a group holding the `access` role of its apps. Mapping confirmed 2026-11-27: ทีมบัญชี → ERPNext, ทีมก่อสร้าง → ConstructionERP, ทีมคลัง → OpenBoxes,
  ทีมผลิต → Carbon, ผู้ดูแลระบบ → all;
- every client has its own browser flow `gate-<client>`: sign in (SSO cookie or employee code +
  password), then "Condition - user role" (`<client>.access`, negated) + "Deny access". Because the
  check comes after the cookie step, an open Keycloak session does not open another team's app.

Test: t0001 in ทีมก่อสร้าง signed in to ConstructionERP; ERPNext then answered 401 "รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้"
with the session still open.

Test people (password in `~/server/apps/kgarden-poc/.env` KC_TEST_USER_PASSWORD): t0001 ทีมก่อสร้าง,
t0002 ทีมผลิต (= Carbon's admin@example.com), t0003 ทีมคลัง (OpenBoxes account `t0003`, no password).
Checked 2026-11-27: t0002 → Carbon signed in, t0001 → Carbon denied; t0003 → OpenBoxes signed in
("Logged in as Test Store"), t0001 → OpenBoxes denied.

## Carbon: first company (2026-11-27)

The test company "K Garden (test)" was set up through Carbon's onboarding with curl (theme, user,
company, industry with dataChoice=none). In the browser the company step logged the admin out: the
form's country and currency pickers call `/api/countries` and `/api/accounting/currencies`, whose
`authorize` refuses a user with no company yet and destroys the session (a Carbon CE bug for the
first admin; report upstream). Carbon CE then has one employee type, Admin, and one location,
Headquarters. The stack now serves plain HTTP on 8086 (`*.localhost` is a secure context in browsers).
