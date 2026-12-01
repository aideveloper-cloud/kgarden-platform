# site-bridge: warehouse → construction site (OpenBoxes → ERPNext → ConstructionERP)

Decided 2026-12-01: the **warehouse** records what it issues to a site (the site asking first comes later).

```
ConstructionERP project ──sites──▶ ERPNext Project (kg_cerp_id)
                         └───────▶ OpenBoxes location "ไซต์ <code> <project>" (type Ward, description cerp:<id>)

OpenBoxes: outbound stock movement  depot ──▶ site      (create, items, pick, ship = Transfer Out)
             │ openboxes-bridge stock (the mirror)
             ▼
ERPNext: Material Issue from the depot's warehouse, project = the site's Project (valued by ERPNext)
             │ site-bridge issues
             ▼
ConstructionERP: site_inventory INBOUND on the project, ERPNext's quantity and cost (THB)
```

* The mirror books a Transfer Out to a location whose description is `cerp:<id>` as a **Material Issue on that
  Project** (project costing), not a transfer to the transit warehouse. A site whose ERPNext Project is missing
  makes the issue wait (retry) until `sites` has run.
* ConstructionERP gets one stock item per ERPNext item code (sku) per project, created on first use, and one
  INBOUND movement per Stock Entry row. Its note carries `ref openboxes-txn-<id>#<row>`, so nothing is posted
  twice (ConstructionERP does not return movement metadata). Cost = ERPNext's valuation rate of that row.
* An Issue ERPNext has not booked yet is simply picked up on a later run.
* ERPNext account: the bridges' account needs **Projects User** (added to `integration@` in kgarden's
  `deploy.py`; locally given to kg.bridge@kgarden.test). ConstructionERP: the access sync's account `KGSYNC`.

```bash
services/site-bridge/run_local.sh sites      # dev Mac: ~/.config/kgarden/bridge.env + sync.env
services/site-bridge/run_local.sh issues
```

Order per round: `openmes-bridge` / warehouse work → `openboxes-bridge stock` → `site-bridge issues`
(`sites` when projects change; it is cheap to run every round).

Tested 2026-12-01 with the ConstructionERP copy (`poc/cerp`): `scripts/platform/test_site_issue_flow.py` 8/8 —
movement dispatched to the site, one submitted Material Issue on PROJ-0045 with 3 × RM-PIPE at cost, one
INBOUND in ConstructionERP with the same quantity and cost, stock on hand +3, a second round adds nothing.
OpenBoxes note: Transfer Out entries carry only the inventory item (no product); the mirror now reads the
product from it.

* Site stock value: ConstructionERP values a site's stock as on hand × the item's **standard cost**, which it does
  not let change once the item has movements (later prices show as variance in its reports). The bridge sets it
  when it creates the site item: ERPNext's valuation at that first issue. An item ERPNext values at 0 is posted at
  0 with a WARNING line.
* Found 2026-12-01: OpenBoxes receipts are mirrored into ERPNext without a price (allow zero valuation), so an
  item that never had a priced receipt (test RM-PLATE) has no cost and reaches the site at 0. Real stock needs a
  cost source. **Decided 2026-12-01**: priced ERPNext Purchase Orders, received by the warehouse in OpenBoxes,
  booked by the mirror as Purchase Receipts at the PO price (services/openboxes-bridge, `orders`).
* Shown in the browser (K1004 with PROJ-0045 granted on the User form): the project, its site stock (2 items,
  8 movements) and stock value ฿2,853 = 20 pipes × 142.63.

Open: returns from a site (a Transfer In from the site), materials the site uses (CONSUMPTION) stay in
ConstructionERP; the site asking first (requisition with ERPNext item codes).
