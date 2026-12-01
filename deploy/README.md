# K Garden on ServerKG

Production stack for the company Mac server **ServerKG** (Apple silicon, Colima; `server@192.168.1.10` on
the LAN, `server@100.102.142.13` over Tailscale). One compose project, `kgarden`, next to the other KGF
apps in `~/server/apps/kgarden`. It follows the KGF deploy guide (DEPLOY.md): build on the dev Mac, ship
images over SSH, Docker context `colima`, databases in the central `kgf-postgres` on network `kgf`.

| Service | What | Memory cap |
|---|---|---|
| `kgf-postgres` (shared) | database `kgarden_erp` (ERPNext) | — |
| `redis-cache`, `redis-queue` | ERPNext cache and job queue | 256 MB each |
| `frontend` → `backend` | ERPNext (nginx → gunicorn), `127.0.0.1:${ERP_PORT}` | 128 MB / 1.5 GB |
| `websocket`, `queue-short`, `queue-long`, `scheduler` | ERPNext realtime, background jobs, scheduler | ~2.2 GB |

The MES (`mes`, `floor`, database `kgarden_mes`) and the Go bridges (`wms-bridge`, `cerp-bridge`) were
retired on 2026-11-27; a final `kgarden_mes` dump is in `~/server/backups/kgarden/kgarden_mes-final-*.dump`.
New bridges come with the platform plan (OpenBoxes, OpenMES, Keycloak).

Nothing listens beyond 127.0.0.1 (8010 is for checks on the server). The public names come
from K Garden's own Cloudflare Tunnel `kgarden`, run by the `tunnel` service once `CF_TUNNEL_TOKEN`
is in `.env`. Its public hostname, set in the dashboard: `erp.kgarden.co.th → http://frontend:8080`. (`construction.kgarden.co.th` goes through `iso-tunnel`,
which is configured by a file, so dashboard hostnames do not apply to it.)

## Images

Built on the build Mac (arm64, same as the server) from **committed** code only:

```bash
deploy/build-erpnext.sh     # frappe + erpnext + kgarden at their HEAD commits -> kgarden/erpnext:<date>-<shas>, :latest
deploy/kg.sh ship server@100.102.142.13     # docker save | ssh docker load, plus compose files
```

The image label `org.kgarden.commits` records which commits are inside (frappe and erpnext are on
`develop`: only ship commits that passed the e2e suite).

## First install (on ServerKG)

```bash
cd ~/server/apps/kgarden
cp .env.example .env && chmod 600 .env     # fill the secrets: openssl rand -hex 24
./kg.sh new-site          # ERPNext site (database kgarden_erp in kgf-postgres) with erpnext + kgarden
./kg.sh setup-company     # setup wizard: COMPANY_NAME / COMPANY_ABBR / CHART_OF_ACCOUNTS (confirm with accounting)
./kg.sh provision         # service accounts, API keys, OAuth addresses; apps-credentials.env for CERP/WMS
./kg.sh up
```

ConstructionERP's own `.env` gets the CERP values from `apps-credentials.env` (then delete that file).

## Updates

```bash
# build machine
deploy/build-erpnext.sh && deploy/kg.sh ship server@100.102.142.13
# server
./kg.sh backup && ./kg.sh migrate     # ERPNext changed
./kg.sh up                            # compose file changed
```

## Backups

The database is in `kgf-postgres`, so ServerKG's nightly `pg_dumpall` (02:00) covers them.
`./kg.sh backup` (launchd `com.kgf.kgarden-backup`, 02:30) adds the ERPNext files and site config
in `~/server/backups/kgarden`, keeping 14 days. Hook it into ServerKG's nightly `backup.sh`; the
server's off-box copy (`offbox.sh`) is not active yet, so nothing leaves the machine until it is.

## Rehearsal on the build Mac

The same compose file runs locally in Colima with another env file:

```bash
KG_ENV=/path/to/rehearsal.env deploy/kg.sh new-site   # DB_HOST='db': a local postgres:16 stands in for kgf-postgres
```

Never point the e2e scripts at production: they create real documents.

## Rehearsal result (2026-11-23, this Mac, Colima arm64)

First install from an empty database (`new-site` → `setup-company` → `provision` → `up`), then an
update with `migrate`. With the seed data loaded into the rehearsal only, the e2e suites passed:
access 34, MES sign-in 15, production 15, CERP bridge 12, CERP AP 16, CERP retention 23. The WMS
suites wait for the droplet link. The whole stack used about 880 MB of memory.

## Known risks

- Frappe prints "PostgreSQL support is ... experimental" on `new-site`. We run Postgres and the
  suites pass, but upstream fixes land for MariaDB first.
- frappe and erpnext are on `develop`; ship only commits that passed the suites.
- The ERPNext backup includes `site_config` with the encryption key: keep backups as private as the server.
- Off-box copies are not set up on ServerKG yet.

## Port registry (KGF deploy guide §5)

| Port | Used by | Access |
|---|---|---|
| 8010 | K Garden ERPNext (`kgarden-frontend-1`, DB `kgarden_erp`) | 127.0.0.1 + Cloudflare Tunnel `kgarden` (`erp.kgarden.co.th`) |
