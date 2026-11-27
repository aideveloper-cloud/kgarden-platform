# Phase 0 test stack (ServerKG)

Trial installs for the platform plan (OpenBoxes, Carbon Community Edition, Keycloak): to measure
memory, try sign-in through Keycloak and the shop floor on a tablet, and map data. Test data only;
nothing is published to the internet. Started 2026-11-27.

| What | Where on ServerKG | Reach it from the LAN |
|---|---|---|
| Keycloak 26.4 (`start-dev`), DB `kgarden_keycloak` in `kgf-postgres` | `~/server/apps/kgarden-poc` (compose project `kgarden-poc`, Colima `default`) | `ssh -N -L 8020:127.0.0.1:8020 server@192.168.1.10` → http://localhost:8020 |
| OpenBoxes v0.9.9-hotfix1 + MariaDB 10.11 | same project; image `kgarden/openboxes` built for arm64 from the release WAR (upstream ships amd64 only) | `-L 8022:127.0.0.1:8022` → http://localhost:8022/openboxes |
| Carbon CE (commit b6b5cb4) | its own Colima VM `carbon` (4 CPU, 6 GiB), Docker Swarm, `~/server/apps/carbon-poc/carbon/contrib/deploying/simple-docker-caddy` | `sudo ssh -N -L 443:127.0.0.1:443 -L 8033:127.0.0.1:8033 server@192.168.1.10` → https://erp.carbon.localhost (self-signed), email at http://localhost:8033 |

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
| OpenBoxes v0.9.9 | no | `UserService.authenticate` checks its own database only; the LDAP block in application.yml is not used. |
| Carbon CE | no | the login screen offers only Google and Azure; SAML SSO is Enterprise-only. GoTrue has a Keycloak provider, but Carbon needs a button for it (code change). |

## One sign-in, each person only their team's apps (tested 2026-11-27)

`poc/keycloak/setup-teams.sh` (after setup-realm.sh):
- every app is a client with a client role `access` (erpnext, constructionerp, openboxes, carbon);
- every team is a group holding the `access` role of its apps. Draft mapping, to confirm with the
  business: ทีมบัญชี → ERPNext, ทีมก่อสร้าง → ConstructionERP, ทีมคลัง → OpenBoxes,
  ทีมผลิต → Carbon, ผู้ดูแลระบบ → all;
- every client has its own browser flow `gate-<client>`: sign in (SSO cookie or employee code +
  password), then "Condition - user role" (`<client>.access`, negated) + "Deny access". Because the
  check comes after the cookie step, an open Keycloak session does not open another team's app.

Test: t0001 in ทีมก่อสร้าง signed in to ConstructionERP; ERPNext then answered 401 "รหัสพนักงานนี้ไม่มีสิทธิ์เข้าระบบนี้"
with the session still open.
