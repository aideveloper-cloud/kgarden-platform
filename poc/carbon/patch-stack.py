"""Adapt Carbon's simple-docker-caddy stack for the Phase 0 test on ServerKG.

Run inside contrib/deploying/simple-docker-caddy of a Carbon checkout; rewrites docker-compose.prod.yml
and Caddyfile in place (deploy files only, no app code):
  * Caddy serves *.carbon.localhost over plain HTTP on ${PUBLIC_PORT} (8086). No public DNS, 443 is
    taken on the dev Mac, and browsers treat http://*.localhost as a secure context, so a test
    browser needs no certificate. It answers those names inside the overlay network too, so the
    apps' server-side calls to SUPABASE_URL reach it. (Production goes through Cloudflare: HTTPS.)
  * Mailpit catches all email (sign-in is by magic link).
  * GoTrue's Keycloak provider for patch 0001's "sign in with employee code" button.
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
      NODE_EXTRA_CA_CERTS: /run/secrets/caddy_root_ca
    volumes:
      - *shim
""", count=2)
# erp + mes + gotrue get Caddy's root CA as a Swarm secret (the caddy-data volume is root-only)
sub("""    secrets:
      - postgres_password
      - jwt_secret
      - anon_key
      - service_role_key
      - session_secret
""", """    secrets:
      - caddy_root_ca
      - postgres_password
      - jwt_secret
      - anon_key
      - service_role_key
      - session_secret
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
# Keycloak sign-in (K Garden patch 0001 adds the button): GoTrue's Keycloak provider. Keycloak runs in
# the other Colima VM; Caddy serves it as http://${KEYCLOAK_HOST}:${PUBLIC_PORT}, so the browser and GoTrue use the
# same address (Keycloak takes the issuer from X-Forwarded-*). GoTrue trusts Caddy's internal CA.
sub("""      GOTRUE_EXTERNAL_AZURE_REDIRECT_URI: ${SUPABASE_AUTH_EXTERNAL_AZURE_REDIRECT_URI:-}
""", """      GOTRUE_EXTERNAL_AZURE_REDIRECT_URI: ${SUPABASE_AUTH_EXTERNAL_AZURE_REDIRECT_URI:-}
      GOTRUE_EXTERNAL_KEYCLOAK_ENABLED: "true"
      GOTRUE_EXTERNAL_KEYCLOAK_CLIENT_ID: ${KEYCLOAK_CLIENT_ID:-carbon}
      GOTRUE_EXTERNAL_KEYCLOAK_SECRET: __KEYCLOAK_CLIENT_SECRET__
      GOTRUE_EXTERNAL_KEYCLOAK_URL: http://${KEYCLOAK_HOST}:${PUBLIC_PORT}/realms/${KEYCLOAK_REALM:-kgarden}
      GOTRUE_EXTERNAL_KEYCLOAK_REDIRECT_URI: ${SUPABASE_URL}/auth/v1/callback
      SSL_CERT_FILE: /run/secrets/caddy_root_ca
""")
sub("""      - smtp_password
      - saml_private_key
    environment:
      GOTRUE_API_HOST: 0.0.0.0
""", """      - smtp_password
      - saml_private_key
      - keycloak_client_secret
      - caddy_root_ca
    environment:
      GOTRUE_API_HOST: 0.0.0.0
""")
sub("""      GOTRUE_MFA_MAX_ENROLLED_FACTORS: 10
    volumes:
      - *shim
""", """      GOTRUE_MFA_MAX_ENROLLED_FACTORS: 10
    volumes:
      - *shim
""")
sub("""  saml_private_key:
    external: true
""", """  saml_private_key:
    external: true
  keycloak_client_secret:
    external: true
  caddy_root_ca:
    external: true
""")
sub("""        aliases: ["${ERP_HOST}", "${MES_HOST}", "${SUPABASE_HOST}"]
""", """        aliases: ["${ERP_HOST}", "${MES_HOST}", "${SUPABASE_HOST}", "${KEYCLOAK_HOST}"]
""")
sub("""      SUPABASE_HOST: ${SUPABASE_HOST}
""", """      SUPABASE_HOST: ${SUPABASE_HOST}
      KEYCLOAK_HOST: ${KEYCLOAK_HOST}
      PUBLIC_PORT: ${PUBLIC_PORT}
""")
stack.write_text(new)

pathlib.Path("Caddyfile").write_text("""# Phase 0 test (ServerKG): plain HTTP on *.localhost, no ACME, no HSTS.
{
\tservers {
\t\ttrusted_proxies static private_ranges
\t}
}

http://{$ERP_HOST}:{$PUBLIC_PORT} {
\treverse_proxy erp:3000
}

http://{$MES_HOST}:{$PUBLIC_PORT} {
\treverse_proxy mes:3000
}

http://{$SUPABASE_HOST}:{$PUBLIC_PORT} {
\treverse_proxy gateway:8000
}

# Keycloak (Phase 0 test, the other Colima VM on this Mac)
http://{$KEYCLOAK_HOST}:{$PUBLIC_PORT} {
\treverse_proxy host.lima.internal:8020
}
""")
print("patched docker-compose.prod.yml and Caddyfile")
