# openboxes-bridge (Rust)

OpenBoxes is the warehouse (it owns stock); ERPNext is the core (item master, accounting). This bridge
keeps them in step, one way each (decided 2026-11-30):

| Direction | What | How |
|---|---|---|
| ERPNext → OpenBoxes | stock items (`is_stock_item`) → products | `productCode` = `item_code`; category = item group (created if missing); unit per the table below; `lotControl` = `has_batch_no`; `active` = not disabled. Only changed items (`modified` cursor). Never creates items in ERPNext. |
| ERPNext → OpenBoxes | **Purchase Orders** (`orders`, from `BRIDGE_PO_SINCE`) → inbound stock movements waiting in the depot's receiving | one per PO and depot, from the supplier's OpenBoxes location (type Supplier + its organization, made on first use, description `erpnext-supplier:<supplier>`), described `erpnext-po:<PO>`, for the quantity still to receive at a mapped warehouse; created, picked and shipped so the warehouse only receives. |
| OpenBoxes → ERPNext | stock transactions → **submitted Stock Entries** (the mirrored stock ledger, for valuation and accounting) | one transaction = one Stock Entry, `kg_idempotency_key = openboxes-txn-<id>` (unique in ERPNext, so nothing is ever posted twice) |

Bins, picking and putaway stay in OpenBoxes. The bridge reads and writes through the APIs only (OpenBoxes
`/api/generic/*`, ERPNext `/api/resource/*`), never a database.

## Transaction mapping

| OpenBoxes type (code) | ERPNext Stock Entry |
|---|---|
| Adjustment (CREDIT) | quantity > 0: Material Receipt → depot; quantity < 0: Material Issue ← depot (OpenBoxes 0.9 posts a lower count this way) |
| Adjustment - Debit, Consumption, Expired, Damaged (DEBIT) | Material Issue ← depot |
| Transfer In **from a supplier** (receipt of an `erpnext-po:<PO>` movement) | **Purchase Receipt against the PO** (ERPNext's own PO → receipt mapping, so the PO rate, links and taxes; the quantities received; into the depot's warehouse). A receipt from a supplier without a PO, or more than the PO still expects, **fails**. Decided 2026-12-01: the warehouse receives in OpenBoxes, purchasing prices in ERPNext. |
| Transfer Out **to a construction site** (location description `cerp:<id>`) | Material Issue ← depot, on the site's ERPNext Project (`services/site-bridge`) |
| Transfer Out / Transfer In (other) | Material Transfer depot → transit / transit → depot |
| Product Inventory, Inventory Baseline, Inventory | nothing: a count snapshot; OpenBoxes posts the difference as an Adjustment |
| anything else | **fails** (logged, retried), never silently skipped |

A transaction whose entries go both ways (a count that raised one lot and lowered another) gives two
Stock Entries, keyed `-in` and `-out`. Receipts use the item's valuation rate; with none yet,
`allow_zero_valuation_rate` is set on that row only.

Units: OpenBoxes counts whole numbers (poc/mapping, ground rule 3): ERPNext `Kg` ↔ OpenBoxes `g` (×1000),
`Litre` ↔ `ml` (×1000), everything else ↔ `EA` (×1).

## Running

```bash
cargo build --release
set -a; . ./bridge.env; set +a
target/release/openboxes-bridge once    # items, orders, then stock; exit 1 if anything failed
target/release/openboxes-bridge run     # every BRIDGE_INTERVAL_SECS, forever
target/release/openboxes-bridge items   # or: orders, stock
```

| Variable | Meaning |
|---|---|
| `ERPNEXT_URL`, `ERPNEXT_API_KEY`, `ERPNEXT_API_SECRET` | the integration account (`integration@…`: Stock User/Manager, Item Manager, Projects User) |
| `ERPNEXT_COMPANY` | company of the Stock Entries, e.g. `K Garden` |
| `ERPNEXT_TRANSIT_WAREHOUSE` | for transfers between depots, e.g. `สินค้าระหว่างทาง - KG` |
| `OPENBOXES_URL` | e.g. `http://openboxes:8080/openboxes` |
| `OPENBOXES_USERNAME`, `OPENBOXES_PASSWORD` | OpenBoxes service account; **must be in OpenBoxes' `KG_LOCAL_LOGIN_USERS`** (password sign-in is off for everyone else) |
| `BRIDGE_WAREHOUSES` | `OpenBoxes depot=ERPNext warehouse;…`. The K Garden depots (`poc/openboxes/setup-depots.py`): `โกดังพระนอน=โกดังพระนอน - KG;โกดังเดชา / ผลิตตะแกรง=โกดังเดชา / ผลิตตะแกรง - KG;โกดังเดชา / ผลิตเสา+ประตู=โกดังเดชา / ผลิตเสา+ประตู - KG;โกดังโชคดี=โกดังโชคดี - KG`. A depot without a mapping fails loudly. |
| `BRIDGE_STATE` | state file (cursors, retries); default `openboxes-bridge-state.json` |
| `BRIDGE_STOCK_SINCE` | first run only: ignore OpenBoxes transactions created before this UTC time (cutover) |
| `BRIDGE_PO_SINCE` | `YYYY-MM-DD`: Purchase Orders dated from this day are sent to OpenBoxes; unset = none (cutover) |
| `BRIDGE_INTERVAL_SECS` (60), `BRIDGE_OVERLAP_MINUTES` (10), `BRIDGE_MAX_ATTEMPTS` (10), `BRIDGE_TZ_OFFSET_HOURS` (7) | |
| `RUST_LOG` | `info` by default |

