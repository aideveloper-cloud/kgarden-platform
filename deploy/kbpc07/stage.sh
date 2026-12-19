#!/usr/bin/env bash
# Put together the six K Garden systems for KB-PC-07 and (optionally) send them to the machine.
#
#   stage.sh build [OUT]         -> OUT/<system>/ (default ~/kbpc07-stage): compose.yaml, .env.example and the
#                                   build sources. Images are NOT built here (this Mac is arm64, KB-PC-07 is amd64):
#                                   `kgf-app up <system>` builds them on the machine.
#   stage.sh ship [OUT]          -> rsync OUT/* to kgarden-erp@192.168.1.30:/srv/apps/ . Never sends or deletes
#                                   .env files or data folders (pgdata, dbdata, sites, logs, storage, data, uploads).
#
# Sources (override with env): committed HEAD only, except CERP (worktree, as poc/cerp/build-image.sh).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
platform=$(cd "$here/../.." && pwd)
FRAPPE_SRC=${FRAPPE_SRC:-$HOME/frappe-bench/apps/frappe}
ERPNEXT_SRC=${ERPNEXT_SRC:-$HOME/Desktop/erpnext}
KGARDEN_SRC=${KGARDEN_SRC:-$HOME/frappe-bench/apps/kgarden}
OPENMES_SRC=${OPENMES_SRC:-$HOME/Desktop/phase0/openmes}
CERP_SRC=${CERP_SRC:-$HOME/Desktop/phase0/cerp}
OPS_SRC=${OPS_SRC:-$HOME/Desktop/KGOffice/open-planner-studio}
HOST=${KBPC07_HOST:-kgarden-erp@192.168.1.30}
SYSTEMS=${SYSTEMS:-"kgarden-keycloak kgarden-openboxes kgarden-erp kgarden-openmes kgarden-cerp kgarden-planner"}
# the modules added 2026-12-19 (stage.sh modules): upstream commit + poc/<x>/patches, checked against the working copy
CRM_SRC=${CRM_SRC:-$HOME/Desktop/phase0/crm}; CRM_BASE=${CRM_BASE:-6254a8a7}
HRM_SRC=${HRM_SRC:-$HOME/Desktop/phase0/hrm}; HRM_BASE=${HRM_BASE:-df40aa1}
MRP_SRC=${MRP_SRC:-$HOME/Desktop/phase0/mrp}; MRP_BASE=${MRP_BASE:-0921b70}

export_head() { # repo dest: committed HEAD as plain files
	mkdir -p "$2"; git -C "$1" archive --format=tar HEAD | tar -x -C "$2"
	echo "  $(basename "$1") $(git -C "$1" rev-parse --short HEAD)"
}

