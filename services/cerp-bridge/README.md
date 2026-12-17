# cerp-bridge: ConstructionERP purchasing ↔ ERPNext (K Garden)

Python 3, standard library only (like `site-bridge` and `openmes-bridge`). Replaces the retired Go bridge
(`git show 0a2c8dc:services/cerp-bridge/`), which read ConstructionERP's database and booked into a separate company.
This one uses ConstructionERP's REST API and books into **K Garden**.

Decided 2026-12-01: ConstructionERP (CERP) keeps purchasing (PO → approval → goods receipt → supplier invoice);
ERPNext is the **supplier master** and **accounting pays in ERPNext**.

```
ERPNext Supplier ───────────── suppliers ─────▶ CERP contact (type supplier), linked both ways
CERP project ─── site-bridge sites ───────────▶ ERPNext Project (kg_cerp_id)
CERP PO approved/issued/… ──── orders ────────▶ ERPNext Purchase Order (submitted, K Garden, project, CON items, VAT)
CERP goods receipt confirmed ── receipts ─────▶ ERPNext Purchase Receipt against that PO
CERP payable invoice approved ─ invoices ─────▶ ERPNext Purchase Invoice (against the PO), retention outstanding
CERP invoice credit_note_issued ───────────────▶ ERPNext Debit Note (return of the whole invoice)
ERPNext Payment Entry (Pay) ─── payments ─────▶ CERP payment (cash, WHT, retention held); invoice paid at 0 outstanding
```

## Rules per command

| Command | Rule |
|---|---|
| `suppliers` | Every ERPNext Supplier → a CERP contact. Link: `Supplier.kg_cerp_id` = contact id and contact `metadata.erpnext_supplier` = Supplier name. Found by that id, else by the metadata link, else an unlinked CERP supplier/subcontractor contact with the same tax id (`vat_number`) is adopted, else created (`contact_type` supplier, legal entity / natural person from `supplier_type`, country TH). Name, tax id, phone (`mobile_no`), email, payment terms (template → `payment_terms_days` = its longest credit days) follow ERPNext; an empty ERPNext value never clears CERP. Disabled → contact inactive (soft delete). |
| `orders` | CERP POs in `approved` / `issued` / `partially_received` / `completed` (`procurement/service.py`) → one **submitted** ERPNext Purchase Order in K Garden: supplier by `kg_cerp_id`, project = the ERPNext Project whose `kg_cerp_id` is the CERP project (must be a K Garden project), `kg_cerp_po_number`, `kg_idempotency_key` = `cerp-po-<id>-<hash>`, transaction date = issue date, schedule date = delivery date (not before the issue date), lines → `CON-MATERIAL` / `CON-LABOR` / `CON-SUBCONTRACT` / `CON-EQUIPMENT` / `CON-OTHER` by the line's `cost_category` (material(s), labor/labour, subcontract(or), equipment/plant, other; anything else CON-MATERIAL), description, qty, unit (UOM made when missing), rate; VAT `exclusive`/`inclusive` → "On Net Total" row on **VAT - KG** at `vat_rate` (inclusive = included in print rate), no mode but a tax amount → an "Actual" row. Submitted only when ERPNext's grand total equals CERP's `amount_total`, else the draft is deleted and the PO retried. |
| ↳ versions | The hash covers what ERPNext books (number, project, vendor, currency, dates, amounts, VAT/WHT, terms, lines), not the status. Edited + re-approved (approved → draft → approved) → the old ERPNext PO is cancelled first, then the new version booked. CERP `cancelled` or back to `draft` → the ERPNext PO is cancelled. A PO with receipts or invoices (`per_received` / `per_billed` > 0) is **never** cancelled: it is logged and waits for a person. A version an ERPNext user cancelled by hand waits for a person too. |
| ↳ waits | A PO whose vendor contact is not linked to an ERPNext supplier (a CERP-only contact) is **not booked**: logged once per PO with the reason, picked up after the supplier is linked. Same for a project without an ERPNext Project (run `site-bridge sites`). |
| `receipts` | Confirmed CERP goods receipts → a submitted Purchase Receipt from the booked PO (ERPNext's `make_purchase_receipt` mapper), accepted qty = received − rejected per PO line, posting date = receipt date, `supplier_delivery_note`, rejected lines in the remarks, key `cerp-receipt-<id>`. Waits while the PO's current version is not booked; future-dated receipts wait for their day. |
| `invoices` | CERP payable invoices `approved` / `sent` / `paid` (`finance/service.py`) → a submitted Purchase Invoice: against the booked PO (`make_purchase_invoice` mapper, each line matched to the PO row with the same description and rate, so `purchase_order` / `po_detail` are set; unmatched lines are added free), else free lines + VAT as an "Actual" row; `bill_no` = invoice number, `bill_date`, posting date, due date, project, `kg_cerp_invoice_number`, `kg_retention_amount` (retention stays outstanding on the PI), key `cerp-invoice-<id>`. Submitted only when the total equals CERP's; a mismatching draft is set aside (key `…:mismatch`) because the integration user may not delete invoices. `credit_note_issued` → Debit Note (`make_debit_note`, whole invoice, against the original's outstanding), key `cerp-credit_note-<id>`. An invoice cancelled in CERP after booking → PI cancelled if nothing settled it, else a person. |
| `payments` | **Direction reversed from the Go bridge.** Submitted ERPNext Payment Entries (Pay, Supplier, company K Garden) allocated to Purchase Invoices this bridge booked → CERP `POST /finance/invoices/{id}/record-payment/` with `idempotency_key` `erpnext:<Payment Entry>:<Purchase Invoice>`, `payment_date`, `reference` = Payment Entry, `amount` = cash allocated to that invoice (allocated − WHT), WHT = the deduction rows on **ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG** (`wht_amount`; `wht_type` / `wht_rate` / `wht_certificate_no` from `kg_wht_type` / `kg_wht_rate` / `kg_wht_certificate_no`), retention held from `kg_retention_held` → `withholding_amount` (a Payment Entry over several invoices is split pro rata). When the PI's `outstanding_amount` is 0 the CERP invoice is marked paid (`POST /finance/{id}/pay/`, as `markInvoicePaid.ts`). |
| ↳ retention release | CERP counts retention held as settled and has no "retention paid back" transaction, so a later Payment Entry for the retention records nothing in CERP (logged once); it brings ERPNext's outstanding to 0, which marks the CERP invoice paid. |
| ↳ cancelled PE | A Payment Entry cancelled after it was sent → a CERP refund (`POST /finance/payments/`, `is_refund`, key `…:cancel`) of the cash. If that CERP payment carried WHT or retention it waits for a person (a CERP refund cannot carry them); a CERP invoice already `paid` stays paid (CERP cannot reopen it) and is logged. |
| `all` | The five in that order. |

