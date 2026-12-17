#!/usr/bin/env bash
# Run cerp-bridge on the dev Mac with ~/.config/kgarden/bridge.env + sync.env (values with spaces: loaded by Python,
# never sourced). Usage: services/cerp-bridge/run_local.sh suppliers|orders|receipts|invoices|payments|all
exec python3 - "$@" <<'PY'
import os, pathlib, runpy, sys
for name in ("bridge.env", "sync.env"):
    for line in (pathlib.Path.home() / ".config/kgarden" / name).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
here = pathlib.Path(os.environ.get("CERP_BRIDGE_DIR", pathlib.Path.home() / "Desktop/kgarden-platform/services/cerp-bridge"))
sys.argv = [str(here / "cerp_bridge.py")] + sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
