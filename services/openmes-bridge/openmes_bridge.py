#!/usr/bin/env python3
"""K Garden production bridge: ERPNext -> OpenMES (master data, work orders) and OpenMES -> OpenBoxes (stock).

Production runs in OpenMES (decided 2026-11-30, replacing Carbon). ERPNext owns items, BOMs and Work Orders;
OpenBoxes owns stock; services/openboxes-bridge mirrors OpenBoxes into ERPNext.

  python3 openmes_bridge.py masterdata   ERPNext items + default BOMs -> OpenMES products / materials / recipes
  python3 openmes_bridge.py orders       open ERPNext Work Orders -> OpenMES; stopped / cancelled ones cancelled
                                         (results also closes ERPNext Work Orders OpenMES finished, see close_finished)
  python3 openmes_bridge.py results      what OpenMES made and used -> OpenBoxes (consumption + receipt), then stock
  python3 openmes_bridge.py stock        OpenBoxes on-hand at the line depots -> OpenMES material stock (so its
                                         "not enough material" warning tells the truth)
  python3 openmes_bridge.py once | run   all three, once / every OPENMES_BRIDGE_INTERVAL_SECS

Results are posted as DIFFERENCES against what OpenBoxes already holds for the order, read back from
OpenBoxes itself (transactions referenced openmes-<order>-...), so a lost state file never posts twice:
  * more good units  -> RECEIPT openmes-<order>-p<total good>, and the materials used since the last post as
                        CONSUMPTION <same>-use: the OpenBoxes bridge makes the pair ONE ERPNext Manufacture,
                        so the goods carry the material cost (scrap included);
                        no materials -> RECEIPT <ref>-only (a plain Material Receipt);
  * materials used but no more good units (scrap) -> CONSUMPTION openmes-<order>-u<digest>-scrap (Material Issue).
  * fewer good units (scrap reported after the batch was finished, OpenMES patch 0009) -> CONSUMPTION of the
                        finished goods openmes-<order>-p<total good>r<total written off>-scrap (Material Issue);
                        later receipts carry r<total written off> too, so no reference comes back.

Settings (environment):
  ERPNEXT_URL, ERPNEXT_API_KEY, ERPNEXT_API_SECRET, ERPNEXT_COMPANY
  OPENMES_URL, OPENMES_API_KEY (an omk_ ERP key: erp:orders:import, erp:production:read, erp:masterdata:write/read)
  OPENBOXES_URL, OPENBOXES_USERNAME, OPENBOXES_PASSWORD (an account in OpenBoxes' KG_LOCAL_LOGIN_USERS)
  OPENMES_LINES             "ERPNext warehouse=OpenMES line code;..." (the Work Order's target warehouse)
  OPENMES_MAKE_GROUPS       ERPNext item groups made (default "Products,Sub Assemblies")
  OPENMES_BUY_GROUPS        ERPNext item groups bought (default "Raw Material")
  OPENMES_BRIDGE_STATE      state file (default openmes-bridge-state.json)
  OPENMES_BRIDGE_SINCE      first run: orders changed after this time (ISO; default 7 days ago)
  OPENMES_BRIDGE_INTERVAL_SECS  (default 60)
"""

import datetime as dt
import hashlib
import http.cookiejar
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("openmes-bridge")

# ERPNext stock UOM -> (OpenMES unit, factor OpenMES unit -> OpenBoxes whole unit)
UNITS = {"Nos": ("pcs", 1), "Unit": ("pcs", 1), "Pcs": ("pcs", 1), "Sheet": ("pcs", 1), "Box": ("pcs", 1),
         "Kg": ("kg", 1000), "Gram": ("g", 1), "Litre": ("l", 1000), "Meter": ("m", 1)}
OB_FACTOR = {"kg": 1000, "l": 1000}   # OpenMES unit -> OpenBoxes g / ml


def env(name, default=None):
    v = os.environ.get(name, default)
    if v is None:
        sys.exit(f"missing setting {name}")
    return v