Every document is handled on its own: one bad document never stops the others. A failure (ERPNext or CERP refused
something) is retried on later runs after 1, 4, 9 … 60 minutes (`CERP_BRIDGE_RETRY_NOW=1` retries at once); a document
that only waits (link, project, prerequisite, a person) is logged once and picked up when ready. Idempotency lives in
the systems, not the state file: ERPNext documents are found by `kg_idempotency_key` (unique in ERPNext), CERP
payments by their `idempotency_key`, so a lost state file posts nothing twice. The state file only remembers which
Payment Entries were handled, what was already logged, retry pauses, and the POs the bridge itself cancelled.
Exit status 1 when a document failed this run (waiting is not a failure).

## Commands

```bash
services/cerp-bridge/run_local.sh suppliers    # dev Mac: ~/.config/kgarden/bridge.env + sync.env (parsed, not sourced)
services/cerp-bridge/run_local.sh orders
services/cerp-bridge/run_local.sh receipts
services/cerp-bridge/run_local.sh invoices
services/cerp-bridge/run_local.sh payments
services/cerp-bridge/run_local.sh all          # one round; run it from the scheduler after site-bridge sites
python3 services/cerp-bridge/cerp_bridge.py all  # with the settings already in the environment
```

## Settings (environment)

| Name | Meaning |
|---|---|
| `ERPNEXT_URL` | ERPNext, e.g. http://erp.localhost:8000 |
| `CERP_ERPNEXT_API_KEY` / `CERP_ERPNEXT_API_SECRET` | token of cerp.integration@example.com (Purchase User/Manager, Purchase Master Manager, Accounts User, Projects Manager, Item Manager) |
| `CERP_ERPNEXT_COMPANY` | default `K Garden` |
| `CERP_VAT_ACCOUNT` | default `VAT - KG` |
| `CERP_WHT_ACCOUNT` | default `ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG` |
| `CERP_URL`, `CERP_SYNC_CODE`, `CERP_SYNC_PASSWORD` | ConstructionERP and its sync account (KGSYNC, admin); CERP allows 10 sign-ins a minute, the bridge waits when throttled |
| `CERP_BRIDGE_STATE` | default `~/.local/state/kgarden/cerp-bridge-state.json` |
| `CERP_BRIDGE_RETRY_NOW` | `1`: ignore retry pauses |
| `LOG_LEVEL` | default INFO |

