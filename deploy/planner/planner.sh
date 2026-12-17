#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OPS="${OPS_DIR:-$HOME/Desktop/KGOffice/open-planner-studio}"
REMOTE_DIR="server/apps/kgarden-planner"
PLATFORM_BASE="/assets/kgarden-planner/"

tag() {
  local sha
  sha="$(git -C "$OPS" rev-parse --short HEAD)"
  echo "$(date +%Y%m%d)-$sha"
}

build() {
  local t sha ctx
  t="$(tag)"
  sha="$(git -C "$OPS" rev-parse HEAD)"
  if [ -n "$(git -C "$OPS" status --porcelain --untracked-files=no)" ]; then
    echo "open-planner-studio has uncommitted changes; commit first" >&2
    exit 1
  fi
  (cd "$OPS" && npm ci --no-audit --no-fund && npm run build && npm run build:platform -- --base "$PLATFORM_BASE")
  echo "$sha" > "$OPS/dist-platform/COMMIT"
  ctx="$(mktemp -d)"
  trap 'rm -rf "$ctx"' RETURN
  cp "$HERE/Dockerfile.web" "$HERE/nginx.conf" "$ctx/"
  cp -R "$OPS/dist" "$ctx/dist"
  docker build --build-arg OPS_COMMIT="$sha" -f "$ctx/Dockerfile.web" -t "kgarden/planner-web:$t" -t kgarden/planner-web:latest "$ctx"
  docker build --label "org.kgarden.commits=open-planner-studio=$sha" -f "$OPS/headless/server/Dockerfile" -t "kgarden/planner-api:$t" -t kgarden/planner-api:latest "$OPS"
  echo "built tag $t"
}

ship() {
  local host="${1:?usage: planner.sh ship user@host}" t
  t="$(tag)"
  docker save "kgarden/planner-web:$t" "kgarden/planner-web:latest" "kgarden/planner-api:$t" "kgarden/planner-api:latest" \
    | gzip | ssh "$host" 'export PATH=/opt/homebrew/bin:$PATH; gunzip | docker load'
  ssh "$host" "mkdir -p ~/$REMOTE_DIR/platform"
  scp "$HERE/compose.yaml" "$host:$REMOTE_DIR/compose.yaml"
  if [ "$(cat "$OPS/dist-platform/COMMIT" 2>/dev/null)" != "$(git -C "$OPS" rev-parse HEAD)" ]; then
    echo "dist-platform is not from HEAD; run planner.sh build first" >&2
    exit 1
  fi
  rsync -a --delete "$OPS/dist-platform/" "$host:$REMOTE_DIR/platform/"
  ssh "$host" "cd ~/$REMOTE_DIR && grep -qs '^PLANNER_TAG=' .env && sed -i '' 's/^PLANNER_TAG=.*/PLANNER_TAG=$t/' .env || echo 'PLANNER_TAG=$t' >> .env
    grep -qs '^OPS_API_TOKEN=' .env || echo \"OPS_API_TOKEN=\$(openssl rand -hex 24)\" >> .env
    chmod 600 .env
    export PATH=/opt/homebrew/bin:\$PATH
    docker compose up -d
    docker compose ps"
}

case "${1:-}" in
  build) build ;;
  ship) shift; ship "$@" ;;
  *) echo "usage: planner.sh build | ship user@host" >&2; exit 2 ;;
esac