def pairs(text):
    out = {}
    for part in filter(None, (p.strip() for p in text.split(";"))):
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def groups(name, default):
    return [g.strip() for g in env(name, default).split(",") if g.strip()]


def http_json(method, url, body=None, headers=None, opener=None, timeout=60):
    h = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data, h, method=method)
    try:
        with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
            raw, st = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, st = e.read(), e.code
    try:
        return st, json.loads(raw) if raw else None
    except ValueError:
        return st, raw.decode("utf-8", "replace")[:300]


# ---------------------------------------------------------------- ERPNext (reads; closes finished Work Orders)

class Erp:
    def __init__(self):
        self.base = env("ERPNEXT_URL").rstrip("/")
        self.h = {"Authorization": f"token {env('ERPNEXT_API_KEY')}:{env('ERPNEXT_API_SECRET')}"}

    def list(self, doctype, fields, filters, limit=0):
        q = urllib.parse.urlencode({"fields": json.dumps(fields), "filters": json.dumps(filters), "limit_page_length": limit})
        st, r = http_json("GET", f"{self.base}/api/resource/{urllib.parse.quote(doctype)}?{q}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext {doctype}: {st} {str(r)[:200]}")
        return r["data"]

    def call(self, method, args):
        st, r = http_json("POST", f"{self.base}/api/method/{method}", args, headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext {method}: {st} {str(r)[:200]}")
        return r.get("message") if isinstance(r, dict) else r

    def doc(self, doctype, name):
        st, r = http_json("GET", f"{self.base}/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name, safe='')}", headers=self.h)
        if st != 200:
            raise RuntimeError(f"ERPNext {doctype} {name}: {st}")
        return r["data"]


# ---------------------------------------------------------------- OpenMES (ERP API key)

class Mes:
    def __init__(self):
        self.base = env("OPENMES_URL").rstrip("/") + "/api/v1/erp"
        self.h = {"X-Api-Key": env("OPENMES_API_KEY")}

    def call(self, method, path, body=None, ok=(200, 207)):
        st, r = http_json(method, self.base + path, body, self.h)
        if st not in ok:
            raise RuntimeError(f"OpenMES {method} {path}: {st} {str(r)[:300]}")
        return st, r

    def report(self, what, r):
        d = r.get("data", {}) if isinstance(r, dict) else {}
        for e in d.get("errors", []):
            log.warning("OpenMES %s row %s %s: %s", what, e.get("row"), e.get("field"), e.get("message"))
        for w in d.get("warnings", []):
            log.info("OpenMES %s row %s %s: %s", what, w.get("row"), w.get("field"), w.get("message"))
        return d

    def orders_since(self, since):
        """Orders changed since `since`, any status, with consumption and scrap (cursor-paginated)."""
        out, cursor = [], None
        while True:
            q = {"status": "all", "since": since, "include": "consumption,scrap", "limit": 100}
            if cursor:
                q["cursor"] = cursor
            st, r = self.call("GET", "/production/completions?" + urllib.parse.urlencode(q))
            out += r.get("data", [])
            cursor = (r.get("meta") or {}).get("next_cursor")
            if not cursor:
                return out


# ---------------------------------------------------------------- OpenBoxes

class OpenBoxes:
    def __init__(self):
        self.base = env("OPENBOXES_URL").rstrip("/")
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.signed_in = False
        self._products, self._codes, self._units, self._depots = {}, {}, {}, None

    def call(self, method, path, body=None):
        if not self.signed_in:
            st, _ = http_json("POST", self.base + "/api/login",
                              {"username": env("OPENBOXES_USERNAME"), "password": env("OPENBOXES_PASSWORD")}, opener=self.op)
            if st != 200:
                raise RuntimeError(f"OpenBoxes sign-in failed ({st})")
            self.signed_in = True
        st, r = http_json(method, self.base + path, body, opener=self.op)
        if st == 401:
            self.signed_in = False
            return self.call(method, path, body)
        return st, r

    def search(self, resource, prop, value, op="eq"):
        st, r = self.call("POST", f"/api/generic/{resource}/search",
                          {"searchAttributes": [{"property": prop, "operator": op, "value": value}]})
        return r.get("data", []) if st == 200 and isinstance(r, dict) else []

    def product_id(self, code):
        if code not in self._products:
            found = self.search("product", "productCode", code)
            self._products[code] = found[0]["id"] if found else None
            if found:
                self._codes[found[0]["id"]] = code
                self._units[code] = found[0].get("unitOfMeasure") or "EA"
        return self._products[code]

    def factor(self, code):
        """OpenMES quantity -> OpenBoxes whole units for a product counted in g / ml there (kg / l in OpenMES)."""
        self.product_id(code)
        return 1000 if (self._units.get(code) or "").lower() in ("g", "ml") else 1

    def product_code(self, pid):
        if pid not in self._codes:
            st, r = self.call("GET", f"/api/generic/product/{pid}")
            self._codes[pid] = (r.get("data") or {}).get("productCode") if st == 200 else None
        return self._codes[pid]

    def depot_id(self, name):
        if self._depots is None:
            st, r = self.call("GET", "/api/generic/location?max=500")
            self._depots = {l["name"]: l["id"] for l in r.get("data", [])}
        return self._depots.get(name)

    def change(self, depot_id, kind, reference, entries, when):
        body = {"transactionType": kind, "comment": reference, "transactionDate": when, "entries": entries}
        st, r = self.call("POST", f"/api/stockAdjustments?location.id={urllib.parse.quote(depot_id)}", body)
        if st != 200:
            raise RuntimeError(f"OpenBoxes refused {kind} {reference}: {r.get('errorMessage') if isinstance(r, dict) else r}")
        return r["data"]

    def posted(self, prefix):
        """What OpenBoxes holds under references starting with `prefix`: ({code: received}, {code: used}) in
        OpenBoxes units, from its own transactions (the truth, whatever this bridge's state says)."""
        received, used = {}, {}
        for t in self.search("transaction", "comment", prefix + "%", "like"):
            if not str(t.get("comment", "")).startswith(prefix):
                continue
            st, full = self.call("GET", f"/api/generic/transaction/{t['id']}")
            full = full.get("data", full) if isinstance(full, dict) else {}
            into = used if str(t.get("comment")).endswith(("-use", "-scrap")) else received
            for e in full.get("transactionEntries", []):
                st, entry = self.call("GET", f"/api/generic/transactionEntry/{e['id']}")
                entry = entry.get("data", entry) if isinstance(entry, dict) else {}
                code = self.product_code(entry["product"]["id"])
                into[code] = into.get(code, 0) + abs(entry.get("quantity") or 0)
        return received, used


# ---------------------------------------------------------------- state

class State:
    def __init__(self, path):
        self.path = path
        try:
            with open(path) as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        self.data.setdefault("failed", {})
        self.data.setdefault("noticed", [])   # things already reported once (not every round)

    def once(self, key):
        """True the first time `key` is seen: report it then, stay quiet after."""
        if key in self.data["noticed"]:
            return False
        self.data["noticed"] = (self.data["noticed"] + [key])[-2000:]
        return True

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- master data

def masterdata(erp, mes, state):
    make, buy = groups("OPENMES_MAKE_GROUPS", "Products,Sub Assemblies"), groups("OPENMES_BUY_GROUPS", "Raw Material")
    items = erp.list("Item", ["item_code", "item_name", "item_group", "stock_uom", "disabled"],
                     [["is_stock_item", "=", 1], ["item_group", "in", make + buy]])
    unit = lambda u: UNITS.get(u, (u, 1))[0]
    made = {i["item_code"] for i in items if i["item_group"] in make and not i["disabled"]}
    # BOMs: each made item's default, submitted, active ERPNext BOM (the one ERPNext costs with)
    recipes = []
    for b in erp.list("BOM", ["name", "item", "quantity"], [["is_default", "=", 1], ["is_active", "=", 1], ["docstatus", "=", 1]]):
        if b["item"] not in made:
            continue
        bom = erp.doc("BOM", b["name"])
        per = float(bom.get("quantity") or 1)
        recipes.append({"product_type_code": b["item"], "components": [
            {"material_code": r["item_code"], "quantity_per_unit": round(float(r["stock_qty"]) / per, 6)} for r in bom["items"]]})
    # a part made here and used in another BOM (sub-assembly) is a product AND a material (SEMI) in OpenMES
    components = {c["material_code"] for r in recipes for c in r["components"]}
    materials = [{"code": i["item_code"], "name": i["item_name"], "unit_of_measure": unit(i["stock_uom"]),
                  "category": "RAW" if i["item_group"] in buy else "SEMI"}
                 for i in items if not i["disabled"] and (i["item_group"] in buy or i["item_code"] in components)]
    products = [{"code": i["item_code"], "name": i["item_name"], "unit_of_measure": unit(i["stock_uom"])}
                for i in items if i["item_code"] in made]
    if materials:
        state.data["materials"] = sorted(m["code"] for m in materials)   # for `stock`: one at no depot counts 0
        d = mes.report("materials", mes.call("POST", "/materials/import", {"materials": materials})[1])
        log.info("materials: %s new, %s updated, %s errors", d.get("imported"), d.get("updated"), len(d.get("errors", [])))
    if products:
        d = mes.report("products", mes.call("POST", "/products/import", {
            "products": products, "create_default_template": True, "default_step_name": "ผลิต"})[1])
        log.info("products: %s new, %s updated, %s errors", d.get("imported"), d.get("updated"), len(d.get("errors", [])))
    if recipes:
        d = mes.report("BOMs", mes.call("POST", "/boms/import", {"mode": "replace", "recipes": recipes})[1])
        log.info("BOMs: %d sent, %s errors", len(recipes), len(d.get("errors", [])))


# ---------------------------------------------------------------- work orders

def orders(erp, mes, state):
    lines = pairs(env("OPENMES_LINES", ""))
    open_wo = erp.list("Work Order", ["name", "production_item", "qty", "fg_warehouse", "planned_end_date", "expected_delivery_date",
                                      "status", "description"],
                       [["docstatus", "=", 1], ["status", "in", ["Not Started", "In Process"]]])
    rows = []
    for w in open_wo:
        line = lines.get(w["fg_warehouse"] or "")
        if not line:
            if state.once(f"noline:{w['name']}"):
                log.warning("Work Order %s: no OpenMES line for warehouse %r (OPENMES_LINES); not sent", w["name"], w["fg_warehouse"])
            continue
        due = (w.get("expected_delivery_date") or w.get("planned_end_date") or "")[:10] or None
        rows.append({"order_no": w["name"], "line_code": line, "product_type_code": w["production_item"],
                     "planned_qty": float(w["qty"]), "due_date": due, "external_system": "erpnext", "external_ref": w["name"],
                     "extra_data": {"fg_warehouse": w["fg_warehouse"]}})
    if rows:
        d = mes.report("work orders", mes.call("POST", "/work-orders/import", {"strategy": "update_or_create", "orders": rows})[1])
        log.info("work orders: %d open in ERPNext, %s new, %s updated, %s errors", len(rows), d.get("imported"), d.get("updated"),
                 len(d.get("errors", [])))
    # stopped / closed / cancelled in ERPNext -> cancelled in OpenMES (a DONE or CANCELLED order is left as it is).
    # Each is sent once (state "ended": order -> ERPNext status sent): OpenMES allows 30 order calls a minute, and
    # sending every order ended in 30 days each round ran into that, which stopped the whole round (results too).
    sent = state.data.setdefault("ended", {})
    ended = erp.list("Work Order", ["name", "status", "docstatus"], [["status", "in", ["Stopped", "Closed", "Cancelled"]],
                                                                     ["modified", ">", iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30))]])
    for w in ended:
        if sent.get(w["name"]) == w["status"]:
            continue
        st, r = mes.call("POST", f"/work-orders/{urllib.parse.quote(w['name'], safe='')}/cancel?by=order_no", {},
                         ok=(200, 202, 404, 409, 422, 429))
        if st == 429:
            log.info("OpenMES busy (too many calls): the other ended Work Orders are sent next round")
            break
        # 200 cancelled, 202 in production: a change request waits for a manager, 404 not in OpenMES,
        # 409 already DONE / CANCELLED: settled. Anything else (refused for now) is tried again next round.
        if st in (200, 202, 404) or (st == 409 and isinstance(r, dict) and r.get("status") in ("DONE", "CANCELLED")):
            sent[w["name"]] = w["status"]
        if st == 200:
            log.info("work order %s cancelled in OpenMES (ERPNext: %s)", w["name"], w["status"])
        elif st == 202:
            log.info("work order %s is in production in OpenMES: cancellation waits for a manager (ERPNext: %s)", w["name"], w["status"])
    else:
        names = {w["name"] for w in ended}
        for no in [n for n in sent if n not in names]:
            sent.pop(no)   # older than 30 days: no longer listed


