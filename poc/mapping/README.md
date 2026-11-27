# Data mapping: production-pos → OpenBoxes and Carbon (draft, 2026-11-27)

Phase 0 deliverable. Source: the production-pos (Laravel) migrations and services, the retired
wms-bridge, and the ERPNext item master. Target models: [targets.md](targets.md). The warehouse and
production teams still need to review and accept this before Phase 2.

## Ground rules

1. **ERPNext is the item master.** `products.sku` is already the ERPNext `item_code`, so products,
   units and categories come from ERPNext Items, not from production-pos. production-pos gives only
   what ERPNext does not have: its WMS attributes (domain, base UOM, stock strategy, tracked units).
2. **OpenBoxes owns stock; Carbon owns production.** Carbon also keeps a stock ledger (`itemLedger`).
   Items in Carbon are created as **Non-Inventory** (`itemTrackingType`), so Carbon never holds a
   second stock figure. Finished goods enter OpenBoxes through the bridge.
3. **OpenBoxes quantities are whole numbers.** Items counted by weight or volume move to their
   smallest unit in OpenBoxes. Bridges convert back for ERPNext.

   | ERPNext stock UOM | WMS `base_uom` | OpenBoxes unit | Factor |
   |---|---|---|---|
   | Kg | KG | g | × 1000 |
   | Litre | LITER | ml | × 1000 |
   | Nos | PCS / PC / EA | EA | × 1 |
   | Sheet | SHEET | EA (one sheet) | × 1 |

   The WMS ledger keeps 6 decimals (`decimal(18,6)`). Rounding to whole grams or millilitres loses
   less than 1 g per movement. The leftover of each balance is written to a "rounding" note at cutover.
4. **Opening balances come from the ledger**, `SUM(stock_ledgers.qty)` per product and warehouse.
   They never come from `product_warehouse.stock` or `products.stock`, which are rounded caches.
5. **History is not migrated.** production-pos stays online read-only as the archive (Phase 2). Only
   balances, open documents and master data move.

## Master data

| production-pos | → OpenBoxes | → Carbon | Rule |
|---|---|---|---|
| `products` (via ERPNext Item) | `Product`: productCode = item_code, name, category, unitOfMeasure from the table above, active | `item`: readableId = item_code, name, unitOfMeasureCode, **itemTrackingType = Non-Inventory** | Only items with `is_stock_item`. In Carbon, only FG and the RM used in BOMs. |
| `products.domain` RM / FG | `Category` "วัตถุดิบ" / "สินค้าสำเร็จรูป" (or the ERPNext Item Group) | type Material (RM) / Part (FG); replenishment Buy (RM) / Make (FG) | |
| `products.tracks_physical_units` | `lotControl = true` (one lot per roll or spool, see below) | — | |
| `products.stock_calc_strategy`, `standard_weight_kg` | not supported: kept as product attributes or tags | — | **Gap**: OpenBoxes has no weight-based stock strategy. |
| `categories` | `Category` | — | Prefer ERPNext Item Groups. |
| `composite_product_items` | — | — | Retail kits; out of scope. BOMs come from ERPNext. |
| `product_units` / `units` (retail) | `ProductPackage` (uom code, whole-number qty) | — | Only for pack sizes used in receiving. |
| `warehouses` (WH-PHRANON, WH-DECHA-MESH, WH-DECHA-POST, WH-CHOKDEE) | `Location` type **Depot**, name = ERPNext warehouse minus " - KG", locationNumber = WMS `code` | `location` (production sites only) | `OPENBOXES_LOCATIONS` in the access sync uses the same names. |
| `warehouse_locations` (bins) | `Location` type **Bin Location**, parent = the depot, name = `code` | `storageUnit` only if production stores there | |
| `outlets` | `Organization` or nothing | — | Retail; check whether still used. |
| `suppliers` | `Organization` (supplier role) only if OpenBoxes receives against POs | — | Suppliers are mastered in ERPNext. |
| `customers`, finance, retail POS tables | — | — | Out of scope (see the open question about retail). |

## Stock

