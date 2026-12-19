#!/usr/bin/env python3
"""mrp-bridge: ERPNext (the core) <-> KGF-MRP (frePPLe Community). ERPNext is read; the plan comes back as DRAFTS only.

ERPNext stays the owner of items, BOMs, sales orders, work orders and purchase orders; KGF-MRP gets a copy to
plan with and proposes what to make and what to buy; those proposals come back to ERPNext as drafts
(see "proposals -> ERPNext drafts" below).

One frePPLe location per ERPNext company (MRP_LOCATION, default = the company name): stock is the sum of the
company's warehouses (the transit warehouse left out), so the plan is company-wide, not per warehouse.

What goes to KGF-MRP (scenario MRP_SCENARIO, default "default"), every row marked source = "erpnext":
  item          enabled stock items + every item on a sent BOM (name = item_code, uom = stock UOM, cost = valuation rate)
  buffer        item @ location, onhand = sum of Bin.actual_qty
  supplier,     supplier of each item's latest submitted Purchase Order line, lead time = Item.lead_time_days
  itemsupplier    (else MRP_DEFAULT_LEADTIME_DAYS), cost = that line's rate
  operation,    one per active submitted BOM (name = BOM name), duration = item lead time (else 1 day);
  operationmaterial  the default BOM also sets operation.item (the way KGF-MRP makes that item)
  customer,     open Sales Order lines (not fully delivered): name "<SO>/<idx>", due = delivery date
  demand
  manufacturingorder  open Work Orders: qty - produced, In Process = confirmed, others = approved
  purchaseorder open Purchase Order lines, qty still to receive, end = schedule date, confirmed

Master rows (location, item, supplier, customer, operation) are updated in place, never deleted. Rows that
are only a copy of ERPNext transactions (buffer, itemsupplier, operationmaterial, demand, MO, PO with
source=erpnext) are replaced on every run.

    python3 mrp_bridge.py load [--dry-run]       ERPNext -> KGF-MRP
    python3 mrp_bridge.py plan                   ask KGF-MRP to run the plan (constrained, supply only), wait
    python3 mrp_bridge.py drafts [--dry-run]     the plan's proposals -> ERPNext draft WO / PO / Material Request
    python3 mrp_bridge.py run                    load, plan, drafts
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import pathlib
import sys
import urllib.parse
from collections import defaultdict

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "hrm-bridge"))
from hrm_bridge import Erp, env, request, short  # noqa: E402

log = logging.getLogger("mrp-bridge")
SOURCE = "erpnext"
OPEN_WO = ["Not Started", "In Process"]


class MrpErp(Erp):
    def children(self, doctype, parent, fields, filters):
        """List rows of a child table (Frappe wants the parent doctype for those)."""
        q = urllib.parse.urlencode({"fields": json.dumps(fields), "filters": json.dumps(list(filters)),
                                    "limit_page_length": 0, "parent": parent})
        st, r = request("GET", f"{self._url(doctype)}?{q}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext list {doctype}: {st} {short(r)}")
        return r["data"]


def erp_write(e, method, doctype, name=None, doc=None):
    st, r = request(method, e._url(doctype, name), doc, headers=e.h)
    if st not in (200, 202):
        raise RuntimeError(f"ERPNext {method} {doctype} {name or ''}: {st} {short(r)}")
    return (r or {}).get("data") if isinstance(r, dict) else None


def erp_user(e):
    st, r = request("GET", f"{e.base}/api/method/frappe.auth.get_logged_user", headers=e.h)
    if st != 200:
        raise RuntimeError(f"ERPNext whoami: {st} {short(r)}")
    return r["message"]


def erp():
    """MRP_ERPNEXT_API_KEY/SECRET (read-only user) when set, else the bridges' ERPNext user."""
    import os

    key = os.environ.get("MRP_ERPNEXT_API_KEY") or env("ERPNEXT_API_KEY")
    secret = os.environ.get("MRP_ERPNEXT_API_SECRET") or env("ERPNEXT_API_SECRET")
    return MrpErp(key=key, secret=secret)


