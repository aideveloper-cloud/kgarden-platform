# KGF-MRP (frePPLe Community)

Production / material planning module, added 2026-12-19. Source: github.com/aideveloper-cloud/MRP
(a copy of frePPLe Community 10.0, **MIT** licence: keep the copyright notice and licence text).
Working copy: `~/Desktop/phase0/mrp` (upstream commit 0921b70), branch `kg/api-fixes` with
`patches/0001-api-create-manufacturing-and-purchase-orders.patch` applied (not committed): upstream's REST
POST for manufacturing orders and purchase orders failed with django-bulk-drf; the bridge needs both.

frePPLe is not a Frappe app, so it is not installed into the bench. Like KGF-HR / KGF-CRM it runs as its own
stack and is joined to the core (ERPNext) by:

- **services/mrp-bridge**: ERPNext → KGF-MRP (items, default BOMs, open Work Orders, open Purchase Orders,
  open Sales Orders, stock), and the plan's proposals back to ERPNext as **drafts only** (decided by the user
  2026-12-19): draft Work Orders, draft Purchase Orders (supplier known in ERPNext) and one draft Material
  Request (no known supplier). See the docstring in `mrp_bridge.py`.
- **KG App `MRP`** in the kgarden app (tile "KGF-MRP วางแผนการผลิต" on /kgarden-apps, roles viewer / planner / admin).

