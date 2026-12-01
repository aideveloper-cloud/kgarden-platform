# ConstructionERP (construction) on the one K Garden sign-in — copy on ServerKG (2026-12-01)

The live construction app (`kgf-construction`, construction.kgarden.co.th, port 8002) holds real company data
and is **not changed**. Everything here runs on a copy: `~/server/apps/kgarden-cerp-poc` on ServerKG (compose
project `kgarden-cerp-poc`: own `postgres:16` + the app on `127.0.0.1:8027`), made from a read-only `pg_dump` of
the live database (`backups/live-*.dump`) and a copy of its file volume. From the Mac:
`ssh -N -L 8027:127.0.0.1:8027 server@192.168.1.10` → http://localhost:8027.

## Code

Worktree `~/Desktop/phase0/cerp`, branch `feat/kg-keycloak` of the main checkout
(`~/Desktop/construction/ConstructionERP`, which is left as it was). Nothing is committed.

| Patch | What |
|---|---|
| `patches/0000-kgf-live-baseline.patch` | The KGF work that was uncommitted in the main checkout (sign-in with employee ID only, must-change-password, KGF branding, …: 37 changed + 19 new files). Staged in the worktree; the user chose to build on it. |
| `patches/0002-company-assets.patch` | Company asset register replacing the เครื่องจักรและอุปกรณ์ page (below). |
| `patches/0003-kgf-rebrand.patch` | Rebrand (2026-12-01): every place users still saw “OpenConstructionERP” says **KGF-Construction** — Thai/English texts, report and export footers, PDF header default, email sender name and subjects, share page, Excel/GAEB creator. The upstream release notice (link to their GitHub) is off in the Thai edition, and /about is a short K Garden page (`app/thai/KgAboutPage.tsx`) that keeps the AGPL-3.0 credit and how to get the source. Upstream texts about their project (about/donate/news/module store) are left as they were; they are hidden in the Thai edition. |
| `patches/0004-return-to-page.patch` | After the Keycloak sign-in ConstructionERP opens the page that was asked for (e.g. /approvals from the K Garden home page), not always the dashboard: `?next=` is kept in sessionStorage through the round trip and checked by `safeNextPath`; when a session ends (e.g. K Garden signed the person out) the app goes to `/login?next=<this page>` and skips Keycloak's sign-out page (that session is already over). |
| `patches/0005-backchannel-logout.patch` | One sign-out for all K Garden apps: each sign-in session remembers its Keycloak session (`oe_users_session.oidc_sid`, added at startup / migration `v71`); Keycloak's back-channel logout (`POST /api/v1/users/auth/oidc/backchannel-logout/`, signed logout_token) revokes it, so its tokens stop working. |
| `patches/0001-keycloak-login.patch` | K Garden sign-in through Keycloak (below), with unit tests `tests/unit/test_kgarden_keycloak.py`. |

0001, settings (backend env, plain or `OE_` prefixed):