class Mrp:
    """KGF-MRP's REST API (basic auth, one scenario)."""

    def __init__(self, base=None, user=None, password=None, scenario=None):
        base = (base or env("MRP_URL", "http://localhost:8032")).rstrip("/")
        scenario = scenario or env("MRP_SCENARIO", "default")
        self.base = base if scenario == "default" else f"{base}/{scenario}"
        tok = base64.b64encode(f"{user or env('MRP_USER')}:{password or env('MRP_PASSWORD')}".encode()).decode()
        self.h = {"Authorization": f"Basic {tok}"}

    def _u(self, model, query=None):
        return f"{self.base}/api/input/{model}/" + (f"?{urllib.parse.urlencode(query)}" if query else "")

    def names(self, model):
        st, r = request("GET", self._u(model, {"format": "json"}), headers=self.h)
        if st != 200 or not isinstance(r, list):
            raise RuntimeError(f"KGF-MRP list {model}: {st} {short(r)}")
        return {x["name"] for x in r}

    PK = {"demand": "name", "manufacturingorder": "reference", "purchaseorder": "reference"}

    def delete_ours(self, model):
        """Delete this bridge's rows. frePPLe refuses a filtered bulk delete that would hit every row of the
        table (also when the table is empty), so then the rows go one by one."""
        st, r = request("GET", self._u(model, {"source": SOURCE, "format": "json"}), headers=self.h)
        if st != 200 or not isinstance(r, list):
            raise RuntimeError(f"KGF-MRP list {model}: {st} {short(r)}")
        if not r:
            return
        st, r2 = request("DELETE", self._u(model, {"source": SOURCE}), headers=self.h)
        if st in (200, 204):
            return
        if st != 400:
            raise RuntimeError(f"KGF-MRP delete {model}: {st} {short(r2)}")
        pk = self.PK.get(model, "id")
        for row in r:
            if row.get("source") != SOURCE:  # never delete someone else's row
                continue
            u = f"{self.base}/api/input/{model}/{urllib.parse.quote(str(row[pk]), safe='')}/"
            st, r3 = request("DELETE", u, headers=self.h)
            if st not in (200, 204, 404):
                raise RuntimeError(f"KGF-MRP delete {model} {row[pk]}: {st} {short(r3)}")

    # tables keyed by an auto id: frePPLe's bulk POST sees every row as the same key, so one row per call
    ONE_BY_ONE = {"buffer", "itemsupplier", "operationmaterial"}

    def post(self, model, rows):
        step = 1 if model in self.ONE_BY_ONE else 500
        for i in range(0, len(rows), step):
            st, r = request("POST", self._u(model), rows[i:i + step], headers=self.h)
            if st not in (200, 201):
                raise RuntimeError(f"KGF-MRP add {model}: {st} {short(r)}")

    def put(self, model, rows):
        for i in range(0, len(rows), 500):
            st, r = request("PUT", self._u(model), rows[i:i + 500], headers=self.h)
            if st not in (200, 201):
                raise RuntimeError(f"KGF-MRP update {model}: {st} {short(r)}")

    def upsert(self, model, rows):
        have = self.names(model)
        new = [r for r in rows if r["name"] not in have]
        old = [r for r in rows if r["name"] in have]
        if new:
            self.post(model, new)
        if old:
            self.put(model, old)
        return len(new), len(old)

    def replace(self, model, rows):
        self.delete_ours(model)
        if rows:
            self.post(model, rows)

    def proposals(self, model):
        st, r = request("GET", self._u(model, {"status": "proposed", "format": "json"}), headers=self.h)
        if st != 200 or not isinstance(r, list):
            raise RuntimeError(f"KGF-MRP proposals {model}: {st} {short(r)}")
        return r

    def wait(self, task, timeout=600):
        """Wait for a KGF-MRP task; True when it finished as Done."""
        import time

        end = time.time() + timeout
        while time.time() < end:
            st, r = request("GET", f"{self.base}/execute/api/status/?id={task}", headers=self.h)
            t = (r or {}).get(str(task)) if isinstance(r, dict) else None
            if t and t.get("status") in ("Done", "Failed", "Canceled"):
                if t["status"] != "Done":
                    log.error("KGF-MRP task %s: %s %s", task, t.get("status"), t.get("message"))
                return t["status"] == "Done"
            time.sleep(3)
        log.error("KGF-MRP task %s still running after %ss", task, timeout)
        return False

    def runplan(self):
        q = {"constraint": "15", "plantype": "1", "env": "supply"}
        st, r = request("POST", f"{self.base}/execute/api/runplan/?{urllib.parse.urlencode(q)}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"KGF-MRP runplan: {st} {short(r)}")
        return r


# ---------------------------------------------------------------- ERPNext -> rows


def days(n):
    return f"{max(int(n or 0), 0)} 00:00:00"


def ts(v, fallback=None):
    """ERPNext date / datetime -> 'YYYY-MM-DD HH:MM:SS' (Bangkok local, as ERPNext stores it)."""
    v = v or fallback
    if not v:
        return None
    s = str(v).replace("T", " ")[:19]
    return s if len(s) > 10 else s + " 00:00:00"


def read_erpnext(e, company, transit=None):
    """Everything the plan needs from ERPNext, as plain lists."""
    whs = {w["name"] for w in e.list("Warehouse", ["name"], [["company", "=", company], ["is_group", "=", 0]])}
    whs.discard(transit)
    items = {i["name"]: i for i in e.list(
        "Item", ["name", "item_name", "stock_uom", "valuation_rate", "item_group", "lead_time_days", "is_stock_item"],
        [["disabled", "=", 0]])}
    bins = [b for b in e.list("Bin", ["item_code", "warehouse", "actual_qty"], [["actual_qty", "!=", 0]])
            if b["warehouse"] in whs]

    boms = e.list("BOM", ["name", "item", "quantity", "is_default"],
                  [["company", "=", company], ["docstatus", "=", 1], ["is_active", "=", 1]])
    bom_items = e.children("BOM Item", "BOM", ["parent", "item_code", "stock_qty"],
                       [["parenttype", "=", "BOM"], ["parent", "in", [b["name"] for b in boms] or [""]]]) if boms else []

    wos = e.list("Work Order", ["name", "production_item", "bom_no", "qty", "produced_qty", "status",
                                "planned_start_date", "planned_end_date", "expected_delivery_date"],
                 [["company", "=", company], ["docstatus", "=", 1], ["status", "in", OPEN_WO]])

    pos = e.list("Purchase Order", ["name", "supplier", "transaction_date"],
                 [["company", "=", company], ["docstatus", "=", 1]])
    po_head = {p["name"]: p for p in pos}
    po_lines = e.children("Purchase Order Item", "Purchase Order", ["parent", "idx", "item_code", "stock_qty", "received_qty",
                                               "conversion_factor", "schedule_date", "rate", "creation",
                                               "warehouse"],
                      [["parenttype", "=", "Purchase Order"], ["parent", "in", list(po_head) or [""]]]) if pos else []
    open_po = {p["name"] for p in e.list("Purchase Order", ["name"], [
        ["company", "=", company], ["docstatus", "=", 1], ["status", "in", ["To Receive and Bill", "To Receive"]]])}

    sos = {s["name"]: s for s in e.list("Sales Order", ["name", "customer", "delivery_date"], [
        ["company", "=", company], ["docstatus", "=", 1],
        ["status", "in", ["To Deliver and Bill", "To Deliver", "On Hold"]]])}
    so_lines = e.children("Sales Order Item", "Sales Order", ["parent", "idx", "item_code", "stock_qty", "delivered_qty",
                                            "conversion_factor", "delivery_date"],
                      [["parenttype", "=", "Sales Order"], ["parent", "in", list(sos) or [""]]]) if sos else []
    return dict(items=items, bins=bins, boms=boms, bom_items=bom_items, wos=wos, po_head=po_head,
                po_lines=po_lines, open_po=open_po, sos=sos, so_lines=so_lines)


def build(d, location, default_lead=7):
    """ERPNext data -> {model: rows} for KGF-MRP."""
    items, warn = d["items"], []
    bom_by = defaultdict(list)
    for b in d["bom_items"]:
        bom_by[b["parent"]].append(b)

    wanted_items = {n for n, i in items.items() if i["is_stock_item"]}
    for b in d["boms"]:
        wanted_items.add(b["item"])
        wanted_items.update(x["item_code"] for x in bom_by[b["name"]])
    missing = sorted(n for n in wanted_items if n not in items)
    if missing:
        warn.append(f"items on BOMs but disabled/unknown, left out: {missing}")
    wanted_items -= set(missing)

    lead = {n: int(items[n].get("lead_time_days") or 0) for n in wanted_items}
    out = defaultdict(list)
    out["location"] = [{"name": location, "description": "ERPNext company", "source": SOURCE}]
    out["item"] = [{
        "name": n, "description": (items[n]["item_name"] or "")[:500], "uom": items[n]["stock_uom"],
        "cost": float(items[n].get("valuation_rate") or 0), "category": items[n].get("item_group"),
        "type": "make to stock", "source": SOURCE} for n in sorted(wanted_items)]

    onhand = defaultdict(float)
    for b in d["bins"]:
        if b["item_code"] in wanted_items:
            onhand[b["item_code"]] += float(b["actual_qty"])
    out["buffer"] = [{"item": n, "location": location, "onhand": round(onhand[n], 6), "source": SOURCE}
                     for n in sorted(wanted_items)]

    # supplier per item = latest PO line's supplier
    latest = {}
    for ln in d["po_lines"]:
        h = d["po_head"].get(ln["parent"])
        if not h or ln["item_code"] not in wanted_items:
            continue
        k = (str(h["transaction_date"]), str(ln["creation"]))
        if ln["item_code"] not in latest or k > latest[ln["item_code"]][0]:
            latest[ln["item_code"]] = (k, h["supplier"], float(ln["rate"] or 0) / float(ln["conversion_factor"] or 1))
    sups = sorted({v[1] for v in latest.values()} | {d["po_head"][p]["supplier"] for p in d["open_po"]})
    out["supplier"] = [{"name": s, "source": SOURCE} for s in sups]
    out["itemsupplier"] = [{
        "item": n, "supplier": s, "location": location, "leadtime": days(lead.get(n) or default_lead),
        "cost": round(c, 6), "priority": 1, "source": SOURCE} for n, (_, s, c) in sorted(latest.items())]

    # operations = BOMs
    for b in d["boms"]:
        comps = bom_by[b["name"]]
        op = {"name": b["name"], "type": "fixed_time", "location": location,
              "duration": days(lead.get(b["item"]) or 1), "description": f"BOM {b['item']}", "source": SOURCE}
        if b["is_default"]:
            op["item"] = b["item"]
        out["operation"].append(op)
        out["operationmaterial"].append({"operation": b["name"], "item": b["item"], "quantity": 1,
                                         "type": "end", "source": SOURCE})
        per = float(b["quantity"] or 1)
        for c in comps:
            if c["item_code"] in wanted_items:
                out["operationmaterial"].append({
                    "operation": b["name"], "item": c["item_code"], "type": "start", "source": SOURCE,
                    "quantity": -round(float(c["stock_qty"]) / per, 6)})
    ops = {o["name"] for o in out["operation"]}
    made = {o["item"] for o in out["operation"] if o.get("item")}
    bought = {r["item"] for r in out["itemsupplier"]}
    blind = sorted(n for n in wanted_items if n not in made and n not in bought)
    if blind:
        warn.append(f"no default BOM and no supplier (KGF-MRP will buy from 'Unknown supplier', lead time 0): {blind}")

    for w in d["wos"]:
        left = float(w["qty"]) - float(w["produced_qty"] or 0)
        if left <= 0:
            continue
        if w["bom_no"] not in ops:
            warn.append(f"{w['name']}: BOM {w['bom_no']} not active/submitted in this company, left out")
            continue
        start = ts(w["planned_start_date"])
        out["manufacturingorder"].append({
            "reference": w["name"], "operation": w["bom_no"], "quantity": round(left, 6),
            "status": "confirmed" if w["status"] == "In Process" else "approved",
            "startdate": start, "enddate": ts(w["planned_end_date"] or w["expected_delivery_date"], start),
            "source": SOURCE})

    for ln in d["po_lines"]:
        if ln["parent"] not in d["open_po"] or ln["item_code"] not in wanted_items:
            continue
        cf = float(ln["conversion_factor"] or 1)
        left = float(ln["stock_qty"] or 0) - float(ln["received_qty"] or 0) * cf
        if left <= 0:
            continue
        h = d["po_head"][ln["parent"]]
        out["purchaseorder"].append({
            "reference": f"{ln['parent']}/{ln['idx']}", "item": ln["item_code"], "supplier": h["supplier"],
            "location": location, "quantity": round(left, 6), "status": "confirmed",
            "startdate": ts(h["transaction_date"]), "enddate": ts(ln["schedule_date"], h["transaction_date"]),
            "source": SOURCE})

    custs = set()
    for ln in d["so_lines"]:
        so = d["sos"][ln["parent"]]
        cf = float(ln["conversion_factor"] or 1)
        left = float(ln["stock_qty"] or 0) - float(ln["delivered_qty"] or 0) * cf
        if left <= 0 or ln["item_code"] not in wanted_items:
            continue
        custs.add(so["customer"])
        out["demand"].append({
            "name": f"{ln['parent']}/{ln['idx']}", "item": ln["item_code"], "location": location,
            "customer": so["customer"], "due": ts(ln["delivery_date"] or so["delivery_date"]),
            "quantity": round(left, 6), "priority": 10, "status": "open", "source": SOURCE})
    out["customer"] = [{"name": c, "source": SOURCE} for c in sorted(custs)]
    return out, warn


# ---------------------------------------------------------------- KGF-MRP proposals -> ERPNext drafts
#
# Decided by the user 2026-12-19: the plan's proposals go back to ERPNext as DRAFTS (docstatus 0), for
# people to check and submit. Each draft carries kg_mrp_ref:
#   Work Order        "wo:<BOM>:<start date>"   one per BOM and start day, qty summed; multi-level BOM off
#                                               (KGF-MRP plans the sub-assemblies itself)
#   Purchase Order    "po:<supplier>"           one per ERPNext supplier, a line per proposal
#   Material Request  "mr:purchase"             one, for proposals with no known supplier
#                                               (frePPLe's "Unknown supplier"): purchasing picks the supplier
# Every run: a draft of ours that nobody else has saved since is rewritten to the new plan, or deleted when
# the plan no longer wants it; a draft someone has changed is left alone (logged). Submitted documents are
# never touched; once submitted they come back to KGF-MRP as open orders on the next load.

UNKNOWN_SUPPLIER = "Unknown supplier"


def day(v):
    return str(v or "")[:10]


def wanted_drafts(mos, pos, company, today, suppliers, wh, bom_item):
    """KGF-MRP proposals -> {kg_mrp_ref: (doctype, doc)} for ERPNext."""
    out, warn = {}, []
    for m in mos:
        bom, start = m["operation"], max(day(m["startdate"]), today)
        if bom not in bom_item:
            warn.append(f"proposal for operation {bom}: not an ERPNext BOM, skipped")
            continue
        ref = f"wo:{bom}:{start}"
        if ref in out:
            out[ref][1]["qty"] = round(out[ref][1]["qty"] + float(m["quantity"]), 6)
            continue
        w = wh["wo"].get(bom) or wh["wo"].get("*") or {}
        out[ref] = ("Work Order", {
            "production_item": bom_item[bom], "bom_no": bom, "qty": round(float(m["quantity"]), 6),
            "company": company, "planned_start_date": f"{start} 08:00:00", "use_multi_level_bom": 0,
            "wip_warehouse": w.get("wip_warehouse"), "fg_warehouse": w.get("fg_warehouse"),
            "source_warehouse": w.get("source_warehouse"), "kg_mrp_ref": ref})
    for p in sorted(pos, key=lambda p: (str(p.get("enddate")), p["item"])):
        sup = p.get("supplier")
        known = sup and sup != UNKNOWN_SUPPLIER and sup in suppliers
        when = max(day(p["enddate"]), today)
        line = {"item_code": p["item"], "qty": round(float(p["quantity"]), 6), "schedule_date": when,
                "warehouse": wh["buy"].get(p["item"]) or wh["buy"].get("*"), "conversion_factor": 1}
        if not line["warehouse"]:
            warn.append(f"no warehouse to buy {p['item']} into (set MRP_PURCHASE_WAREHOUSE), skipped")
            continue
        if known:
            ref = f"po:{sup}"
            doc = out.setdefault(ref, ("Purchase Order", {
                "supplier": sup, "company": company, "transaction_date": today, "items": [],
                "kg_mrp_ref": ref}))[1]
        else:
            ref = "mr:purchase"
            doc = out.setdefault(ref, ("Material Request", {
                "material_request_type": "Purchase", "company": company, "transaction_date": today,
                "items": [], "kg_mrp_ref": ref}))[1]
        doc["items"].append(line)
    for doctype, doc in out.values():
        if doc.get("items"):
            doc["schedule_date"] = min(i["schedule_date"] for i in doc["items"])
    return out, warn


def signature(doctype, doc):
    """What the bridge decides in a draft, to see whether it must be rewritten."""
    if doctype == "Work Order":
        return (doc.get("bom_no"), round(float(doc.get("qty") or 0), 6), day(doc.get("planned_start_date")))
    return tuple(sorted((i.get("item_code"), round(float(i.get("stock_qty") or i.get("qty") or 0), 6),
                         day(i.get("schedule_date"))) for i in doc.get("items") or []))


def warehouses(e, company):
    """Warehouses for new drafts: per BOM from its latest Work Order; for buying, MRP_PURCHASE_WAREHOUSE or the
    item's latest Purchase Order line."""
    import os

    wo = {}
    for w in e.list("Work Order", ["bom_no", "wip_warehouse", "fg_warehouse", "source_warehouse", "creation"],
                    [["company", "=", company], ["docstatus", "=", 1]]):  # oldest first, so the latest wins
        if w.get("fg_warehouse"):
            wo[w["bom_no"]] = w
            wo["*"] = w
    buy = {}
    fixed = os.environ.get("MRP_PURCHASE_WAREHOUSE")
    if fixed:
        buy["*"] = fixed
    else:
        heads = {p["name"] for p in e.list("Purchase Order", ["name"], [["company", "=", company], ["docstatus", "=", 1]])}
        if heads:
            for ln in sorted(e.children("Purchase Order Item", "Purchase Order", ["parent", "item_code", "warehouse", "creation"],
                                        [["parent", "in", list(heads)]]), key=lambda x: str(x["creation"])):
                if ln.get("warehouse"):
                    buy[ln["item_code"]] = ln["warehouse"]
                    buy["*"] = ln["warehouse"]
    return {"wo": wo, "buy": buy}


def drafts(dry_run=False):
    import datetime as _dt

    company = env("ERPNEXT_COMPANY")
    e, m = erp(), Mrp()
    me = erp_user(e)
    today = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=7))).date().isoformat()
    bom_item = {b["name"]: b["item"] for b in e.list("BOM", ["name", "item"], [["company", "=", company], ["docstatus", "=", 1]])}
    suppliers = {s["name"] for s in e.list("Supplier", ["name"], [["disabled", "=", 0]])}
    want, warn = wanted_drafts(m.proposals("manufacturingorder"), m.proposals("purchaseorder"), company, today,
                               suppliers, warehouses(e, company), bom_item)
    for w in warn:
        log.warning(w)

    have = {}
    for dt_ in ("Work Order", "Purchase Order", "Material Request"):
        for d in e.list(dt_, ["name", "kg_mrp_ref", "modified_by", "owner"],
                        [["company", "=", company], ["docstatus", "=", 0], ["kg_mrp_ref", "is", "set"]]):
            have.setdefault(d["kg_mrp_ref"], []).append((dt_, d))

    n = {"created": 0, "updated": 0, "same": 0, "deleted": 0, "held": 0}
    for ref, docs in have.items():
        for dt_, d in docs:
            mine = d["owner"] == me and d["modified_by"] == me
            if not mine:
                n["held"] += 1
                log.info("%s %s (%s) changed by %s: left alone", dt_, d["name"], ref, d["modified_by"])
                want.pop(ref, None)  # a person took this draft over; do not make a second one
                continue
            if ref not in want or want[ref][0] != dt_:
                n["deleted"] += 1
                log.info("delete %s %s (%s): no longer in the plan", dt_, d["name"], ref)
                if not dry_run:
                    erp_write(e, "DELETE", dt_, d["name"])
                continue
            new_dt, doc = want.pop(ref)
            cur = erp_write(e, "GET", dt_, d["name"])
            if signature(dt_, cur) == signature(dt_, doc):
                n["same"] += 1
                continue
            n["updated"] += 1
            log.info("update %s %s (%s)", dt_, d["name"], ref)
            if not dry_run:
                erp_write(e, "PUT", dt_, d["name"], doc)
    for ref, (dt_, doc) in want.items():
        n["created"] += 1
        if dry_run:
            log.info("would create %s (%s)", dt_, ref)
            continue
        r = erp_write(e, "POST", dt_, doc=doc)
        log.info("created %s %s (%s)", dt_, (r or {}).get("name"), ref)
    log.info("drafts%s: %s", " (dry run)" if dry_run else "", json.dumps(n))
    return n


