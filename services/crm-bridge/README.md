# crm-bridge: KGF-CRM ↔ ERPNext customers

Python 3, standard library only (uses hrm-bridge's ERPNext client). Added 2026-12-19 when the user asked for
KGF-CRM (Horilla CRM, `poc/crm`) "in the core". Rule chosen by the user: **the CRM owns leads and deals; a deal
that is Closed Won makes its account an ERPNext Customer; ERPNext owns real customers.**

```
KGF-CRM won deal ──account + contacts──▶ ERPNext Customer (kg_crm_id) + Contact (kg_crm_id, linked to the Customer)
ERPNext Customer ──name / phone / website──▶ KGF-CRM account (made or updated)
```

Order of a run: ERPNext → CRM first (so every linked Customer carries its account id), then won deals.

| Step | Rule |
|---|---|
| ERPNext → CRM | Every ERPNext customer is sent. KGF-CRM finds its account by the Customer's `kg_crm_id`, then by the stored ERPNext name, then by exact account name (one unlinked match only), else makes an account (type Customer - Direct, company `CRM_COMPANY`, owner `KGF_CRM_ACCOUNT_OWNER` in KGF-CRM's settings, else none). A Customer **renamed in ERPNext** keeps its account (found by `kg_crm_id`). **Two ERPNext customers with the same name, or two CRM accounts with that name = held, never guessed.** Disabled customers not yet in the CRM are not brought in. The bridge then writes the account id into `kg_crm_id` of Customers that lack it. |
| After linking | **ERPNext owns the customer.** The CRM account takes ERPNext's name, phone (`mobile_no`) and website on every run (an empty ERPNext phone / website does not wipe the CRM's). Apart from `kg_crm_id` the bridge never changes a Customer. |
| Won deal → Customer | Accounts with an opportunity in a stage of type **won** (and still active) that have no Customer yet. Found by `kg_crm_id`, then by exact customer name (spaces and case ignored) among Customers not linked to any account; several = held. A same-name Customer **already linked to another account** = held ("merge the accounts in KGF-CRM": typical after a converted lead made a second account). None = a new Customer (type Company, website; group / territory from `CRM_CUSTOMER_GROUP` / `CRM_TERRITORY` if set). The link is saved in KGF-CRM. |
| Contacts | Contacts of that account (account relationships, and contact roles on its won deals) with an e-mail or phone become ERPNext Contacts linked to the Customer; contacts with neither are skipped. Made once, never updated. Existing ERPNext Contacts are not matched by e-mail (a person already in ERPNext gets a second Contact). |
| Never | Deleted or merged. |

A run with nothing to change writes nothing (checked on the Mac: third run = `{"CRM account unchanged": 2}`).
Exit status 1 when ERPNext or KGF-CRM refused something.

```bash
services/crm-bridge/run_local.sh customers --dry-run   # dev Mac: ~/.config/kgarden/bridge.env
services/crm-bridge/run_local.sh customers
python3 services/crm-bridge/test_crm_bridge.py         # tests (fake ERPNext and KGF-CRM)
```

| Setting | Meaning |
|---|---|
| `ERPNEXT_URL` | ERPNext |
| `CRM_ERPNEXT_API_KEY` / `CRM_ERPNEXT_API_SECRET` | token of crm.integration@example.com (Sales User, Sales Manager; API only, no password; user approved 2026-12-19) |
| `CRM_URL` | KGF-CRM, default http://localhost:8031 |
| `CRM_EXPORT_TOKEN` | same value as `KGF_EXPORT_TOKEN` in KGF-CRM's environment |
| `CRM_COMPANY` | KGF-CRM company that new accounts go to (may be empty when KGF-CRM has only one) |
| `CRM_CUSTOMER_GROUP`, `CRM_TERRITORY` | optional, for new Customers |

ERPNext side (kgarden app, `setup.py`): custom fields `Customer.kg_crm_id` and `Contact.kg_crm_id` (unique, read
only). Home page tile: KG App `CRM` "KGF-CRM ลูกค้าสัมพันธ์" (`access/setup.py`, icon `apps/crm.svg`), work page =
the deal pipeline.

Mac 2026-12-19 (test data only): 1 Customer + 1 Contact made from the invented won deal "TEST Won Fence Co.", 1 CRM
account made from the invented ERPNext customer "TEST ERPNext Only Co."; after the CRM test database was rebuilt the
same rows were found again by `kg_crm_id` / name (nothing duplicated); next run unchanged. Not in the scheduler yet.
Users with only "view own accounts" in KGF-CRM do not see accounts without an owner: set `KGF_CRM_ACCOUNT_OWNER`.
