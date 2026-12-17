#!/usr/bin/env python3
"""cerp-bridge: ConstructionERP (CERP) purchasing -> ERPNext (company K Garden), ERPNext payments -> CERP.

Decided 2026-12-01 (replaces the retired Go bridge, which read CERP's database and booked into KGF Construction):
ERPNext is the master of suppliers and pays them; CERP buys (PO, approval, goods receipts, supplier invoices).

  suppliers  every ERPNext Supplier -> a CERP contact (type supplier); linked both ways: Supplier.kg_cerp_id =
             contact id, contact metadata.erpnext_supplier = Supplier name. An existing CERP contact with the same
             tax id is adopted. Name / tax id / phone / email / payment terms follow ERPNext; disabled -> inactive.
  orders     CERP POs approved / issued / partially_received / completed -> one submitted ERPNext Purchase Order
             per PO *version* (kg_idempotency_key cerp-po-<id>-<content hash>): an edit + re-approval cancels the
             old ERPNext PO and books a new one, a cancelled (or back-to-draft) CERP PO cancels it - but never a PO
             that already has receipts or invoices (that waits for a person). A PO whose vendor contact is not
             linked to an ERPNext supplier, or whose project has no ERPNext Project yet, waits.
  receipts   confirmed CERP goods receipts -> Purchase Receipt against the booked PO (cerp-receipt-<id>)
  invoices   CERP payable invoices approved / sent / paid -> Purchase Invoice (cerp-invoice-<id>), billed against
             the booked PO when it has one, retention on kg_retention_amount (stays outstanding);
             credit_note_issued -> Debit Note (return of the whole invoice, cerp-credit_note-<id>)
  payments   submitted ERPNext Payment Entries (Pay, Supplier, K Garden) against invoices booked here -> CERP
             record-payment (idempotency_key erpnext:<PE>:<PI>) with WHT and retention held; the invoice is marked
             paid in CERP once its ERPNext outstanding is 0. A cancelled Payment Entry -> refund in CERP.
  all        the five in that order

Idempotent: every ERPNext document carries its key and CERP payments carry theirs, so a lost state file never posts
twice. One document's problem never stops the others; a failure is retried on a later run with a growing pause
(1, 4, 9 ... 60 minutes; CERP_BRIDGE_RETRY_NOW=1 retries at once). Something that only waits (a missing supplier
link, a project not made yet, a receipt before its PO) is logged once and picked up when it is ready.
Standard library only. Settings (environment, see README.md):
  ERPNEXT_URL, CERP_ERPNEXT_API_KEY, CERP_ERPNEXT_API_SECRET, CERP_ERPNEXT_COMPANY (default "K Garden"),
  CERP_VAT_ACCOUNT (default "VAT - KG"), CERP_WHT_ACCOUNT (default "ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG"),
  CERP_URL, CERP_SYNC_CODE, CERP_SYNC_PASSWORD,
  CERP_BRIDGE_STATE (default ~/.local/state/kgarden/cerp-bridge-state.json)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "openmes-bridge"))
from openmes_bridge import State, env, http_json  # noqa: E402

log = logging.getLogger("cerp-bridge")

LIVE_PO = {"approved", "issued", "partially_received", "completed"}            # procurement/service.py
LIVE_INVOICE = {"approved", "sent", "paid", "credit_note_issued"}               # finance/service.py
SUPPLIER_TYPES = {"supplier", "subcontractor", "contractor", "consultant"}       # contacts a PO may buy from
# CERP line cost category -> non-stock ERPNext item (kgarden.construction.setup); anything else CON-MATERIAL
COST_ITEMS = {"material": "CON-MATERIAL", "materials": "CON-MATERIAL",
              "labor": "CON-LABOR", "labour": "CON-LABOR",
              "subcontract": "CON-SUBCONTRACT", "subcontractor": "CON-SUBCONTRACT",
              "equipment": "CON-EQUIPMENT", "plant": "CON-EQUIPMENT",
              "other": "CON-OTHER", "others": "CON-OTHER"}
BKK = dt.timezone(dt.timedelta(hours=7))


class Wait(Exception):
    """Not an error: the document waits for something (a link, a prerequisite, a person). Logged once."""


def today():
    return dt.datetime.now(BKK).strftime("%Y-%m-%d")


def num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def r2(v):
    return round(num(v) + 0.0, 2)


def same(a, b):
    return abs(num(a) - num(b)) <= 0.01


def money(v):
    return f"{r2(v):.2f}"


def rate_text(v):
    v = num(v)
    return str(int(v)) if v == int(v) else str(v)


def cost_item(category):
    return COST_ITEMS.get((category or "").strip().lower(), "CON-MATERIAL")


def not_future(date, what):
    if date and date > today():
        raise Wait(f"{what} is dated {date}; ERPNext books it on that day")


def clean(v):
    """Drop client-side keys a mapper leaves (__islocal, unsaved names) before the document is inserted."""
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()
                if not k.startswith("__") and not (k in ("name", "parent") and x is None)}
    if isinstance(v, list):
        return [clean(x) for x in v]
    return v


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
    """The useful part of an error answer (ERPNext's _server_messages / CERP's detail)."""
    if isinstance(r, dict):
        if r.get("_server_messages"):
            try:
                return "; ".join(json.loads(m).get("message", m) for m in json.loads(r["_server_messages"]))[:400]
            except ValueError:
                pass
        if r.get("exception"):
            return str(r["exception"])[:400]
        if r.get("detail"):
            return json.dumps(r["detail"], ensure_ascii=False)[:400]
    return str(r)[:400]


# ---------------------------------------------------------------- ERPNext (the integration user cerp.integration@)

class Erp:
    def __init__(self):
        self.base = env("ERPNEXT_URL").rstrip("/")
        self.h = {"Authorization": f"token {env('CERP_ERPNEXT_API_KEY')}:{env('CERP_ERPNEXT_API_SECRET')}"}
        self.company = env("CERP_ERPNEXT_COMPANY", "K Garden")

    def _url(self, doctype, name=None):
        u = f"{self.base}/api/resource/{urllib.parse.quote(doctype)}"
        return u + (f"/{urllib.parse.quote(name, safe='')}" if name else "")

    def list(self, doctype, fields, filters, order="creation asc"):
        q = urllib.parse.urlencode({"fields": json.dumps(fields), "filters": json.dumps(filters),
                                    "limit_page_length": 0, "order_by": order})
        st, r = request("GET", f"{self._url(doctype)}?{q}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext list {doctype}: {st} {short(r)}")
        return r["data"]

    def get(self, doctype, name):
        st, r = request("GET", self._url(doctype, name), headers=self.h)
        if st == 404:
            return None
        if st != 200:
            raise RuntimeError(f"ERPNext {doctype} {name}: {st} {short(r)}")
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

    def delete(self, doctype, name):
        st, r = request("DELETE", self._url(doctype, name), headers=self.h)
        if st not in (200, 202, 404):
            raise RuntimeError(f"ERPNext delete {doctype} {name}: {st} {short(r)}")

    def call(self, method, args):
        st, r = request("POST", f"{self.base}/api/method/{method}", args, headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext {method.rsplit('.', 1)[-1]}: {st} {short(r)}")
        return r.get("message") if isinstance(r, dict) else r

    def submit(self, doctype, name):
        return self.call("frappe.client.submit", {"doc": self.get(doctype, name)})

    def cancel(self, doctype, name):
        return self.call("frappe.client.cancel", {"doctype": doctype, "name": name})

    def by_key(self, doctype, prefix, extra=()):
        """Documents whose kg_idempotency_key starts with prefix, any docstatus (oldest first)."""
        return self.list(doctype, ["name", "docstatus", "kg_idempotency_key", *extra],
                         [["kg_idempotency_key", "like", prefix + "%"]])


# ---------------------------------------------------------------- ConstructionERP (the sync account KGSYNC, admin)

class Cerp:
    def __init__(self):
        self.base = env("CERP_URL").rstrip("/") + "/api/v1"
        self.h = None

    def login(self):
        for n in range(4):   # CERP allows 10 sign-ins a minute per address: wait it out (Retry-After 60)
            st, r = request("POST", self.base + "/users/auth/login/",
                            {"email": env("CERP_SYNC_CODE", "KGSYNC"), "password": env("CERP_SYNC_PASSWORD")})
            if st != 429 or n == 3:
                break
            log.info("ConstructionERP sign-in throttled; waiting %d s", 20 * (n + 1))
            time.sleep(20 * (n + 1))
        if st != 200 or not isinstance(r, dict) or not r.get("access_token"):
            raise RuntimeError(f"ConstructionERP refused the sync account's sign-in: {st}")
        self.h = {"Authorization": f"Bearer {r['access_token']}"}

    def call(self, method, path, body=None, ok=(200, 201, 204)):
        if self.h is None:
            self.login()
        st, r = request(method, self.base + path, body, headers=self.h)
        if st == 401:
            self.login()
            st, r = request(method, self.base + path, body, headers=self.h)
        if st not in ok:
            raise RuntimeError(f"ConstructionERP {method} {path.split('?')[0]}: {st} {short(r)}")
        return r

    def pages(self, path, size=100):
        """Every row of a paginated CERP list ({items, total})."""
        out, sep = [], "&" if "?" in path else "?"
        while True:
            r = self.call("GET", f"{path}{sep}limit={size}&offset={len(out)}")
            rows = r if isinstance(r, list) else (r or {}).get("items", [])
            out += rows
            if isinstance(r, list) or not rows or len(out) >= (r or {}).get("total", 0):
                return out

    def projects(self):
        r = self.call("GET", "/projects/?limit=500")
        return r if isinstance(r, list) else (r or {}).get("items", [])


# ---------------------------------------------------------------- one document at a time

class Runner:
    """Runs one document's work: a Wait is logged once, an error is retried later with a growing pause."""

    def __init__(self, state):
        self.state = state
        self.failed = state.data["failed"]
        self.now = time.time()
        self.counts = {"done": 0, "waiting": 0, "errors": 0, "later": 0}

    def __call__(self, key, label, fn):
        f = self.failed.get(key)
        if f and f.get("next_ts", 0) > self.now and os.environ.get("CERP_BRIDGE_RETRY_NOW") != "1":
            self.counts["later"] += 1
            return None
        try:
            r = fn()
            self.failed.pop(key, None)
            if r:
                self.counts["done"] += 1
            return r
        except Wait as w:
            self.failed.pop(key, None)
            self.counts["waiting"] += 1
            tag = hashlib.sha1(str(w).encode()).hexdigest()[:8]
            if self.state.once(f"wait:{key}:{tag}"):
                log.info("%s waits: %s", label, w)
        except Exception as e:   # one document's problem must not stop the others
            f = self.failed.setdefault(key, {"attempts": 0})
            f["attempts"] += 1
            f["error"] = str(e)[:400]
            pause = min(60, f["attempts"] ** 2)
            f["next_ts"] = self.now + 60 * pause
            self.counts["errors"] += 1
            log.warning("%s failed (attempt %d, next try in %d min): %s", label, f["attempts"], pause, e)
        return None

    def summary(self, what):
        c = self.counts
        log.info("%s: %d posted/changed, %d waiting, %d errors%s", what, c["done"], c["waiting"], c["errors"],
                 f", {c['later']} retried later" if c["later"] else "")
        return c["errors"]


