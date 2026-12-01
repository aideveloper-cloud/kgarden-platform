use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;

/// What the bridge remembers between runs (a JSON file; ERPNext's kg_idempotency_key is the real guard
/// against double posting, so losing this file only costs a re-check).
#[derive(Default, Serialize, Deserialize)]
pub struct State {
    /// ERPNext Item.modified of the last item copied to OpenBoxes.
    pub items_cursor: Option<String>,
    /// OpenBoxes Transaction.dateCreated of the newest transaction seen.
    pub stock_cursor: Option<String>,
    /// OpenBoxes transaction id -> outcome (stock entry name or "skipped: ...").
    pub done: BTreeMap<String, Done>,
    /// OpenBoxes transaction id -> last failure. Retried every cycle until it works or turns dead.
    pub failed: BTreeMap<String, Failure>,
    /// ERPNext Purchase Order + OpenBoxes depot ("PO|depot") -> the inbound stock movement made for it.
    #[serde(default)]
    pub orders: BTreeMap<String, String>,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct Done {
    pub created: String,
    pub result: String,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct Failure {
    pub created: String,
    pub attempts: u32,
    pub last_error: String,
    pub dead: bool,
    /// Not retried before this time (attempts² minutes, at most an hour), so a stuck transaction does
    /// not flood the log.
    #[serde(default)]
    pub next_try: Option<String>,
}

impl State {
    pub fn load(path: &Path) -> Result<Self> {
        match std::fs::read_to_string(path) {
            Ok(text) => serde_json::from_str(&text).with_context(|| format!("state file {} is damaged", path.display())),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Self::default()),
            Err(e) => Err(e).with_context(|| format!("cannot read {}", path.display())),
        }
    }

    /// Written to a temporary file first, so a crash never leaves half a state file.
    pub fn save(&self, path: &Path) -> Result<()> {
        let tmp = path.with_extension("tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        std::fs::rename(&tmp, path)?;
        Ok(())
    }

    /// Forget finished transactions far behind the cursor (they can no longer come back in the overlap).
    pub fn prune(&mut self, keep_after: &str) {
        self.done.retain(|_, d| d.created.as_str() >= keep_after);
    }
}
