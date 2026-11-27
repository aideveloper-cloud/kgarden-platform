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

## Carbon (production)
- `item`: readableId, name, description, type (Part, Material, Tool, Service, Consumable,
  Fixture), replenishmentSystem (Buy, Make, Buy and Make), itemTrackingType (Inventory,
  Non-Inventory, Serial, Batch), unitOfMeasureCode, active; `itemCost` (unitCost, costingMethod).
- `location`, `storageUnit` (bins), `workCenter`, `process`.
- `job` (work order): jobId, itemId, quantity, quantityComplete, scrapQuantity, status (Draft,
  Ready, In Progress, Paused, Completed, Cancelled, ...), dueDate, locationId;
  `jobOperation` (process, workCenter, times, quantities, status); `jobMaterial` (itemId,
  quantity, quantityIssued, unitOfMeasureCode).
- Shop floor results: `productionEvent` (Setup / Labor / Machine; start, end, employee,
  workCenter) and `productionQuantity` (Production / Scrap / Rework, quantity, scrap reason).
- Carbon also keeps its own stock (`itemLedger`, **numeric** quantities).