# ---------------------------------------------------------------- suppliers: ERPNext -> CERP contacts

def suppliers(erp, cerp, state):
    run = Runner(state)
    sups = erp.list("Supplier", ["name", "supplier_name", "supplier_type", "disabled", "tax_id", "mobile_no",
                                 "email_id", "payment_terms", "default_currency", "kg_cerp_id"], [])
    contacts = cerp.pages("/contacts/?is_active=true", 500) + cerp.pages("/contacts/?is_active=false", 500)
    by_id = {c["id"]: c for c in contacts}
    by_erp = {(c.get("metadata") or {}).get("erpnext_supplier"): c for c in contacts
              if (c.get("metadata") or {}).get("erpnext_supplier")}
    by_tax = {}
    for c in contacts:
        if c.get("vat_number") and not (c.get("metadata") or {}).get("erpnext_supplier"):
            by_tax.setdefault(c["vat_number"].strip(), []).append(c)
    terms_days = {}

    def credit_days(template):
        if not template:
            return None
        if template not in terms_days:
            doc = erp.get("Payment Terms Template", template) or {}
            days = [int(num(t.get("credit_days"))) for t in doc.get("terms", [])]
            terms_days[template] = str(max(days)) if days else None
        return terms_days[template]

    def one(s):
        want = {"company_name": s["supplier_name"][:255], "vat_number": (s.get("tax_id") or "").strip()[:50] or None,
                "primary_phone": (s.get("mobile_no") or "").strip()[:50] or None,
                "primary_email": (s.get("email_id") or "").strip().lower()[:255] or None,
                "payment_terms_days": credit_days(s.get("payment_terms"))}
        want = {k: v for k, v in want.items() if v}          # ERPNext blanks never clear what CERP holds
        c = by_id.get(s.get("kg_cerp_id") or "")
        if c and (c.get("metadata") or {}).get("erpnext_supplier") not in (None, s["name"]):
            c = None                                          # that contact belongs to another supplier
        c = c or by_erp.get(s["name"])
        if not c and want.get("vat_number"):
            same_tax = [x for x in by_tax.get(want["vat_number"], []) if x["contact_type"] in SUPPLIER_TYPES]
            if same_tax:
                c = sorted(same_tax, key=lambda x: not x.get("is_active", True))[0]
                by_tax[want["vat_number"]].remove(c)
                log.info("supplier %s: adopted CERP contact %s (same tax id %s)", s["name"], c["id"], want["vat_number"])
        changed = False
        meta = {"erpnext_supplier": s["name"], "source": "erpnext"}
        if c is None:
            if s.get("disabled"):
                return False                                  # nothing to make for a disabled supplier
            body = {"contact_type": "supplier", "legal_name": s["supplier_name"][:255], "country_code": "TH",
                    "party_kind": "natural_person" if s.get("supplier_type") == "Individual" else "legal_entity",
                    "currency_code": s.get("default_currency") or "THB", "metadata": meta, **want}
            try:
                c = cerp.call("POST", "/contacts/", body)
            except RuntimeError as e:
                if " 409 " not in str(e) or "primary_email" not in body:
                    raise
                log.warning("supplier %s: CERP has another contact with email %s; created without the email",
                            s["name"], body.pop("primary_email"))
                c = cerp.call("POST", "/contacts/", body)
            log.info("supplier %s -> CERP contact %s created", s["name"], c["id"])
            by_id[c["id"]] = by_erp[s["name"]] = c
            changed = True
        else:
            diff = {k: v for k, v in want.items() if (c.get(k) or None) != v}
            if (c.get("metadata") or {}).get("erpnext_supplier") != s["name"]:
                diff["metadata"] = meta
            if diff:
                try:
                    c = cerp.call("PATCH", f"/contacts/{c['id']}", diff)
                except RuntimeError as e:
                    if " 409 " not in str(e) or "primary_email" not in diff:
                        raise
                    log.warning("supplier %s: CERP has another contact with email %s; not copied",
                                s["name"], diff.pop("primary_email"))
                    c = cerp.call("PATCH", f"/contacts/{c['id']}", diff) if diff else c
                log.info("supplier %s -> CERP contact %s updated: %s", s["name"], c["id"],
                         ", ".join(k for k in diff if k != "metadata") or "link")
                changed = True
            if s.get("disabled") and c.get("is_active", True):
                cerp.call("DELETE", f"/contacts/{c['id']}")
                log.info("supplier %s disabled in ERPNext -> CERP contact %s inactive", s["name"], c["id"])
                changed = True
            elif not s.get("disabled") and not c.get("is_active", True):
                raise Wait(f"enabled in ERPNext but CERP contact {c['id']} is inactive, and CERP's API cannot "
                           "reactivate a contact; reactivate it in ConstructionERP")
        if s.get("kg_cerp_id") != c["id"]:
            erp.update("Supplier", s["name"], {"kg_cerp_id": c["id"]})
            log.info("supplier %s: kg_cerp_id %s -> %s", s["name"], s.get("kg_cerp_id") or "(none)", c["id"])
            changed = True
        return changed

    for s in sups:
        run(f"supplier:{s['name']}", f"supplier {s['name']}", lambda s=s: one(s))
    return run.summary(f"suppliers ({len(sups)} in ERPNext)")


