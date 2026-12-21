# ชุด K Garden 6 ระบบบน KB-PC-07 (192.168.1.30)

ไฟล์ deploy ตามคู่มือของเครื่อง KB-PC-07: ไม่มี `ports:` และใช้ network `proxy` / `internal`
ทุกระบบมีฐานข้อมูลของตัวเอง ข้อมูลเก็บเป็นโฟลเดอร์ในโฟลเดอร์ระบบ และ image เป็น `linux/amd64`
ที่ build บนเครื่องนั้นเลย เพราะ Mac และ ServerKG เป็น arm64

| ระบบ (`/srv/apps/…`) | route | ฐานข้อมูล (container) |
|---|---|---|
| `kgarden-keycloak` | `kgarden-keycloak:8080` | `kgarden-keycloak-db` (PostgreSQL 17) |
| `kgarden-erp` | `kgarden-erp:8080` | `kgarden-erp-db` (PostgreSQL 16) |
| `kgarden-openboxes` | `kgarden-openboxes:8080` (`/openboxes/`) | `kgarden-openboxes-db` (MariaDB 10.11) |
| `kgarden-openmes` | `kgarden-openmes:80` | `kgarden-openmes-db` (PostgreSQL 17) |
| `kgarden-cerp` | `kgarden-cerp:8080` | `kgarden-cerp-db` (PostgreSQL 16) |
| `kgarden-planner` | `kgarden-planner:8080` | ไม่มี (API `kgarden-planner-api` ไม่ผูก URL ใช้ภายในเท่านั้น) |

**ไม่ได้แทน ServerKG:** เครื่องนี้ยังไม่เปิดออกอินเทอร์เน็ต ระบบที่ใช้งานจริงผ่าน erp.kgarden.co.th
ยังอยู่ที่ ServerKG ห้ามนำ `CF_TUNNEL_TOKEN` หรือ tunnel มาใช้ที่เครื่องนี้

## ติดตั้งใหม่ (ตัดสินใจแล้ว 2026-12-17: ไม่คัดลอกข้อมูลจาก ServerKG)

URL ของแต่ละระบบจะรู้ก็ต่อเมื่อสั่ง `kgf-app route` แล้ว ระหว่างนั้นค่า `80XX` ใน `.env` เป็นแค่ตัวแทน

```bash
# 1) บน Mac: รวบรวมไฟล์แล้วส่งขึ้นเครื่อง (ไม่ส่งและไม่ลบ .env และโฟลเดอร์ข้อมูล)
deploy/kbpc07/stage.sh build && deploy/kbpc07/stage.sh ship

# 2) บน KB-PC-07: สร้าง .env ของทั้ง 6 ระบบ (รหัสผ่านสุ่มใหม่ทั้งหมด สิทธิ์ 600 ไม่แสดงค่าออกมา)
cd /srv/apps && python3 kgarden-keycloak/init-env.py

# 3) Keycloak ก่อน (ต้องมี URL ที่ถูกต้องตั้งแต่แรก จึงใส่ค่าชั่วคราวไว้ก่อน)
python3 kgarden-keycloak/init-env.py --url kgarden-keycloak=http://192.168.1.30
kgf-app up kgarden-keycloak
kgf-app route kgarden-keycloak kgarden-keycloak:8080          # -> ได้ port เช่น 8002
python3 kgarden-keycloak/init-env.py --url kgarden-keycloak=http://192.168.1.30:<port>
kgf-app up kgarden-keycloak

# 4) ผูก URL ของระบบอื่นแล้วใส่ลง .env (ยังไม่ได้ลองว่า kgf-app route ยอมผูกก่อนที่ container จะมีหรือไม่
#    ถ้าไม่ยอม ให้ kgf-app up ระบบนั้นก่อน แล้วค่อยกลับมาทำข้อนี้)
kgf-app route kgarden-erp kgarden-erp:8080
kgf-app route kgarden-openboxes kgarden-openboxes:8080
kgf-app route kgarden-openmes kgarden-openmes:80
kgf-app route kgarden-cerp kgarden-cerp:8080
kgf-app route kgarden-planner kgarden-planner:8080
python3 kgarden-keycloak/init-env.py --url kgarden-erp=http://192.168.1.30:<port> --url kgarden-openboxes=… \
  --url kgarden-openmes=… --url kgarden-cerp=…

# 5) realm, clients, ทีม (secret ของแต่ละ client ถูกเขียนลง .env ของระบบนั้น)
kgarden-keycloak/setup-realm.sh
KC_CONTAINER=kgarden-keycloak DOCKER_CONTEXT=default kgarden-keycloak/setup-teams.sh

# 6) build และเปิดระบบ (build บนเครื่องนี้ ครั้งแรกใช้เวลานาน)
kgf-app up kgarden-erp
kgf-app up kgarden-openboxes
kgf-app up kgarden-openmes
kgf-app up kgarden-cerp
kgf-app up kgarden-planner

# 7) ERPNext: สร้าง site, ตั้งบริษัท (ADMIN_EMAIL ใน .env ต้องเป็นคนจริง และต้องให้บัญชีเลือกผังบัญชีก่อน), ผูก Keycloak
cd /srv/apps/kgarden-erp
./kg.sh new-site
./kg.sh setup-company
./kg.sh provision
./keycloak-login.sh

kgf-app list
```

