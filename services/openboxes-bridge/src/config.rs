use anyhow::{bail, Context, Result};
use std::collections::HashMap;
use std::path::PathBuf;
use std::time::Duration;

/// Settings from the environment (see README.md).
pub struct Config {
    pub erp_url: String,
    pub erp_key: String,
    pub erp_secret: String,
    pub company: String,
    pub transit_warehouse: String,
    pub ob_url: String,
    pub ob_user: String,
    pub ob_password: String,
    /// OpenBoxes depot name -> ERPNext warehouse
    pub warehouses: HashMap<String, String>,
    pub state_path: PathBuf,
    pub interval: Duration,
    /// Transactions created up to this long before the cursor are read again (late commits).
    pub overlap_minutes: i64,
    /// First run only: ignore OpenBoxes transactions created before this (ISO time, UTC).
    pub stock_since: Option<String>,
    pub max_attempts: u32,
    /// OpenBoxes keeps UTC; ERPNext posting dates are local (Thailand: +7, no daylight saving).
    pub tz_offset_hours: i64,
    /// Purchase Orders dated from this day (YYYY-MM-DD) are sent to OpenBoxes to be received; none without it.
    pub po_since: Option<String>,
}

fn env(name: &str) -> Result<String> {
    match std::env::var(name) {
        Ok(v) if !v.trim().is_empty() => Ok(v.trim().to_string()),
        _ => bail!("{name} is not set"),
    }
}

fn env_or(name: &str, default: &str) -> String {
    env(name).unwrap_or_else(|_| default.to_string())
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let mut warehouses = HashMap::new();
        // "Main Warehouse=คลังวัตถุดิบ - KG; Depot 2=..."
        for pair in env("BRIDGE_WAREHOUSES")?.split(';') {
            let pair = pair.trim();
            if pair.is_empty() {
                continue;
            }
            let (ob, erp) = pair
                .split_once('=')
                .with_context(|| format!("BRIDGE_WAREHOUSES: '{pair}' is not 'OpenBoxes depot=ERPNext warehouse'"))?;
            warehouses.insert(ob.trim().to_string(), erp.trim().to_string());
        }
        Ok(Self {
            erp_url: env("ERPNEXT_URL")?.trim_end_matches('/').to_string(),
            erp_key: env("ERPNEXT_API_KEY")?,
            erp_secret: env("ERPNEXT_API_SECRET")?,
            company: env("ERPNEXT_COMPANY")?,
            transit_warehouse: env("ERPNEXT_TRANSIT_WAREHOUSE")?,
            ob_url: env("OPENBOXES_URL")?.trim_end_matches('/').to_string(),
            ob_user: env("OPENBOXES_USERNAME")?,
            ob_password: env("OPENBOXES_PASSWORD")?,
            warehouses,
            state_path: PathBuf::from(env_or("BRIDGE_STATE", "openboxes-bridge-state.json")),
            interval: Duration::from_secs(env_or("BRIDGE_INTERVAL_SECS", "60").parse().context("BRIDGE_INTERVAL_SECS")?),
            overlap_minutes: env_or("BRIDGE_OVERLAP_MINUTES", "10").parse().context("BRIDGE_OVERLAP_MINUTES")?,
            stock_since: env("BRIDGE_STOCK_SINCE").ok(),
            max_attempts: env_or("BRIDGE_MAX_ATTEMPTS", "10").parse().context("BRIDGE_MAX_ATTEMPTS")?,
            tz_offset_hours: env_or("BRIDGE_TZ_OFFSET_HOURS", "7").parse().context("BRIDGE_TZ_OFFSET_HOURS")?,
            po_since: env("BRIDGE_PO_SINCE").ok(),
        })
    }
}

/// OpenBoxes counts in whole numbers, so ERPNext's weight/volume units move to their smallest unit there
/// (poc/mapping/README.md, ground rule 3). Returns (OpenBoxes unit, OpenBoxes units per ERPNext unit).
pub fn openboxes_unit(erp_stock_uom: &str) -> (&'static str, f64) {
    match erp_stock_uom {
        "Kg" => ("g", 1000.0),
        "Litre" => ("ml", 1000.0),
        _ => ("EA", 1.0),
    }
}
