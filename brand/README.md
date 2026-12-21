# KGF brand: one look for every module

Decided with the user on 2026-12-21: **style A** (charcoal header, white page, KGF orange) and **shared brand
only**. Every module gets the same logo, names, colours, fonts, header, buttons and sign-in page; each app's own
screen layouts stay as upstream made them, so upstream updates stay easy to take.

Values: [`kgf-tokens.css`](kgf-tokens.css). Logos: [`logo/`](logo/).

## Rules

| Part | Rule |
|---|---|
| Name | `KGF-<Module>` with a Thai word in menus and tiles: KGF-Warehouse คลังสินค้า, KGF-Production การผลิต, KGF-Construction ก่อสร้าง, KGF-CRM ลูกค้าสัมพันธ์, KGF-HR บุคคล, KGF-MRP วางแผนการผลิต, KGF-Planner วางแผนงาน. The tab title is `<page> - KGF-<Module>`. |
| Logo | On the charcoal header: `logo/kgf-mark-reverse.png` (white and orange). On white (sign-in card, About page, print): `logo/kgf-logo.png`. Never recolour, stretch or redraw the logo. |
| Favicon | `logo/kgf-favicon.png` (64 px), `logo/kgf-apple-touch.png` (180 px), `logo/kgf-icon-512.png` (PWA). |
| Header / sidebar | Charcoal `#1f1f1f`, 56 px high, white text, a 3 px orange `#f5a623` line under it (or on top of a sidebar). Active menu item: orange background, charcoal text. |
| Page | `#f6f5f2` behind white cards; card border `#e4e1db`, radius 12 px, no heavy shadows. |
| Buttons | Main action: `#d97f06` with white bold text (hover `#e0921a`), or `#f5a623` with charcoal text where the app's button text is not bold. Second action: white, grey border, charcoal text. One main action per screen. |
| Links and orange text | `#a35f00` on white (`#f5a623` text is too light on white). |
| Notices, selected rows, badges | Cream `#fdf1dc` with text `#854f0b`. |
| Status | good `#0f766e`, watch `#b45309`, bad `#c62828`. |
| Fonts | Headings and menus Prompt; body Sarabun; fallback Noto Sans Thai. Weights 400 / 500 / 600. |
| Corners | 8 px controls, 12 px cards. |
| Language | Thai first (`lang="th"`), English where the app has no translation yet. |
| Sign-in | Keycloak theme `kgarden` (poc/keycloak/themes/kgarden) is the only sign-in page people see. |
| Credits | Keep the open-source credit on each About page: AGPL-3.0 (Construction, Production), LGPL-2.1 (Horilla CRM/HR), MIT (frePPLe), Apache-2.0 / EPL (OpenBoxes), and the Planner's licence. |

## Where each module stands (2026-12-21)

| Module | Owner of the source | State | To do |
|---|---|---|---|
| ERPNext home + KPI pages (kgarden app) | this deploy | **style A live 2026-12-21** (kgarden 5e9f07b, kg_dashboard.css v6) | — (checked signed in) |
| ERPNext desk (/app) | this deploy | ERPNext's own look | not done: logo and colours (another ERPNext rebuild) |
| Keycloak sign-in (`kgarden` theme) | this deploy | charcoal / orange; **fonts and orange stripe added and live 2026-12-21** | — (a changed stylesheet gets a new name, kgarden-<n>.css in theme.properties: Keycloak serves it with a 30-day cache; then restart Keycloak) |
| KGF-CRM (poc/crm 0001, 0005) | CRM session | **style A done 2026-12-21** (patch 0005: charcoal sidebar, reverse mark, fonts, #a35f00 text; white top header kept) | — |
| KGF-HR (poc/hrm 0001, 0004) | this deploy | **style A live 2026-12-21** (patch 0004, kgf-brand.css) | — (v=2: collapsed-rail current item, body font; checked signed in) |
| KGF-MRP (poc/mrp 0004-0006, theme `kgf`) | MRP session | **style A live 2026-12-21** (patch 0006, image kg4) | check signed in |
| KGF-Production (poc/openmes 0004, 0017) | this deploy | **style A live 2026-12-21** (0017, image 0.29.3-kg22) | — (checked signed in) |
| KGF-Warehouse (poc/openboxes brand-war.py) | this deploy | **style A live 2026-12-21** (brand/kgf-brand.css appended to css/openboxes.css and the webpack bundle; reverse mark as header logo; no rebuild of the WAR needed) | check signed in (not seen yet); static files cached 1 day |
| KGF-Construction (phase0/cerp worktree) | this deploy | **style A live 2026-12-21** (cerp a11b1bbed, image kg12; theme-th.css tokens, sidebar, sign-in panel) | sign-in page checked; the signed-in screens not seen yet |
| KGF-Planner (open-planner-studio) | this deploy | **live 2026-12-21** (0d8b2524b: name KGF-Planner, KGF mark, orange line; already amber and Thai) | the ribbon stays the app's own; the iframe page could add ?v= so browsers pick up a new bundle |

Each change is a patch in `poc/<module>/patches/` that `deploy/kbpc07/stage.sh` reproduces; one rebuild per module.