## โมดูลใหม่ 3 ระบบ (เพิ่ม 2026-12-19)

| ระบบ | URL | โฟลเดอร์ | ที่มา |
|---|---|---|---|
| KGF-CRM ลูกค้าสัมพันธ์ (Horilla CRM) | http://192.168.1.30:8008 | `/srv/apps/kgarden-crm` | upstream `6254a8a7` + `poc/crm/patches` 0001-0003 |
| KGF-HR บุคคล (Horilla HR) | http://192.168.1.30:8009 | `/srv/apps/kgarden-hr` | upstream `df40aa1` + `poc/hrm/patches` 0001-0004 |
| KGF-MRP วางแผนการผลิต (frePPLe 10) | http://192.168.1.30:8010 | `/srv/apps/kgarden-mrp` | upstream `0921b70` + `poc/mrp/patches` 0001-0006 (image `kg4`) |

```bash
# บน Mac: ต้นฉบับ = upstream + patches; สคริปต์ไม่ยอมถ้า patches ไม่ตรงกับ working copy
./stage.sh modules                                   # -> ~/kbpc07-stage-modules/kgarden-{crm,hr,mrp}
SYSTEMS="kgarden-crm kgarden-hr kgarden-mrp" ./stage.sh ship ~/kbpc07-stage-modules
# บน KB-PC-07
kgf-app up kgarden-crm; kgf-app up kgarden-hr; kgf-app up kgarden-mrp   # MRP คอมไพล์ C++ ~15 นาที
# Keycloak: CRM_URL / HR_URL / MRP_URL ใน kgarden-keycloak/.env แล้วรัน setup-realm.sh กับ setup-teams.sh
```

- **เข้าระบบ:** ทุกตัวเข้าด้วยรหัสพนักงานผ่าน Keycloak (clients `crm`, `hrm`, `mrp`) บัญชีรหัสผ่านในเครื่อง
  (`?local=1`): CRM `admin`, HR `kgadmin`, MRP `admin` รหัสผ่านอยู่ใน `.env` ของแต่ละระบบ
  (`CRM_ADMIN_PASSWORD`, `HR_ADMIN_PASSWORD`, `MRP_ADMIN_PASSWORD`) ไม่ส่งทางแชท
