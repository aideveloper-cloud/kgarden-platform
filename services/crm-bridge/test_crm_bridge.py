"""crm-bridge against a fake ERPNext and a fake KGF-CRM. Invented companies and people only.
Run: python3 services/crm-bridge/test_crm_bridge.py"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import crm_bridge as cb  # noqa: E402


class FakeErp:
    def __init__(self, customers=()):
        self.docs = {"Customer": [dict(c) for c in customers], "Contact": []}
        self.writes = []
        self.n = 0

    def list(self, doctype, fields, filters=()):
        rows = self.docs[doctype]
        for f, op, *v in filters:
            if op == "is":
                rows = [r for r in rows if r.get(f)]
        return [{k: r.get(k) for k in fields} for r in rows]

    def insert(self, doctype, doc):
        self.n += 1
        doc = dict(doc, name=doc.get("customer_name") or f"CONT-{self.n}")
        self.docs[doctype].append(doc)
        self.writes.append(("insert", doctype, doc["name"]))
        return doc

    def update(self, doctype, name, fields):
        next(r for r in self.docs[doctype] if r["name"] == name).update(fields)
        self.writes.append(("update", doctype, name))


class FakeCrm:
    """Keeps links the way kgf_crm does (by account id first, then ERPNext name, then exact account name)."""

    def __init__(self, accounts):
        self.accounts = accounts
        self.pushed = []
        self.link_calls = 0

    def acc(self, i):
        return next((a for a in self.accounts if a["id"] == i), None)

    def won_accounts(self):
        return [a for a in self.accounts if a.get("won_opportunities") or a.get("erpnext_customer")]

    def save_links(self, customers=(), contacts=()):
        self.link_calls += 1
        conflicts = []
        for row in customers:
            other = [a for a in self.accounts if a.get("erpnext_customer") == row["erpnext_customer"]
                     and a["id"] != row["account_id"]]
            if other:
                conflicts.append(row)
                continue
            self.acc(row["account_id"])["erpnext_customer"] = row["erpnext_customer"]
        for row in contacts:
            for a in self.accounts:
                for c in a.get("contacts", []):
                    if c["id"] == row["contact_id"]:
                        c["erpnext_contact"] = row["erpnext_contact"]
        return {"linked": len(customers) + len(contacts) - len(conflicts), "conflicts": conflicts}

    def erpnext_customers(self, customers, company="", dry_run=False):
        self.pushed.append((list(customers), dry_run))
        counts, links = {}, []
        for row in customers:
            a = self.acc(int(row["kg_crm_id"])) if str(row.get("kg_crm_id") or "").isdigit() else None
            if a and a.get("erpnext_customer") != row["name"]:
                a["erpnext_customer"] = row["name"]
                counts["relinked"] = counts.get("relinked", 0) + 1
            a = a or next((x for x in self.accounts if x.get("erpnext_customer") == row["name"]), None)
            if not a:
                if row["disabled"] or sum(cb.norm(r["customer_name"]) == cb.norm(row["customer_name"])
                                          for r in customers) > 1:
                    continue
                a = next((x for x in self.accounts if not x.get("erpnext_customer")
                          and cb.norm(x["name"]) == cb.norm(row["customer_name"])), None)
                if not a:
                    a = account(1000 + len(self.accounts), row["customer_name"], won=False)
                    self.accounts.append(a)
                    counts["created"] = counts.get("created", 0) + 1
                if not dry_run:
                    a["erpnext_customer"] = row["name"]
            a["name"] = row["customer_name"]
            links.append({"customer": row["name"], "account_id": a["id"]})
        return {"counts": counts, "held": [], "links": [] if dry_run else links}


def account(i, name, won=True, contacts=()):
    return {"id": i, "name": name, "active": True, "website": "", "erpnext_customer": None,
            "won_opportunities": [{"id": 100 + i, "name": "deal"}] if won else [], "contacts": list(contacts)}


def contact(i, email="", phone=""):
    return {"id": i, "first_name": "สมชาย", "last_name": "ทดสอบ", "email": email, "phone": phone, "mobile": "",
            "title": "", "erpnext_contact": None}


class Bridge(unittest.TestCase):
    def test_won_account_becomes_customer_then_quiet(self):
        erp = FakeErp()
        crm = FakeCrm([account(1, "บริษัท ทดสอบ จำกัด", contacts=[contact(5, email="a@x.test"), contact(6)]),
                       account(2, "Open Deal Co", won=False)])
        t = cb.customers(erp, crm)
        self.assertEqual(t.failures, [])
        self.assertIn(("insert", "Customer", "บริษัท ทดสอบ จำกัด"), erp.writes)
        made = erp.docs["Customer"][0]
        self.assertEqual(made["kg_crm_id"], "1")
        self.assertEqual(len(erp.docs["Contact"]), 1)  # contact 6 has no email or phone
        self.assertEqual(erp.docs["Contact"][0]["links"], [{"link_doctype": "Customer", "link_name": made["name"]}])
        self.assertEqual(crm.accounts[0]["erpnext_customer"], made["name"])
        self.assertFalse(any(d["customer_name"] == "Open Deal Co" for d in erp.docs["Customer"]))
        before = list(erp.writes)
        t2 = cb.customers(erp, crm)
        self.assertEqual(erp.writes, before, "second run writes nothing to ERPNext")
        self.assertEqual(crm.link_calls, 1)
        self.assertEqual(t2.failures, [])

    def test_existing_customer_matched_by_name(self):
        erp = FakeErp([{"name": "CUST-1", "customer_name": "Acme  Fence", "kg_crm_id": None, "disabled": 0}])
        crm = FakeCrm([account(3, "acme fence")])
        cb.customers(erp, crm)
        self.assertEqual(erp.writes, [("update", "Customer", "CUST-1")])
        self.assertEqual(erp.docs["Customer"][0]["kg_crm_id"], "3")
        self.assertEqual(crm.accounts[0]["erpnext_customer"], "CUST-1")

    def test_two_name_matches_are_held(self):
        erp = FakeErp([{"name": "C1", "customer_name": "Twin", "kg_crm_id": None, "disabled": 0},
                       {"name": "C2", "customer_name": "Twin", "kg_crm_id": None, "disabled": 0}])
        crm = FakeCrm([account(4, "Twin")])
        t = cb.customers(erp, crm)
        self.assertEqual(erp.writes, [])
        self.assertEqual(len(t.waits), 1)
        self.assertIsNone(crm.accounts[0]["erpnext_customer"])

    def test_dry_run_writes_nothing(self):
        erp = FakeErp()
        crm = FakeCrm([account(1, "Dry Co", contacts=[contact(5, phone="0800000000")])])
        t = cb.customers(erp, crm, dry_run=True)
        self.assertEqual(erp.writes, [])
        self.assertEqual(crm.link_calls, 0)
        self.assertEqual(t.counts.get("customer made"), 1)
        self.assertTrue(crm.pushed[-1][1])

    def test_erpnext_customer_gets_account_id_then_quiet(self):
        erp = FakeErp([{"name": "C9", "customer_name": "Old Customer", "kg_crm_id": None, "disabled": 0,
                        "mobile_no": "02-000", "website": ""}])
        crm = FakeCrm([])
        cb.customers(erp, crm)
        rows, _ = crm.pushed[-1]
        self.assertEqual(rows[0]["phone"], "02-000")
        new_id = crm.accounts[0]["id"]
        self.assertEqual(erp.docs["Customer"][0]["kg_crm_id"], str(new_id))
        before = list(erp.writes)
        cb.customers(erp, crm)
        self.assertEqual(erp.writes, before)

    def test_second_account_with_same_name_is_held(self):
        erp = FakeErp()
        crm = FakeCrm([account(1, "Same Name Co")])
        cb.customers(erp, crm)
        crm.accounts.append(account(2, "same name co"))
        writes = list(erp.writes)
        t = cb.customers(erp, crm)
        self.assertEqual(erp.writes, writes, "no second Customer, no stolen link")
        self.assertEqual(t.failures, [])
        self.assertTrue(any("merge the accounts" in w for w in t.waits))
        self.assertIsNone(crm.acc(2)["erpnext_customer"])

    def test_rename_in_erpnext_keeps_the_account(self):
        erp = FakeErp()
        crm = FakeCrm([account(1, "Before Ltd")])
        cb.customers(erp, crm)
        c = erp.docs["Customer"][0]
        c["name"], c["customer_name"] = "After Ltd", "After Ltd"  # renamed in ERPNext
        n = len(crm.accounts)
        t = cb.customers(erp, crm)
        self.assertEqual(len(crm.accounts), n, "no duplicate CRM account")
        self.assertEqual(crm.acc(1)["erpnext_customer"], "After Ltd")
        self.assertEqual(crm.acc(1)["name"], "After Ltd")
        self.assertEqual(t.failures, [])

    def test_contact_doc_names(self):
        d = cb.contact_doc({"id": 1, "first_name": "", "last_name": "Solo", "email": "", "phone": "1", "mobile": "2"}, "C")
        self.assertEqual((d["first_name"], d["last_name"]), ("Solo", ""))
        self.assertEqual(len(d["phone_nos"]), 2)


if __name__ == "__main__":
    unittest.main()