# ---------------------------------------------------------------- shared lookups

class Links:
    """ERPNext suppliers / projects linked to CERP ids, and the CERP POs (read once per run)."""

    def __init__(self, erp, cerp):
        self.erp, self.cerp = erp, cerp
        self.suppliers = {s["kg_cerp_id"]: s for s in erp.list("Supplier", ["name", "disabled", "kg_cerp_id"],
                                                                 [["kg_cerp_id", "is", "set"]])}
        self.projects = {p["kg_cerp_id"]: p for p in erp.list("Project", ["name", "company", "kg_cerp_id"],
                                                                [["kg_cerp_id", "is", "set"]])}
        self.cerp_projects = cerp.projects()
        self._pos = None
        self._booked = None

    def supplier(self, contact_id, what, vendor_name=""):
        s = self.suppliers.get(contact_id or "")
        if not s:
            who = f"'{vendor_name}' " if vendor_name else ""
            raise Wait(f"vendor {who}(CERP contact {contact_id or 'none'}) is not linked to an ERPNext supplier "
                       f"(ERPNext is the supplier master: make or link the supplier in ERPNext, then run "
                       f"suppliers); {what} is not booked")
        if s.get("disabled"):
            raise Wait(f"ERPNext supplier {s['name']} is disabled; {what} is not booked")
        return s["name"]

    def project(self, project_id, what):
        p = self.projects.get(project_id)
        if not p:
            raise Wait(f"CERP project {project_id} has no ERPNext Project yet (site-bridge sites makes it)")
        if p["company"] != self.erp.company:
            raise Wait(f"ERPNext Project {p['name']} belongs to {p['company']}, not {self.erp.company}; "
                       f"{what} cannot use it")
        return p["name"]

    def pos(self):
        """Every CERP purchase order, by id (CERP lists them per project)."""
        if self._pos is None:
            self._pos = {}
            for p in self.cerp_projects:
                for po in self.cerp.pages(f"/procurement/?project_id={p['id']}"):
                    self._pos[po["id"]] = po
        return self._pos

    def booked(self, refresh=False):
        """ERPNext Purchase Orders made by this bridge, by CERP PO id (any docstatus, oldest first)."""
        if self._booked is None or refresh:
            self._booked = {}
            for d in self.erp.by_key("Purchase Order", "cerp-po-", ["per_received", "per_billed", "grand_total"]):
                self._booked.setdefault(d["kg_idempotency_key"][8:44], []).append(d)   # cerp-po-<36-char id>-<hash>
        return self._booked

    def current_po(self, po_id, what):
        """The submitted ERPNext PO standing for the CERP PO's current version."""
        po = self.pos().get(po_id)
        if not po:
            raise Wait(f"CERP purchase order {po_id} is not readable")
        want = po_key(po)
        for d in self.booked().get(po_id, []):
            if d["docstatus"] == 1 and (d["kg_idempotency_key"] == want or d["kg_idempotency_key"].startswith(want + "-")):
                return po, d["name"]
        raise Wait(f"CERP PO {po['po_number']} ({po['status']}) has no booked ERPNext Purchase Order for its "
                   f"current version yet; {what} follows it")


