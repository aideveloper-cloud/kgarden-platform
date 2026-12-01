//! ERPNext Purchase Orders -> OpenBoxes inbound stock movements, so the warehouse receives against the PO.
//!
//! Purchasing orders (and prices) in ERPNext; the warehouse counts what arrives and receives it in OpenBoxes;
//! `stock` then books that receipt in ERPNext as a Purchase Receipt against the PO (see stock.rs), so stock
//! carries the PO price. One inbound movement per PO and depot, from the supplier's OpenBoxes location
//! (type Supplier, description "erpnext-supplier:<supplier>"), described "erpnext-po:<PO>", for the quantity
//! still to receive, sent (shipped) so it waits in the depot's receiving list.

use anyhow::{bail, Context, Result};
use chrono::{Duration, Utc};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use tracing::{info, warn};

use crate::config::{openboxes_unit, Config};
use crate::erpnext::Erp;
use crate::openboxes::Ob;
use crate::state::State;

pub const PO_PREFIX: &str = "erpnext-po:";
const SUPPLIER_PREFIX: &str = "erpnext-supplier:";
const SUPPLIER_TYPE: &str = "4"; // OpenBoxes location type Supplier

pub struct Outcome {
    pub sent: usize,
    pub failed: usize,
}

pub fn sync(cfg: &Config, erp: &Erp, ob: &Ob, state: &mut State) -> Result<Outcome> {
    let mut out = Outcome { sent: 0, failed: 0 };
    let Some(since) = cfg.po_since.as_deref() else {
        return Ok(out); // purchase orders are not sent until BRIDGE_PO_SINCE is set
    };
    let depot_of: BTreeMap<&str, &str> = cfg.warehouses.iter().map(|(d, w)| (w.as_str(), d.as_str())).collect();
    let pos = erp.list(
        "Purchase Order",
        &["name", "supplier", "supplier_name"],
        json!([["docstatus", "=", 1], ["status", "in", ["To Receive and Bill", "To Receive"]], ["transaction_date", ">=", since]]),
        "transaction_date asc",
        0,
        0,
    )?;
    for po in pos {
        let name = po["name"].as_str().unwrap_or_default().to_string();
        match send_po(erp, ob, state, &po, &depot_of) {
            Ok(n) => out.sent += n,
            Err(e) => {
                out.failed += 1;
                warn!(purchase_order = %name, error = %format!("{e:#}"), "purchase order not sent to OpenBoxes");
            }
        }
    }
    Ok(out)
}

fn send_po(erp: &Erp, ob: &Ob, state: &mut State, po: &Value, depot_of: &BTreeMap<&str, &str>) -> Result<usize> {
    let name = po["name"].as_str().context("purchase order without name")?;
    let doc = erp.get("Purchase Order", name)?.with_context(|| format!("{name} is gone"))?;
    // depot -> [(item code, quantity in OpenBoxes units)], only stock lines still to receive at a mapped warehouse
    let mut lines: BTreeMap<String, Vec<(String, i64)>> = BTreeMap::new();
    for row in doc["items"].as_array().cloned().unwrap_or_default() {
        let wh = row["warehouse"].as_str().unwrap_or_default();
        let Some(depot) = depot_of.get(wh) else { continue };
        let factor = row["conversion_factor"].as_f64().unwrap_or(1.0);
        let left = (row["qty"].as_f64().unwrap_or(0.0) - row["received_qty"].as_f64().unwrap_or(0.0)) * factor;
        let (_, ob_factor) = openboxes_unit(row["stock_uom"].as_str().unwrap_or("Nos"));
        let qty = (left * ob_factor).round() as i64;
        if qty > 0 {
            lines.entry(depot.to_string()).or_default().push((row["item_code"].as_str().unwrap_or_default().to_string(), qty));
        }
    }
    let mut sent = 0;
    for (depot, items) in lines {
        let key = format!("{name}|{depot}");
        if state.orders.contains_key(&key) {
            continue;
        }
        let reference = format!("{PO_PREFIX}{name}");
        // Already in OpenBoxes (state lost)? The movement's requisition carries the reference.
        if let Some(found) = ob.search("requisition", "description", &reference)?.into_iter().find(|r| destination_name(ob, r) == depot) {
            state.orders.insert(key, found["requestNumber"].as_str().unwrap_or("?").to_string());
            continue;
        }
        let identifier = inbound(ob, &depot, &supplier_location(ob, po)?, &reference, &items)?;
        info!(purchase_order = name, depot = %depot, movement = %identifier, lines = items.len(), "purchase order waiting in OpenBoxes receiving");
        state.orders.insert(key, identifier);
        sent += 1;
    }
    Ok(sent)
}

