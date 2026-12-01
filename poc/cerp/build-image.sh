#!/usr/bin/env bash
# Build the K Garden ConstructionERP image (worktree ~/Desktop/phase0/cerp, branch feat/kg-keycloak) on the dev Mac.
# The upstream Dockerfile builds the frontend inside Docker, which needs ~14 GB; Colima has 6 GB. So the frontend
# is built on the Mac first (`npm run build` in frontend/, node_modules borrowed from the main checkout) and this
# script builds the image from a copy of the Dockerfile whose frontend stage is replaced by that dist folder.
#   build-image.sh <tag>      e.g. build-image.sh kgarden/cerp:kg1
set -euo pipefail
SRC=${CERP_SRC:-$HOME/Desktop/phase0/cerp}
TAG=${1:?image tag}
[ -f "$SRC/frontend/dist/index.html" ] || { echo "build the frontend first: cd $SRC/frontend && npm run build"; exit 1; }
DF=$(mktemp "${TMPDIR:-/tmp}/cerp-dockerfile.XXXXXX")
trap 'rm -f "$DF"' EXIT
python3 - "$SRC/Dockerfile" "$DF" <<'PY'
import sys
s = open(sys.argv[1]).read()
a = s.index("FROM node:"); b = s.index("FROM backend-base AS unified")
s = s[:a] + s[b:]
old = "COPY --from=frontend-build /build/dist backend/app/_frontend_dist/"
assert s.count(old) == 1
s = s.replace(old, "COPY --from=frontend-dist / backend/app/_frontend_dist/")
open(sys.argv[2], "w").write(s)
PY
export DOCKER_CONTEXT=${DOCKER_CONTEXT:-colima}
docker build -q -f "$DF" --build-context frontend-dist="$SRC/frontend/dist" -t "$TAG" "$SRC"