# ---------------------------------------------------------------- orders: CERP POs -> ERPNext Purchase Orders

def po_lines(po):
    return sorted(po.get("items") or [], key=lambda i: (i.get("sort_order") or 0, str(i["id"])))


def po_key(po):
    """cerp-po-<id>-<hash of what ERPNext books>: a new hash = a new ERPNext PO (status is not content)."""
    content = {k: po.get(k) for k in ("po_number", "project_id", "vendor_contact_id", "currency_code", "issue_date",
                                      "delivery_date", "amount_subtotal", "tax_amount", "amount_total", "vat_mode",
                                      "vat_rate", "wht_type", "wht_rate", "payment_terms")}
    content["items"] = [[i.get(k) for k in ("description", "quantity", "unit", "unit_rate", "amount", "cost_category")]
                        for i in po_lines(po)]
    h = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return f"cerp-po-{po['id']}-{h}"


class Uoms:
    def __init__(self, erp):
        self.erp, self.known = erp, {"Nos"}

    def __call__(self, unit):
        u = (unit or "").strip()[:140] or "Nos"
        if u not in self.known:
            if not self.erp.get("UOM", u):
                try:
                    self.erp.insert("UOM", {"uom_name": u})
                    log.info("ERPNext UOM %s created", u)
                except RuntimeError as e:
                    if "Duplicate" not in str(e) and "409" not in str(e):
                        raise
            self.known.add(u)
        return u


def vat_rows(erp, mode, rate, tax_amount):
    account = env("CERP_VAT_ACCOUNT", "VAT - KG")
    if mode in ("exclusive", "inclusive"):
        r = num(rate) if rate not in (None, "") else 7.0
        return [{"charge_type": "On Net Total", "account_head": account, "rate": r,
                 "description": f"ภาษีมูลค่าเพิ่ม {rate_text(r)}%", "included_in_print_rate": int(mode == "inclusive"),
                 "category": "Total", "add_deduct_tax": "Add"}]
    if mode in (None, "", "none") and num(tax_amount) > 0:
        # no VAT mode: CERP keeps the caller's own tax amount, booked as it stands
        return [{"charge_type": "Actual", "account_head": account, "tax_amount": r2(tax_amount),
                 "description": "ภาษีมูลค่าเพิ่ม", "category": "Total", "add_deduct_tax": "Add"}]
    if mode not in (None, "", "none"):
        raise RuntimeError(f"unknown vat_mode {mode!r}")
    return []