def run_all():
    """load -> plan (wait) -> drafts: what the scheduler runs."""
    load()
    m = Mrp()
    r = m.runplan()
    if not m.wait(r.get("taskid")):
        raise RuntimeError("KGF-MRP plan did not finish; no drafts written")
    drafts()


MASTERS = ["location", "item", "supplier", "customer", "operation"]
# deleted children first, added parents first
COPIES = ["buffer", "itemsupplier", "operationmaterial", "demand", "manufacturingorder", "purchaseorder"]


def load(dry_run=False):
    company = env("ERPNEXT_COMPANY")
    location = env("MRP_LOCATION", company)
    d = read_erpnext(erp(), company, env("ERPNEXT_TRANSIT_WAREHOUSE", ""))
    rows, warn = build(d, location, int(env("MRP_DEFAULT_LEADTIME_DAYS", "7")))
    for w in warn:
        log.warning(w)
    counts = {m: len(rows.get(m, [])) for m in MASTERS + COPIES}
    if dry_run:
        log.info("dry run: %s", json.dumps(counts))
        return counts
    m = Mrp()
    for model in reversed(COPIES):
        m.delete_ours(model)
    for model in MASTERS:
        if rows.get(model):
            m.upsert(model, rows[model])
    for model in COPIES:
        if rows.get(model):
            m.post(model, rows[model])
    log.info("loaded: %s", json.dumps(counts))
    return counts


def load_env():
    """~/.config/kgarden/bridge.env (KG_CONFIG_DIR), like services/scheduler; the environment wins."""
    import os

    f = pathlib.Path(os.environ.get("KG_CONFIG_DIR", pathlib.Path.home() / ".config/kgarden")) / "bridge.env"
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv):
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "load":
        load(dry_run="--dry-run" in argv)
    elif cmd == "plan":
        m = Mrp()
        r = m.runplan()
        log.info("runplan task %s: %s", r.get("taskid"), "done" if m.wait(r.get("taskid")) else "NOT done")
    elif cmd == "drafts":
        drafts(dry_run="--dry-run" in argv)
    elif cmd == "run":
        run_all()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
