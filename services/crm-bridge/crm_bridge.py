#!/usr/bin/env python3
"""crm-bridge: KGF-CRM (Horilla CRM) <-> ERPNext customers. Decided by the user 2026-12-19:

  1. Won deals -> ERPNext. A CRM account with a Closed Won opportunity becomes an ERPNext Customer
     (kg_crm_id = the account id), its contacts ERPNext Contacts linked to that Customer (kg_crm_id = contact id).
     Before making a Customer the bridge looks for one: by kg_crm_id, then by exact customer name (one match
     only, not linked to another account); several matches = held and logged, never guessed.
  2. ERPNext -> CRM (runs first). Every ERPNext customer goes to KGF-CRM as an account (KGF-CRM finds it by
     kg_crm_id, then by its ERPNext name, then by exact account name, else makes it); the bridge then writes the
     account id into kg_crm_id of Customers that lack it, so a rename in ERPNext keeps the link. Once linked,
     ERPNext owns the customer: the CRM account takes ERPNext's name, phone and website; apart from kg_crm_id the
     bridge never changes a Customer. A same-name Customer already linked to another account is held (two CRM
     accounts for one customer: merge them in KGF-CRM).

Talks to KGF-CRM's kgf_crm endpoints (bearer token KGF_EXPORT_TOKEN) and to ERPNext as its integration user.

    python3 crm_bridge.py customers [--dry-run]
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "hrm-bridge"))
from hrm_bridge import Erp, Report, env, request, short  # noqa: E402

log = logging.getLogger("crm-bridge")


class Crm:
    """KGF-CRM's endpoints for this bridge (kgf_crm app)."""

    def __init__(self, base=None, token=None):
        self.base = (base or env("CRM_URL", "http://localhost:8031")).rstrip("/")
        self.h = {"Authorization": f"Bearer {token or env('CRM_EXPORT_TOKEN')}"}

    def won_accounts(self):
        st, r = request("GET", f"{self.base}/kgf/api/erpnext/won-accounts/", headers=self.h)
        if st != 200 or not isinstance(r, dict) or not isinstance(r.get("accounts"), list):
            raise RuntimeError(f"KGF-CRM won accounts: {st} {short(r)}")
        return r["accounts"]

    def save_links(self, customers=(), contacts=()):
        body = {"customers": list(customers), "contacts": list(contacts)}
        st, r = request("POST", f"{self.base}/kgf/api/erpnext/links/", body, headers=self.h)
        if st != 200 or not isinstance(r, dict):
            raise RuntimeError(f"KGF-CRM links: {st} {short(r)}")
        return r

    def erpnext_customers(self, customers, company="", dry_run=False):
        body = {"customers": customers, "company": company, "dry_run": dry_run}
        st, r = request("POST", f"{self.base}/kgf/api/erpnext/customers/", body, headers=self.h)
        if st != 200 or not isinstance(r, dict):
            raise RuntimeError(f"KGF-CRM customers: {st} {short(r)}")
        return r


def norm(s):
    return " ".join((s or "").split()).casefold()


def customer_doc(acc, group=None, territory=None):
    doc = {"customer_name": acc["name"].strip(), "customer_type": "Company", "kg_crm_id": str(acc["id"])}
    if acc.get("website"):
        doc["website"] = acc["website"]
    if group:
        doc["customer_group"] = group
    if territory:
        doc["territory"] = territory
    return doc


def contact_doc(c, customer):
    doc = {
        "first_name": (c.get("first_name") or "").strip() or (c.get("last_name") or "").strip() or "-",
        "last_name": (c.get("last_name") or "").strip() if (c.get("first_name") or "").strip() else "",
        "kg_crm_id": str(c["id"]),
        "links": [{"link_doctype": "Customer", "link_name": customer}],
    }
    if c.get("title"):
        doc["designation"] = c["title"]
    if c.get("email"):
        doc["email_ids"] = [{"email_id": c["email"], "is_primary": 1}]
    phones = []
    if c.get("phone"):
        phones.append({"phone": c["phone"], "is_primary_phone": 1})
    if c.get("mobile"):
        phones.append({"phone": c["mobile"], "is_primary_mobile_no": 1})
    if phones:
        doc["phone_nos"] = phones
    return doc


CUSTOMER_FIELDS = ["name", "customer_name", "kg_crm_id", "disabled", "mobile_no", "website"]


def to_crm(erp, crm, t, dry_run, crm_company):
    """ERPNext customers -> KGF-CRM accounts; then the account id onto Customers that lack it."""
    rows = [
        {"name": c["name"], "customer_name": c["customer_name"], "kg_crm_id": c.get("kg_crm_id") or "",
         "phone": c.get("mobile_no") or "", "website": c.get("website") or "", "disabled": bool(c.get("disabled"))}
        for c in erp.list("Customer", CUSTOMER_FIELDS)
    ]
    r = crm.erpnext_customers(rows, company=crm_company, dry_run=dry_run)
    for k, n in (r.get("counts") or {}).items():
        if n:
            t.add(f"CRM account {k}", n)
    for h in r.get("held", []):
        t.wait(f"ERPNext customer {h.get('customer')}: {h.get('reason')}")
    have = {row["name"]: row["kg_crm_id"] for row in rows}
    for link in r.get("links", []):
        want = str(link["account_id"])
        if have.get(link["customer"]) == want:
            continue
        t.add("customer KGF-CRM id written")
        if not dry_run:
            try:
                erp.update("Customer", link["customer"], {"kg_crm_id": want})
            except RuntimeError as e:
                t.fail(f"write KGF-CRM id on {link['customer']}", e)


