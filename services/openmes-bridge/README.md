# openmes-bridge: ERPNext → OpenMES, OpenMES → OpenBoxes (→ ERPNext)

Production runs in OpenMES (poc/openmes). ERPNext owns items, BOMs and Work Orders (decided 2026-11-30);
OpenBoxes owns stock; `services/openboxes-bridge` mirrors OpenBoxes into ERPNext.

```
ERPNext Item / default BOM ──masterdata──▶ OpenMES products, materials, recipes
ERPNext Work Order (open)  ──orders─────▶ OpenMES work order on the line of its target warehouse
                                           (stopped / closed / cancelled in ERPNext → cancelled in OpenMES)
operators on tablets: batches, steps, good / scrap
OpenMES totals per order   ──results────▶ OpenBoxes depot of the order: CONSUMPTION + RECEIPT (differences)
                                           └─ openboxes-bridge ─▶ ERPNext: ONE Manufacture per post
```

Only the OpenMES **ERP API** is used (`omk_` key with `erp:orders:import`, `erp:production:read`,
`erp:masterdata:write`, `erp:masterdata:read`), no forms or patches.

## Rules

* **masterdata**: stock items of `OPENMES_MAKE_GROUPS` (default `Products,Sub Assemblies`) → products (one-step
  routing "ผลิต" when they have none); of `OPENMES_BUY_GROUPS` (default `Raw Material`) → materials (RAW); a made
  part used in another BOM is also a material (SEMI). Each made item's **default, active, submitted** ERPNext
  BOM → its recipe (per one unit, `mode: replace`). Units: Nos / Sheet → pcs, Kg → kg, Litre → l.
* **orders**: submitted Work Orders `Not Started` / `In Process` → `order_no` = Work Order name, line from
  `OPENMES_LINES` (`ERPNext warehouse=line code;…` on the Work Order's target warehouse), due date, and the
  target warehouse in `extra_data.fg_warehouse`. A Work Order whose warehouse has no line is reported once.
* **results**: OpenMES orders changed since the last round (`production/completions?status=all&since=…
  &include=consumption,scrap`), each settled against what **OpenBoxes already holds for it** (transactions
  referenced `openmes-<order>-…`, read back from OpenBoxes, so a lost state file never posts twice):
  more good units → materials used since the last post as CONSUMPTION `openmes-<order>-p<total>-use` and the
  goods as RECEIPT `openmes-<order>-p<total>` (OpenBoxes bridge → one Manufacture: goods valued from the
  materials, scrap included); no materials → RECEIPT `…-only`; materials used with no more good units →
  CONSUMPTION `…-u<digest>-scrap` (Material Issue). Depot = the order's ERPNext warehouse minus " - KG".
  kg / l become g / ml in OpenBoxes (whole numbers only). An order OpenBoxes refuses (e.g. not enough
  material) is retried with a growing pause; orders made by hand in OpenMES (no `fg_warehouse`) are skipped.

```
python3 openmes_bridge.py masterdata | orders | results | once | run
```

Settings: `ERPNEXT_URL`, `ERPNEXT_API_KEY`, `ERPNEXT_API_SECRET`; `OPENMES_URL`, `OPENMES_API_KEY`;
`OPENBOXES_URL`, `OPENBOXES_USERNAME`, `OPENBOXES_PASSWORD`; `OPENMES_LINES`; `OPENMES_MAKE_GROUPS`,
`OPENMES_BUY_GROUPS`; `OPENMES_BRIDGE_STATE`, `OPENMES_BRIDGE_SINCE`, `OPENMES_BRIDGE_INTERVAL_SECS`.

## Tested 2026-11-30 (Mac: OpenMES 0.29.3-kg1, OpenBoxes, ERPNext, Keycloak)

* masterdata: 12 materials (2 SEMI), 4 products, 4 BOMs; a second run only updates.
* Work Order MFG-WO-2026-00045 (3 × FG-POST at โกดังเดชา / ผลิตเสา+ประตู) → OpenMES; the floor ran a batch of
  3: 2 good + 1 scrap → OpenBoxes −6 RM-PIPE, −3 RM-PLATE, +2 FG-POST → ERPNext **one Manufacture**
  (MAT-STE-2026-00405): 2 posts at 427.90 = all material used, scrap included.
* Second run and a run with the state file deleted post nothing again.

## Open

* Done 2026-12-01: the ERPNext Work Order follows. openboxes-bridge links each Manufacture to its Work Order
  (produced qty, In Process / Completed) when it is open, makes that item and stays within plan; `results` notes
  orders OpenMES finished (state `closing`) and closes their ERPNext Work Order (`close_work_order`, Closed) once
  ERPNext holds what was made - an order finished short of plan. Linked entries keep the materials OpenMES reported
  (not the BOM), from the line's warehouse.
* Runs every minute through services/scheduler (launchd); currency THB set 2026-12-01.
