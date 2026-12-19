#!/usr/bin/env python3
"""Fresh install on KB-PC-07: write /srv/apps/<system>/.env from .env.example with new random secrets.

    python3 init-env.py [--apps /srv/apps]                 create the .env files that are missing (never overwrites)
    python3 init-env.py --url kgarden-erp=http://192.168.1.30:8003 [--url ...]
                                                          after `kgf-app route`: put a system's address into every
                                                          .env that refers to it (only the URL keys, nothing else)

Prints key names only, never values. Files are written with mode 600.
"""
import argparse, base64, os, re, secrets

SYSTEMS = ["kgarden-keycloak", "kgarden-erp", "kgarden-openboxes", "kgarden-openmes", "kgarden-cerp", "kgarden-planner"]
# keys that get a fresh secret when empty
SECRET_KEYS = {
    "KEYCLOAK_ADMIN_PASSWORD", "POSTGRES_PASSWORD", "ERP_ADMIN_PASSWORD", "PG_SUPERUSER_PASSWORD",
    "OPENBOXES_DB_ROOT_PASSWORD", "OPENBOXES_DB_PASSWORD", "REVERB_APP_SECRET", "ADMIN_PASSWORD",
    "JWT_SECRET", "OPS_API_TOKEN", "APP_KEY",
}
# system -> (key, suffix) pairs that hold its browser address, in any system's .env
URL_KEYS = {
    "kgarden-keycloak": [("KEYCLOAK_URL", "")],
    "kgarden-erp": [("ERP_PUBLIC_URL", ""), ("ERP_URL", "")],
    "kgarden-openboxes": [("OPENBOXES_URL", "/openboxes/")],
    "kgarden-openmes": [("APP_URL", ""), ("OPENMES_URL", ""), ("SANCTUM_STATEFUL_DOMAINS", "@hostport")],
    "kgarden-cerp": [("CERP_PUBLIC_URL", ""), ("CERP_URL", ""), ("ALLOWED_ORIGINS", ""), ("FRONTEND_URL", "")],
}
# keys whose name is shared by several systems: only set them in the owner's own .env
OWN_ONLY = {"APP_URL": "kgarden-openmes", "SANCTUM_STATEFUL_DOMAINS": "kgarden-openmes",
            "ALLOWED_ORIGINS": "kgarden-cerp", "FRONTEND_URL": "kgarden-cerp"}


def secret(key):
    if key == "APP_KEY":
        return "base64:" + base64.b64encode(secrets.token_bytes(32)).decode()
    return secrets.token_hex(24)


def write(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def set_key(text, key, value):
    line = f"{key}={value}"
    text, n = re.subn(rf"^{key}=.*$", lambda m: line, text, flags=re.M)
    return text if n else text + ("" if text.endswith("\n") else "\n") + line + "\n"


def create(apps):
    for s in SYSTEMS:
        d = os.path.join(apps, s)
        env, example = os.path.join(d, ".env"), os.path.join(d, ".env.example")
        if os.path.exists(env):
            print(f"{s}: .env exists, left as it is")
            continue
        if not os.path.exists(example):
            print(f"{s}: no .env.example (not shipped yet?)")
            continue
        text, made = open(example).read(), []
        for key in SECRET_KEYS:
            if re.search(rf"^{key}=$", text, flags=re.M):
                text = set_key(text, key, secret(key))
                made.append(key)
        if s == "kgarden-cerp":  # the app and its database share one password
            pw = re.search(r"^POSTGRES_PASSWORD=(.*)$", text, flags=re.M).group(1)
            text = set_key(text, "OE_DB_PASSWORD", pw)
        build_info = os.path.join(d, "build-info")
        if os.path.exists(build_info):
            for line in open(build_info).read().splitlines():
                k, _, v = line.partition("=")
                text = set_key(text, k, v)
        write(env, text)
        print(f"{s}: .env created, new secrets: {', '.join(sorted(made)) or '-'}")


def set_url(apps, system, url):
    url = url.rstrip("/")
    hostport = re.sub(r"^https?://", "", url)
    for s in SYSTEMS:
        env = os.path.join(apps, s, ".env")
        if not os.path.exists(env):
            continue
        text, changed = open(env).read(), []
        for key, suffix in URL_KEYS[system]:
            if OWN_ONLY.get(key, s) != s and key in OWN_ONLY:
                continue
            if not re.search(rf"^{key}=", text, flags=re.M):
                continue
            value = hostport if suffix == "@hostport" else url + suffix
            text = set_key(text, key, value)
            changed.append(key)
        if system == "kgarden-keycloak" and s == "kgarden-cerp" and re.search(r"^OIDC_ISSUER_URL=", text, flags=re.M):
            text = set_key(text, "OIDC_ISSUER_URL", url + "/realms/kgarden")
            changed.append("OIDC_ISSUER_URL")
        if changed:
            write(env, text)
            print(f"{s}: {', '.join(changed)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--apps", default="/srv/apps")
    ap.add_argument("--url", action="append", default=[], metavar="SYSTEM=URL")
    a = ap.parse_args()
    if a.url:
        for pair in a.url:
            system, _, url = pair.partition("=")
            if system not in URL_KEYS or not url.startswith("http"):
                raise SystemExit(f"bad --url {pair}")
            set_url(a.apps, system, url)
    else:
        create(a.apps)