def orders(erp, cerp, state, links):
    run = Runner(state)
    uom = Uoms(erp)
    by_me = state.data.setdefault("cancelled_by_bridge", [])
    pos = links.pos()
    booked = links.booked()

    def cancel_po(d, why):
        doc = erp.get("Purchase Order", d["name"])
        if not doc or doc["docstatus"] != 1:
            return
        if num(doc.get("per_received")) > 0 or num(doc.get("per_billed")) > 0:
            raise Wait(f"ERPNext PO {d['name']} should be cancelled ({why}) but already has receipts or invoices "
                       f"(received {num(doc.get('per_received')):g}%, billed {num(doc.get('per_billed')):g}%); "
                       "needs a person to decide")
        erp.cancel("Purchase Order", d["name"])
        by_me.append(d["name"])
        state.data["cancelled_by_bridge"] = by_me[-2000:]
        d["docstatus"] = 2
        log.info("ERPNext PO %s cancelled: %s", d["name"], why)

    def one(po):
        live = po["status"] in LIVE_PO
        want = po_key(po)
        docs = booked.get(po["id"], [])
        mine = lambda d: d["kg_idempotency_key"] == want or d["kg_idempotency_key"].startswith(want + "-")
        current = [d for d in docs if d["docstatus"] == 1 and mine(d)]
        stale = [d for d in docs if d["docstatus"] == 1 and not mine(d)]
        if not live:
            for d in stale + current:
                cancel_po(d, f"CERP PO {po['po_number']} is {po['status']}")
            return bool(stale or current)
        for d in stale:   # an older version (edited + re-approved): out first, so the money is never committed twice
            cancel_po(d, f"CERP PO {po['po_number']} was changed and approved again")
        if current:
            return bool(stale)
        what = f"PO {po['po_number']}"
        supplier = links.supplier(po.get("vendor_contact_id"), what, po.get("vendor_name") or "")
        project = links.project(po["project_id"], what)
        key = want
        gone = [d for d in docs if mine(d) and d["docstatus"] == 2]
        if gone:
            if not all(d["name"] in by_me for d in gone):
                raise Wait(f"ERPNext PO {gone[-1]['name']} for this version was cancelled by hand; needs a person")
            key = f"{want}-{len(gone) + 1}"   # the same content again after the bridge cancelled it: book anew
        for d in docs:
            if d["docstatus"] == 0:   # a draft left by an interrupted run: built again, never submitted as it stands
                erp.delete("Purchase Order", d["name"])
        date = po.get("issue_date") or today()
        schedule = max(po.get("delivery_date") or date, date)
        items = []
        for n, it in enumerate(po_lines(po), 1):
            items.append({"item_code": cost_item(it.get("cost_category")), "description": it["description"],
                          "qty": num(it["quantity"]), "uom": uom(it.get("unit")), "conversion_factor": 1,
                          "rate": num(it["unit_rate"]), "schedule_date": schedule, "project": project, "idx": n})
        if not items:
            raise Wait(f"CERP PO {po['po_number']} has no lines")
        terms = f"ConstructionERP {po['po_number']}"
        if po.get("payment_terms"):
            terms += f"\nเงื่อนไขการชำระ: {po['payment_terms']}"
        if po.get("wht_type") and num(po.get("wht_amount")):
            terms += f"\nหัก ณ ที่จ่าย {po.get('wht_rate')}% ({po['wht_type']}) = {po.get('wht_amount')} บาท (ตอนจ่าย)"
        doc = erp.insert("Purchase Order", {
            "company": erp.company, "supplier": supplier, "transaction_date": date, "schedule_date": schedule,
            "currency": po.get("currency_code") or "THB", "project": project, "kg_idempotency_key": key,
            "kg_cerp_po_number": po["po_number"], "terms": terms, "items": items, "ignore_pricing_rule": 1,
            "disable_rounded_total": 1, "taxes": vat_rows(erp, po.get("vat_mode"), po.get("vat_rate"), po.get("tax_amount"))})
        if not same(doc["grand_total"], po["amount_total"]):
            erp.delete("Purchase Order", doc["name"])
            raise RuntimeError(f"ERPNext total {doc['grand_total']} differs from CERP total {po['amount_total']}; not booked")
        erp.submit("Purchase Order", doc["name"])
        booked.setdefault(po["id"], []).append({"name": doc["name"], "docstatus": 1, "kg_idempotency_key": key,
                                                "per_received": 0, "per_billed": 0})
        log.info("CERP PO %s (%s) -> ERPNext PO %s, %s %s, supplier %s, project %s", po["po_number"], po["status"],
                 doc["name"], po["amount_total"], doc.get("currency"), supplier, project)
        return True

    for po in pos.values():
        run(f"po:{po['id']}", f"PO {po['po_number']}", lambda po=po: one(po))
    return run.summary(f"orders ({len(pos)} CERP POs)")


# ---------------------------------------------------------------- receipts: CERP goods receipts -> Purchase Receipt

def receipts(erp, cerp, state, links):
    run = Runner(state)
    have = {}
    for d in erp.by_key("Purchase Receipt", "cerp-receipt-"):
        have.setdefault(d["kg_idempotency_key"], []).append(d)
    grs = []
    for p in links.cerp_projects:
        grs += cerp.pages(f"/procurement/goods-receipts/?project_id={p['id']}")

    def one(gr):
        key = f"cerp-receipt-{gr['id']}"
        docs = have.get(key, [])
        if any(d["docstatus"] == 1 for d in docs):
            return False
        if docs and all(d["docstatus"] == 2 for d in docs):
            raise Wait(f"Purchase Receipt {docs[-1]['name']} for it was cancelled in ERPNext; needs a person")
        ref = gr.get("delivery_note_number") or f"GR-{gr['id'][:8]}"
        not_future(gr.get("receipt_date"), f"goods receipt {ref}")
        po, erp_po = links.current_po(gr["po_id"], f"goods receipt {ref}")
        line = {it["id"]: n for n, it in enumerate(po_lines(po), 1)}
        po_doc = erp.get("Purchase Order", erp_po)
        row_of = {r["idx"]: r["name"] for r in po_doc["items"]}
        accepted, notes = {}, []
        for it in gr.get("items") or []:
            n = line.get(it.get("po_item_id"))
            if n is None or n not in row_of:
                raise RuntimeError(f"receipt line for CERP PO item {it.get('po_item_id')} has no row in ERPNext PO {erp_po}")
            q = num(it.get("quantity_received")) - num(it.get("quantity_rejected"))
            if q > 0:
                accepted[row_of[n]] = accepted.get(row_of[n], 0) + q
            if num(it.get("quantity_rejected")) > 0:
                notes.append(f"line {n} rejected {it['quantity_rejected']}: {it.get('rejection_reason') or ''}")
        if not accepted:
            if state.once(f"empty:{key}"):
                log.info("goods receipt %s accepts nothing (all rejected or zero); nothing to book", ref)
            return False
        doc = erp.call("erpnext.buying.doctype.purchase_order.mapper.make_purchase_receipt", {"source_name": erp_po})
        rows = []
        for row in doc.get("items", []):
            q = accepted.get(row.get("purchase_order_item"))
            if q:
                row.update({"qty": q, "received_qty": q, "rejected_qty": 0, "stock_qty": q * num(row.get("conversion_factor") or 1)})
                rows.append(row)
        if len(rows) != len(accepted):
            raise Wait(f"ERPNext PO {erp_po} has nothing left to receive on some received lines; needs a person")
        doc.update({"items": rows, "posting_date": gr["receipt_date"], "set_posting_time": 1,
                    "supplier_delivery_note": gr.get("delivery_note_number") or "", "kg_idempotency_key": key,
                    "remarks": "\n".join(filter(None, [f"ConstructionERP goods receipt {ref} ({po['po_number']})",
                                                       *notes, gr.get("notes") or ""]))})
        for d in docs:                 # a draft from an interrupted run: built again
            erp.delete("Purchase Receipt", d["name"])
        made = erp.insert("Purchase Receipt", clean(doc))
        erp.submit("Purchase Receipt", made["name"])
        log.info("CERP goods receipt %s (%s) -> ERPNext Purchase Receipt %s against %s", ref, po["po_number"],
                 made["name"], erp_po)
        return True

    for gr in grs:
        if gr.get("status") == "confirmed":
            run(f"receipt:{gr['id']}", f"goods receipt {gr.get('delivery_note_number') or gr['id'][:8]}",
                lambda gr=gr: one(gr))
    return run.summary(f"receipts ({len(grs)} CERP goods receipts)")