- **ใครเข้าได้:** CRM = ทีมขาย + ผู้ดูแลระบบ, MRP = ทีมผลิต + ผู้ดูแลระบบ, HR = ทุกทีม (พนักงานดูข้อมูลตัวเอง
  สิทธิ์ในระบบตั้งใน KGF-HR; super admin ของ ERPNext = superuser ของ HR) HR ไม่สร้างคนใหม่: ต้องมีพนักงานรหัสตรงกันใน KGF-HR
- **ข้อมูล:** CRM เริ่มว่าง (บริษัท K Garden and Fence, บทบาท Sales Manager / Sales Representative, ขั้นดีลมาตรฐาน)
  HR คัดลอกจาก Mac test (พนักงานปัจจุบัน 101 คน จาก byteHR) MRP เริ่มว่าง (มีแค่ scenario ตัวอย่างของ frePPLe)
- **HTTP บน LAN:** HR ตั้ง `KGF_COOKIE_SECURE=0` ไม่อย่างนั้น cookie แบบ Secure จะทำให้เข้าระบบไม่ได้
- **MRP หลัง image ใหม่:** `docker compose up -d --force-recreate -V web` (ไฟล์ตั้งค่า `/etc/frepple` อยู่ใน volume ของ image)
- **bridges ยังปิด:** hrm-bridge / crm-bridge / mrp-bridge ต้องมีบริษัทใน ERPNext ก่อน (ยังไม่ตั้ง ตามที่ตัดสินใจไว้)

## สิ่งที่ต้องรู้

- **Keycloak ผ่าน HTTP:** realm ตั้ง `sslRequired=external` ไว้ จึงรับ HTTP จาก IP ในวง LAN (192.168.x) ได้
  แต่ Tailscale (100.64.x) ไม่นับเป็น LAN ถ้าจะเข้าจากนอกออฟฟิศต้องให้เจ้าของเครื่องทำ HTTPS ให้
  ทุกข้อเกี่ยวกับ sign-in ต้องทดสอบบนเครื่องจริง
- **ERPNext ขอ token จาก Keycloak ทาง URL เดียวกับที่ browser ใช้:** container ต้องเข้า
  `http://192.168.1.30:<port>` ได้ ตรวจด้วย `docker compose exec backend curl -sI <KEYCLOAK_URL>`
- **service แบบรันครั้งเดียว (`restart: "no"`):** `kgarden-erp` / `perms` และ `configurator`,
  `kgarden-openmes` / `backend-image` และ `storage-init`, `kgarden-cerp` / `data-perms`,
  `kgarden-openboxes` / `uploads-perms` ตัวเหล่านี้ตั้งสิทธิ์โฟลเดอร์ เขียน config หรือ build image แล้วจบ
  สถานะ exited จึงเป็นเรื่องปกติ
- **ERPNext ใช้เฉพาะโค้ดที่ commit แล้วของ frappe / erpnext / kgarden** (`stage.sh` จะเตือนถ้ามีงานที่ยังไม่ commit)
- **ระบบใหม่ยังไม่มีคน:** ต้องเพิ่มคนใน ERPNext แล้วให้ access sync (`sync/access_sync.py`) ส่งไป Keycloak
- **เจ้าของเครื่องต้องทำเอง:** ทดสอบ `sudo /usr/local/sbin/kgf-dbdump.sh` และนัดเวลา reboot เพื่อทดสอบ

## ยังไม่เสร็จ

- **ERPNext:** ต้องตรวจว่า `base_url` ของ KG App แต่ละตัว (หน้าแรก `/kgarden-apps`) ชี้มาที่ URL ของเครื่องนี้
- **bridges และ access sync** (`services/*`, `sync/*`, launchd บน Mac) ยังชี้ไปที่ ServerKG
- **การรันครั้งแรก:** โฟลเดอร์ `planner-bundle` ถูก mount ไว้ใต้ `sites/assets` ซึ่ง entrypoint ของ ERPNext
  ลบแล้วสร้างใหม่ทุกครั้งที่เริ่ม ต้องเปิด `/assets/kgarden-planner/` ดูว่าเปิดได้จริง
