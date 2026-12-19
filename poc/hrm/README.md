# KGF-HR (Horilla HR) — HR module, added 2026-12-18

Source: github.com/aideveloper-cloud/hrm (a copy of Horilla HR, github.com/horilla/horilla-hr), Django 5.2 +
PostgreSQL + Redis, **LGPL-2.1**. Covers employees, attendance, leave, payroll, recruitment, onboarding /
offboarding, performance (PMS), assets, helpdesk. Working copy: `~/Desktop/phase0/hrm`, branch `kg/branding`
(tested on upstream commit `df40aa1`, 2026-12-08).

Shown to people as **KGF-HR**, following KGF-Warehouse / KGF-Production / KGF-Construction.

## Patches (apply to a df40aa1 checkout: `git apply --binary poc/hrm/patches/*.patch`)

| Patch | What |
|---|---|
| `0001-kgf-branding.patch` | K Garden look. One setting `BRAND_NAME` (default `KGF-HR`, env `BRAND_NAME`) replaces the built-in "Horilla" name: page titles, sign-in page, emails' sender name and logo, careers pages, invitation mail, report exports. KGF logo / mark / favicons / app icons replace Horilla's files under the same names (`static/images/ui/auth-logo.png`, `horilla-logo.png`, `horilla-sticker-round.png`, `static/favicons/*`, `horilla_theme/.../img/horilla-logo.png` and `logo.svg`), so every screen picks them up. PWA manifest name and colours. New default colour theme **KGF Orange Theme (Default)** (`horilla_theme/models.py` THEMES_DATA; created on the first migrate; Horilla's coral theme stays as a choice), and Horilla's coral accent written straight into ~130 pages / stylesheets (`#E54F38` and its shades) is KGF orange `#D97F06`. Onboarding / setup texts say KGF-HR; the sign-in placeholder is an employee code. About box (Settings → System preferences): "KGF-HR <version>" plus the credit "Based on Horilla HR, licensed under LGPL-2.1". **Telemetry off by default** (`HORILLA_TELEMETRY=False`: no usage reports to the Horilla team, no consent screen at first sign-in) and no upstream version notices (`HORILLA_VERSION_CHECK=False`), as with OpenMES. |
| `0002-kgf-hr-kwin-functions.patch` | Apply after 0001. New app `kgf_hr` (sidebar menu **งาน HR เพิ่มเติม**, URLs under `/kgf/`): the functions KWIN People v3 had and Horilla lacks, ported from KWIN's rules, **no AI** (templates and HR's own work). See *KWIN functions* below. Adds `kgf_hr` to `INSTALLED_APPS` and `SIDEBARS`; migrations `kgf_hr/0001_initial`, `0002_bytehrsyncrun_bytehrlink`, `0003_bytehrleavetypemap_bytehrpersonal_bytehrrecord`; byteHR import (see *Employees from byteHR*); settings `BYTEHR_*` read from the environment. |

Not renamed on purpose (would break migrations, the REST API and upstream merges): Python packages and
app labels (`horilla_*`), URL / API paths, database tables, code comments. Help links (`DOC_BASE_URL`) still
open docs.horilla.com. No Thai yet (Horilla ships 13 languages, not Thai).

Licence: LGPL-2.1 — keep `LICENSE` and the source notices; changed source must be available to people we
give the program to (same internal-git plan as the AGPL modules, see `../README.md` "K Garden branding").

## Mac test stack

```bash
cd ~/Desktop/phase0/hrm
docker compose -p kg-hrmtest -f docker-compose.yml -f ~/Desktop/kgarden-platform/poc/hrm/compose.mac.yaml \
  up -d --build web scheduler db redis
# -> http://localhost:8030 ; the source folder is mounted: templates show after a reload, Python code and
#    static files after `docker restart kg-hrmtest-web-1` (gunicorn does not reload; static is collected at start)
```

First visit asks to initialise the database (password `DB_INIT_PASSWORD` of the upstream compose file, dev only).

## Checked 2026-12-18 (Mac test stack)

Sign-in page, database set-up wizard, dashboard: KGF logo, KGF orange, tab title "KGF-HR". Page text of
dashboard, employees, attendance, leave, payslips, recruitment, settings, forgot password has no "Horilla"
except the licence credit in Settings. The telemetry screen no longer appears. A placeholder email
`<code>@kgarden.local` is accepted by the set-up wizard and the employee form (OpenBoxes / CERP refuse it). The company step of the wizard was left
empty (real company details needed).

