#!/usr/bin/env python3
"""hrm-bridge: KGF-HR (Horilla, the owner of employee records) -> ERPNext Employee.

One way. KGF-HR's export (/kgf/api/erpnext/employees/, bearer token) gives the people; ERPNext gets:
  - Department (per company, under "All Departments"), Designation, Branch: found by name, the missing ones made;
    never renamed or deleted;
  - Employee: found by kg_hrm_id (the KGF-HR id, unique), made or brought up to date; a person KGF-HR has
    made inactive becomes status Left (relieving date = contract end, else today); never deleted;
  - reports_to in a second pass, once every manager has an Employee.
Not sent: identity numbers and bank details (they stay in KGF-HR's restricted table), attendance and leave
(ERPNext here has no HR app; KGF-HR keeps them).

Companies: KGF-HR's company name -> ERPNext company by HRM_COMPANY_MAP ("KGF-HR name=ERPNext name; ..."),
else the same name. People of a company with no ERPNext company wait (logged once per run).

    python3 hrm_bridge.py employees [--dry-run]
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "openmes-bridge"))
from openmes_bridge import env, http_json, pairs  # noqa: E402

log = logging.getLogger("hrm-bridge")

GENDER = {"male": "Male", "female": "Female", "other": "Other"}
MARITAL = {"single": "Single", "married": "Married", "divorced": "Divorced", "widowed": "Widowed"}
ROOT_DEPARTMENT = "All Departments"


def request(method, url, body=None, headers=None):
    """http_json with a growing pause on connection errors and 502/503/504 (3 tries)."""
    for n in range(3):
        try:
            st, r = http_json(method, url, body, headers=headers)
        except (urllib.error.URLError, OSError) as e:
            if n == 2:
                raise RuntimeError(f"{method} {url.split('?')[0]}: {e}")
            time.sleep(2 * (n + 1))
            continue
        if st in (502, 503, 504) and n < 2:
            time.sleep(2 * (n + 1))
            continue
        return st, r
    return st, r


def short(r):
    if isinstance(r, dict):
        if r.get("_server_messages"):
            try:
                return "; ".join(json.loads(m).get("message", m) for m in json.loads(r["_server_messages"]))[:400]
            except ValueError:
                pass
        if r.get("exception"):
            return str(r["exception"])[:400]
    return str(r)[:400]


class Erp:
    """ERPNext as the integration user hrm.integration@ (HR User + HR Manager)."""

    def __init__(self, base=None, key=None, secret=None):
        self.base = (base or env("ERPNEXT_URL")).rstrip("/")
        key = key or env("HRM_ERPNEXT_API_KEY")
        secret = secret or env("HRM_ERPNEXT_API_SECRET")
        self.h = {"Authorization": f"token {key}:{secret}"}

    def _url(self, doctype, name=None):
        u = f"{self.base}/api/resource/{urllib.parse.quote(doctype)}"
        return u + (f"/{urllib.parse.quote(name, safe='')}" if name else "")

    def list(self, doctype, fields, filters=()):
        q = urllib.parse.urlencode({"fields": json.dumps(fields), "filters": json.dumps(list(filters)),
                                    "limit_page_length": 0, "order_by": "creation asc"})
        st, r = request("GET", f"{self._url(doctype)}?{q}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext list {doctype}: {st} {short(r)}")
        return r["data"]

    def insert(self, doctype, doc):
        st, r = request("POST", self._url(doctype), doc, headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext insert {doctype}: {st} {short(r)}")
        return r["data"]

    def update(self, doctype, name, fields):
        st, r = request("PUT", self._url(doctype, name), fields, headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext update {doctype} {name}: {st} {short(r)}")
        return r["data"]


class Hrm:
    """KGF-HR's export for this bridge."""

    def __init__(self, base=None, token=None):
        self.base = (base or env("HRM_URL", "http://localhost:8030")).rstrip("/")
        self.h = {"Authorization": f"Bearer {token or env('HRM_EXPORT_TOKEN')}"}

    def export(self):
        st, r = request("GET", f"{self.base}/kgf/api/erpnext/employees/", headers=self.h)
        if st != 200 or not isinstance(r, dict) or not isinstance(r.get("employees"), list):
            raise RuntimeError(f"KGF-HR export: {st} {short(r)}")
        return r


def today():
    import datetime as dt

    return dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).date().isoformat()


def wanted(p, company, department, link_user=None, relieving=None):
    """The ERPNext Employee fields for one KGF-HR person (reports_to comes in the second pass)."""
    doc = {
        "kg_hrm_id": str(p["id"]),
        "employee_number": p["code"],
        "first_name": p["first_name"],
        "last_name": p.get("last_name") or "",
        "gender": GENDER.get((p.get("gender") or "").lower()),
        "date_of_birth": p.get("dob"),
        "date_of_joining": p.get("date_joining"),
        "company": company,
        "department": department,
        "designation": p.get("position") or None,
        "branch": p.get("location") or None,
        "status": "Active" if p.get("active") else "Left",
        "cell_number": p.get("phone") or "",
        "personal_email": p.get("email") or "",
        "marital_status": MARITAL.get((p.get("marital_status") or "").lower()),
        "contract_end_date": p.get("contract_end_date"),
        "create_user_permission": 0,
    }
    if doc["status"] == "Left":
        doc["relieving_date"] = relieving or p.get("contract_end_date") or today()
    if link_user:
        doc["user_id"] = link_user
    return doc


def missing_required(doc):
    return [label for f, label in (("gender", "gender"), ("date_of_birth", "date of birth"),
                                   ("date_of_joining", "joining date")) if not doc.get(f)]