def customers(erp, crm, dry_run=False, crm_company="", group=None, territory=None):
    t = Report()
    # ---- 1. ERPNext customers -> KGF-CRM (first, so every linked Customer carries its account id)
    to_crm(erp, crm, t, dry_run, crm_company)

    # ---- 2. won deals -> ERPNext
    accounts = crm.won_accounts()
    erp_customers = erp.list("Customer", CUSTOMER_FIELDS)
    by_crm_id = {c["kg_crm_id"]: c for c in erp_customers if c.get("kg_crm_id")}
    by_name = {}
    for c in erp_customers:
        by_name.setdefault(norm(c["customer_name"]), []).append(c)
    erp_contacts = {c["kg_crm_id"]: c["name"] for c in erp.list("Contact", ["name", "kg_crm_id"], [["kg_crm_id", "is", "set"]])}

    link_customers, link_contacts = [], []
    for acc in accounts:
        cust = acc.get("erpnext_customer")
        if not cust:
            if not acc.get("won_opportunities") or not acc.get("active", True):
                continue
            hit = by_crm_id.get(str(acc["id"]))
            if hit:
                cust = hit["name"]
                t.add("customer found by KGF-CRM id")
            else:
                same = [c for c in by_name.get(norm(acc["name"]), []) if not c.get("disabled")]
                taken = [c for c in same if c.get("kg_crm_id")]
                free = [c for c in same if not c.get("kg_crm_id")]
                if taken:
                    t.wait(f"account {acc['id']} {acc['name']!r}: ERPNext customer {taken[0]['name']} with this name "
                           f"belongs to KGF-CRM account {taken[0]['kg_crm_id']} (merge the accounts in KGF-CRM)")
                    continue
                if len(free) > 1:
                    t.wait(f"account {acc['id']} {acc['name']!r}: {len(free)} ERPNext customers with this name")
                    continue
                if free:
                    cust = free[0]["name"]
                    t.add("customer matched by name")
                    if not dry_run:
                        try:
                            erp.update("Customer", cust, {"kg_crm_id": str(acc["id"])})
                        except RuntimeError as e:
                            t.fail(f"link customer {cust}", e)
                            continue
                    free[0]["kg_crm_id"] = str(acc["id"])
                else:
                    t.add("customer made")
                    if dry_run:
                        cust = None
                    else:
                        try:
                            cust = erp.insert("Customer", customer_doc(acc, group, territory))["name"]
                        except RuntimeError as e:
                            t.fail(f"make customer for account {acc['id']}", e)
                            continue
            if cust:
                link_customers.append({"account_id": acc["id"], "erpnext_customer": cust})
        for c in acc.get("contacts", []):
            if c.get("erpnext_contact"):
                continue
            if not (c.get("email") or c.get("phone") or c.get("mobile")):
                t.add("contact skipped (no email or phone)")
                continue
            have = erp_contacts.get(str(c["id"]))
            if have:
                link_contacts.append({"contact_id": c["id"], "erpnext_contact": have})
                t.add("contact found by KGF-CRM id")
                continue
            t.add("contact made")
            if dry_run or not cust:
                continue
            try:
                name = erp.insert("Contact", contact_doc(c, cust))["name"]
                link_contacts.append({"contact_id": c["id"], "erpnext_contact": name})
            except RuntimeError as e:
                t.fail(f"make contact {c['id']}", e)
    if (link_customers or link_contacts) and not dry_run:
        r = crm.save_links(link_customers, link_contacts)
        t.add("links saved in KGF-CRM", r.get("linked", 0))
        for c in r.get("conflicts", []):
            t.fail("KGF-CRM link", json.dumps(c, ensure_ascii=False))
    return t


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(message)s")
    if not argv or argv[0] not in ("customers", "all"):
        sys.exit("usage: crm_bridge.py customers [--dry-run]")
    dry = "--dry-run" in argv
    erp = Erp(key=env("CRM_ERPNEXT_API_KEY"), secret=env("CRM_ERPNEXT_API_SECRET"))
    t = customers(erp, Crm(), dry_run=dry, crm_company=env("CRM_COMPANY", ""),
                  group=env("CRM_CUSTOMER_GROUP", "") or None, territory=env("CRM_TERRITORY", "") or None)
    log.info("%s%s", "dry run: " if dry else "", json.dumps(t.counts, ensure_ascii=False, sort_keys=True))
    return 1 if t.failures else 0


if __name__ == "__main__":
    sys.exit(main())