build() {
	local out=${1:-$HOME/kbpc07-stage}
	case "$(basename "$out")" in kbpc07-stage*) ;; *) echo "OUT must be a folder named kbpc07-stage*"; exit 1 ;; esac
	rm -rf "$out"; mkdir -p "$out"
	for s in $SYSTEMS; do
		mkdir -p "$out/$s"; cp "$here/$s"/compose.yaml "$here/$s"/.env.example "$out/$s/"
	done
	cp "$here/kgarden-openmes/Caddyfile" "$out/kgarden-openmes/"
	cp "$here/init-env.py" "$out/kgarden-keycloak/"
	cp "$here/kgarden-keycloak/setup-realm.sh" "$platform/poc/keycloak/setup-teams.sh" "$out/kgarden-keycloak/"
	cp -R "$platform/poc/keycloak/themes" "$out/kgarden-keycloak/themes"
	cp "$here/../kg.sh" "$here/kgarden-erp/keycloak-login.sh" "$out/kgarden-erp/"
	chmod +x "$out"/kgarden-keycloak/*.sh "$out"/kgarden-erp/*.sh

	echo "OpenBoxes"
	[ -f "$platform/poc/openboxes/openboxes-kgarden.war" ] || { echo "missing openboxes-kgarden.war (poc/openboxes/build-war.sh)"; exit 1; }
	mkdir -p "$out/kgarden-openboxes/src"
	cp "$platform/poc/openboxes/Dockerfile" "$platform/poc/openboxes/openboxes-kgarden.war" "$out/kgarden-openboxes/src/"

	echo "ERPNext (committed HEAD, as build-erpnext.sh)"
	local ctx="$out/kgarden-erp/src" commits=""
	mkdir -p "$ctx"; cp "$here"/../erpnext/{Containerfile,main-entrypoint.sh,start.sh} "$ctx/"
	for pair in "frappe:$FRAPPE_SRC" "erpnext:$ERPNEXT_SRC" "kgarden:$KGARDEN_SRC"; do
		local name=${pair%%:*} src=${pair#*:} sha
		sha=$(git -C "$src" rev-parse HEAD)
		git init -q -b develop "$ctx/src/$name"
		git -C "$ctx/src/$name" fetch -q --depth 1 "file://$src" "$sha"
		git -C "$ctx/src/$name" reset -q --hard FETCH_HEAD
		commits+="$name=${sha:0:10} "
		echo "  $name ${sha:0:10}"
		[ -z "$(git -C "$src" status --porcelain --untracked-files=no)" ] || echo "  WARNING: $name has uncommitted changes; they are NOT included"
	done
	echo "ERPNEXT_COMMITS=$commits" > "$out/kgarden-erp/build-info"

	echo "OpenMES"
	export_head "$OPENMES_SRC" "$out/kgarden-openmes/src"

	echo "CERP (worktree + frontend built on the Mac)"
	[ -f "$CERP_SRC/frontend/dist/index.html" ] || { echo "build the CERP frontend first: cd $CERP_SRC/frontend && npm run build"; exit 1; }
	rsync -a --exclude .git --exclude node_modules --exclude frontend/dist --exclude '__pycache__' \
		--exclude '.env*' --exclude '.venv' --exclude 'venv' --exclude '*.dump' --exclude '*.sql' --exclude '*.sql.gz' \
		--exclude '*.db' --exclude '*.sqlite*' --exclude '/backups/' \
		"$CERP_SRC/" "$out/kgarden-cerp/src/"
	rsync -a "$CERP_SRC/frontend/dist/" "$out/kgarden-cerp/frontend-dist/"
	python3 - "$CERP_SRC/Dockerfile" "$out/kgarden-cerp/src/Dockerfile.kgarden" <<'PY'
import sys
s = open(sys.argv[1]).read()
a = s.index("FROM node:"); b = s.index("FROM backend-base AS unified")
s = s[:a] + s[b:]
old = "COPY --from=frontend-build /build/dist backend/app/_frontend_dist/"
assert s.count(old) == 1
s = s.replace(old, "COPY --from=frontend-dist / backend/app/_frontend_dist/")
open(sys.argv[2], "w").write(s)
PY

	echo "Planner (committed HEAD)"
	if [ -n "$(git -C "$OPS_SRC" status --porcelain --untracked-files=no)" ]; then
		echo "open-planner-studio has uncommitted changes; commit first"; exit 1
	fi
	(cd "$OPS_SRC" && npm ci --no-audit --no-fund && npm run build && npm run build:platform -- --base /assets/kgarden-planner/)
	mkdir -p "$out/kgarden-planner/web"
	cp "$here/../planner/Dockerfile.web" "$here/../planner/nginx.conf" "$out/kgarden-planner/web/"
	rsync -a "$OPS_SRC/dist/" "$out/kgarden-planner/web/dist/"
	export_head "$OPS_SRC" "$out/kgarden-planner/src"
	echo "OPS_COMMIT=$(git -C "$OPS_SRC" rev-parse HEAD)" > "$out/kgarden-planner/build-info"
	rsync -a "$OPS_SRC/dist-platform/" "$out/kgarden-erp/planner-bundle/"

	du -sh "$out"/* ; echo "staged in $out"
}

export_patched() { # repo base patch-dir dest: upstream commit + patches; refuses if it is not the working copy
	local repo=$1 base=$2 pdir=$3 dest=$4 f n=0
	rm -rf "$dest"; mkdir -p "$dest"; git -C "$repo" archive "$base" | tar -x -C "$dest"
	(cd "$dest" && git init -q && git apply --binary --whitespace=nowarn "$pdir"/*.patch && rm -rf .git)
	while read -r f; do
		[ -L "$repo/$f" ] || [ -d "$repo/$f" ] && continue  # links and submodules (frePPLe odoo_addon)
		cmp -s "$repo/$f" "$dest/$f" || { echo "  differs from the working copy: $f"; n=$((n+1)); }
	done < <(git -C "$repo" ls-files -co --exclude-standard)
	[ $n -eq 0 ] || { echo "  $(basename "$repo"): patches are behind the working copy; update poc/*/patches first"; exit 1; }
	echo "  $(basename "$repo") $base + $(ls "$pdir" | wc -l | tr -d ' ') patches"
}

