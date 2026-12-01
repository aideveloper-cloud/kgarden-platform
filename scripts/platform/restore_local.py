"""Undo setup_local.py and remove the test data from the LOCAL ERPNext. Run with the bench's Python from sites/:

    cd ~/frappe-bench/sites && ../env/bin/python -I ~/Desktop/kgarden-platform/scripts/platform/restore_local.py

Removes: the test people, Stock Entries and Purchase Receipts the bridges posted (kg_idempotency_key openboxes-txn-*;
newest first), Purchase Orders of the purchasing test (remarks "openboxes-bridge (test"),
Work Orders described "openmes-bridge (test", KPI snapshots; puts back the Social Login Key, KG App addresses and
site config saved in ~/.local/state/kgarden/erpnext-before-tests.json.
"""

import json
import pathlib
import sys

import frappe

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))   # run with python -I
from setup_local import BACKUP, PEOPLE  # noqa: E402


def main():
    frappe.init(site="erp.localhost", sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    for name in frappe.get_all("Stock Entry", filters={"kg_idempotency_key": ["like", "openboxes-txn-%"]}, order_by="creation desc", pluck="name"):
        se = frappe.get_doc("Stock Entry", name)
        if se.docstatus == 1:
            se.cancel()
        frappe.delete_doc("Stock Entry", name, force=True, ignore_permissions=True)
        print("removed", name)
    for name in frappe.get_all("Purchase Receipt", filters={"kg_idempotency_key": ["like", "openboxes-txn-%"]}, order_by="creation desc", pluck="name"):
        pr = frappe.get_doc("Purchase Receipt", name)
        if pr.docstatus == 1:
            pr.cancel()
        frappe.delete_doc("Purchase Receipt", name, force=True, ignore_permissions=True)
        print("removed", name)
    for name in frappe.get_all("Purchase Order", filters={"remarks": ["like", "%openboxes-bridge (test%"]}, pluck="name"):
        po = frappe.get_doc("Purchase Order", name)
        if po.docstatus == 1:
            po.cancel()
        frappe.delete_doc("Purchase Order", name, force=True, ignore_permissions=True)
        print("removed", name)
    for name in frappe.get_all("Work Order", filters={"description": ["like", "%openmes-bridge (test%"]}, pluck="name"):
        wo = frappe.get_doc("Work Order", name)
        if wo.docstatus == 1:
            wo.cancel()
        frappe.delete_doc("Work Order", name, force=True, ignore_permissions=True)
        print("removed", name)
    for email, _, _ in PEOPLE:
        if frappe.db.exists("User", email):
            try:
                frappe.delete_doc("User", email, force=True, ignore_permissions=True)
                print("removed", email)
            except Exception as e:   # linked records: keep the user, switched off
                frappe.db.rollback()
                frappe.db.set_value("User", email, "enabled", 0)
                print("disabled", email, type(e).__name__)
    if frappe.db.table_exists("KG KPI Snapshot"):
        frappe.db.delete("KG KPI Snapshot")
    if BACKUP.exists():
        before = json.loads(BACKUP.read_text())
        key = frappe.get_doc("Social Login Key", "keycloak")
        sl = before["social_login"]
        key.base_url = sl["base_url"]
        if sl.get("secret"):
            key.client_secret = sl["secret"]
        key.enable_social_login = sl["enable"] or 0
        key.save()
        for app, url in before["kg_app_urls"].items():
            frappe.db.set_value("KG App", app, "base_url", url)
        from frappe.installer import update_site_config
        update_site_config("kg_openboxes", before["kg_openboxes"] if before["kg_openboxes"] else "None")
        BACKUP.unlink()
        print("settings restored")
    frappe.db.commit()


if __name__ == "__main__":
    main()