## Build the image (Mac, arm64)

    B=~/Desktop/phase0/mrp-build; mkdir -p $B
    cd ~/Desktop/phase0/mrp   # patches applied: git apply ~/Desktop/kgarden-platform/poc/mrp/patches/000*.patch
    # kgf_sso is new (untracked): git stash create leaves it out, so add its files by hand
    git archive --format=tar.gz $(for f in freppledb/kgf_sso/*.py; do echo --prefix=frepple-10.0.0/freppledb/kgf_sso/ --add-file=$f; done) \
      --prefix=frepple-10.0.0/ -o $B/frepple-10.0.0.tar.gz $(git stash create || echo HEAD)
    tar -xzOf $B/frepple-10.0.0.tar.gz frepple-10.0.0/freppledb/input/serializers.py | grep -c "K Garden patch"   # must be 3
    tar -tzf $B/frepple-10.0.0.tar.gz | grep -c kgf_sso/                                                            # must be 3
    cp contrib/container/dockerfile $B/Dockerfile
    cd $B && docker build -t kgarden/frepple:10.0.0-kg4 .   # kg4 = patches 0001-0004

## Run (Mac test stack)

    docker compose -p kg-mrptest -f ~/Desktop/kgarden-platform/poc/mrp/compose.mac.yaml up -d
    # after a new image: add --force-recreate -V web. /etc/frepple (djangosettings.py) is an anonymous volume, and
    # without -V the old settings stay (the sign-in was off on kg2 until then). The database is a named volume and stays.
    # -> http://localhost:8032

The DB password is in `~/Desktop/phase0/mrp.env` (mode 600). On first start the upstream entrypoint also
loads its two demo scenarios (scenario1 distribution, scenario2 manufacturing); the K Garden data goes into
the `default` scenario only.

## Bridge

The bridge reads `~/.config/kgarden/bridge.env` itself. Settings: `MRP_URL`, `MRP_USER`, `MRP_PASSWORD` (KGF-MRP user with
rights on the input tables), optional `MRP_SCENARIO`, `MRP_LOCATION`, `MRP_DEFAULT_LEADTIME_DAYS`,
`MRP_ERPNEXT_API_KEY/SECRET` (ERPNext user mrp.integration@example.com: Manufacturing User, Purchase User,
Stock User; else the bridges' ERPNext user, which cannot write purchases), `MRP_PURCHASE_WAREHOUSE`
(else the item's latest PO line warehouse). `ERPNEXT_COMPANY` picks the company.

    python3 services/mrp-bridge/mrp_bridge.py load --dry-run
    python3 services/mrp-bridge/mrp_bridge.py load
    python3 services/mrp-bridge/mrp_bridge.py plan          # waits for the plan
    python3 services/mrp-bridge/mrp_bridge.py drafts --dry-run
    python3 services/mrp-bridge/mrp_bridge.py drafts
    python3 services/mrp-bridge/mrp_bridge.py run           # load + plan + drafts
    python3 services/mrp-bridge/test_mrp_bridge.py

Items with neither a default BOM nor a supplier on a Purchase Order are logged as a warning: frePPLe then
buys them from its own "Unknown supplier" with lead time 0, so their purchase proposals are not real yet.

## K Garden sign-in (Keycloak) — patch 0002, tested 2026-12-19 (27/27)

Same as KGF-CRM: `freppledb/kgf_sso` (app + middleware, settings at the end of djangosettings.py). frePPLe's
sign-in page goes to Keycloak (`?local=1` password form only for `KGF_LOCAL_LOGIN_USERS`, default
`admin,erpnext.bridge`); state / nonce / PKCE; ID token checked against the realm keys; the person = frePPLe user
named by `kg_employee_code`, made at first sign-in from `kg_role` (app MRP on the ERPNext User form): admin /
superadmin → superuser, planner → group "KGF-MRP ผู้วางแผน", viewer → group "KGF-MRP ดูแผน"; no role = refused
(Thai). Rights are set in the default scenario only. frePPLe makes every NEW user a superuser while
`DEFAULT_USER_GROUP` has no permissions, so the role's superuser flag is written back after the first save. The
unusable password is set only once: a new hash each sign-in would end that person's sessions on other devices. frePPLe keeps sessions in signed cookies, so back-channel
logout writes the Keycloak sid into table `kgf_sso_ended` and sessions with it are signed out (checked every 30 s).
Env for the web container: `KGF_KEYCLOAK_ISSUER=http://kc.localhost:8020/realms/kgarden`,
`KGF_KEYCLOAK_INTERNAL_ISSUER=http://host.docker.internal:8020/realms/kgarden`, `KGF_KEYCLOAK_CLIENT_ID=mrp`,
`KGF_KEYCLOAK_CLIENT_SECRET` (= `KC_MRP_CLIENT_SECRET` from poc/keycloak/.env), `KGF_LOCAL_LOGIN_USERS`; on the
Mac these are in `~/Desktop/phase0/mrp.env` (mode 600, the compose env_file).
Keycloak: client `mrp` in setup-realm.sh (redirect `/kgf/sso/callback/`, sign-out back to `/`, back-channel
`/kgf/sso/backchannel-logout/`), gate + kg_* claims in setup-teams.sh (teams ทีมผลิต and ผู้ดูแลระบบ),
`MRP` → `mrp` in sync/access_sync.py, and `MRP` in the teams ทีมผลิต / ผู้ดูแลระบบ in kgarden
`access/people.py` TEAM_APPS (without it the sync sends no `kg_mrp_role`).
Test: `scripts/platform/test_mrp_login.py` (t0009 super admin, k1003 planner, k1004 refused, local password only
for admin / erpnext.bridge, sign-out, back-channel, the bridge's API account).

## K Garden look — patch 0004 (2026-12-19)

`0004-kgf-branding.patch` (binary: `git apply`): KGF logo and favicons replace frePPLe's files under the same names
(`static/img/frepple*.svg|png`, `favicon.ico`, taken from KGF-CRM), page titles say KGF-MRP (`BRANDING`), manifest
"KGF-MRP วางแผนการผลิต", new theme `kgf` (copy of `orange` with KGF orange `#d97f06`, light `#fbe3c2`) compiled to
`static/css/kgf/bootstrap.min.css` and made the default (`FREPPLE_DEFAULT_THEME`, other themes stay a choice), Help →
"About KGF-MRP" with the credit "based on frePPLe (MIT licence)", no link to the frePPLe website. `frepple.min.js` is
edited with `frepple.js` (the image build runs no npm/grunt).
Rebuild the theme after editing `css/kgf/theme.scss`: bootstrap@5.3.8 + sass@1.77.6 in a scratch folder, symlink its
`node_modules` into the repo root, and compile `css/frepple.scss` with load paths `css/kgf` and `css`, style compressed,
and the function `theme-name()` = "kgf" (as Gruntfile.js `themeconfig`).
Existing users keep the theme saved on their account: after the new image, switch those on the old default once
(`User.objects.using(db).filter(theme='earth').update(theme='kgf')` for every scenario in use).
Patch 0003 (`own-session-cookie`, from the KB-PC-07 deploy) lets KGF-MRP use its own session cookie name
(`KGF_SESSION_COOKIE`): KGF-CRM, KGF-HR and KGF-MRP share one address there.

### Drafts

Each draft has the custom field `kg_mrp_ref` (kgarden setup.py): `wo:<BOM>:<day>`, `po:<supplier>`,
`mr:purchase`. On every `drafts` run a draft the bridge made and nobody else has saved since is rewritten to the
new plan or deleted when no longer wanted; a draft a person changed is left alone (logged as held), and no
second one is made for it. Submitted documents are never touched; they come back into the plan as open orders.
Work Orders take their warehouses from the latest Work Order of the same BOM, and have multi-level BOM off
(KGF-MRP plans the sub-assemblies).

## Open

- `run` is not in services/scheduler yet (a plan every minute is too much; e.g. hourly or on demand).
- Thai (frePPLe has no Thai translation; the K Garden look is done, patch 0004).
- Deploy to KB-PC-07; a dedicated read-only ERPNext user for the bridge.