def close_finished(erp, state):
    """OpenMES finished an order (DONE) -> close the open ERPNext Work Order once ERPNext holds what was made.

    `results` notes every finished order it reads (state "closing": order -> quantity made); only those are
    looked at, so this costs one ERPNext read per finished order, nothing per open one. A Work Order made to
    plan completes by itself (its Manufacture entries are linked, see openboxes-bridge); one finished short of
    plan stays open in ERPNext until closed here. It waits while production is still on its way (OpenMES ->
    OpenBoxes -> ERPNext). Made over plan: its entries are not linked (ERPNext refuses more than planned), so
    it is closed straight away."""
    closed = 0
    closing = state.data.setdefault("closing", {})
    for no, made in list(closing.items()):
        try:
            w = erp.doc("Work Order", no)
        except RuntimeError:
            closing.pop(no)   # not an ERPNext Work Order (any more)
            continue
        if w.get("docstatus") != 1 or w.get("status") not in ("Not Started", "In Process"):
            closing.pop(no)   # completed by its linked entries, or closed / stopped by a person
            continue
        planned, have = float(w.get("qty") or 0), float(w.get("produced_qty") or 0)
        if made <= planned and have + 1e-9 < made:
            continue          # production still on its way to ERPNext
        erp.call("erpnext.manufacturing.doctype.work_order.work_order.close_work_order", {"work_order": no, "status": "Closed"})
        log.info("Work Order %s closed: finished in OpenMES (%s made of %s; ERPNext has %s)", no, made, planned, have)
        closing.pop(no)
        closed += 1
    return closed