# ---------------------------------------------------------------- invoices: CERP payables -> Purchase Invoice / Debit Note

def invoices(erp, cerp, state, links):
    run = Runner(state)
    uom = Uoms(erp)
    have = {}
    for d in erp.by_key("Purchase Invoice", "cerp-", ["grand_total", "outstanding_amount", "is_return"]):
        have.setdefault(d["kg_idempotency_key"], []).append(d)
    invs = cerp.pages("/finance/invoices/?direction=payable")

    def free_line(line, project):
        return {"item_code": cost_item(line.get("cost_category")), "description": line["description"],
                "qty": num(line["quantity"]), "uom": uom(line.get("unit")), "conversion_factor": 1,
                "rate": num(line["unit_rate"]), "project": project}

    def submit_checked(doc, total, label):
        made = erp.insert("Purchase Invoice", clean(doc))
        if not same(made["grand_total"], total):
            # Accounts User may not delete: the draft is set aside (key renamed) for a person, never submitted
            erp.update("Purchase Invoice", made["name"], {"kg_idempotency_key": doc["kg_idempotency_key"] + ":mismatch"})
            raise RuntimeError(f"ERPNext total {made['grand_total']} differs from CERP {total}; draft {made['name']} "
                               "set aside (kg_idempotency_key ...:mismatch) for a person to delete")
        erp.submit("Purchase Invoice", made["name"])
        log.info("%s -> ERPNext %s %s (%s)", label, "Debit Note" if doc.get("is_return") else "Purchase Invoice",
                 made["name"], made["grand_total"])
        return made["name"]

    def booked(key):
        docs = have.get(key, [])
        sub = [d for d in docs if d["docstatus"] == 1]
        if sub:
            return sub[0]
        if docs and docs[-1]["docstatus"] == 2:
            raise Wait(f"{docs[-1]['name']} for it was cancelled in ERPNext; needs a person")
        if docs:   # draft from an interrupted run, figures checked when it was made: submit it now
            d = erp.get("Purchase Invoice", docs[-1]["name"])
            return {"name": d["name"], "draft": d}
        return None

    def invoice(inv):
        key = f"cerp-invoice-{inv['id']}"
        label = f"CERP invoice {inv['invoice_number']}"
        b = booked(key)
        if b and b.get("draft"):
            if not same(b["draft"]["grand_total"], inv["amount_total"]):
                raise Wait(f"draft {b['name']} differs from CERP; needs a person")
            erp.submit("Purchase Invoice", b["name"])
            return True
        if b:
            return False
        what = f"invoice {inv['invoice_number']}"
        supplier = links.supplier(inv.get("contact_id"), what, inv.get("counterparty_name") or "")
        project = links.project(inv["project_id"], what)
        not_future(inv.get("invoice_date"), what)
        lines = sorted(inv.get("line_items") or [], key=lambda i: (i.get("sort_order") or 0, str(i["id"])))
        if inv.get("purchase_order_id"):
            po, erp_po = links.current_po(inv["purchase_order_id"], what)
            doc = erp.call("erpnext.buying.doctype.purchase_order.mapper.make_purchase_invoice", {"source_name": erp_po})
            pool, items = list(doc.get("items", [])), []
            for line in lines:   # bill each line against the PO row with the same text and rate
                row = next((r for r in pool if r.get("description") == line["description"]
                            and abs(num(r.get("rate")) - num(line["unit_rate"])) < 0.005), None)
                if row:
                    pool.remove(row)
                    row["qty"] = num(line["quantity"])
                    items.append(row)
                else:
                    items.append(free_line(line, project))
            doc["items"] = items
            if supplier != doc.get("supplier"):
                raise Wait(f"invoice supplier {supplier} differs from PO {erp_po} supplier {doc.get('supplier')}")
        else:
            doc = {"company": erp.company, "supplier": supplier, "currency": inv.get("currency_code") or "THB",
                   "items": [free_line(line, project) for line in lines],
                   "taxes": vat_rows(erp, None, None, inv.get("tax_amount"))}
        if not doc["items"]:
            raise Wait("the invoice has no lines")
        doc.pop("payment_schedule", None)
        doc.update({"posting_date": inv["invoice_date"], "set_posting_time": 1, "bill_no": inv["invoice_number"],
                    "bill_date": inv["invoice_date"], "project": project, "kg_idempotency_key": key,
                    "kg_cerp_invoice_number": inv["invoice_number"], "disable_rounded_total": 1, "update_stock": 0,
                    "remarks": f"ConstructionERP invoice {inv['invoice_number']}"})
        if inv.get("due_date") and inv["due_date"] >= inv["invoice_date"]:
            doc["due_date"] = inv["due_date"]
        else:
            doc.pop("due_date", None)
        if num(inv.get("retention_amount")) > 0:
            doc["kg_retention_amount"] = r2(inv["retention_amount"])
            doc["remarks"] += (f"\nเงินประกันผลงาน {money(inv['retention_amount'])} บาท: หักไว้ตอนจ่าย "
                               "ค้างอยู่ในใบนี้จนกว่าจะคืน")
        name = submit_checked(doc, inv["amount_total"], label)
        have[key] = [{"name": name, "docstatus": 1, "kg_idempotency_key": key}]
        return True

    def credit_note(inv):
        key = f"cerp-credit_note-{inv['id']}"
        b = booked(key)
        if b and not b.get("draft"):
            return False
        pi = booked(f"cerp-invoice-{inv['id']}")
        if not pi or pi.get("draft"):
            raise Wait("its Purchase Invoice is not booked yet")
        if b and b.get("draft"):
            erp.submit("Purchase Invoice", b["name"])
            return True
        doc = erp.call("erpnext.accounts.doctype.purchase_invoice.mapper.make_debit_note", {"source_name": pi["name"]})
        date = str(inv.get("updated_at") or today())[:10]
        doc.pop("payment_schedule", None)
        doc.pop("due_date", None)
        doc.update({"posting_date": date, "set_posting_time": 1, "bill_no": f"CN {inv['invoice_number']}",
                    "bill_date": date, "update_outstanding_for_self": 0, "kg_idempotency_key": key,
                    "kg_cerp_invoice_number": inv["invoice_number"], "kg_retention_amount": 0,
                    "remarks": f"ConstructionERP credit note for invoice {inv['invoice_number']}"})
        submit_checked(doc, -abs(num(inv["amount_total"])), f"CERP credit note {inv['invoice_number']}")
        return True

    def withdrawn(inv):
        """An invoice booked earlier and now cancelled (or reopened) in CERP: cancel the PI if nothing settled it."""
        b = have.get(f"cerp-invoice-{inv['id']}", [])
        sub = [d for d in b if d["docstatus"] == 1]
        if not sub:
            return False
        d = erp.get("Purchase Invoice", sub[0]["name"])
        if not same(d["outstanding_amount"], d["grand_total"]):
            raise Wait(f"CERP invoice is {inv['status']} but Purchase Invoice {d['name']} is already (partly) paid; "
                       "needs a person")
        erp.cancel("Purchase Invoice", d["name"])
        sub[0]["docstatus"] = 2
        log.info("ERPNext Purchase Invoice %s cancelled: CERP invoice %s is %s", d["name"], inv["invoice_number"],
                 inv["status"])
        return True

    for inv in invs:
        label = f"invoice {inv['invoice_number']}"
        if inv["status"] in LIVE_INVOICE:
            run(f"invoice:{inv['id']}", label, lambda inv=inv: invoice(inv))
            if inv["status"] == "credit_note_issued":
                run(f"credit_note:{inv['id']}", f"credit note {inv['invoice_number']}", lambda inv=inv: credit_note(inv))
        else:
            run(f"invoice:{inv['id']}", label, lambda inv=inv: withdrawn(inv))
    return run.summary(f"invoices ({len(invs)} CERP payables)")