ERPNext custom fields used (they exist, made by kgarden): Supplier / Project `kg_cerp_id`; Purchase Order
`kg_cerp_po_number`, `kg_idempotency_key`; Purchase Receipt `kg_idempotency_key`; Purchase Invoice
`kg_idempotency_key`, `kg_retention_amount`, `kg_cerp_invoice_number`; Payment Entry `kg_idempotency_key`,
`kg_retention_held`, `kg_wht_type`, `kg_wht_rate`, `kg_wht_certificate_no`.

How accounting enters a payment with WHT and retention (what `payments` reads): Payment Entry from the Purchase
Invoice, allocated = invoice total − retention held, a deduction row on ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG with
**−WHT** (negative on a Pay entry credits the WHT payable), paid amount = allocated − WHT, `kg_retention_held`,
`kg_wht_type` (CERP's codes: service, hire_of_work, professional, transport, advertising, rent), `kg_wht_rate`,
`kg_wht_certificate_no`.

## Tested

`scripts/platform/test_cerp_purchasing.py` (2026-12-01, CERP copy http://localhost:8027 ↔ local ERPNext): **23/23**.
New ERPNext supplier → CERP supplier contact linked both ways, rename follows, disable → inactive; CERP project →
ERPNext Project (site-bridge); CERP PO (VAT 7% exclusive) approved → one submitted ERPNext PO in K Garden with
project, CON-MATERIAL/CON-LABOR lines, VAT - KG row, totals equal; again → nothing twice and the waiting PO is not
logged again; a PO for a CERP-only contact is not booked and says why; VAT-inclusive PO booked then cancelled in CERP
→ ERPNext PO cancelled; edit + re-approve → old PO cancelled, new one booked; issued → same PO; goods receipt
confirmed → one Purchase Receipt (12 + 2) against the PO; invoice with retention approved → one Purchase Invoice
against the PO (po_detail per line), total 2996, VAT row, kg_retention_amount 140; ERPNext Payment Entry with WHT 84
and retention 140 held → one CERP payment (cash 2772, WHT 84 service 3% + certificate, withholding 140), invoice
still approved; retention released in ERPNext → CERP invoice paid, no extra payment; `all` again without the state
file → nothing added, no errors, no draft left. Checked by hand: a cancelled Payment Entry → CERP refund of its cash
(once). GL checked: PE debits the supplier 2856, credits cash 2772 and WHT payable 84.

## Known gaps / notes

* CERP's contact API cannot **reactivate** a contact (no `is_active` in the update schema; DELETE only deactivates):
  a supplier enabled again in ERPNext is logged for a person.
* The ERPNext supplier name is kept in the contact's `metadata.erpnext_supplier` (`custom_properties` is read-only).
* CERP has no retention-paid-back transaction (see above), and a CERP refund cannot carry WHT or retention.
* K Garden's only Payable account is `เงินทดรองจ่ายพนักงาน - KG` (its default payable), so supplier invoices are
  credited there, and the CON items have no K Garden expense account (company default `ต้นทุนขายสินค้าและบริการ - KG`).
  Accounting should set a supplier creditors account and CON item expense accounts in ERPNext.
* The ERPNext Suppliers' old `kg_cerp_id` values pointed at contacts of the old local CERP; the first `suppliers` run
  against this CERP relinked them to new contacts.