# ---------------------------------------------------------------- results -> OpenBoxes

def depot_of(order):
    wh = ((order.get("extra_data") or {}).get("fg_warehouse") or "")
    return wh[:-5] if wh.endswith(" - KG") else wh   # OpenBoxes depot = ERPNext warehouse minus " - KG"


def ob_qty(qty, unit):
    n = float(qty) * OB_FACTOR.get(unit, 1)
    if abs(n - round(n)) > 1e-6:
        raise RuntimeError(f"{qty} {unit} is not a whole number of OpenBoxes units ({n})")
    return int(round(n))


def results(mes, ob, state):
    since = state.data.get("since") or env("OPENMES_BRIDGE_SINCE", iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)))
    started = dt.datetime.now(dt.timezone.utc)
    posted = waiting = 0
    for o in mes.orders_since(since):
        no = o["order_no"]
        if not (o.get("extra_data") or {}).get("fg_warehouse"):
            # made in OpenMES by hand, not from an ERPNext Work Order: no ERPNext warehouse, nothing to post
            if state.once(f"notfromerp:{no}"):
                log.info("order %s did not come from ERPNext (no fg_warehouse); its stock is not posted", no)
            continue
        if o.get("status") == "DONE":   # finished: close the ERPNext Work Order once its production is there
            state.data.setdefault("closing", {})[no] = float(o.get("produced_qty") or 0)
        f = state.data["failed"].get(no)
        if f and f.get("next", "") > iso(started):
            waiting += 1
            continue
        try:
            n = settle(o, ob)
            posted += n
            state.data["failed"].pop(no, None)
        except Exception as e:   # one order must not stop the others; retried with a growing pause
            f = state.data["failed"].setdefault(no, {"attempts": 0})
            f["attempts"] += 1
            f["error"] = str(e)[:300]
            f["next"] = iso(started + dt.timedelta(minutes=min(60, f["attempts"] ** 2)))
            waiting += 1
            log.warning("order %s not settled (attempt %d): %s", no, f["attempts"], e)
    # failed orders are read again next round; the cursor moves only when none waits (overlap 10 minutes)
    if not state.data["failed"]:
        state.data["since"] = iso(started - dt.timedelta(minutes=10))
    else:
        state.data.setdefault("since", since)
    return posted, waiting


