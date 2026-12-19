"""mrp-bridge build() against invented ERPNext data. Run: python3 services/mrp-bridge/test_mrp_bridge.py"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mrp_bridge as mb  # noqa: E402


def data(**over):
    d = dict(
        items={
            "FG": {"item_name": "Finished", "stock_uom": "Nos", "valuation_rate": 100, "item_group": "FG",
                   "lead_time_days": 3, "is_stock_item": 1},
            "RM": {"item_name": "Raw", "stock_uom": "Kg", "valuation_rate": 5, "item_group": "RM",
                   "lead_time_days": 0, "is_stock_item": 1},
            "SVC": {"item_name": "Service", "stock_uom": "Nos", "valuation_rate": 0, "item_group": "S",
                    "lead_time_days": 0, "is_stock_item": 0},
        },
        bins=[{"item_code": "RM", "warehouse": "A", "actual_qty": 4}, {"item_code": "RM", "warehouse": "B", "actual_qty": 6}],
        boms=[{"name": "BOM-FG-1", "item": "FG", "quantity": 2, "is_default": 1},
              {"name": "BOM-FG-2", "item": "FG", "quantity": 1, "is_default": 0}],
        bom_items=[{"parent": "BOM-FG-1", "item_code": "RM", "stock_qty": 3},
                   {"parent": "BOM-FG-2", "item_code": "RM", "stock_qty": 2}],
        wos=[{"name": "WO-1", "production_item": "FG", "bom_no": "BOM-FG-1", "qty": 10, "produced_qty": 4,
              "status": "In Process", "planned_start_date": "2026-12-20 08:00:00.123", "planned_end_date": None,
              "expected_delivery_date": None},
             {"name": "WO-2", "production_item": "FG", "bom_no": "BOM-OLD", "qty": 1, "produced_qty": 0,
              "status": "Not Started", "planned_start_date": "2026-12-21", "planned_end_date": None,
              "expected_delivery_date": None},
             {"name": "WO-3", "production_item": "FG", "bom_no": "BOM-FG-2", "qty": 5, "produced_qty": 5,
              "status": "In Process", "planned_start_date": "2026-12-21", "planned_end_date": None,
              "expected_delivery_date": None}],
        po_head={"PO-1": {"name": "PO-1", "supplier": "Sup A", "transaction_date": "2026-12-01"},
                 "PO-2": {"name": "PO-2", "supplier": "Sup B", "transaction_date": "2026-12-05"}},
        po_lines=[{"parent": "PO-1", "idx": 1, "item_code": "RM", "stock_qty": 1000, "received_qty": 0.2,
                   "conversion_factor": 1000, "schedule_date": "2026-12-28", "rate": 5000, "creation": "x"},
                  {"parent": "PO-2", "idx": 1, "item_code": "RM", "stock_qty": 50, "received_qty": 0,
                   "conversion_factor": 1, "schedule_date": None, "rate": 6, "creation": "y"}],
        open_po={"PO-1"},
        sos={"SO-1": {"name": "SO-1", "customer": "Cust", "delivery_date": "2027-01-10"}},
        so_lines=[{"parent": "SO-1", "idx": 1, "item_code": "FG", "stock_qty": 8, "delivered_qty": 3,
                   "conversion_factor": 1, "delivery_date": None},
                  {"parent": "SO-1", "idx": 2, "item_code": "SVC", "stock_qty": 1, "delivered_qty": 0,
                   "conversion_factor": 1, "delivery_date": None}],
    )
    d.update(over)
    return d


class Build(unittest.TestCase):
    def setUp(self):
        self.rows, self.warn = mb.build(data(), "KG", default_lead=7)

    def by(self, model, key="name"):
        return {r[key]: r for r in self.rows[model]}

    def test_items_and_stock(self):
        self.assertEqual(set(self.by("item")), {"FG", "RM"})  # non-stock SVC left out
        self.assertEqual(self.by("buffer", "item")["RM"]["onhand"], 10)
        self.assertTrue(all(r["source"] == "erpnext" for m in self.rows.values() for r in m))

    def test_bom_operations(self):
        ops = self.by("operation")
        self.assertEqual(ops["BOM-FG-1"]["item"], "FG")
        self.assertNotIn("item", ops["BOM-FG-2"])  # only the default BOM is the way to make FG
        self.assertEqual(ops["BOM-FG-1"]["duration"], "3 00:00:00")
        mat = [(r["operation"], r["item"], r["quantity"]) for r in self.rows["operationmaterial"]]
        self.assertIn(("BOM-FG-1", "FG", 1), mat)
        self.assertIn(("BOM-FG-1", "RM", -1.5), mat)  # 3 per 2 made

    def test_work_orders(self):
        mos = self.by("manufacturingorder", "reference")
        self.assertEqual(set(mos), {"WO-1"})  # WO-2 unknown BOM, WO-3 done
        self.assertEqual(mos["WO-1"]["quantity"], 6)
        self.assertEqual(mos["WO-1"]["status"], "confirmed")
        self.assertEqual(mos["WO-1"]["startdate"], "2026-12-20 08:00:00")
        self.assertTrue(any("WO-2" in w for w in self.warn))

    def test_purchase(self):
        pos = self.by("purchaseorder", "reference")
        self.assertEqual(set(pos), {"PO-1/1"})  # PO-2 not open
        self.assertEqual(pos["PO-1/1"]["quantity"], 800)  # 1000 stock - 0.2 * 1000
        isup = self.by("itemsupplier", "item")["RM"]
        self.assertEqual(isup["supplier"], "Sup B")  # latest PO
        self.assertEqual(isup["cost"], 6)
        self.assertEqual(isup["leadtime"], "7 00:00:00")  # default when the item has none

    def test_sales(self):
        dem = self.by("demand")
        self.assertEqual(set(dem), {"SO-1/1"})
        self.assertEqual(dem["SO-1/1"]["quantity"], 5)
        self.assertEqual(dem["SO-1/1"]["due"], "2027-01-10 00:00:00")
        self.assertEqual([c["name"] for c in self.rows["customer"]], ["Cust"])


class Drafts(unittest.TestCase):
    WH = {"wo": {"BOM-FG-1": {"wip_warehouse": "WIP", "fg_warehouse": "FG WH", "source_warehouse": "RM WH"}},
          "buy": {"RM": "RM WH", "*": "RM WH"}}

    def build(self, mos=(), pos=()):
        return mb.wanted_drafts(list(mos), list(pos), "KG", "2026-12-19", {"Sup A"}, self.WH,
                                {"BOM-FG-1": "FG"})

    def test_work_orders_merge_per_bom_and_day(self):
        out, warn = self.build(mos=[
            {"operation": "BOM-FG-1", "quantity": "2", "startdate": "2026-12-20T00:00:00"},
            {"operation": "BOM-FG-1", "quantity": "3", "startdate": "2026-12-20T09:00:00"},
            {"operation": "BOM-FG-1", "quantity": "1", "startdate": "2026-12-01T00:00:00"},  # late -> today
            {"operation": "Other", "quantity": "1", "startdate": "2026-12-20"}])
        self.assertEqual(set(out), {"wo:BOM-FG-1:2026-12-20", "wo:BOM-FG-1:2026-12-19"})
        dt, wo = out["wo:BOM-FG-1:2026-12-20"]
        self.assertEqual((dt, wo["qty"], wo["production_item"], wo["use_multi_level_bom"]), ("Work Order", 5, "FG", 0))
        self.assertEqual((wo["wip_warehouse"], wo["fg_warehouse"]), ("WIP", "FG WH"))
        self.assertTrue(any("Other" in w for w in warn))

    def test_purchase_known_supplier_po_else_material_request(self):
        out, _ = self.build(pos=[
            {"item": "RM", "supplier": "Sup A", "quantity": "10", "enddate": "2026-12-28T00:00:00"},
            {"item": "RM2", "supplier": "Unknown supplier", "quantity": "4", "enddate": "2026-12-10T00:00:00"},
            {"item": "RM3", "supplier": "Not in ERPNext", "quantity": "1", "enddate": "2026-12-30"}])
        dt, po = out["po:Sup A"]
        self.assertEqual((dt, po["supplier"], len(po["items"]), po["schedule_date"]), ("Purchase Order", "Sup A", 1, "2026-12-28"))
        dt, mr = out["mr:purchase"]
        self.assertEqual((dt, mr["material_request_type"]), ("Material Request", "Purchase"))
        self.assertEqual([(i["item_code"], i["schedule_date"]) for i in mr["items"]],
                         [("RM2", "2026-12-19"), ("RM3", "2026-12-30")])
        self.assertEqual(mr["items"][0]["warehouse"], "RM WH")

    def test_signature_matches_erpnext_shape(self):
        _, mr = self.build(pos=[{"item": "RM2", "supplier": None, "quantity": "4", "enddate": "2026-12-20"}])[0]["mr:purchase"]
        cur = {"items": [{"item_code": "RM2", "qty": 4.0, "stock_qty": 4.0, "schedule_date": "2026-12-20"}]}
        self.assertEqual(mb.signature("Material Request", cur), mb.signature("Material Request", mr))


if __name__ == "__main__":
    unittest.main()
