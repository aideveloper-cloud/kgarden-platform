#!/usr/bin/env python3
"""Run the K Garden bridges on a schedule: one round per call, in the order the data flows.

    python3 services/scheduler/kg_bridges.py            # one round (launchd / cron run it every minute)
    python3 services/scheduler/kg_bridges.py --hold CMD  # run CMD while no round may start (the tests)

A round:
  1. openmes-bridge  orders, results (production -> OpenBoxes; closes ERPNext Work Orders OpenMES finished);
                     masterdata (items + BOMs -> OpenMES) only every MASTERDATA_EVERY_MIN minutes (default 15)
  2. openboxes-bridge once   (items, purchase orders -> OpenBoxes, OpenBoxes stock -> ERPNext)
  3. site-bridge all         (construction sites; warehouse issues -> site stock)
  4. cerp-bridge all         (suppliers -> ConstructionERP; its POs, receipts, invoices -> ERPNext; ERPNext
                             payments -> ConstructionERP)
  5. hrm-bridge employees    (KGF-HR people -> ERPNext Employee, Department, Designation, Branch);
                             skipped while HRM_EXPORT_TOKEN is not set
One bridge failing does not stop the others. Rounds never overlap: a lock file
(~/.local/state/kgarden/bridges.lock); a round that finds it taken is skipped. Settings come from
~/.config/kgarden/bridge.env and sync.env (values with spaces are fine). Output: ~/.local/state/kgarden/logs/bridges.log.
"""
import datetime as dt
import fcntl
import os
import pathlib
import subprocess
import sys
import time

HOME = pathlib.Path.home()
REPO = pathlib.Path(__file__).resolve().parents[2]
CONFIG = pathlib.Path(os.environ.get("KG_CONFIG_DIR", HOME / ".config/kgarden"))
STATE = pathlib.Path(os.environ.get("KG_STATE_DIR", HOME / ".local/state/kgarden"))
LOCK = STATE / "bridges.lock"
LOG = STATE / "logs/bridges.log"
LAST_MASTERDATA = STATE / "bridges.masterdata"


def load_env():
    for name in ("bridge.env", "sync.env"):
        path = CONFIG / name
        if path.exists():
            for line in path.read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, _, v = line.partition("=")
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 5_000_000:   # keep one old file
        LOG.replace(LOG.with_suffix(".log.1"))
    with LOG.open("a") as f:
        f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}\n")


def run(name, argv, timeout=600):
    t = time.monotonic()
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=os.environ)
        text = (out.stdout + out.stderr).strip()
        log(f"== {name}: exit {out.returncode} in {time.monotonic() - t:.1f}s")
        if text:
            log(text[-20000:])
        return out.returncode
    except Exception as e:   # one bridge must not stop the others
        log(f"== {name}: failed to run: {e}")
        return 1


def one_round():
    py = sys.executable
    every = int(os.environ.get("MASTERDATA_EVERY_MIN", "15")) * 60
    due = not LAST_MASTERDATA.exists() or time.time() - LAST_MASTERDATA.stat().st_mtime > every
    mes = str(REPO / "services/openmes-bridge/openmes_bridge.py")
    if due and run("openmes-bridge masterdata", [py, mes, "masterdata"]) == 0:
        LAST_MASTERDATA.touch()
    run("openmes-bridge orders", [py, mes, "orders"])
    run("openmes-bridge results", [py, mes, "results"])
    run("openboxes-bridge once", [str(REPO / "services/openboxes-bridge/target/release/openboxes-bridge"), "once"])
    run("site-bridge all", [py, str(REPO / "services/site-bridge/site_bridge.py"), "all"])
    run("cerp-bridge all", [py, str(REPO / "services/cerp-bridge/cerp_bridge.py"), "all"])
    if os.environ.get("HRM_EXPORT_TOKEN"):
        run("hrm-bridge employees", [py, str(REPO / "services/hrm-bridge/hrm_bridge.py"), "employees"])


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    load_env()
    lock = open(LOCK, "w")
    if len(sys.argv) > 2 and sys.argv[1] == "--hold":
        fcntl.flock(lock, fcntl.LOCK_EX)   # waits for a running round to finish
        sys.exit(subprocess.run(sys.argv[2:]).returncode)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("round skipped: another round or the tests are running")
        return
    one_round()


if __name__ == "__main__":
    main()
