"""hrm-bridge against a fake ERPNext and a fake KGF-HR export. Invented people only.
Run: python3 services/hrm-bridge/test_hrm_bridge.py"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hrm_bridge as hb  # noqa: E402


class FakeErp:
    def __init__(self):
        self.docs = {
            "Company": [{"name": "K Garden", "abbr": "KG"}, {"name": "KGF Construction", "abbr": "KGFC"}],
            "Department": [{"name": "All Departments", "department_name": "All Departments", "company": None},
                           {"name": "บัญชี - KG", "department_name": "บัญชี", "company": "K Garden"}],
            "Designation": [{"name": "Accountant"}],
            "Branch": [],
            "Employee": [],
            "User": [{"name": "t1@kg.test", "kg_employee_code": "T0001", "enabled": 1}],
        }
        self.writes = []
        self.n = 0

    def list(self, doctype, fields, filters=()):
        rows = self.docs[doctype]
        for f, op, *v in filters:
            if op == "is":
                rows = [r for r in rows if r.get(f)]
        return [{k: r.get(k) for k in fields} for r in rows]

    def insert(self, doctype, doc):
        doc = dict(doc)
        if doctype == "Employee":
            self.n += 1
            doc["name"] = f"HR-EMP-{self.n:05d}"
        elif doctype == "Department":
            abbr = next(c["abbr"] for c in self.docs["Company"] if c["name"] == doc["company"])
            doc["name"] = f"{doc['department_name']} - {abbr}"
        else:
            doc["name"] = doc.get("designation_name") or doc.get("branch")
        self.docs[doctype].append(doc)
        self.writes.append(("insert", doctype, doc["name"]))
        return doc

    def update(self, doctype, name, fields):
        row = next(r for r in self.docs[doctype] if r["name"] == name)
        row.update(fields)
        self.writes.append(("update", doctype, name, tuple(sorted(fields))))
        return row


def person(i, **kw):
    p = {"id": i, "code": f"T{i:04d}", "first_name": f"คน{i}", "last_name": "ทดสอบ", "gender": "male", "dob": "1990-01-02",
         "phone": "0800000000", "email": f"t{i}@example.com", "marital_status": "single", "active": True,
         "company": "K Garden and Fence Co., Ltd.", "department": "บัญชี", "position": "Accountant",
         "location": "สำนักงานใหญ่", "date_joining": "2024-05-01", "contract_end_date": None, "manager_id": None}
    p.update(kw)
    return p


class FakeHrm:
    def __init__(self, people, companies=("K Garden and Fence Co., Ltd.",)):
        self.people, self.companies = people, list(companies)

    def export(self):
        return {"companies": self.companies, "employees": self.people}


MAP = {"K Garden and Fence Co., Ltd.": "K Garden"}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.erp = FakeErp()
        self.people = [person(1), person(2, department="ติดตั้ง", position="ช่างติดตั้ง", location="ปฏิบัติการ", manager_id=1)]

    def run_once(self, **kw):
        return hb.employees(self.erp, FakeHrm(self.people), company_map=MAP, **kw)

    def test_dry_run_writes_nothing(self):
        r = self.run_once(dry_run=True)
        self.assertEqual(self.erp.writes, [])
        self.assertEqual((r.counts["employees_created"], r.counts["departments_created"]), (2, 1))

    def test_creates_org_and_employees_then_nothing_on_rerun(self):
        r = self.run_once()
        self.assertEqual(r.failures, [])
        emp = {e["employee_number"]: e for e in self.erp.docs["Employee"]}
        self.assertEqual(emp["T0002"]["department"], "ติดตั้ง - KG")
        self.assertEqual((emp["T0002"]["designation"], emp["T0002"]["branch"]), ("ช่างติดตั้ง", "ปฏิบัติการ"))
        self.assertEqual(emp["T0002"]["reports_to"], emp["T0001"]["name"])
        self.assertEqual((emp["T0001"]["gender"], emp["T0001"]["company"], emp["T0001"]["create_user_permission"]), ("Male", "K Garden", 0))
        self.assertNotIn("user_id", emp["T0001"])  # users linked only when asked
        self.assertEqual(self.erp.docs["Department"][-1]["parent_department"], "All Departments")
        self.erp.writes.clear()
        again = self.run_once()
        self.assertEqual(self.erp.writes, [])
        self.assertEqual(again.counts["employees_unchanged"], 2)
        self.assertEqual(again.waits, [])  # KGF Construction is not connected yet (by choice): no noise

    def test_changes_follow_and_leaving_is_status_left(self):
        self.run_once()
        self.people[0] = person(1, position="Manager", active=False, contract_end_date="2026-11-30")
        self.erp.writes.clear()
        self.run_once()
        e = next(x for x in self.erp.docs["Employee"] if x["employee_number"] == "T0001")
        self.assertEqual((e["designation"], e["status"], e["relieving_date"]), ("Manager", "Left", "2026-11-30"))
        self.assertFalse([w for w in self.erp.writes if w[0] == "delete"])

    def test_missing_required_or_unknown_company_waits(self):
        self.people = [person(3, gender=""), person(4, company="Other Co")]
        r = self.run_once()
        self.assertEqual(self.erp.docs["Employee"], [])
        self.assertTrue(any("T0003: no gender" in w for w in r.waits))
        self.assertTrue(any("'Other Co' has no ERPNext company" in w for w in hb.employees(
            self.erp, FakeHrm(self.people, ["Other Co"]), company_map=MAP).waits))

    def test_people_gone_before_the_first_sync_are_not_made(self):
        self.people = [person(5, active=False)]
        r = self.run_once()
        self.assertEqual((self.erp.docs["Employee"], r.counts["left_not_created"]), ([], 1))

    def test_link_users_by_employee_code_only_when_asked(self):
        self.run_once(link_users=True)
        e = next(x for x in self.erp.docs["Employee"] if x["employee_number"] == "T0001")
        self.assertEqual(e["user_id"], "t1@kg.test")


if __name__ == "__main__":
    unittest.main()
