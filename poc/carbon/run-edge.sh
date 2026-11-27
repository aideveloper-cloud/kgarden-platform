#!/usr/bin/env bash
# Publish Carbon's Caddy (PUBLIC_PORT, default 8086) and Mailpit (8033) on 127.0.0.1 of ServerKG only. Swarm services can
# only publish on 0.0.0.0, which Colima would forward to the whole LAN, so two plain containers on the
# stack's attachable overlay network forward the ports instead. Run after `deploy.sh deploy`.
set -euo pipefail
export DOCKER_CONTEXT=${DOCKER_CONTEXT:-colima-carbon}
net=${STACK_NAME:-carbon}_internal
edge() { # name host-port target
	docker rm -f "$1" >/dev/null 2>&1 || true
	docker run -d --name "$1" --restart unless-stopped --network "$net" --memory 32m \
		-p "127.0.0.1:$2:$2" alpine/socat:1.8.0.3 "TCP-LISTEN:$2,fork,reuseaddr" "TCP:$3" >/dev/null
	echo "127.0.0.1:$2 -> $3"
}
edge carbon-edge-https ${PUBLIC_PORT:-8086} caddy:${PUBLIC_PORT:-8086}
edge carbon-edge-mail 8033 mailpit:8025