def settle(o, ob):
    """Post the difference between what OpenMES says the order made / used and what OpenBoxes holds for it."""
    no, code = o["order_no"], o["product_type_code"]
    made = float(o.get("produced_qty") or 0)
    used = {}
    for c in o.get("consumption") or []:
        used[c["material_code"]] = (float(c.get("consumed_qty") or 0) + float(c.get("scrap_qty") or 0)
                                    - float(c.get("returned_qty") or 0), c.get("unit_of_measure") or "pcs")
    if made <= 0 and not any(q for q, _ in used.values()):
        return 0
    depot = depot_of(o)
    depot_id = ob.depot_id(depot)
    if not depot_id:
        raise RuntimeError(f"OpenBoxes has no depot {depot!r} (from the order's fg_warehouse)")
    prefix = f"openmes-{no}-"
    have_in, have_used = ob.posted(prefix)
    fg_factor = ob.factor(code)
    fg_total = ob_qty(made * fg_factor, "pcs")
    taken_back = have_used.get(code, 0)   # good units written off later (scrap reported after Done)
    d_made = fg_total - (have_in.get(code, 0) - taken_back)
    d_used = {}
    for m, (q, u) in used.items():
        d = ob_qty(q, u) - have_used.get(m, 0)
        if d > 0:
            d_used[m] = d
    when = iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30))
    entries = lambda d: [{"productId": pid_or_fail(ob, c), "quantity": q} for c, q in sorted(d.items())]
    # after a write-off the receipt references carry how much was written off (r<n>): openmes-<order>-p<n>
    # alone could come back (3 made, 1 written off, 1 more made = 3 again) and pair with the old -use
    rev = f"r{taken_back}" if taken_back else ""
    n = 0
    if d_made < 0:   # OpenMES lowered the good quantity (scrap reported after Done): write the goods off
        ref = f"openmes-{no}-p{fg_total}r{taken_back - d_made}-scrap"
        ob.change(depot_id, "CONSUMPTION", ref, entries({code: -d_made}), when)
        log.info("order %s: %s %s written off, scrapped after it was made, at %s (%s)", no, -d_made, code, depot, ref)
        n = 1
    if d_made > 0:
        ref = f"openmes-{no}-p{fg_total}{rev}"
        if d_used:   # materials first: the ERPNext mirror needs both halves of the Manufacture
            ob.change(depot_id, "CONSUMPTION", ref + "-use", entries(d_used), when)
        ob.change(depot_id, "RECEIPT", ref if d_used else ref + "-only", entries({code: d_made}), when)
        log.info("order %s: +%s %s%s at %s (%s)", no, d_made, code, " with materials " + ", ".join(f"{q} {m}" for m, q in sorted(d_used.items())) if d_used else "", depot, ref)
        n = 1
    elif d_used:   # materials used, no more good units: scrap (also with a write-off: the goods are not made)
        digest = hashlib.sha1(json.dumps(sorted((m, ob_qty(q, u)) for m, (q, u) in used.items())).encode()).hexdigest()[:10]
        ref = f"openmes-{no}-u{digest}-scrap"
        ob.change(depot_id, "CONSUMPTION", ref, entries(d_used), when)
        log.info("order %s: scrap used %s at %s (%s)", no, ", ".join(f"{q} {m}" for m, q in sorted(d_used.items())), depot, ref)
        n = 1
    return n