## Failures and the log

- Every posting is a log line: `stock posted to ERPNext txn=<OpenBoxes number> stock_entry=<name>`.
- A transaction that cannot be posted (item missing in ERPNext, unmapped depot, not enough stock in
  ERPNext, …) is logged as `WARN could not post transaction; will retry` with the reason and retried after
  attempts² minutes (at most an hour). After `BRIDGE_MAX_ATTEMPTS` it is logged as `ERROR giving up` and
  left in the state file (`failed`, `dead: true`): fix the cause, delete that entry, and it is posted on the
  next pass.
- Losing the state file is safe: the bridge re-reads from `BRIDGE_STOCK_SINCE` and finds what it already
  posted by `kg_idempotency_key` (`already in ERPNext`).
- A Stock Entry cancelled in ERPNext is not posted again (a person decided).

## Tested (2026-11-30, local: OpenBoxes v0.9.9 + KG patches, ERPNext bench erp.localhost)

Items: 14 created, then 0 changes on re-run. Stock: counts raised and lowered in OpenBoxes (g → kg
conversion, lots), receipts and issues in ERPNext with the right balances; re-runs and a lost state file
post nothing twice; a product made only in OpenBoxes is refused and retried with backoff; `run` picks up
new counts within one interval. Logs: no errors from the bridge in OpenBoxes. In ERPNext (v16 keeps the Error Log in its log
database; without a running scheduler new entries wait in Redis, `insert_queue_for_Error Log`) the only
bridge entries were 404s from looking up an item missing in ERPNext; lookups now use a search, so a
retry no longer writes to the Error Log.

## Purchasing (2026-12-01)

ERPNext needs the company's **Stock Received But Not Billed** account (Company → Stock settings) for any Purchase
Receipt. The local test company had none; `สินค้าได้รับแล้วยังไม่ได้รับใบแจ้งหนี้ - KG` was added under หนี้สินหมุนเวียน
(test site only): **accounting must choose it for production**. OpenBoxes notes: an inbound movement needs PICKED
before DISPATCHED (that builds the shipment); a supplier location needs an organization (code required); the
v2 receiving API (`/api/receipts/v2/…`: start, line into the shipment's receiving bin `R-<number>`, complete)
is what the receiving screen uses — the older `/api/partialReceiving` fails on completion without a bin.

Tested: `scripts/platform/test_purchase_receipt_flow.py` 9/9 — PO 5 × RM-PLATE at 250 → one inbound in
OpenBoxes (not twice) → 4 received → one Purchase Receipt for 4 at 250 into the depot's warehouse, linked to the
PO line → PO 80 % received → RM-PLATE valued; mirroring again adds nothing. A test receipt against a made-up PO
was refused ("ไม่พบ คำสั่งซื้อ TEST") and marked handled by hand in the state file.

Stock received in OpenBoxes **without** a PO (opening stock, counts) still comes in as a Material Receipt at the
item's valuation (0 when it has none): bring opening stock in with its value in ERPNext (Stock Reconciliation)
before cutover.

## Not done yet

- Transfers between two depots (mapped, not yet exercised end to end).
- ERPNext batches: the local site has serial/batch numbers turned off in Stock Settings, so lots stay in
  OpenBoxes only; batch-tracked items are supported by the code but untested.
- ERPNext must refuse stock postings from anyone but the bridge (validation in the `kgarden` app).
- Nightly reconciliation (OpenBoxes balance vs ERPNext per item and warehouse, alert only).
- Container image and compose service for ServerKG.
- OpenBoxes quirks to know: `POST /api/stockAdjustments` is broken in 0.9.9 (use record stock); record
  stock with no `transactionDate` can fail ("transactionDate is invalid") because the adjustment is dated
  1 s after the baseline, i.e. in the future.

Production (`services/openmes-bridge`): a receipt with reference `openmes-<order>-p<n>` and its consumption
`openmes-<order>-p<n>-use` become ONE **Manufacture** Stock Entry (materials out, finished goods in, valued from
the materials); the consumption alone is skipped. `-scrap` stays a Material Issue, `-only` a Material Receipt.