fn destination_name(ob: &Ob, requisition: &Value) -> String {
    requisition["destination"]["id"]
        .as_str()
        .and_then(|id| ob.generic_cached("location", id).ok())
        .and_then(|l| l["name"].as_str().map(String::from))
        .unwrap_or_default()
}

/// The supplier's OpenBoxes location, made on first use.
fn supplier_location(ob: &Ob, po: &Value) -> Result<String> {
    let supplier = po["supplier"].as_str().context("purchase order without supplier")?;
    let link = format!("{SUPPLIER_PREFIX}{supplier}");
    if let Some(loc) = ob.search("location", "description", &link)?.first() {
        return Ok(loc["id"].as_str().context("location without id")?.to_string());
    }
    let name = po["supplier_name"].as_str().filter(|s| !s.is_empty()).unwrap_or(supplier);
    let org = supplier_organization(ob, supplier, name, &link)?;
    let made = ob.post("/api/generic/location", &json!({
        "name": name, "description": link, "locationType": { "id": SUPPLIER_TYPE }, "active": true,
        "organization": { "id": org },
    }))?;
    info!(supplier, "OpenBoxes supplier location created");
    Ok(made["data"]["id"].as_str().context("new location without id")?.to_string())
}

/// The supplier's OpenBoxes organization (a location needs one), code "KG" + a hash of the ERPNext supplier id.
fn supplier_organization(ob: &Ob, supplier: &str, name: &str, link: &str) -> Result<String> {
    if let Some(org) = ob.search("organization", "description", link)?.first() {
        return Ok(org["id"].as_str().context("organization without id")?.to_string());
    }
    let mut hash: u32 = 0x811c9dc5; // FNV-1a: short, stable, no extra crate
    for b in supplier.bytes() {
        hash = (hash ^ b as u32).wrapping_mul(0x01000193);
    }
    let made = ob.post("/api/generic/organization", &json!({
        "name": name, "code": format!("KG{hash:08X}"), "description": link, "partyType": { "id": "1" },
    }))?;
    Ok(made["data"]["id"].as_str().context("new organization without id")?.to_string())
}

fn depot_id(ob: &Ob, depot: &str) -> Result<String> {
    let found = ob.search("location", "name", depot)?;
    let Some(loc) = found.first() else { bail!("OpenBoxes has no depot '{depot}'") };
    Ok(loc["id"].as_str().context("depot without id")?.to_string())
}

/// Create, fill and send an inbound stock movement (OpenBoxes' own steps); returns its identifier.
fn inbound(ob: &Ob, depot: &str, supplier: &str, reference: &str, items: &[(String, i64)]) -> Result<String> {
    let dest = depot_id(ob, depot)?;
    ob.put(&format!("/api/chooseLocation/{dest}"))?; // the movement is made at the receiving depot
    let user = ob.get("/api/getAppContext")?["data"]["user"]["id"].as_str().context("no OpenBoxes user")?.to_string();
    let now = Utc::now() + Duration::hours(7);
    let made = ob.post("/api/stockMovements", &json!({
        "description": reference, "origin": { "id": supplier }, "destination": { "id": dest },
        "requestedBy": { "id": user }, "dateRequested": now.format("%m/%d/%Y").to_string(),
    }))?;
    let id = made["data"]["id"].as_str().context("stock movement without id")?.to_string();
    let identifier = made["data"]["identifier"].as_str().unwrap_or(&id).to_string();
    let mut line_items = Vec::new();
    for (n, (code, qty)) in items.iter().enumerate() {
        let product = ob.search("product", "productCode", code)?;
        let Some(p) = product.first() else { bail!("item {code} is not in OpenBoxes yet (bridge items)") };
        line_items.push(json!({ "product": { "id": p["id"] }, "quantityRequested": qty, "sortOrder": (n + 1) * 100 }));
    }
    ob.post(&format!("/api/stockMovements/{id}/updateItems"), &json!({ "id": id, "lineItems": line_items }))?;
    ob.post(&format!("/api/stockMovements/{id}/status"), &json!({ "status": "PICKED" }))?; // builds the shipment
    ob.post(&format!("/api/stockMovements/{id}/updateShipment"), &json!({
        "id": id, "dateShipped": now.format("%m/%d/%Y %H:%M +07:00").to_string(), "shipmentType": { "id": "1" },
    }))?;
    ob.post(&format!("/api/stockMovements/{id}/status"), &json!({ "status": "DISPATCHED" }))?;
    Ok(identifier)
}