# ---------------------------------------------------------------- payments: ERPNext Payment Entries -> CERP

def idem(pe, pi, suffix=""):
    k = f"erpnext:{pe}:{pi}{suffix}"
    return k if len(k) <= 64 else "erpnext:" + hashlib.sha1(k.encode()).hexdigest() + suffix[:8]


def payments(erp, cerp, state):
    run = Runner(state)
    seen = state.data.setdefault("payment_entries", {})       # PE name -> docstatus already handled
    wht_account = env("CERP_WHT_ACCOUNT", "ภาษีหัก ณ ที่จ่ายค้างจ่าย - KG")
    pis = {d["name"]: d["kg_idempotency_key"][len("cerp-invoice-"):]
           for d in erp.list("Purchase Invoice", ["name", "kg_idempotency_key"],
                             [["kg_idempotency_key", "like", "cerp-invoice-%"], ["docstatus", "=", 1]])}
    pes = erp.list("Payment Entry", ["name", "docstatus"],
                   [["payment_type", "=", "Pay"], ["party_type", "=", "Supplier"], ["company", "=", erp.company],
                    ["docstatus", "in", [1, 2]]])
    cache = {}

    def cerp_invoice(inv_id):
        if inv_id not in cache:
            cache[inv_id] = (cerp.call("GET", f"/finance/{inv_id}"),
                             cerp.pages(f"/finance/payments/?invoice_id={inv_id}"))
        return cache[inv_id]

    def mark_paid(pi, inv_id):
        """The invoice is settled in ERPNext (outstanding 0): mark it paid in CERP too."""
        inv, _ = cerp_invoice(inv_id)
        d = erp.get("Purchase Invoice", pi)
        if d and same(d["outstanding_amount"], 0) and inv["status"] in ("approved", "sent"):
            cerp.call("POST", f"/finance/{inv_id}/pay/")
            inv["status"] = "paid"
            log.info("CERP invoice %s marked paid (ERPNext %s outstanding 0)", inv["invoice_number"], pi)
            return True
        return False

    def one(pe_name):
        pe = erp.get("Payment Entry", pe_name)
        refs = [r for r in pe.get("references", []) if r.get("reference_doctype") == "Purchase Invoice"
                and r.get("reference_name") in pis and num(r.get("allocated_amount")) > 0]
        if not refs:
            seen[pe_name] = pe["docstatus"]
            return False
        total_alloc = sum(num(r["allocated_amount"]) for r in pe.get("references", [])) or 1
        wht_total = -sum(num(d.get("amount")) for d in pe.get("deductions", []) if d.get("account") == wht_account)
        held_total = num(pe.get("kg_retention_held"))
        changed = False
        for r in refs:
            pi, inv_id = r["reference_name"], pis[r["reference_name"]]
            inv, paid = cerp_invoice(inv_id)
            share = num(r["allocated_amount"]) / total_alloc
            wht, held = r2(abs(wht_total) * share), r2(held_total * share)
            cash = r2(num(r["allocated_amount"]) - wht)
            key = idem(pe_name, pi)
            sent = next((p for p in paid if p.get("idempotency_key") == key), None)
            if pe["docstatus"] == 2:
                if not sent:
                    continue   # cancelled before it was ever sent
                rkey = idem(pe_name, pi, ":cancel")
                if any(p.get("idempotency_key") == rkey for p in paid):
                    continue
                if num(sent.get("wht_amount")) > 0 or num(sent.get("withholding_amount")) > 0:
                    raise Wait(f"Payment Entry {pe_name} was cancelled in ERPNext after CERP recorded it with WHT "
                               f"{sent.get('wht_amount')} / retention {sent.get('withholding_amount')}; a CERP refund "
                               "cannot carry those, so a person must reverse payment "
                               f"{sent['id']} on invoice {inv['invoice_number']} in ConstructionERP")
                p = cerp.call("POST", "/finance/payments/", {
                    "invoice_id": inv_id, "payment_date": today(), "amount": money(sent["amount"]), "is_refund": True,
                    "currency_code": inv.get("currency_code") or "", "reference": f"{pe_name} cancelled",
                    "idempotency_key": rkey, "metadata": {"source": "erpnext", "payment_entry": pe_name,
                                                          "reverses": sent["id"]}})
                paid.append(p)
                log.info("ERPNext Payment Entry %s cancelled -> CERP refund %s on invoice %s", pe_name,
                         money(sent["amount"]), inv["invoice_number"])
                if inv["status"] == "paid" and state.once(f"paidrefund:{pe_name}:{pi}"):
                    log.warning("CERP invoice %s stays 'paid' (CERP cannot reopen a paid invoice); check it by hand",
                                inv["invoice_number"])
                changed = True
                continue
            if not sent:
                settled = sum((-1 if p.get("is_refund") else 1) * (num(p.get("amount")) + num(p.get("withholding_amount"))
                              + num(p.get("wht_amount"))) for p in paid)
                left = r2(num(inv["amount_total"]) - settled)
                if left <= 0.005:
                    # retention released (or an extra payment): CERP already counts retention held as settled and
                    # has no "retention paid back" transaction, so nothing is recorded there
                    if state.once(f"nothingleft:{key}"):
                        log.info("Payment Entry %s pays %s on %s, but CERP invoice %s has nothing left to settle "
                                 "(retention release or overpayment); nothing recorded in CERP", pe_name,
                                 money(r["allocated_amount"]), pi, inv["invoice_number"])
                elif cash + wht + held > left + 0.01:
                    raise Wait(f"Payment Entry {pe_name} settles {money(cash + wht + held)} on {pi} but CERP invoice "
                               f"{inv['invoice_number']} has only {money(left)} left; needs a person")
                else:
                    if wht > 0 and not pe.get("kg_wht_type"):
                        raise RuntimeError(f"Payment Entry {pe_name} deducts WHT {money(wht)} but has no kg_wht_type")
                    body = {"payment_date": str(pe["posting_date"]), "amount": money(cash),
                            "withholding_amount": money(held), "currency_code": inv.get("currency_code") or "",
                            "reference": pe_name, "idempotency_key": key,
                            "metadata": {"source": "erpnext", "payment_entry": pe_name, "purchase_invoice": pi}}
                    if wht > 0:
                        body.update({"wht_type": pe["kg_wht_type"], "wht_amount": money(wht),
                                     "wht_rate": rate_text(pe.get("kg_wht_rate")) if pe.get("kg_wht_rate") else None,
                                     "wht_certificate_no": pe.get("kg_wht_certificate_no") or None})
                    p = cerp.call("POST", f"/finance/invoices/{inv_id}/record-payment/", body)
                    paid.append(p)
                    log.info("ERPNext Payment Entry %s -> CERP payment on invoice %s: cash %s, WHT %s, retention held %s",
                             pe_name, inv["invoice_number"], money(cash), money(wht), money(held))
                    changed = True
            changed = mark_paid(pi, inv_id) or changed
        seen[pe_name] = pe["docstatus"]
        return changed

    for pe in pes:
        if seen.get(pe["name"]) != pe["docstatus"]:
            run(f"payment:{pe['name']}:{pe['docstatus']}", f"Payment Entry {pe['name']}",
                lambda n=pe["name"]: one(n))
    return run.summary(f"payments ({len(pes)} ERPNext Payment Entries)")


# ---------------------------------------------------------------- main

COMMANDS = ("suppliers", "orders", "receipts", "invoices", "payments", "all")


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in COMMANDS:
        sys.exit(__doc__)
    path = os.path.expanduser(env("CERP_BRIDGE_STATE", "~/.local/state/kgarden/cerp-bridge-state.json"))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    state = State(path)
    erp, cerp = Erp(), Cerp()
    errors = 0
    try:
        if cmd in ("suppliers", "all"):
            errors += suppliers(erp, cerp, state)
        if cmd in ("orders", "receipts", "invoices", "all"):
            links = Links(erp, cerp)
            if cmd in ("orders", "all"):
                errors += orders(erp, cerp, state, links)
            if cmd in ("receipts", "all"):
                errors += receipts(erp, cerp, state, links)
            if cmd in ("invoices", "all"):
                links.booked(refresh=True)
                errors += invoices(erp, cerp, state, links)
        if cmd in ("payments", "all"):
            errors += payments(erp, cerp, state)
    finally:
        state.save()
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
