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