def stock(mes, ob, state):
    """OpenBoxes on-hand at the production lines' depots -> OpenMES material stock (stock_quantity).

    OpenBoxes holds the stock; OpenMES only checks an order's BOM against its own material stock, which nothing
    else fills, so every order showed "not enough material". Sent every round for the materials `masterdata`
    sent (nothing else, so nothing is created; an unchanged value writes nothing), so the count OpenMES lowers itself when a
    batch consumes is set back to the truth once the bridge has posted that use to OpenBoxes. OpenMES keeps its
    own reservations for running batches on top. A material at none of the depots counts 0."""
    depots = {ob.depot_id(depot_of({"extra_data": {"fg_warehouse": wh}})) for wh in pairs(env("OPENMES_LINES", ""))} - {None}
    if not depots:
        return 0
    st, d = ob.call("GET", "/api/generic/productAvailability?max=100000")
    if st != 200:
        raise RuntimeError(f"OpenBoxes stock not read: {st}")
    on_hand = {c: 0 for c in state.data.get("materials", [])}
    for r in d.get("data", []):
        if (r.get("location") or {}).get("id") in depots and r.get("productCode") in on_hand:
            on_hand[r["productCode"]] = on_hand.get(r["productCode"], 0) + (r.get("quantityOnHand") or 0)
    factors = state.data.setdefault("ob_factor", {})
    rows = []
    for code, q in sorted(on_hand.items()):
        if code not in factors:
            factors[code] = ob.factor(code)
        rows.append({"code": code, "stock_quantity": round(q / factors[code], 3)})
    if not rows:
        return 0
    d = mes.report("stock", mes.call("POST", "/materials/import", {"materials": rows})[1])
    return d.get("updated") or 0