modules() {
	local out=${1:-$HOME/kbpc07-stage-modules} s
	case "$(basename "$out")" in kbpc07-stage*) ;; *) echo "OUT must be a folder named kbpc07-stage*"; exit 1 ;; esac
	rm -rf "$out"; mkdir -p "$out"
	for s in ${MODULES:-kgarden-crm kgarden-hr kgarden-mrp}; do
		mkdir -p "$out/$s"; cp "$here/$s"/compose.yaml "$here/$s"/.env.example "$out/$s/"
		case $s in
			kgarden-crm) export_patched "$CRM_SRC" "$CRM_BASE" "$platform/poc/crm/patches" "$out/$s/src" ;;
			kgarden-hr) export_patched "$HRM_SRC" "$HRM_BASE" "$platform/poc/hrm/patches" "$out/$s/src" ;;
			kgarden-mrp) # frePPLe's dockerfile wants a source tarball frepple-<v>.tar.gz next to it
				export_patched "$MRP_SRC" "$MRP_BASE" "$platform/poc/mrp/patches" "$out/$s/tmp/frepple-10.0.0"
				mkdir -p "$out/$s/src"; cp "$out/$s/tmp/frepple-10.0.0/contrib/container/dockerfile" "$out/$s/src/Dockerfile"
				tar -czf "$out/$s/src/frepple-10.0.0.tar.gz" -C "$out/$s/tmp" frepple-10.0.0; rm -rf "$out/$s/tmp" ;;
		esac
		[ -d "$here/$s/extra" ] && cp -R "$here/$s/extra/." "$out/$s/"
	done
	du -sh "$out"/*; echo "staged in $out. Send: SYSTEMS='${MODULES:-kgarden-crm kgarden-hr kgarden-mrp}' stage.sh ship $out"
}

ship() {
	local out=${1:-$HOME/kbpc07-stage} d
	for s in $SYSTEMS; do [ -d "$out/$s" ] || { echo "not staged: $s"; exit 1; }; done
	ssh "$HOST" "mkdir -p $(printf '/srv/apps/%s ' $SYSTEMS)"
	for s in $SYSTEMS; do
		# build inputs are replaced exactly; the rest is only added/updated, never deleted
		for d in src web frontend-dist planner-bundle themes; do
			[ -d "$out/$s/$d" ] && rsync -az --delete "$out/$s/$d/" "$HOST:/srv/apps/$s/$d/"
		done
		rsync -az --exclude src --exclude web --exclude frontend-dist --exclude planner-bundle --exclude .env \
			"$out/$s/" "$HOST:/srv/apps/$s/"
	done
	echo "sent. On the machine: create each .env from .env.example (chmod 600), then follow README.md"
}

case "${1:-}" in
	build) shift; build "$@" ;;
	ship) shift; ship "$@" ;;
	modules) shift; modules "$@" ;;
	*) echo "usage: stage.sh build [OUT] | modules [OUT] | ship [OUT]" >&2; exit 2 ;;
esac
