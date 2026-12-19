# scheduler: run the K Garden bridges every minute

`kg_bridges.py` runs one round of the bridges in the order the data flows - openmes-bridge (orders, results,
closing finished Work Orders; master data every 15 minutes), openboxes-bridge `once` (items, purchase orders,
stock -> ERPNext), site-bridge `all`, cerp-bridge `all` (construction purchasing), hrm-bridge `employees` (KGF-HR people -> ERPNext Employee; skipped while `HRM_EXPORT_TOKEN` is unset) - with the settings in `~/.config/kgarden/bridge.env` and `sync.env`.
One bridge failing does not stop the others; rounds never overlap (lock `~/.local/state/kgarden/bridges.lock`).
Log: `~/.local/state/kgarden/logs/bridges.log` (one old file kept at 5 MB).

```
services/scheduler/install-launchd.sh          # macOS: launch agent th.co.kgarden.bridges, every minute
services/scheduler/install-launchd.sh remove   # stop it
python3 services/scheduler/kg_bridges.py       # one round by hand
```

The platform tests (`scripts/platform/run_all.sh`) hold the lock while they run (`kg_bridges.py --hold`), so a
scheduled round never runs the bridges under them. Installed on the dev Mac 2026-12-01 (the test stack:
Keycloak, OpenBoxes, ERPNext on the Mac; OpenMES and the ConstructionERP copy on ServerKG through the tunnels).
Purchase orders are sent only from `BRIDGE_PO_SINCE` on (set it at go-live).
