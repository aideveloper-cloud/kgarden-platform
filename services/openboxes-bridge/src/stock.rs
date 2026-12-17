//! OpenBoxes -> ERPNext: every stock-changing OpenBoxes transaction becomes one submitted Stock Entry in
//! ERPNext's mirrored stock ledger, tagged kg_idempotency_key = "openboxes-txn-<id>".
//!
//! | OpenBoxes type (code)                                   | ERPNext Stock Entry                      |
//! |---------------------------------------------------------|------------------------------------------|
//! | Adjustment (CREDIT; a negative quantity = a lower count) | Material Receipt -> depot (Issue if < 0) |
//! | Transfer In (CREDIT)                                    | Material Transfer transit -> depot       |
//! | Adjustment - Debit, Consumption, Expired, Damaged (DEBIT)| Material Issue <- depot                 |
//! | Transfer Out (DEBIT)                                    | Material Transfer depot -> transit       |
//! | Product Inventory / Inventory Baseline / Inventory      | none: a count snapshot; OpenBoxes posts  |
//! |                                                         | the difference as an Adjustment          |
//! | OpenMES production: receipt `openmes-<order>-p<n>` + its | ONE Manufacture at the depot: materials  |
//! | consumption `openmes-<order>-p<n>-use`                   | out, goods in, valued from the materials; |
//! |                                                          | linked to the Work Order <order> when open |

use anyhow::{bail, Context, Result};
use chrono::{DateTime, Duration, Utc};
use serde_json::{json, Value};
use std::collections::HashMap;
use tracing::{error, info, warn};

use crate::config::{openboxes_unit, Config};
use crate::erpnext::Erp;
use crate::openboxes::Ob;
use crate::state::{Done, Failure, State};

const PAGE: usize = 100;

pub struct Outcome {
    pub posted: usize,
    pub skipped: usize,
    pub failed: usize,
    pub dead: usize,
}

struct Ctx<'a> {
    cfg: &'a Config,
    erp: &'a Erp,
    ob: &'a Ob,
    types: HashMap<String, (String, String)>, // id -> (name, code)
    items: HashMap<String, Value>,            // ERPNext item_code -> Item
}

