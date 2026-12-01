//! K Garden OpenBoxes bridge.
//!   items  ERPNext stock items -> OpenBoxes products
//!   orders ERPNext Purchase Orders (from BRIDGE_PO_SINCE) -> OpenBoxes inbound movements to receive against
//!   stock  OpenBoxes stock transactions -> ERPNext Stock Entries / Purchase Receipts (mirrored ledger)
//!   once   items, orders, then stock, then exit (exit code 1 if anything failed)
//!   run    once every BRIDGE_INTERVAL_SECS, forever

mod config;
mod erpnext;
mod items;
mod openboxes;
mod orders;
mod state;
mod stock;

use anyhow::{bail, Result};
use tracing::{error, info};

use config::Config;
use erpnext::Erp;
use openboxes::Ob;
use state::State;

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .with_target(false)
        .init();
    let cmd = std::env::args().nth(1).unwrap_or_else(|| "once".into());
    match run(&cmd) {
        Ok(true) => {}
        Ok(false) => std::process::exit(1),
        Err(e) => {
            error!(error = %format!("{e:#}"), "bridge stopped");
            std::process::exit(2);
        }
    }
}

fn run(cmd: &str) -> Result<bool> {
    let cfg = Config::from_env()?;
    let erp = Erp::new(&cfg.erp_url, &cfg.erp_key, &cfg.erp_secret)?;
    let ob = Ob::new(&cfg.ob_url, &cfg.ob_user, &cfg.ob_password)?;
    let (do_items, do_orders, do_stock) = match cmd {
        "items" => (true, false, false),
        "orders" => (false, true, false),
        "stock" => (false, false, true),
        "once" | "run" => (true, true, true),
        other => bail!("unknown command '{other}' (items | orders | stock | once | run)"),
    };
    info!(cmd, erpnext = %cfg.erp_url, openboxes = %cfg.ob_url, "openboxes-bridge starting");
    loop {
        let ok = cycle(&cfg, &erp, &ob, do_items, do_orders, do_stock);
        if cmd != "run" {
            return ok;
        }
        std::thread::sleep(cfg.interval);
    }
}

/// One pass. Errors are logged, never fatal in `run`: the next pass tries again.
fn cycle(cfg: &Config, erp: &Erp, ob: &Ob, do_items: bool, do_orders: bool, do_stock: bool) -> Result<bool> {
    let mut state = State::load(&cfg.state_path)?;
    let mut ok = true;
    if do_items {
        match items::sync(cfg, erp, ob, &mut state) {
            Ok(o) => {
                info!(created = o.created, updated = o.updated, unchanged = o.unchanged, failed = o.failed, "items done");
                ok &= o.failed == 0;
            }
            Err(e) => {
                error!(error = %format!("{e:#}"), "items pass failed");
                ok = false;
            }
        }
        state.save(&cfg.state_path)?;
    }
    if do_orders {
        match orders::sync(cfg, erp, ob, &mut state) {
            Ok(o) => {
                info!(sent = o.sent, failed = o.failed, "orders done");
                ok &= o.failed == 0;
            }
            Err(e) => {
                error!(error = %format!("{e:#}"), "orders pass failed");
                ok = false;
            }
        }
        state.save(&cfg.state_path)?;
    }
    if do_stock {
        match stock::sync(cfg, erp, ob, &mut state) {
            Ok(o) => {
                let waiting = state.failed.values().filter(|f| !f.dead).count();
                let dead = state.failed.values().filter(|f| f.dead).count();
                info!(posted = o.posted, skipped = o.skipped, failed = o.failed, newly_dead = o.dead, retrying = waiting, dead, "stock done");
                ok &= o.failed == 0 && o.dead == 0;
            }
            Err(e) => {
                error!(error = %format!("{e:#}"), "stock pass failed");
                ok = false;
            }
        }
        state.save(&cfg.state_path)?;
    }
    Ok(ok)
}