## KWIN functions (`kgf_hr`, patch 0002)

| Screen | What it does | KWIN rules kept |
|---|---|---|
| การฝึกอบรม `/kgf/training/` | Courses, people enrolled, result and score, monthly totals (courses, budget, completion rate, person-hours, unique people), CSV | One record per person per course; score only when completed; results only once the course is held and not in the future; a course with results stays completed; CSV cells that start a formula are quoted |
| โครงสร้างเงินเดือน `/kgf/salary-bands/` | Salary bands (THB) by level / department / position | Planning only: not used by payroll, not linked to anyone; min ≤ max |
| คัดกรอง Resume `/kgf/screenings/` | Pick a candidate from Recruitment: the PDF resume text (8 MB / 25 pages / 30,000 chars) and the job text are filled in; criteria rows; **ค้นคำใน Resume** finds keywords and copies the line; HR sets the result; printable report | No score, no ranking, no auto reject; criteria about age, sex, religion, health, family, GPA, school rank etc. are refused; a quote must be copied exactly from the resume (CRLF safe); a keyword hit is only "needs context"; "reviewed" needs every criterion explained and reviewer notes, is a separate step, and any later edit goes back to draft |
| แคมเปญประกาศงาน `/kgf/campaigns/` | Advert text, picture, channel / group link, copy button | Nothing is posted by the system; "posted" needs the real http(s) post URL; edits after review go back to draft |
| คำตอบผู้สมัคร `/kgf/faqs/` | Answer bank and a try-it box | Only approved answers are used, by keyword match (not AI, not LINE yet); otherwise the hand-over-to-HR reply; edits to an approved answer go back to draft |
| HR Studio `/kgf/studio/` | 14 kinds (notice, policy, announcement, job post, warning / termination letter drafts, presentation, video script, infographic, course, action plan, project, legal / news brief, email summary) from KWIN's templates; edit; exports TXT, printable HTML / PDF, slides (and timed scene player for video), SVG infographic 1080×1350 | Missing facts stay `[ระบุ…]` and block "reviewed"; edits after review go back to draft; no sending or publishing; warning / termination drafts carry the "HR and an expert decide" note |
| Dashboard ผู้บริหาร `/kgf/dashboard/` | Headcount by department, candidates in progress, hires, recorded hours / OT, approved leave days (incl. cancel requested, as Horilla counts them), training, net / gross pay of confirmed or paid payslips (drafts shown as a count only); printable management brief | Pay only for users who may view payslips (`payroll.view_payslip`); a person without attendance records is not counted absent; figures are recorded data, not estimates |

Permissions are Django's per model (`kgf_hr.view_trainingcourse`, `add_…`, `change_…`, …) plus
`kgf_hr.view_executive_dashboard`; give them through Horilla's groups / permissions screens. Records
created while one company is selected belong to it; others show for every company.

Tests: `docker exec kg-hrmtest-web-1 python manage.py test kgf_hr` (72 tests: the rules above, every form posted through its view, screening review rules, access, byteHR import against a fake server).

Not taken from KWIN: AI drafting / review (left out on purpose for now), LINE / e-mail / Facebook links,
period close and archive, CSV employee import (Horilla has its own import), PDPA erase, encrypted
personal PDF letters, roles and self-service (Horilla has them), v7.2 LMS and foreign-worker papers (not in
the export). Studio has no PPTX, PNG or video-file export yet (needs python-pptx / a renderer in the image).

## Employees from byteHR (decided 2026-12-18)

**KGF-HR owns the employee records.** Until people are kept here directly, they are pulled from byteHR
(public API, https://developer.byte-hr.com: header `x-api-key`, `GET /api/employees` and
`GET /api/contracts`, paging `currentPage` / `limit` ≤ 100). Code: `kgf_hr/bytehr.py`.

Set up (Mac test stack): create `~/Desktop/phase0/hrm-bytehr.env`, mode 600, outside git:

```
BYTEHR_BASE_URL=https://<host byteHR gives with the key>
BYTEHR_API_KEY=<key>
```

