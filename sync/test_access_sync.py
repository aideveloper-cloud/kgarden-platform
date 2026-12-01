import unittest

from access_sync import Person, attribute_diff, kc_attributes, people_from_erpnext, plan_keycloak

MANAGED = {"kg_source": ["erpnext"], "kg_superadmin": ["false"]}


class PeopleFromErpnext(unittest.TestCase):
    def test_reads_code_team_and_skips_bad_rows(self):
        rows = [
            {"name": "A@x.com", "kg_employee_code": "K1001", "kg_team": "ทีมคลัง", "enabled": 1, "first_name": "A"},
            {"name": "b@x.com", "kg_employee_code": "k1001", "kg_team": "ทีมคลัง", "enabled": 1},  # same code
            {"name": "c@x.com", "kg_employee_code": "bad code!", "kg_team": "ทีมคลัง", "enabled": 1},
            {"name": "d@x.com", "kg_employee_code": "K1004", "kg_team": "ทีมอื่น", "enabled": 1},
            {"name": "e@x.com", "kg_employee_code": None, "enabled": 1},             # no code: ignored
            {"name": "f@x.com", "kg_employee_code": "K1006", "enabled": 1},          # no team: ignored
        ]
        people, skipped = people_from_erpnext(rows)
        self.assertEqual([p.code for p in people], ["k1001"])
        self.assertEqual(people[0].email, "a@x.com")
        self.assertEqual(len(skipped), 3)


class PlanKeycloak(unittest.TestCase):
    def p(self, code, team="ทีมคลัง", enabled=True, email=None):
        return Person(code, email or f"{code}@x.com", "F", "L", enabled, team)

    def test_new_person_is_created_and_joins_team(self):
        plan = plan_keycloak([self.p("k1")], [], {})
        self.assertEqual([p.code for p in plan.create], ["k1"])
        self.assertEqual(plan.join, [("k1", "ทีมคลัง")])

    def test_team_change_moves_groups(self):
        kc = [{"id": "1", "username": "k1", "email": "k1@x.com", "firstName": "F", "lastName": "L",
               "enabled": True, "attributes": MANAGED}]
        plan = plan_keycloak([self.p("k1", team="ทีมผลิต")], kc, {"ทีมคลัง": {"k1"}})
        self.assertEqual(plan.join, [("k1", "ทีมผลิต")])
        self.assertEqual(plan.leave, [("k1", "ทีมคลัง")])
        self.assertEqual(plan.update, [])

    def test_disabled_in_erpnext_disables_and_changed_email_updates(self):
        kc = [{"id": "1", "username": "k1", "email": "old@x.com", "firstName": "F", "lastName": "L",
               "enabled": True, "attributes": MANAGED}]
        plan = plan_keycloak([self.p("k1", enabled=False)], kc, {"ทีมคลัง": {"k1"}})
        self.assertEqual(plan.update[0][2], {"email": "k1@x.com", "enabled": False})

    def test_gone_from_erpnext_is_disabled_only_if_managed(self):
        kc = [{"id": "1", "username": "k9", "enabled": True, "attributes": MANAGED},
              {"id": "2", "username": "t0001", "enabled": True, "attributes": {}}]
        plan = plan_keycloak([], kc, {})
        self.assertEqual(plan.disable, [("1", "k9")])

    def test_email_owned_by_another_account_is_skipped(self):
        kc = [{"id": "2", "username": "t0001", "email": "k1@x.com", "enabled": True, "attributes": {}}]
        plan = plan_keycloak([self.p("k1")], kc, {})
        self.assertEqual(plan.create, [])
        self.assertIn("t0001", plan.skipped[0][1])

    def test_hand_made_account_is_left_alone(self):
        kc = [{"id": "2", "username": "k1", "enabled": True, "attributes": {}}]
        plan = plan_keycloak([self.p("k1")], kc, {})
        self.assertEqual(plan.create, [])
        self.assertEqual(plan.join, [])
        self.assertEqual(plan.skipped[0][0], "k1")


class Attributes(unittest.TestCase):
    def test_role_scopes_and_refs_per_client(self):
        p = Person("k1", "k1@x.com", "F", "L", True, "ทีมก่อสร้าง", {
            "CERP": {"role": "purchaser", "scopes": ["PROJ-2", "PROJ-1"], "scope_doctype": "Project",
                     "scope_refs": {"PROJ-1": "uuid-1"}}})
        self.assertEqual(kc_attributes(p), {
            "kg_superadmin": ["false"], "kg_constructionerp_role": ["purchaser"],
            "kg_constructionerp_scopes": ["PROJ-1", "PROJ-2"], "kg_constructionerp_scope_doctype": ["Project"],
            "kg_constructionerp_scope_refs": ['{"PROJ-1": "uuid-1"}']})

    def test_no_role_yet_sends_no_role(self):
        p = Person("k1", "", "", "", True, "ทีมผลิต", {"OPENMES": {"role": None, "scopes": []}})
        self.assertEqual(kc_attributes(p), {"kg_superadmin": ["false"]})

    def test_diff_keeps_other_attributes_and_drops_stale_kg_ones(self):
        cur = {"kg_source": ["erpnext"], "locale": ["th"], "kg_openboxes_role": ["operator"], "kg_superadmin": ["false"]}
        self.assertEqual(attribute_diff(cur, {"kg_superadmin": ["false"]}),
                         {"kg_source": ["erpnext"], "locale": ["th"], "kg_superadmin": ["false"]})
        self.assertEqual(attribute_diff(cur, {"kg_openboxes_role": ["operator"], "kg_superadmin": ["false"]}), {})


if __name__ == "__main__":
    unittest.main()


class PlanCerpTest(__import__("unittest").TestCase):
    def person(self, code, team="ทีมก่อสร้าง", role="purchaser", enabled=True):
        from access_sync import Person
        return Person(code, f"{code}@example.com", "ก", "ข", enabled, team, {"CERP": {"role": role}} if role else {})

    def test_new_construction_person_gets_an_account_with_the_mapped_role(self):
        from access_sync import CERP_ROLES, plan_cerp
        create, update, skipped = plan_cerp([self.person("k1004")], {}, CERP_ROLES)
        self.assertEqual([(p.code, r) for p, r in create], [("k1004", "editor")])
        self.assertEqual((update, skipped), ([], []))

    def test_role_change_and_leaving_switch_the_account(self):
        from access_sync import CERP_ROLES, plan_cerp
        accounts = {"k1": {"id": "a1", "role": "editor", "is_active": True},
                    "k2": {"id": "a2", "role": "editor", "is_active": True},
                    "k3": {"id": "a3", "role": "viewer", "is_active": False}}
        people = [self.person("k1", role="project_manager"), self.person("k2", team="ทีมคลัง"), self.person("k3", role="viewer")]
        _, update, _ = plan_cerp(people, accounts, CERP_ROLES)
        self.assertEqual(update, [("a1", "k1", {"role": "manager"}), ("a2", "k2", {"is_active": False}),
                                  ("a3", "k3", {"is_active": True})])

    def test_no_role_is_reported_and_unknown_accounts_are_left_alone(self):
        from access_sync import CERP_ROLES, plan_cerp
        create, update, skipped = plan_cerp([self.person("k5", role=None)], {"kgsync": {"id": "s", "role": "admin", "is_active": True}}, CERP_ROLES)
        self.assertEqual((create, update), ([], []))
        self.assertEqual(skipped, [("k5", "no ConstructionERP role on the User form")])
