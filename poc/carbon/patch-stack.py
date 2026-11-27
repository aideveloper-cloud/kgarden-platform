"""Adapt Carbon's simple-docker-caddy stack for the Phase 0 test on ServerKG.

Run inside contrib/deploying/simple-docker-caddy of a Carbon checkout; rewrites docker-compose.prod.yml
and Caddyfile in place (deploy files only, no app code):
  * Caddy serves *.carbon.localhost with its internal CA on 443 only (port 80 is taken on ServerKG,
    and there is no public DNS), and answers those names inside the overlay network too, so the apps'
    server-side calls to SUPABASE_URL reach it. The apps trust Caddy's root via NODE_EXTRA_CA_CERTS.
  * Mailpit catches all email (sign-in is by magic link).
  * No Swarm service publishes a port: Swarm binds 0.0.0.0, which Colima forwards to every
    interface of ServerKG. run-edge.sh publishes Caddy and Mailpit on 127.0.0.1 only instead.
"""
import pathlib, sys

stack = pathlib.Path("docker-compose.prod.yml")
s = stack.read_text()
new = s

def sub(old, rep, count=1):
    global new
    n = new.count(old)
    if n != count:
        sys.exit(f"expected {count} x {old[:60]!r}, found {n}")
    new = new.replace(old, rep)

# caddy: no published ports (run-edge.sh), and the public names as aliases on the overlay network
sub("""    ports:
      - target: 80
        published: 80
        mode: host
      - target: 443
        published: 443
        mode: host
      - target: 443
        published: 443
        protocol: udp
        mode: host
""", """""")
sub("""  caddy:
    image: caddy:2-alpine
    networks: [internal]
""", """  caddy:
    image: caddy:2-alpine
    networks:
      internal:
        aliases: ["${ERP_HOST}", "${MES_HOST}", "${SUPABASE_HOST}"]
""")
# erp + mes trust Caddy's internal CA
for app in ("erp", "mes"):
    sub(f"""  {app}:
    image: ${{CARBON_IMAGE_{app.upper()}:-carbon/{app}:latest}}
""", f"""  {app}:
    image: ${{CARBON_IMAGE_{app.upper()}:-carbon/{app}:latest}}
    # Phase 0: trust Caddy's internal CA (self-signed *.carbon.localhost)
""")
sub("""      SMTP_FROM: ${SMTP_FROM:-}
    volumes:
      - *shim
""", """      SMTP_FROM: ${SMTP_FROM:-}
      NODE_EXTRA_CA_CERTS: /caddy-data/caddy/pki/authorities/local/root.crt
    volumes:
      - *shim
      - caddy-data:/caddy-data:ro
""", count=2)
# mailpit
sub("""  # ──────────────────────────── Data plane ───────────────────────────────────
""", """  # Phase 0: catches every email (magic links, invites). UI through run-edge.sh.
  mailpit:
    image: axllent/mailpit:v1.27
    networks: [internal]
    deploy:
      <<: *restart
      replicas: 1
      resources:
        limits:
          memory: 128M

  # ──────────────────────────── Data plane ───────────────────────────────────
""")
stack.write_text(new)

pathlib.Path("Caddyfile").write_text("""# Phase 0 test (ServerKG): internal CA, no ACME, no HSTS.
{
\tservers {
\t\ttrusted_proxies static private_ranges
\t}
}

{$ERP_HOST} {
\ttls internal
\treverse_proxy erp:3000
}

{$MES_HOST} {
\ttls internal
\treverse_proxy mes:3000
}

{$SUPABASE_HOST} {
\ttls internal
\treverse_proxy gateway:8000
}
""")
print("patched docker-compose.prod.yml and Caddyfile")
