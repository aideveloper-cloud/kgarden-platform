#!/usr/bin/env bash
# Build openboxes-kgarden.war: the release WAR with patches/*.patch applied. Only the patched Groovy
# classes are recompiled (against the WAR's own libraries, Groovy 2.4 / Grails 3.3) and swapped in,
# so no Gradle/Node build is needed. Needs docker (eclipse-temurin:8-jdk) and git.
#   poc/openboxes/build-war.sh [version]   -> poc/openboxes/openboxes-kgarden.war
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ver=${1:-v0.9.9-hotfix1}
mkdir -p "$HOME/.cache"   # under $HOME: Colima only mounts the home folder into its VM
work=$(mktemp -d "$HOME/.cache/openboxes-war.XXXXXX")
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL -o release.war "https://github.com/openboxes/openboxes/releases/download/$ver/openboxes.war"
git clone -q --depth 1 --branch "$ver" https://github.com/openboxes/openboxes.git src
git -C src apply "$here"/patches/*.patch
mkdir x out && (cd x && unzip -q ../release.war 2>/dev/null || true)   # the WAR starts with a launch script
files=$(git -C src diff --name-only | grep '\.groovy$')
docker run --rm -v "$work":/w -w /w eclipse-temurin:8-jdk \
	java -cp "x/WEB-INF/lib/*" org.codehaus.groovy.tools.FileSystemCompiler \
	-cp "x/WEB-INF/classes:x/WEB-INF/lib/*" -d out $(printf 'src/%s ' $files)
python3 - "$here/openboxes-kgarden.war" <<'PY'
import os, sys, zipfile
src = zipfile.ZipFile("release.war")
compiled = {os.path.join(r, f)[len("out/"):] for r, _, fs in os.walk("out") for f in fs}
# drop every class (incl. closures) of a recompiled top-level class, then add the new ones
stems = {p.split("$")[0].removesuffix(".class") for p in compiled}
with zipfile.ZipFile(sys.argv[1], "w") as dst:
    for info in src.infolist():
        n = info.filename
        if n.startswith("WEB-INF/classes/") and n.endswith(".class") and n[len("WEB-INF/classes/"):].split("$")[0].removesuffix(".class") in stems:
            continue
        dst.writestr(info, src.read(n), compress_type=info.compress_type)
    for p in sorted(compiled):
        dst.write("out/" + p, "WEB-INF/classes/" + p, compress_type=zipfile.ZIP_DEFLATED)
print("patched classes:", len(compiled))
PY
python3 "$here/brand-war.py" "$here/openboxes-kgarden.war"   # KGF-Warehouse logo, icon and name
echo "built $here/openboxes-kgarden.war"
