#!/usr/bin/env python3
"""site-bridge: construction sites between ConstructionERP, OpenBoxes and ERPNext (K Garden).

The warehouse issues material to a site in OpenBoxes (an outbound stock movement from its depot to the site);
the stock mirror (services/openboxes-bridge) books that Transfer Out in ERPNext as a Material Issue to the
site's project, at ERPNext's valuation; this bridge then puts the same rows (item, quantity, cost) into the
project's site stock in ConstructionERP (site_inventory INBOUND), so the site sees what arrived and what it cost.

  sites    ConstructionERP projects -> ERPNext Project (kg_cerp_id) + OpenBoxes site location
           (type Ward, named "ไซต์ <project>", description "cerp:<project id>": the link the mirror reads)
  issues   ERPNext Material Issues of site Transfer Outs -> ConstructionERP site stock (INBOUND)

Idempotent: every ConstructionERP movement carries its reference ("ref openboxes-txn-<id>#<row>") in its note
and is not posted again; an issue ERPNext has not booked yet waits for the next run. Standard library only.
Settings (environment, see README.md): ERPNEXT_URL/API_KEY/API_SECRET/COMPANY, OPENBOXES_URL/USERNAME/PASSWORD,
CERP_URL, CERP_SYNC_CODE, CERP_SYNC_PASSWORD.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "openmes-bridge"))
from openmes_bridge import Erp, OpenBoxes, env, http_json  # noqa: E402

SITE_TYPE = "5"          # OpenBoxes location type Ward: a place stock is issued to, not a depot
SITE_PREFIX = "ไซต์ "
LINK = "cerp:"           # OpenBoxes location description -> ConstructionERP project id


class Cerp:
    """ConstructionERP API as its K Garden sync account (password sign-in allowed by KGARDEN_LOCAL_LOGIN)."""

    def __init__(self):
        self.base = env("CERP_URL").rstrip("/") + "/api/v1"
        st, r = http_json("POST", self.base + "/users/auth/login/",
                          {"email": env("CERP_SYNC_CODE", "KGSYNC"), "password": env("CERP_SYNC_PASSWORD")})
        if st != 200 or not isinstance(r, dict) or not r.get("access_token"):
            sys.exit(f"ConstructionERP refused the sync account's sign-in: {st}")
        self.h = {"Authorization": f"Bearer {r['access_token']}"}

    def call(self, method, path, body=None, ok=(200, 201)):
        st, r = http_json(method, self.base + path, body, headers=self.h)
        if st not in ok:
            raise RuntimeError(f"ConstructionERP {method} {path}: {st} {str(r)[:200]}")
        return r

    def projects(self):
        r = self.call("GET", "/projects/?limit=500")
        return r if isinstance(r, list) else (r or {}).get("items", [])

    def items(self, project_id):
        r = self.call("GET", f"/site-inventory/projects/{project_id}/items")
        return r if isinstance(r, list) else (r or {}).get("items", [])

    def movements(self, project_id):
        r = self.call("GET", f"/site-inventory/projects/{project_id}/movements?limit=1000")
        return r if isinstance(r, list) else (r or {}).get("items", [])


class ErpWrite(Erp):
    def write(self, method, doctype, body, name=None):
        path = f"/api/resource/{urllib.parse.quote(doctype)}" + (f"/{urllib.parse.quote(name)}" if name else "")
        st, r = http_json(method, self.base + path, body, headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext {method} {doctype}: {st} {str(r)[:300]}")
        return r["data"]


def site_name(project):
    code = project.get("project_code") or ""
    return (SITE_PREFIX + (f"{code} " if code else "") + project["name"])[:255]


# ---------------------------------------------------------------- sites

def sites(cerp, erp, ob):
    """Every active ConstructionERP project gets an ERPNext Project and an OpenBoxes site location."""
    made = 0
    projects = [p for p in cerp.projects() if str(p.get("status", "active")).lower() not in {"archived", "deleted"}]
    erp_projects = {r["kg_cerp_id"]: r for r in erp.list("Project", ["name", "project_name", "kg_cerp_id"],
                                                          [["kg_cerp_id", "is", "set"]])}
    st, r = ob.call("GET", "/api/generic/location?max=2000")
    linked = {(l.get("description") or "")[len(LINK):]: l for l in (r or {}).get("data", [])
              if (l.get("description") or "").startswith(LINK) and l.get("active", True)}
    for p in projects:
        pid = str(p["id"])
        if pid not in erp_projects:
            doc = erp.write("POST", "Project", {"project_name": site_name(p)[len(SITE_PREFIX):][:140], "kg_cerp_id": pid,
                                                "company": env("ERPNEXT_COMPANY"), "status": "Open"})
            print(f"  ERPNext project {doc['name']} for {p['name']}")
            made += 1
        loc = linked.get(pid)
        if loc is None:
            st, r = ob.call("POST", "/api/generic/location", {"name": site_name(p), "description": LINK + pid,
                                                             "locationType": {"id": SITE_TYPE}, "active": True})
            if st not in (200, 201):
                raise RuntimeError(f"OpenBoxes site for {p['name']}: {st} {str(r)[:200]}")
            print(f"  OpenBoxes site '{site_name(p)}'")
            made += 1
        elif loc["name"] != site_name(p):
            ob.call("PUT", f"/api/generic/location/{loc['id']}", {"name": site_name(p)})
            print(f"  OpenBoxes site renamed '{site_name(p)}'")
    print(f"sites: {len(projects)} projects, {made} created")


# ---------------------------------------------------------------- issues

def issues(cerp, erp):
    """ERPNext site issues (posted by the stock mirror) -> ConstructionERP site stock, once each row."""
    entries = erp.list("Stock Entry", ["name", "project", "posting_date", "posting_time", "kg_idempotency_key", "remarks"],
                       [["stock_entry_type", "=", "Material Issue"], ["docstatus", "=", 1], ["project", "is", "set"],
                        ["kg_idempotency_key", "like", "openboxes-txn-%"]])
    if not entries:
        print("issues: none")
        return 0
    cerp_of = {r["name"]: r["kg_cerp_id"] for r in erp.list("Project", ["name", "kg_cerp_id"], [["kg_cerp_id", "is", "set"]])}
    posted = errors = 0
    cache = {}
    entries.sort(key=lambda e: (str(e["posting_date"]), str(e["posting_time"])))   # oldest first: first cost wins
    for se in entries:
        pid = cerp_of.get(se["project"])
        if not pid:
            continue   # an ERPNext project that is not a ConstructionERP site
        try:
            if pid not in cache:
                cache[pid] = ({i.get("sku"): i for i in cerp.items(pid) if i.get("sku")},
                              {m.get("note") or "" for m in cerp.movements(pid)})
            items, notes = cache[pid]
            doc = erp.doc("Stock Entry", se["name"])
            for n, row in enumerate(doc["items"], 1):
                rate = round(row.get("valuation_rate") or row.get("basic_rate") or 0, 4)
                if not rate:
                    print(f"  WARNING {se['name']} row {n}: {row['item_code']} has no cost in ERPNext (valuation 0); "
                          "the site gets it at 0 - give the item a valuation (priced receipt) in ERPNext")
                ref = f"ref {se['kg_idempotency_key']}#{n}"
                if any(ref in note for note in notes):
                    continue
                item = items.get(row["item_code"])
                if item is None:
                    # standard cost = ERPNext's valuation at the first issue: ConstructionERP values the site's stock
                    # with it and does not let it change once the item has movements (later prices = variance there)
                    item = cerp.call("POST", f"/site-inventory/projects/{pid}/items", {
                        "name": row.get("item_name") or row["item_code"], "sku": row["item_code"],
                        "unit": (row.get("stock_uom") or "")[:20], "currency": "THB", "standard_unit_cost": str(rate)})
                    items[row["item_code"]] = item
                cerp.call("POST", f"/site-inventory/projects/{pid}/movements", {
                    "item_id": item["id"], "movement_type": "INBOUND", "quantity": str(row["transfer_qty"] or row["qty"]),
                    "unit_cost": str(rate), "currency": "THB",
                    "occurred_at": f"{se['posting_date']}T{str(se['posting_time'])[:8]}+07:00",
                    "note": f"เบิกจากคลัง {row.get('s_warehouse') or ''} ({se['name']}) {ref}"})
                notes.add(ref)
                posted += 1
                print(f"  {se['name']} row {n}: {row['item_code']} x {row['transfer_qty'] or row['qty']} -> site {pid}")
        except Exception as e:   # one entry's problem must not stop the others
            errors += 1
            print(f"  ERROR {se['name']}: {e}")
    print(f"issues: {posted} rows posted to site stock, {errors} errors")
    return 1 if errors else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["sites", "issues", "all"])
    a = ap.parse_args()
    cerp, erp = Cerp(), ErpWrite()
    rc = 0
    if a.command in ("sites", "all"):
        sites(cerp, erp, OpenBoxes())
    if a.command in ("issues", "all"):
        rc = issues(cerp, erp)
    sys.exit(rc)


if __name__ == "__main__":
    main()