def diff(current, doc):
    def norm(v):
        return "" if v in (None, "") else str(v)

    return {k: v for k, v in doc.items() if norm(current.get(k)) != norm(v)}


class Report:
    def __init__(self):
        self.counts, self.waits, self.failures = {}, [], []

    def add(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def wait(self, what):
        self.waits.append(what)
        log.info("waits: %s", what)

    def fail(self, what, error):
        self.failures.append(f"{what}: {error}")
        log.error("%s: %s", what, error)


EMPLOYEE_FIELDS = ["name", "kg_hrm_id", "employee_number", "first_name", "last_name", "gender", "date_of_birth",
                   "date_of_joining", "company", "department", "designation", "branch", "status", "cell_number",
                   "personal_email", "marital_status", "contract_end_date", "create_user_permission",
                   "relieving_date", "reports_to", "user_id"]


def employees(erp, hrm, dry_run=False, company_map=None, link_users=False):
    report = Report()
    data = hrm.export()
    people = data["employees"]
    company_map = company_map or {}
    erp_companies = {c["name"]: c for c in erp.list("Company", ["name", "abbr"])}
    for name in data.get("companies", []):
        target = company_map.get(name, name)
        if target not in erp_companies:
            report.wait(f"KGF-HR company '{name}' has no ERPNext company (set HRM_COMPANY_MAP)")

    # ---- departments, designations, branches -------------------------------------------
    depts = {(d["department_name"], d["company"]): d["name"]
             for d in erp.list("Department", ["name", "department_name", "company"]) if d.get("company")}
    designations = {d["name"] for d in erp.list("Designation", ["name"])}
    branches = {b["name"] for b in erp.list("Branch", ["name"])}
    placed = []
    for p in people:
        company = company_map.get(p["company"], p["company"])
        if company not in erp_companies:
            continue
        dept = None
        if p.get("department"):
            key = (p["department"], company)
            if key not in depts:
                planned = f"{p['department']} - {erp_companies[company]['abbr']}"
                try:
                    if not dry_run:
                        planned = erp.insert("Department", {"department_name": p["department"], "company": company,
                                                            "parent_department": ROOT_DEPARTMENT})["name"]
                    depts[key] = planned
                    report.add("departments_created")
                except RuntimeError as e:
                    report.fail(f"department {p['department']}", e)
            dept = depts.get(key)
        for doctype, value, have, field in (("Designation", p.get("position"), designations, "designation_name"),
                                            ("Branch", p.get("location"), branches, "branch")):
            if value and value not in have:
                try:
                    if not dry_run:
                        erp.insert(doctype, {field: value})
                    have.add(value)
                    report.add({"Designation": "designations_created", "Branch": "branches_created"}[doctype])
                except RuntimeError as e:
                    report.fail(f"{doctype} {value}", e)
        placed.append((p, company, dept))

    # ---- users to link (optional: saving an Employee with a user changes that User) ----------
    users = {}
    if link_users:
        users = {u["kg_employee_code"].upper(): u["name"]
                 for u in erp.list("User", ["name", "kg_employee_code"], [["kg_employee_code", "is", "set"], ["enabled", "=", 1]])}

    # ---- employees -------------------------------------------------------------------------
    current = {e["kg_hrm_id"]: e for e in erp.list("Employee", EMPLOYEE_FIELDS, [["kg_hrm_id", "is", "set"]])}
    by_hrm = {}
    for p, company, dept in placed:
        have = current.get(str(p["id"]))
        doc = wanted(p, company, dept, users.get(p["code"].upper()), have.get("relieving_date") if have else None)
        doc = {k: v for k, v in doc.items() if v is not None or (have and have.get(k))}
        missing = missing_required(doc)
        if missing:
            report.wait(f"{p['code']}: no {', '.join(missing)} in KGF-HR")
            continue
        try:
            if have is None:
                if doc["status"] == "Left":
                    report.add("left_not_created")  # someone already gone before the first sync: not made
                    continue
                name = f"(new {p['code']})" if dry_run else erp.insert("Employee", doc)["name"]
                report.add("employees_created")
            else:
                name = have["name"]
                change = diff(have, doc)
                if change:
                    if not dry_run:
                        erp.update("Employee", name, change)
                    report.add("employees_updated")
                else:
                    report.add("employees_unchanged")
            by_hrm[p["id"]] = name
        except RuntimeError as e:
            report.fail(f"employee {p['code']}", e)

    # ---- managers ------------------------------------------------------------------------------
    for p, _company, _dept in placed:
        name = by_hrm.get(p["id"])
        if not name or name.startswith("(new"):
            continue
        boss = by_hrm.get(p.get("manager_id")) if p.get("manager_id") else None
        if boss and boss.startswith("(new"):
            continue
        have = current.get(str(p["id"])) or {}
        if (have.get("reports_to") or None) != boss:
            try:
                if not dry_run:
                    erp.update("Employee", name, {"reports_to": boss})
                report.add("managers_set")
            except RuntimeError as e:
                report.fail(f"manager of {p['code']}", e)

    gone = set(current) - {str(p["id"]) for p in people}
    if gone:
        report.wait(f"{len(gone)} ERPNext employees no longer in KGF-HR's export (left as they are)")
    return report


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not argv or argv[0] not in ("employees", "all"):
        sys.exit("usage: hrm_bridge.py employees|all [--dry-run]")
    dry = "--dry-run" in argv
    report = employees(Erp(), Hrm(), dry_run=dry, company_map=pairs(env("HRM_COMPANY_MAP", "")),
                       link_users=env("HRM_LINK_USERS", "0") == "1")
    log.info("%s%s", "dry run: " if dry else "", json.dumps(report.counts, ensure_ascii=False, sort_keys=True))
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
