//! ERPNext -> OpenBoxes: stock items become OpenBoxes products (ERPNext owns the item master).

use anyhow::{Context, Result};
use serde_json::{json, Value};
use std::collections::HashMap;
use tracing::{error, info};

use crate::config::{openboxes_unit, Config};
use crate::erpnext::Erp;
use crate::openboxes::Ob;
use crate::state::State;

const PAGE: usize = 200;

pub struct Outcome {
    pub created: usize,
    pub updated: usize,
    pub unchanged: usize,
    pub failed: usize,
}

pub fn sync(cfg: &Config, erp: &Erp, ob: &Ob, state: &mut State) -> Result<Outcome> {
    let _ = cfg;
    let mut out = Outcome { created: 0, updated: 0, unchanged: 0, failed: 0 };
    let mut categories: HashMap<String, String> = HashMap::new();
    let cursor = state.items_cursor.clone();
    let mut start = 0;
    loop {
        let mut filters = vec![json!(["is_stock_item", "=", 1])];
        if let Some(c) = &cursor {
            filters.push(json!(["modified", ">", c]));
        }
        let items = erp.list(
            "Item",
            &["item_code", "item_name", "stock_uom", "item_group", "has_batch_no", "disabled", "modified"],
            Value::Array(filters),
            "modified asc",
            start,
            PAGE,
        )?;
        let n = items.len();
        for item in &items {
            let code = item["item_code"].as_str().unwrap_or_default();
            match copy_item(ob, item, &mut categories) {
                Ok(Change::Created) => {
                    info!(item = code, "product created in OpenBoxes");
                    out.created += 1;
                }
                Ok(Change::Updated) => {
                    info!(item = code, "product updated in OpenBoxes");
                    out.updated += 1;
                }
                Ok(Change::Unchanged) => out.unchanged += 1,
                Err(e) => {
                    // Stop here: the cursor must not move past an item that was not copied.
                    error!(item = code, error = %format!("{e:#}"), "could not copy item to OpenBoxes; will retry");
                    out.failed += 1;
                    return Ok(out);
                }
            }
            state.items_cursor = item["modified"].as_str().map(String::from);
        }
        if n < PAGE {
            break;
        }
        start += PAGE;
    }
    Ok(out)
}

enum Change {
    Created,
    Updated,
    Unchanged,
}

fn copy_item(ob: &Ob, item: &Value, categories: &mut HashMap<String, String>) -> Result<Change> {
    let code = item["item_code"].as_str().context("item without item_code")?;
    let group = item["item_group"].as_str().unwrap_or("All Item Groups");
    let (unit, _) = openboxes_unit(item["stock_uom"].as_str().unwrap_or(""));
    let name = item["item_name"].as_str().unwrap_or(code);
    let active = item["disabled"].as_i64().unwrap_or(0) == 0;
    let lot_control = item["has_batch_no"].as_i64().unwrap_or(0) == 1;
    let category_id = category(ob, group, categories)?;

    let wanted = json!({
        "productCode": code,
        "name": name,
        "unitOfMeasure": unit,
        "category": { "id": category_id },
        "productType": { "id": "DEFAULT" },
        "lotControl": lot_control,
        "active": active,
    });
    let existing = ob.search("product", "productCode", code)?;
    match existing.first() {
        None => {
            ob.post("/api/generic/product", &wanted).with_context(|| format!("create product {code}"))?;
            Ok(Change::Created)
        }
        Some(p) => {
            let id = p["id"].as_str().context("product without id")?;
            // The generic read gives category as its name.
            let same = p["name"].as_str() == Some(name)
                && p["unitOfMeasure"].as_str() == Some(unit)
                && p["category"].as_str() == Some(group)
                && p["active"].as_bool() == Some(active);
            if same {
                return Ok(Change::Unchanged);
            }
            ob.post(&format!("/api/generic/product/{id}"), &wanted).with_context(|| format!("update product {code}"))?;
            Ok(Change::Updated)
        }
    }
}

/// OpenBoxes category for an ERPNext item group (same name), created when missing.
fn category(ob: &Ob, group: &str, cache: &mut HashMap<String, String>) -> Result<String> {
    if let Some(id) = cache.get(group) {
        return Ok(id.clone());
    }
    let id = match ob.search("category", "name", group)?.first() {
        Some(c) => c["id"].as_str().context("category without id")?.to_string(),
        None => {
            let created = ob.post("/api/generic/category", &json!({ "name": group }))?;
            info!(category = group, "category created in OpenBoxes");
            created["data"]["id"].as_str().context("new category without id")?.to_string()
        }
    };
    cache.insert(group.to_string(), id.clone());
    Ok(id)
}