pub fn sync(cfg: &Config, erp: &Erp, ob: &Ob, state: &mut State) -> Result<Outcome> {
    let mut out = Outcome { posted: 0, skipped: 0, failed: 0, dead: 0 };
    let mut ctx = Ctx { cfg, erp, ob, types: transaction_types(ob)?, items: HashMap::new() };

    // Read newest first until we are past the cursor (minus an overlap for late commits).
    let floor = state
        .stock_cursor
        .as_deref()
        .and_then(|c| c.parse::<DateTime<Utc>>().ok())
        .map(|c| (c - Duration::minutes(cfg.overlap_minutes)).to_rfc3339_opts(chrono::SecondsFormat::Secs, true))
        .or_else(|| cfg.stock_since.clone());
    let mut window: Vec<Value> = Vec::new();
    let mut offset = 0;
    'pages: loop {
        let page = ob.get(&format!("/api/generic/transaction?sort=dateCreated&order=desc&max={PAGE}&offset={offset}"))?["data"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let n = page.len();
        for t in page {
            let created = t["dateCreated"].as_str().unwrap_or_default().to_string();
            if floor.as_deref().is_some_and(|f| created.as_str() < f) {
                break 'pages;
            }
            window.push(t);
        }
        if n < PAGE {
            break;
        }
        offset += PAGE;
    }
    window.sort_by(|a, b| (a["dateCreated"].as_str(), a["id"].as_str()).cmp(&(b["dateCreated"].as_str(), b["id"].as_str())));
    if let Some(newest) = window.last().and_then(|t| t["dateCreated"].as_str()) {
        if state.stock_cursor.as_deref().is_none_or(|c| newest > c) {
            state.stock_cursor = Some(newest.to_string());
        }
    }

    // Earlier failures that fell out of the window are fetched again by id.
    let in_window: std::collections::HashSet<String> = window.iter().filter_map(|t| t["id"].as_str().map(String::from)).collect();
    for (id, f) in state.failed.clone() {
        if !f.dead && !in_window.contains(&id) {
            match ob.get(&format!("/api/generic/transaction/{id}")) {
                Ok(v) if !v["data"].is_null() => window.push(v["data"].clone()),
                _ => warn!(txn = %id, "failed transaction is no longer in OpenBoxes"),
            }
        }
    }

    for t in &window {
        let id = t["id"].as_str().unwrap_or_default().to_string();
        let created = t["dateCreated"].as_str().unwrap_or_default().to_string();
        if state.done.contains_key(&id) || state.failed.get(&id).is_some_and(|f| f.dead) {
            continue;
        }
        let now = Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
        if state.failed.get(&id).and_then(|f| f.next_try.as_deref()).is_some_and(|n| n > now.as_str()) {
            continue;
        }
        let number = t["transactionNumber"].as_str().unwrap_or_default().to_string();
        match process(&mut ctx, t) {
            Ok(Result_::Posted(name)) => {
                info!(txn = %number, txn_id = %id, stock_entry = %name, "stock posted to ERPNext");
                state.failed.remove(&id);
                state.done.insert(id, Done { created, result: name });
                out.posted += 1;
            }
            Ok(Result_::Existing(name)) => {
                info!(txn = %number, txn_id = %id, stock_entry = %name, "already in ERPNext");
                state.failed.remove(&id);
                state.done.insert(id, Done { created, result: name });
                out.skipped += 1;
            }
            Ok(Result_::Skipped(why)) => {
                info!(txn = %number, txn_id = %id, reason = %why, "transaction skipped");
                state.failed.remove(&id);
                state.done.insert(id, Done { created, result: format!("skipped: {why}") });
                out.skipped += 1;
            }
            Err(e) => {
                let f = state.failed.entry(id.clone()).or_insert(Failure { created, attempts: 0, last_error: String::new(), dead: false, next_try: None });
                f.attempts += 1;
                let wait = Duration::minutes(i64::from(f.attempts * f.attempts).min(60));
                f.next_try = Some((Utc::now() + wait).to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
                f.last_error = format!("{e:#}");
                f.dead = f.attempts >= cfg.max_attempts;
                if f.dead {
                    error!(txn = %number, txn_id = %id, attempts = f.attempts, error = %f.last_error, "giving up on transaction: fix it and clear it from the state file");
                    out.dead += 1;
                } else {
                    warn!(txn = %number, txn_id = %id, attempts = f.attempts, next_try = f.next_try.as_deref().unwrap_or(""), error = %f.last_error, "could not post transaction; will retry");
                    out.failed += 1;
                }
            }
        }
    }
    if let Some(c) = state.stock_cursor.clone().and_then(|c| c.parse::<DateTime<Utc>>().ok()) {
        state.prune(&(c - Duration::days(7)).to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
    }
    Ok(out)
}

enum Result_ {
    Posted(String),
    /// Already in ERPNext from an earlier run whose state was lost.
    Existing(String),
    Skipped(String),
}

fn transaction_types(ob: &Ob) -> Result<HashMap<String, (String, String)>> {
    let list = ob.get("/api/generic/transactionType?max=100")?["data"].as_array().cloned().unwrap_or_default();
    let mut map = HashMap::new();
    for t in list {
        let id = t["id"].as_str().unwrap_or_default().to_string();
        let name = t["name"].as_str().unwrap_or_default().to_string();
        // An enum: {"enumType": "...TransactionCode", "name": "DEBIT"} (a plain string in other versions)
        let code = t["transactionCode"]["name"].as_str().or(t["transactionCode"].as_str()).unwrap_or_default().to_string();
        map.insert(id, (name, code));
    }
    if map.is_empty() {
        bail!("OpenBoxes returned no transaction types");
    }
    Ok(map)
}

fn process(ctx: &mut Ctx, t: &Value) -> Result<Result_> {
    let id = t["id"].as_str().context("transaction without id")?;
    let base_key = format!("openboxes-txn-{id}");
    let type_id = t["transactionType"]["id"].as_str().context("transaction without type")?;
    let (type_name, code) = ctx.types.get(type_id).cloned().with_context(|| format!("unknown transaction type {type_id}"))?;
    // Direction of a positive quantity. OpenBoxes 0.9 posts a lower count as an Adjustment (CREDIT) with a
    // negative quantity, so for adjustments the sign of each entry decides receipt or issue.
    let kind = match (type_name.as_str(), code.as_str()) {
        ("Transfer In", _) => Kind::TransferIn,
        ("Transfer Out", _) => Kind::TransferOut,
        (_, "CREDIT") => Kind::Adjust(1.0),
        (_, "DEBIT") => Kind::Adjust(-1.0),
        (_, "PRODUCT_INVENTORY" | "INVENTORY") => return Ok(Result_::Skipped(format!("{type_name}: count snapshot, no stock change"))),
        // Never skip what we do not understand: fail loudly so a person looks at it.
        _ => bail!("transaction type '{type_name}' (code '{code}') is not mapped to ERPNext"),
    };

    let depot = depot_name(ctx.ob, t)?;
    let warehouse = ctx
        .cfg
        .warehouses
        .get(&depot)
        .with_context(|| format!("no ERPNext warehouse mapped for OpenBoxes depot '{depot}' (BRIDGE_WAREHOUSES)"))?
        .clone();

    // Production (services/openmes-bridge): the finished goods (`openmes-<order>-p<n>`) and the
    // materials they used (`<same>-use`) become ONE Manufacture entry, so ERPNext values the goods
    // from the materials. The material transaction alone is therefore skipped. Scrap (-scrap) and goods
    // with no materials (-only) stay a plain Material Issue / Receipt.
    if let Some(reference) = t["comment"].as_str().filter(|c| c.starts_with("openmes-")) {
        if reference.ends_with("-use") {
            return Ok(Result_::Skipped("production material use: posted with its finished goods as one Manufacture entry".into()));
        }
        if !reference.ends_with("-scrap") && !reference.ends_with("-only") {
            if !matches!(kind, Kind::Adjust(s) if s > 0.0) {
                bail!("production result {reference} is not a receipt ({type_name})");
            }
            return manufacture(ctx, t, &base_key, reference, &depot, &warehouse);
        }
    }
    // Purchasing: a Transfer In from a supplier is goods received against an ERPNext Purchase Order (sent to
    // OpenBoxes by `orders`): a Purchase Receipt on that PO, at the PO price, for what was actually received.
    if matches!(kind, Kind::TransferIn) {
        if let Some(supplier) = supplier_source(ctx, t)? {
            return purchase_receipt(ctx, t, &base_key, &supplier, &warehouse);
        }
    }
    let transit = ctx.cfg.transit_warehouse.clone();
    // Construction (services/site-bridge): a Transfer Out to a site location (an OpenBoxes Ward whose description
    // is "cerp:<ConstructionERP project id>") is material issued to that project: a Material Issue on its ERPNext
    // Project (project costing), not a transfer to the transit warehouse.
    let site_project = match kind {
        Kind::TransferOut => site_project(ctx, t)?,
        _ => None,
    };

    // (purpose, from, to) -> rows
    let mut groups: Vec<(Target, Vec<Value>)> = Vec::new();
    for e in t["transactionEntries"].as_array().cloned().unwrap_or_default() {
        let eid = e["id"].as_str().context("entry without id")?;
        let entry = ctx.ob.generic_cached("transactionEntry", eid)?;
        let qty = entry["quantity"].as_f64().unwrap_or(0.0);
        if qty == 0.0 {
            continue;
        }
        let target = match kind {
            Kind::TransferIn => ("Material Transfer", Some(transit.clone()), Some(warehouse.clone())),
            Kind::TransferOut if site_project.is_some() => ("Material Issue", Some(warehouse.clone()), None),
            Kind::TransferOut => ("Material Transfer", Some(warehouse.clone()), Some(transit.clone())),
            Kind::Adjust(sign) if qty * sign > 0.0 => ("Material Receipt", None, Some(warehouse.clone())),
            Kind::Adjust(_) => ("Material Issue", Some(warehouse.clone()), None),
        };
        let row = entry_row(ctx, &entry, qty.abs(), &target)?;
        match groups.iter_mut().find(|(k, _)| *k == target) {
            Some((_, rows)) => rows.push(row),
            None => groups.push((target, vec![row])),
        }
    }
    if groups.is_empty() {
        return Ok(Result_::Skipped("no quantities".into()));
    }

    let at = t["transactionDate"].as_str().and_then(|d| d.parse::<DateTime<Utc>>().ok()).unwrap_or_else(Utc::now)
        + Duration::hours(ctx.cfg.tz_offset_hours);
    let several = groups.len() > 1;
    let mut names = Vec::new();
    let mut all_existing = true;
    for ((purpose, _, _), rows) in groups {
        // One transaction normally gives one Stock Entry; a count that raised some lots and lowered
        // others gives a receipt and an issue, keyed -in / -out.
        let key = match (several, purpose) {
            (false, _) => base_key.clone(),
            (true, "Material Issue") => format!("{base_key}-out"),
            (true, _) => format!("{base_key}-in"),
        };
        if let Some(name) = existing(ctx.erp, &key)? {
            names.push(name);
            continue;
        }
        all_existing = false;
        let mut doc = json!({
            "doctype": "Stock Entry",
            "stock_entry_type": purpose,
            "purpose": purpose,
            "company": ctx.cfg.company,
            "set_posting_time": 1,
            "posting_date": at.format("%Y-%m-%d").to_string(),
            "posting_time": at.format("%H:%M:%S").to_string(),
            "kg_idempotency_key": key,
            "remarks": format!("OpenBoxes {} ({type_name}){}", t["transactionNumber"].as_str().unwrap_or(id),
                t["comment"].as_str().map(|c| format!(": {c}")).unwrap_or_default()),
            "items": rows,
            "docstatus": 1,
        });
        if let Some(project) = &site_project {
            doc["project"] = json!(project);
            for row in doc["items"].as_array_mut().into_iter().flatten() {
                row["project"] = json!(project);
            }
        }
        let created = ctx.erp.insert("Stock Entry", &doc)?;
        names.push(created["name"].as_str().unwrap_or_default().to_string());
    }
    let joined = names.join(", ");
    Ok(if all_existing { Result_::Existing(joined) } else { Result_::Posted(joined) })
}

/// One production result: the OpenBoxes receipt of finished goods `t` plus its material use
/// (`<reference>-use`, posted first by the OpenMES bridge) -> one Manufacture Stock Entry at the line's warehouse.
fn manufacture(ctx: &mut Ctx, t: &Value, key: &str, reference: &str, depot: &str, warehouse: &str) -> Result<Result_> {
    if let Some(name) = existing(ctx.erp, key)? {
        return Ok(Result_::Existing(name));
    }
    let use_ref = format!("{reference}-use");
    let found = ctx.ob.search("transaction", "comment", &use_ref)?;
    let Some(uses) = found.first() else {
        bail!("material use {use_ref} is not in OpenBoxes yet (the OpenMES bridge posts it first)");
    };
    let uses_id = uses["id"].as_str().context("material use without id")?;
    let uses = ctx.ob.generic_cached("transaction", uses_id)?;
    let use_depot = depot_name(ctx.ob, &uses)?;
    if use_depot != depot {
        bail!("{reference}: goods received at '{depot}' but materials used at '{use_depot}'");
    }
    let raw: Target = ("Manufacture", Some(warehouse.to_string()), None);
    let fg: Target = ("Manufacture", None, Some(warehouse.to_string()));
    let mut rows = Vec::new();
    for e in uses["transactionEntries"].as_array().cloned().unwrap_or_default() {
        let entry = ctx.ob.generic_cached("transactionEntry", e["id"].as_str().context("entry without id")?)?;
        let qty = entry["quantity"].as_f64().unwrap_or(0.0).abs();
        if qty > 0.0 {
            rows.push(entry_row(ctx, &entry, qty, &raw)?);
        }
    }
    let mut fg_qty = 0.0;
    for e in t["transactionEntries"].as_array().cloned().unwrap_or_default() {
        let entry = ctx.ob.generic_cached("transactionEntry", e["id"].as_str().context("entry without id")?)?;
        let qty = entry["quantity"].as_f64().unwrap_or(0.0).abs();
        if qty > 0.0 {
            let mut row = entry_row(ctx, &entry, qty, &fg)?;
            row["is_finished_item"] = json!(1);
            fg_qty += row["qty"].as_f64().unwrap_or(0.0);
            rows.push(row);
        }
    }
    if fg_qty == 0.0 {
        return Ok(Result_::Skipped("no quantities".into()));
    }
    // The ERPNext Work Order this result belongs to (`openmes-<Work Order>-p<n>`): linked, so the Work Order shows
    // what was made (produced qty, In Process / Completed) - when it is still open, makes this item and
    // this result stays within the planned quantity; otherwise the entry is posted on its own, as before.
    let fg_item = rows.iter().find(|r| r["is_finished_item"] == json!(1)).and_then(|r| r["item_code"].as_str()).unwrap_or_default().to_string();
    let work_order = match reference.strip_prefix("openmes-").and_then(|r| r.rsplit_once("-p")) {
        Some((wo, _)) => link_work_order(ctx, wo, &fg_item, fg_qty)?,
        None => None,
    };
    let at = t["transactionDate"].as_str().and_then(|d| d.parse::<DateTime<Utc>>().ok()).unwrap_or_else(Utc::now)
        + Duration::hours(ctx.cfg.tz_offset_hours);
    let doc = json!({
        "doctype": "Stock Entry",
        "stock_entry_type": "Manufacture",
        "purpose": "Manufacture",
        "company": ctx.cfg.company,
        "from_bom": 0,
        "fg_completed_qty": fg_qty,
        "set_posting_time": 1,
        "posting_date": at.format("%Y-%m-%d").to_string(),
        "posting_time": at.format("%H:%M:%S").to_string(),
        "kg_idempotency_key": key,
        "remarks": format!("OpenBoxes {} + {} (production): {reference}",
            t["transactionNumber"].as_str().unwrap_or_default(), uses["transactionNumber"].as_str().unwrap_or(uses_id)),
        "items": rows,
        "docstatus": 1,
    });
    let mut doc = doc;
    if let Some(wo) = &work_order {
        doc["work_order"] = json!(wo);
    }
    let created = ctx.erp.insert("Stock Entry", &doc)?;
    Ok(Result_::Posted(created["name"].as_str().unwrap_or_default().to_string()))
}

/// `wo` when a Manufacture of `qty` x `item` may be linked to that ERPNext Work Order, else None (with the reason
/// logged): submitted, Not Started / In Process, the same item, and within the planned quantity plus
/// Manufacturing Settings' overproduction allowance (ERPNext refuses more).
fn link_work_order(ctx: &mut Ctx, wo: &str, item: &str, qty: f64) -> Result<Option<String>> {
    let Some(doc) = ctx.erp.get("Work Order", wo)? else {
        info!(work_order = wo, "production not linked: no such ERPNext Work Order");
        return Ok(None);
    };
    let status = doc["status"].as_str().unwrap_or_default();
    if doc["docstatus"].as_i64() != Some(1) || !matches!(status, "Not Started" | "In Process") {
        info!(work_order = wo, status, "production not linked: the Work Order is not open");
        return Ok(None);
    }
    if doc["production_item"].as_str() != Some(item) {
        info!(work_order = wo, item, "production not linked: the Work Order makes another item");
        return Ok(None);
    }
    // the bridge's account may not read Manufacturing Settings: then no allowance (ERPNext's default)
    let allowance = ctx.erp.get("Manufacturing Settings", "Manufacturing Settings").ok().flatten()
        .and_then(|s| s["overproduction_percentage_for_work_order"].as_f64()).unwrap_or(0.0);
    let planned = doc["qty"].as_f64().unwrap_or(0.0);
    let produced = doc["produced_qty"].as_f64().unwrap_or(0.0);
    if produced + qty > planned * (1.0 + allowance / 100.0) + 1e-9 {
        info!(work_order = wo, planned, produced, qty, "production not linked: more than the Work Order plans");
        return Ok(None);
    }
    Ok(Some(wo.to_string()))
}

/// (Stock Entry purpose, from warehouse, to warehouse)
type Target = (&'static str, Option<String>, Option<String>);

#[derive(Clone, Copy)]
enum Kind {
    TransferIn,
    TransferOut,
    /// +1.0: a positive quantity raises the stock (CREDIT); -1.0: it lowers it (DEBIT)
    Adjust(f64),
}

/// The Stock Entry already in ERPNext under this key (an earlier run posted it but did not record it).
/// A draft left by an interrupted run is submitted; a cancelled one counts as handled by a person.
fn existing(erp: &Erp, key: &str) -> Result<Option<String>> {
    existing_doc(erp, "Stock Entry", key)
}

fn existing_doc(erp: &Erp, doctype: &str, key: &str) -> Result<Option<String>> {
    let found = erp.list(doctype, &["name", "docstatus"], json!([["kg_idempotency_key", "=", key]]), "creation asc", 0, 1)?;
    let Some(se) = found.first() else { return Ok(None) };
    let name = se["name"].as_str().unwrap_or_default().to_string();
    match se["docstatus"].as_i64() {
        Some(0) => {
            erp.submit(doctype, &name)?;
        }
        Some(2) => warn!(stock_entry = %name, key, "was cancelled in ERPNext; not posted again"),
        _ => {}
    }
    Ok(Some(name))
}

fn entry_row(ctx: &mut Ctx, entry: &Value, qty_ob: f64, target: &Target) -> Result<Value> {
    let (purpose, s_wh, t_wh) = target;
    let lot = match entry["inventoryItem"]["id"].as_str() {
        Some(ii) => ctx.ob.generic_cached("inventoryItem", ii)?["lotNumber"].as_str().map(String::from),
        None => None,
    };
    // Shipment-based entries (Transfer Out of an outbound stock movement) carry only the inventory item,
    // whose product is the entry's product.
    let pid = match entry["product"]["id"].as_str() {
        Some(p) => p.to_string(),
        None => {
            let ii = entry["inventoryItem"]["id"].as_str().context("entry without product or inventory item")?;
            ctx.ob.generic_cached("inventoryItem", ii)?["product"]["id"].as_str().context("inventory item without product")?.to_string()
        }
    };
    let pid = pid.as_str();
    let product = ctx.ob.generic_cached("product", pid)?;
    let code = product["productCode"].as_str().context("product without productCode")?.to_string();
    let item = erp_item(ctx, &code)?;
    let uom = item["stock_uom"].as_str().unwrap_or("Nos").to_string();
    let (_, factor) = openboxes_unit(&uom);
    let mut row = json!({
        "item_code": code,
        "qty": qty_ob / factor,
        "uom": uom,
        "stock_uom": uom,
        "conversion_factor": 1,
        "s_warehouse": s_wh,
        "t_warehouse": t_wh,
    });
    if *purpose == "Material Receipt" {
        let rate = item["valuation_rate"].as_f64().unwrap_or(0.0);
        if rate > 0.0 {
            row["basic_rate"] = json!(rate);
        } else {
            row["allow_zero_valuation_rate"] = json!(1); // no cost known yet; never hides a real rate
        }
    }
    if item["has_batch_no"].as_i64() == Some(1) {
        let lot = lot.with_context(|| format!("{code} is batch-tracked in ERPNext but the OpenBoxes entry has no lot"))?;
        ensure_batch(ctx.erp, &code, &lot)?;
        row["batch_no"] = json!(lot);
        row["use_serial_batch_fields"] = json!(1);
    }
    Ok(row)
}

/// Depot name of the transaction's inventory (inventory -> warehouse location).
/// The supplier's name when this transaction's source is an OpenBoxes Supplier location, else None.
fn supplier_source(ctx: &mut Ctx, t: &Value) -> Result<Option<String>> {
    let Some(src) = t["source"]["id"].as_str() else { return Ok(None) };
    let loc = ctx.ob.generic_cached("location", src)?;
    let kind = loc["locationType"]["locationTypeCode"].as_str().or(loc["locationType"]["name"].as_str()).unwrap_or_default();
    Ok(kind.eq_ignore_ascii_case("SUPPLIER").then(|| loc["name"].as_str().unwrap_or(src).to_string()))
}

/// Goods received from a supplier -> one submitted Purchase Receipt against the ERPNext Purchase Order named in
/// the inbound movement ("erpnext-po:<PO>"), made with ERPNext's own mapping from the PO (rates, links, taxes),
/// with the quantities actually received, into the depot's warehouse.
fn purchase_receipt(ctx: &mut Ctx, t: &Value, key: &str, supplier: &str, warehouse: &str) -> Result<Result_> {
    if let Some(name) = existing_doc(ctx.erp, "Purchase Receipt", key)? {
        return Ok(Result_::Existing(name));
    }
    let movement = t["requisition"]["id"].as_str().context("receipt without its stock movement")?;
    let description = ctx.ob.get(&format!("/api/stockMovements/{movement}"))?["data"]["description"].as_str().unwrap_or_default().to_string();
    let Some(po) = description.strip_prefix(crate::orders::PO_PREFIX).map(str::trim) else {
        bail!("received from supplier '{supplier}' without an ERPNext Purchase Order (inbound movement '{description}'): receive purchases against the PO the bridge sends");
    };
    // received quantity per item, in ERPNext stock units
    let mut received: Vec<(String, f64)> = Vec::new();
    for e in t["transactionEntries"].as_array().cloned().unwrap_or_default() {
        let entry = ctx.ob.generic_cached("transactionEntry", e["id"].as_str().context("entry without id")?)?;
        let qty = entry["quantity"].as_f64().unwrap_or(0.0).abs();
        if qty == 0.0 {
            continue;
        }
        let code = entry_product_code(ctx, &entry)?;
        let item = erp_item(ctx, &code)?;
        let (_, factor) = openboxes_unit(item["stock_uom"].as_str().unwrap_or("Nos"));
        match received.iter_mut().find(|(c, _)| *c == code) {
            Some((_, q)) => *q += qty / factor,
            None => received.push((code, qty / factor)),
        }
    }
    let mut doc = ctx.erp.call("erpnext.buying.doctype.purchase_order.mapper.make_purchase_receipt", &json!({ "source_name": po }))?;
    if doc.is_null() {
        bail!("ERPNext could not make a Purchase Receipt from {po}");
    }
    let mut rows = Vec::new();
    for (code, mut left) in received {
        for row in doc["items"].as_array().cloned().unwrap_or_default().into_iter().filter(|r| r["item_code"] == code.as_str()) {
            if left <= 1e-9 {
                break;
            }
            let cf = row["conversion_factor"].as_f64().unwrap_or(1.0);
            let open = row["qty"].as_f64().unwrap_or(0.0) * cf; // still to receive, stock units
            let take = left.min(open);
            if take <= 1e-9 {
                continue;
            }
            let mut r = row.clone();
            r["qty"] = json!(take / cf);
            r["received_qty"] = json!(take / cf);
            r["stock_qty"] = json!(take);
            r["warehouse"] = json!(warehouse);
            rows.push(r);
            left -= take;
        }
        if left > 1e-6 {
            bail!("{left} {code} received from '{supplier}' is more than {po} still expects");
        }
    }
    if rows.is_empty() {
        return Ok(Result_::Skipped(format!("nothing left to receive on {po}")));
    }
    let at = t["transactionDate"].as_str().and_then(|d| d.parse::<DateTime<Utc>>().ok()).unwrap_or_else(Utc::now)
        + Duration::hours(ctx.cfg.tz_offset_hours);
    doc["items"] = json!(rows);
    doc["set_warehouse"] = json!(warehouse);
    doc["set_posting_time"] = json!(1);
    doc["posting_date"] = json!(at.format("%Y-%m-%d").to_string());
    doc["posting_time"] = json!(at.format("%H:%M:%S").to_string());
    doc["kg_idempotency_key"] = json!(key);
    doc["remarks"] = json!(format!("OpenBoxes {} (receipt from {supplier}): {po}", t["transactionNumber"].as_str().unwrap_or("?")));
    doc["docstatus"] = json!(1);
    let created = ctx.erp.insert("Purchase Receipt", &doc)?;
    Ok(Result_::Posted(created["name"].as_str().unwrap_or_default().to_string()))
}

/// An entry's product code (shipment entries carry only the inventory item, whose product it is).
fn entry_product_code(ctx: &mut Ctx, entry: &Value) -> Result<String> {
    let pid = match entry["product"]["id"].as_str() {
        Some(p) => p.to_string(),
        None => {
            let ii = entry["inventoryItem"]["id"].as_str().context("entry without product or inventory item")?;
            ctx.ob.generic_cached("inventoryItem", ii)?["product"]["id"].as_str().context("inventory item without product")?.to_string()
        }
    };
    Ok(ctx.ob.generic_cached("product", &pid)?["productCode"].as_str().context("product without productCode")?.to_string())
}

/// The ERPNext Project of a Transfer Out's destination when that destination is a construction site
/// ("cerp:<id>" in the OpenBoxes location description), else None. A site without its ERPNext Project yet
/// fails, so the issue waits for `site-bridge sites` instead of being booked as a plain transfer.
fn site_project(ctx: &mut Ctx, t: &Value) -> Result<Option<String>> {
    let Some(dest) = t["destination"]["id"].as_str() else { return Ok(None) };
    let loc = ctx.ob.generic_cached("location", dest)?;
    let Some(cerp_id) = loc["description"].as_str().and_then(|d| d.strip_prefix("cerp:")) else { return Ok(None) };
    let found = ctx.erp.list("Project", &["name"], json!([["kg_cerp_id", "=", cerp_id]]), "creation asc", 0, 1)?;
    let Some(project) = found.first() else {
        bail!("site '{}' has no ERPNext Project (kg_cerp_id {cerp_id}) yet: run site-bridge sites", loc["name"].as_str().unwrap_or(dest));
    };
    Ok(Some(project["name"].as_str().unwrap_or_default().to_string()))
}

fn depot_name(ob: &Ob, t: &Value) -> Result<String> {
    let inv = t["inventory"]["id"].as_str().context("transaction without inventory")?;
    let loc_id = ob.generic_cached("inventory", inv)?["warehouse"]["id"].as_str().context("inventory without warehouse")?.to_string();
    Ok(ob.generic_cached("location", &loc_id)?["name"].as_str().context("location without name")?.to_string())
}

fn erp_item(ctx: &mut Ctx, code: &str) -> Result<Value> {
    if let Some(i) = ctx.items.get(code) {
        return Ok(i.clone());
    }
    // A search, not GET /Item/<code>: a 404 there lands in ERPNext's Error Log on every retry.
    let item = ctx
        .erp
        .list("Item", &["name", "stock_uom", "has_batch_no", "valuation_rate", "is_stock_item"], json!([["name", "=", code]]), "name asc", 0, 1)?
        .into_iter()
        .next()
        .with_context(|| format!("item {code} is in OpenBoxes but not in ERPNext (create it in ERPNext; the bridge copies it over)"))?;
    if item["is_stock_item"].as_i64() != Some(1) {
        bail!("item {code} is not a stock item in ERPNext");
    }
    ctx.items.insert(code.to_string(), item.clone());
    Ok(item)
}

fn ensure_batch(erp: &Erp, item: &str, lot: &str) -> Result<()> {
    match erp.list("Batch", &["name", "item"], json!([["name", "=", lot]]), "name asc", 0, 1)?.into_iter().next() {
        Some(b) if b["item"].as_str() == Some(item) => Ok(()),
        Some(b) => bail!("ERPNext batch {lot} belongs to {}, not {item}", b["item"].as_str().unwrap_or("?")),
        None => {
            erp.insert("Batch", &json!({ "batch_id": lot, "item": item }))?;
            info!(item, batch = lot, "batch created in ERPNext");
            Ok(())
        }
    }
}
