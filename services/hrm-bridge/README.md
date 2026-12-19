# hrm-bridge: KGF-HR → ERPNext Employee

Python 3, standard library only (like `cerp-bridge` and `site-bridge`). Added 2026-12-18 when the user asked for
KGF-HR's people in ERPNext "like the other modules". KGF-HR (Horilla, `poc/hrm`) **owns the employee
records**; ERPNext gets a copy for the rest of the platform (sales people, projects, accounting later).

```
KGF-HR /kgf/api/erpnext/employees/ (bearer token) ──employees──▶ ERPNext Department / Designation / Branch / Employee
```

| KGF-HR | ERPNext |
|---|---|
| id | `Employee.kg_hrm_id` (custom field from the kgarden app, unique, read only): how the bridge finds the person |
| badge id (employee code) | `employee_number` |
| first / last name, gender, date of birth, phone, email, marital status | `first_name`, `last_name`, `gender` (Male/Female/Other), `date_of_birth`, `cell_number`, `personal_email`, `marital_status` |
| company | `company` through `HRM_COMPANY_MAP` (`K Garden and Fence Co., Ltd.=K Garden`), else the same name; no ERPNext company → the people wait |
| department | `Department` "<name> - <company abbr>" under All Departments: found by name + company, made when missing |
| job position | `Designation`, made when missing |
| work location | `Branch`, made when missing |
| joining date, contract end date | `date_of_joining`, `contract_end_date` |
| active / inactive | status Active / **Left** (relieving date = contract end date, else today); never deleted |
| reporting manager | `reports_to`, in a second pass |

Not sent: tax / social security / passport / work permit numbers and bank details (they stay in KGF-HR's
restricted table; ERPNext's HR roles would see them), attendance, leave and overtime (ERPNext here has no HR
app; KGF-HR keeps them). `create_user_permission` is always 0 and `user_id` is left empty unless
`HRM_LINK_USERS=1`: saving an Employee with a user adds the Employee role to that User and saves it (ERPNext's
`employee.py`), so linking to the sign-in users is a separate decision. With it on, the user is the ERPNext
User whose `kg_employee_code` is the employee code.

A person needs gender, date of birth and joining date (ERPNext requires them); without one they wait and are
logged. People already inactive before their first sync are not made. A run that changes nothing writes nothing.
Exit status 1 when ERPNext refused something.

```bash
services/hrm-bridge/run_local.sh employees --dry-run   # dev Mac: ~/.config/kgarden/bridge.env
services/hrm-bridge/run_local.sh employees
python3 services/hrm-bridge/test_hrm_bridge.py        # tests (fake ERPNext and KGF-HR)
```

| Setting | Meaning |
|---|---|
| `ERPNEXT_URL` | ERPNext |
| `HRM_ERPNEXT_API_KEY` / `HRM_ERPNEXT_API_SECRET` | token of hrm.integration@example.com (HR User, HR Manager; API only, no password) |
| `HRM_URL` | KGF-HR, default http://localhost:8030 |
| `HRM_EXPORT_TOKEN` | same value as `KGF_EXPORT_TOKEN` in KGF-HR's environment |
| `HRM_COMPANY_MAP` | `KGF-HR name=ERPNext name; …` |
| `HRM_LINK_USERS` | `1`: link `user_id` by employee code (default 0) |

First run on the Mac 2026-12-18: 101 employees (all K Garden), 9 departments, 58 designations, 3 branches made,
92 managers set; second run: 101 unchanged. KGF Construction (the second ERPNext company) is not connected yet
(user: not now). In the every-minute scheduler since 2026-12-18 (`services/scheduler`, step 5; user's choice): a round with nothing to change takes about 0.3 s and writes nothing.
