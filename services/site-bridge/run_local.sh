#!/usr/bin/env bash
# Run site-bridge on the dev Mac with ~/.config/kgarden/bridge.env + sync.env (values with spaces: loaded by Python).
exec python3 - "$@" <<'PY'
import os, pathlib, runpy, sys
for name in ("bridge.env", "sync.env"):
    for line in (pathlib.Path.home() / ".config/kgarden" / name).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
here = pathlib.Path(os.environ.get("SITE_BRIDGE_DIR", pathlib.Path.home() / "Desktop/kgarden-platform/services/site-bridge"))
sys.argv = [str(here / "site_bridge.py")] + sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
