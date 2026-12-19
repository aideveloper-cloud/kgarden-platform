#!/usr/bin/env bash
# Run hrm-bridge on the dev Mac with ~/.config/kgarden/bridge.env (values with spaces: loaded by Python,
# never sourced). Usage: services/hrm-bridge/run_local.sh employees [--dry-run]
exec python3 - "$@" <<'PY'
import os, pathlib, runpy, sys
for line in (pathlib.Path.home() / ".config/kgarden/bridge.env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
here = pathlib.Path(os.environ.get("HRM_BRIDGE_DIR", pathlib.Path.home() / "Desktop/kgarden-platform/services/hrm-bridge"))
sys.argv = [str(here / "hrm_bridge.py")] + sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