def pid_or_fail(ob, code):
    pid = ob.product_id(code)
    if not pid:
        raise RuntimeError(f"OpenBoxes has no product {code}")
    return pid


# ---------------------------------------------------------------- main

def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd not in ("masterdata", "orders", "results", "stock", "once", "run"):
        sys.exit(__doc__)
    state = State(env("OPENMES_BRIDGE_STATE", "openmes-bridge-state.json"))

    def one_round():
        erp, mes = Erp(), Mes()
        if cmd in ("masterdata", "once", "run"):
            masterdata(erp, mes, state)
        if cmd in ("orders", "once", "run"):
            orders(erp, mes, state)
        ob = OpenBoxes()
        if cmd in ("results", "once", "run"):
            p, w = results(mes, ob, state)
            log.info("results: %d posted, %d waiting", p, w)
            c = close_finished(erp, state)
            if c:
                log.info("work orders closed: %d", c)
        if cmd in ("results", "stock", "once", "run"):
            log.info("stock: %d OpenMES materials sent", stock(mes, ob, state))
        state.save()

    if cmd == "run":
        while True:
            try:
                one_round()
            except (RuntimeError, OSError) as e:
                log.warning("round failed: %s", e)
            time.sleep(int(env("OPENMES_BRIDGE_INTERVAL_SECS", "60")))
    else:
        one_round()


if __name__ == "__main__":
    main()
