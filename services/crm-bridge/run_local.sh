#!/usr/bin/env bash
# Run crm-bridge on the dev Mac with ~/.config/kgarden/bridge.env (values with spaces: loaded by Python,
# never sourced). Usage: services/crm-bridge/run_local.sh customers [--dry-run]
exec python3 - "$@" <<'PY'
import os, pathlib, runpy, sys
for line in (pathlib.Path.home() / ".config/kgarden/bridge.env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
here = pathlib.Path(os.environ.get("CRM_BRIDGE_DIR", pathlib.Path.home() / "Desktop/kgarden-platform/services/crm-bridge"))
sys.argv = [str(here / "crm_bridge.py")] + sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