then `docker compose ... up -d --force-recreate web` (`compose.mac.yaml` reads the file if present).
On a server use the same variables, or `BYTEHR_API_KEY_FILE=/path/to/key` instead of the key itself.
API host: `https://developer.byte-hr.com` (the portal's own *Test API* box calls `/api/...` on the portal; checked 2026-12-18: no key → 401 `API key was not provided!`).

Run: menu **งาน HR เพิ่มเติม → ดึงพนักงานจาก byteHR** (buttons *ทดลองดึง* / *ดึงและบันทึก*; permissions
`kgf_hr.view_bytehrsyncrun`, `kgf_hr.run_bytehr_sync`), or
`docker exec kg-hrmtest-web-1 python manage.py sync_bytehr` (dry run) / `... sync_bytehr --apply`.
First dry run on live data 2026-12-18: 220 people in byteHR = 101 current + 119 former (`employeeType` `Ex-employee`, contract ended: resigned 113, desertion 3, lay-off 2, end of term 1); one contract per person; 0 errors, 0 warnings. **Former employees are not imported** (user's choice): the run lists their count only.

| byteHR | KGF-HR |
|---|---|
| `systemID` | link table `kgf_hr.ByteHRLink` (same person even if the code changes); first run also adopts an existing employee whose Badge ID = `employeeID` |
| `employeeID` | Badge ID, and the login's username (no usable password: K Garden SSO later, or HR sets one) |
| `firstNameThai` / `lastNameThai` (else English; `BYTEHR_NAME_LANGUAGE=en` swaps) | first / last name |
| `email`, `phone`, `birthDate` (date part), `gender`, `maritalStatus`, `address{…}` | email (left empty if invalid or used by another employee), phone (left empty if Horilla's format check fails), date of birth, gender, marital status, address / district → city / province → state / postal code / country |
| `companyName` / `companyNameThai` | company, only if a company of that name already exists in KGF-HR (not created; listed in the run) |
| `branchNameThai` / `branchName` | work location |
| `employeeType` | employee type (created if new) |
| contract (open one with the latest start): `department`, `position`, `joinDate` (else `startDate`), `endDate` | department, job position (created if new), joining date, contract end date |
| `managers` (lowest `managerLevel`) | reporting manager, matched by full name among the imported people; only a single match is used |
| `bank{…}` | bank name / account / branch / SWIFT (`BYTEHR_IMPORT_BANK`, default on since 2026-12-18) |
| `taxNo`, `socialSecurity{no, hospitals, disability}`, `passportNumber`, `workPermitNumber`, `providentFundID`, `scanId`, `nationality`, title, custom fields | own table `kgf_hr.ByteHRPersonal`, page **เลขประจำตัวพนักงาน**, seen only with permission `view_bytehrpersonal` (not on the employee profile) |

Rules: every page is fetched before anything is written (a short or failed fetch writes nothing); a dry
run rolls everything back so its counts are real; one bad row is reported and skipped; values byteHR
sends overwrite the same fields in KGF-HR (empty byteHR values do not clear company / department / type);
**nothing is deleted or deactivated**: people imported earlier whose contract has since ended, and linked people byteHR no
longer lists, are only listed for HR to archive. The run log keeps counts and employee codes, never byteHR rows. Horilla
creates a 0-baht payroll contract for each new employee (its normal behaviour); the import dates it from
the joining date, wages must be entered in Payroll (byteHR contracts have no salary). No schedule yet:
runs are started by hand.

## Employees to ERPNext (added 2026-12-18)

`services/hrm-bridge` (see its README) reads `/kgf/api/erpnext/employees/` with the bearer token
`KGF_EXPORT_TOKEN` (set in `~/Desktop/phase0/hrm-bytehr.env`; empty = the endpoint refuses everyone) and keeps
ERPNext's Employee, Department, Designation and Branch in step. The export has only the fields ERPNext gets:
no identity numbers, no bank details. Gender: byteHR's value is read also when bilingual ("Male / ชาย"),
else taken from the title (นาย → male, นาง / นางสาว → female); the 101 genders on the Mac come from the titles
(byteHR's own gender value has not been seen: the key was rate-limited).

## History from byteHR (added 2026-12-18)

The user asked for everything byteHR can give, kept in KGF-HR in place of byteHR. Current employees only
(user's choice again: the 119 former employees' history stays in byteHR).

```
docker exec kg-hrmtest-web-1 python manage.py sync_bytehr --history            # dry run: fetch, map, count
docker exec kg-hrmtest-web-1 python manage.py sync_bytehr --history --apply --resume
docker exec kg-hrmtest-web-1 python manage.py sync_bytehr --rebuild-attendance  # pass B only, no byteHR calls
```

Two passes: **A** fetches every row and stores it in `ByteHRRecord` (leave types, balances and leave
requests are written straight away); **B** uses no byteHR calls: it works out shifts, holidays and each
person's shift from the stored timesheets first, then makes attendance from them (about 2 minutes for
20,000 days on the Mac).

| byteHR | KGF-HR |
|---|---|
| `/api/leaves` leave names (12) | leave types, mapped to short Thai names (`LEAVE_NAMES` in `kgf_hr/bytehr_history.py`; Horilla allows 30 characters), map kept in `ByteHRLeaveTypeMap`; reset off; paid / unpaid set only where the name says (HR checks the rest) |
| `/api/leaves` `currentYear.balance` | available days (byteHR's balance; approved requests are not deducted again) |
| `/api/requests/leave` (2026 only) | leave requests: Approved → approved, Submitted → requested, Cancelled → cancelled, Rejected → rejected; half day when under 1 day; description "นำเข้าจาก byteHR (requestID)" |
| `/api/timesheets` (2025-04 on) | attendance for days with a sign-in (clock in / out as written, next-day sign-out kept, validated, overtime **not** approved); shifts made from the timesheets (only shifts someone works regularly, with the weekdays they work), each person's usual shift, public holidays (a date most people working that day have marked as holiday) |
| `/api/requests/overtime` (2026 only), timesheet details (late minutes, OT tiers, absent / day-off flags), balances, leave requests | `ByteHRRecord`, page **OT และประวัติจาก byteHR** (permission `view_bytehrrecord`), names removed |
| `/api/requests/reimbursement` | none in byteHR |

Rules: each step is stored as soon as it is fetched, timesheets one month at a time; a re-run updates the
same rows (key: requestID, or person + date); attendance someone entered in KGF-HR is never overwritten;
`--resume` skips months an earlier run finished (always re-reads the last two months). byteHR has an
**undocumented rate limit** (429 "Rate limit exceeded. Try again later!", no Retry-After, nothing in the
docs). Seen 2026-12-18: the first 429 came after somewhere between several hundred and about a thousand
requests that day, and the key was still blocked more than an hour later (not measured further). The client
pauses 0.3 s between pages and stops after three 429 retries (~70 s) instead of hammering; the run keeps
what it stored and says to run again later with `--resume`. A dry run costs as many requests as an apply.

Live dry run 2026-12-18 (current employees): 307 balances, 784 leave requests, 1,216 OT requests, 30,585
timesheet days (19,460 with a sign-in), 12 leave types, 12 holidays, 0 errors. Rows of former employees
skipped: 627 balances, 334 leave requests, 114 OT requests, 9,582 timesheet days.

**A cutover rule is needed before real use:** while byteHR is still in use, a re-run overwrites changes HR made
to the same records in KGF-HR. Once HR works in KGF-HR, stop running the import.

## Not done yet

- **Sign-in with K Garden (Keycloak):** Horilla's SSO has only Microsoft and Google, matched by email. Needs a
  Keycloak provider that matches username = employee code (as OpenMES / CERP), never creates accounts, and
  back-channel logout; Keycloak client `hrm` + team gate in `setup-realm.sh` / `setup-teams.sh`.
- **Home page tile:** KG App row (e.g. `HRM`, "KGF-HR ทรัพยากรบุคคล") and `WORK_PAGES` entry in the kgarden app.
- **Employee data to the sign-in teams (access sync):** not written. Employees reach ERPNext through
  `services/hrm-bridge` (added 2026-12-18), run every minute by `services/scheduler`; KGF Construction not connected
  (user: not now).
- **Thai** translation, and deploy to KB-PC-07 (`deploy/kbpc07/kgarden-hrm`).

## Mac test admin (local test stack only)

Username `kgadmin`; the password is in `~/Desktop/phase0/hrm-test-admin.txt` (not in git).