| production-pos | → OpenBoxes | Rule |
|---|---|---|
| Balance `SUM(stock_ledgers.qty)` per product × warehouse | Inventory import (productCode, lot, bin, quantity) at cutover | Converted per the unit table. Untracked items go to the default lot. |
| `physical_units` (ACTIVE): `unit_code`, `lot_code`, `actual_weight`, `location_id` | `InventoryItem` lot = `unit_code` (comment = `lot_code`), qty = `actual_weight` in g, bin = `location_id` | One roll or spool = one lot, so FIFO by roll and "cut from this roll" still work. The ACTIVE sum must equal the ledger balance; differences go through `weight_reconciliations` before cutover. |
| `physical_units` QUARANTINE | Bin of type **Hold** | |
| `physical_units` DEPLETED / SCRAPPED / TRANSFERRED_OUT | — | History only. |
| `product_batches` (retail batch + expiry) | `InventoryItem` lot + expirationDate | Only if retail stock moves too. |

### Movements, for the bridge and for training

| WMS `movement_type` (reference_type) | OpenBoxes transaction | ERPNext (via bridge) |
|---|---|---|
| RECEIVE (goods_receiving, warehouse_floor_receive) | Inbound / Receipt | Purchase Receipt or Material Receipt |
| RECEIVE (production_output) | Receipt of FG, posted by the bridge from Carbon's production quantity | Manufacture (backflush from WIP) |
| ISSUE (warehouse_floor_cut) | Transfer out to the WIP location ("cut" from a roll lot) | Material Transfer → WIP |
| ISSUE (supplier_return) | Return to supplier | Purchase Return |
| CONSUMPTION (spoolman_consumption_event) | Consumption | Material Issue |
| TRANSFER_OUT / TRANSFER_IN (stock_transfer) | Stock movement between depots | Material Transfer (with transit) |
| COUNT (stock_opname) | Cycle count / inventory adjustment | Stock Reconciliation |
| ADJUSTMENT | (never posted) | — |

## Production (/pos/production → Carbon)

| production-pos | → Carbon | Rule |
|---|---|---|
| Work Orders (read live from ERPNext, not stored) | `job`: jobId = ERPNext WO name, itemId, quantity, dueDate, status Ready; `jobMaterial` from the WO's required items | ERPNext → Carbon: file import in CE, API with Enterprise. |
| `production_logs` (start/stop, operator, warehouse) | `productionEvent` type Labor: startTime, endTime, employeeId | No history migration. At cutover, no open log may remain (`ended_at IS NULL`). |
| `production_outputs.good_qty` | `productionQuantity` type Production | The bridge reads it and posts FG to ERPNext (Manufacture) and OpenBoxes (receipt). |
| `production_outputs.scrap_qty` + `scrap_reason` | `productionQuantity` type Scrap + `scrapReasonId` | Scrap reasons become a Carbon list. |
| `production_outputs.client_key` | bridge idempotency key | Same rule: one Carbon quantity row = one ERPNext entry. |
| operators (free text / employee code) | `employee` (Carbon account from the access sync) | |
| machines / work centers | — | **Gap**: production-pos has none. Carbon needs at least one `workCenter` and `process` per line. |

## People and access

| production-pos | → | Rule |
|---|---|---|
| `users.employee_code` | Keycloak username (access sync) | Already planned. |
| Spatie roles super-admin, warehouse-admin, warehouse-pos | KG app access role admin / supervisor / operator for OPENBOXES on the User form | Generate the rows once from production-pos. |
| `user_outlets` → warehouses | scope rows (ERPNext warehouses) for OPENBOXES | Same one-off export. |
| `warehouses.pos_pin` (shared tablet PIN) | — | **Gap**: Keycloak has no PIN sign-in (see risks). |

## Open documents at cutover

- `stock_transfers` in_transit: finish or cancel them before cutover.
- `purchase_orders` ordered / partial_received: close them in production-pos. Receive the rest in
  OpenBoxes against the ERPNext PO.
- `stock_opnames` draft: finalize or delete them.
- `spoolman_consumption_events` PENDING: post them first.

## Gaps and decisions needed

1. Weight-based stock (`ACTUAL_WEIGHT_BASED`, `SPOOL_WEIGHT_BASED`) and Spoolman have no OpenBoxes
   equivalent. Proposal: grams + one lot per spool, and a bridge from Spoolman to OpenBoxes consumption.
2. Who posts finished goods into OpenBoxes: the Carbon→ERPNext bridge (proposed) or a person
   receiving them in OpenBoxes.
3. Carbon work centers and processes must be defined (none exist today).
4. Tablet PIN sign-in.
5. Retail tables (customers, sales, payables): are they still used in production-pos, and where do
   they go?
6. The team must confirm the unit table (g / ml) with the people who count stock.
