# Target data models (read 2026-11-27 from OpenBoxes v0.9.9-hotfix1 and Carbon b6b5cb4)

## OpenBoxes (warehouse)
- `Product`: id, productCode, name, description, productType (one: "Default"), category (tree),
  unitOfMeasure (free text), upc, lotControl, lotAndExpiryControl, serialized, active, costPerUnit.
  Pack sizes: `ProductPackage` (uom code + **Integer** quantity per pack). UOM codes seeded:
  BTL, BX, CS, EA, PK, RL.
- `Location`: name, locationNumber, locationType (Depot, Supplier, Bin Location, Receiving, Hold,
  Zone, ...), parentLocation (bins under a depot), organization, active.
- `InventoryItem`: product + lotNumber + expirationDate (a lot; no lot = the default item).
- `Transaction` (type, date, source, destination, number, confirmed) with `TransactionEntry`
  (product, inventoryItem, binLocation, **Integer quantity**, reasonCode).
- **Quantities are whole numbers** (InventoryItem, TransactionEntry, ProductPackage, CycleCount).
- Bulk import (Excel/CSV, admin UI): products, categories, locations, bin locations, inventory
  (productCode, lot, expiry, bin, quantity), product packages, suppliers, users.

## OpenMES (production; replaced Carbon on 2026-11-30)
- Products (made) with a process template (routing: steps on lines / workstations) and a recipe (BOM: material,
  quantity per unit); materials (bought, category RAW / SEMI) in units such as pcs, kg, l (decimals).
- Work order: order_no, product, planned / produced qty, line, status (PENDING → ACCEPTED → IN_PROGRESS → DONE …),
  due date, extra_data. Batches (production runs) with steps the operator starts and completes; scrap entries
  with a reason; material consumption per order.
- ERP API (`/api/v1/erp/*`, scoped keys): import products, materials, recipes, routings, work orders; read
  orders with consumption, scrap and costs; webhooks.