* `OIDC_INTERNAL_ISSUER_URL`: Keycloak as the server reaches it (`http://host.lima.internal:8025/realms/kgarden`
  through the Mac's `ssh -R 8025` tunnel); browsers keep `OIDC_ISSUER_URL` (`http://kc.localhost:8020/…`).
  Discovery, token and keys go to the internal address; the login and sign-out addresses given to the browser
  are the public ones.
* `OIDC_MATCH_EMPLOYEE_CODE=true`: the K Garden mode. The id_token is verified (signature from Keycloak's keys,
  issuer, audience, at_hash, **nonce**) and its claims are used (Keycloak's userinfo refuses a token issued for
  the browser's address when asked at the internal one, as in OpenMES). The person is matched to an **existing**
  account by employee code (`kg_employee_code` / `preferred_username`), never by email, never created
  (Thai refusal: "ยังไม่มีบัญชีในระบบก่อสร้างสำหรับรหัสพนักงาน …"). The Keycloak subject is linked on the first
  sign-in and must match afterwards. Role and projects come from the `kg_*` claims (the existing
  `kgarden_access` code: purchaser → editor, project scope → "K Garden access" team per project).
* `OIDC_PROMPT` (empty = use the K Garden sign-in the person already has; `login` = ask every time).
* The login page goes straight to Keycloak (state + nonce + `ui_locales=th`); password sign-in only with
  `/login?local=1` and only for `KGARDEN_LOCAL_LOGIN` (the sync account). Sign-out ends the Keycloak session
  (`id_token_hint`) and comes back to `/login`.
* With `OIDC_MATCH_EMPLOYEE_CODE` the ERPNext access poller is not needed (no `KGARDEN_ACCESS_API_KEY`
  warning): the access sync switches accounts off and changes roles itself.

Copy settings (in its `.env`, mode 600): `CERP_IMAGE=kgarden/cerp:kg10` (kg9 and older kept to roll back to), `OIDC_ENABLED=true`, the two issuers,
`OIDC_CLIENT_ID=constructionerp` + secret, `OIDC_SCOPES=openid profile email`, `OIDC_PROMPT=`,
`OIDC_MATCH_EMPLOYEE_CODE=true`, `OIDC_AUTO_CREATE_USERS=false`, `KGARDEN_ACCESS_ENABLED=true`,
`KGARDEN_LOCAL_LOGIN=kgsync@employee.invalid`. Sync account: `openconstructionerp create-admin KGSYNC`
(password in the Mac's `~/.config/kgarden/sync.env` `CERP_SYNC_PASSWORD`). Keycloak client `constructionerp`:
redirect `http://localhost:8027/auth/oidc/callback`, post-logout `http://localhost:8027/login`
(`poc/keycloak/setup-realm.sh`).

## Image

`build-image.sh kgarden/cerp:kg1`. The upstream Dockerfile builds the frontend inside Docker (~14 GB; Colima has
6 GB and the build was killed), so the frontend is built on the Mac first and copied in:

```bash
cd ~/Desktop/phase0/cerp/frontend && ln -sfn ~/Desktop/construction/ConstructionERP/frontend/node_modules node_modules
node --max-old-space-size=12288 ./node_modules/vite/bin/vite.js build && rm node_modules
~/Desktop/kgarden-platform/poc/cerp/build-image.sh kgarden/cerp:kg1
docker save kgarden/cerp:kg1 | gzip -1 | ssh server@192.168.1.10 'export PATH=/opt/homebrew/bin:$PATH DOCKER_CONTEXT=colima; gunzip | docker load'
```

`npm run build` runs a type check first that fails on 4 errors in an existing test file
(`features/finance/__tests__/markInvoicePaid.test.ts`), not in K Garden's files, hence vite directly.

## Tested 2026-12-01

* Unit tests in the image: K Garden access + Keycloak + employee-ID login, 30 pass; 1 fails in the baseline's
  `test_a_demo_employee_id_takes_the_demo_path` (demo login, not touched by 0001).
* `scripts/platform/test_cerp_login.py`, 13/13 (kg2): config, Keycloak form then back with our state, tokens + id_token,
  K1004 signed in as `editor`, code replay refused, second sign-in without a password prompt, wrong nonce refused,
  sign-out ends Keycloak and returns to `/login`, sign-in form shown again, t0002 (production) refused by the
  team gate in Thai, password sign-in refused for K1004 and allowed for the sync account.
* Browser (signed in by hand as k1004): /login goes straight to the Thai K Garden sign-in, back into the app's
  dashboard as Test Purchase. First try (kg1) landed on "ตั้งรหัสผ่านของคุณเอง": accounts the sync creates carry the
  baseline's must-change-password mark; kg2 clears it on a K Garden sign-in (the test now opens the project list
  to catch it). Sign-out from the app ended the Keycloak session (the form asked for the password again).
* Access sync created K1004's account (ทีมก่อสร้าง, purchaser → editor); a second run changes nothing.
* Warehouse → site: `scripts/platform/test_site_issue_flow.py` 8/8 (see `services/site-bridge`).

## Company assets (2026-12-01)

The เครื่องจักรและอุปกรณ์ menu (`/equipment`) now opens a company asset register in the layout of K Garden's
earlier asset app (thaieurosteel.vercel.app): tabs พนักงาน (staff phone lines: number, department, network,
monthly fee, tap to call), รถส่วนกลาง (plate, type, make/model, colour, chassis, user, spare key, Fleet Card, GPS,
photo) and วัสดุ (tools / consumables: photo, quantity, check status ตรวจสอบแล้ว ครบ / ไม่ครบ / ยังไม่ตรวจ, the
รอตรวจสอบเพิ่ม flag, note), each with summary cards, search and filter chips. Editors add and edit (status, quantity,
note, photo from the phone camera); managers also delete. The Equipment & Fleet page (maintenance, inspections)
moved to `/equipment/fleet`, linked from the new page. Everything else is unchanged.

Backend module `kg_assets` (table `oe_kg_asset`, migration v70; API `/api/v1/kg-assets`: list, summary, create,
edit, delete, photo PUT/GET; photos in `<OE_DATA_DIR>/kg_assets`, served to signed-in people only).
Data: read on 2026-12-01 from the earlier app's screens (a viewer account; its photos are Google Drive images)
into `~/.local/state/kgarden/asset-import` (mode 600, holds staff names and phone numbers, not in this repo) and
loaded with `import-assets.py` (idempotent: `source_ref`): 42 phone lines (฿15,610 a month), 16 vehicles,
116 items with their 116 photos. `scripts/platform/test_kg_assets.py` 12/12. The earlier app keeps running; changes
made there after 2026-12-01 are not in the copy.

## Not done

* The live app is untouched: moving these changes there needs its own go-ahead (backup, build, `.env`,
  Keycloak client addresses for construction.kgarden.co.th, the sync account).
* Site requests from ConstructionERP to the warehouse (the site asks first) — later, on top of this.
