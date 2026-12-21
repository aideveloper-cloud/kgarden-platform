#!/usr/bin/env python3
"""Show OpenBoxes as K Garden's warehouse system (KGF-Warehouse) in a built WAR, in place.

    python3 poc/openboxes/brand-war.py poc/openboxes/openboxes-kgarden.war

* the header logo (assets/openboxes_logo_40x40.jpg, what `openboxes.logo.url` points at) becomes the
  reverse KGF mark on charcoal and both favicons the KGF mark (brand/);
* KGF brand style A (brand/kgf-brand.css: charcoal header, KGF orange for OpenBoxes blue, Prompt and
  Sarabun) is appended to the stylesheets of the page layouts (css/openboxes.css) and of the React screens
  (the main webpack/bundle.<hash>.css), once;
* "OpenBoxes" in the screen texts (messages*.properties, used by the pages and the React screens) and in
  the compiled page templates (gsp_*.class: the browser tab title, the footer) becomes "KGF-Warehouse";
  "Powered by OpenBoxes" becomes "K Garden & Fence";
* Thai: i18n/messages_th.properties (OpenBoxes ships no Thai) is added, and application.yml gets 'th' as
  a supported locale and the default one (a person can still pick another language in their profile).
  OpenBoxes reads the default language from the base messages.properties (LocalizationService, used by the
  React screens), so the base file becomes Thai (plus any English text Thai lacks) and the English texts move
  to messages_en.properties.

Only files are swapped (no recompiling), so it also works on the release WAR. Safe to run twice.
OpenBoxes is EPL-1.0: the source notices inside the WAR are kept. build-war.sh runs this at the end.
"""
import os
import pathlib
import re
import struct
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
BRAND = "KGF-Warehouse"
FILES = {
    "WEB-INF/classes/assets/openboxes_logo_40x40.jpg": HERE / "brand/kgf-mark-40-reverse.jpg",
    "WEB-INF/classes/assets/favicon.ico": HERE / "brand/favicon.ico",
    "images/favicon.ico": HERE / "brand/favicon.ico",
}
BRAND_CSS = HERE / "brand/kgf-brand.css"
BRAND_CSS_MARK = b"/* KGF brand style A"
BRAND_CSS_TARGET = re.compile(r"css/openboxes\.css|webpack/bundle\.[0-9a-f]+\.css")
THAI = HERE / "i18n/messages_th.properties"
THAI_PATH = "WEB-INF/classes/messages_th.properties"
BASE_PATH = "WEB-INF/classes/messages.properties"
EN_PATH = "WEB-INF/classes/messages_en.properties"
# "OpenBoxes" as a word; not "OpenBoxes ID" (the record id column name people import by)
WORD = re.compile(r"\bOpenBoxes\b(?! ID)")


def rebrand_messages(data: bytes) -> bytes:
    text = data.decode("iso-8859-1")   # Java .properties encoding (non-Latin text is \uXXXX escaped)
    out = []
    for line in text.splitlines(keepends=True):
        if line.startswith("react.default.poweredBy.label="):
            line = "react.default.poweredBy.label=K Garden & Fence\n"
        elif "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            line = key + "=" + WORD.sub(BRAND, value)
        out.append(line)
    if not any(l.startswith("locale.th.label=") for l in out):   # the language picker's name for Thai
        out.append(("" if not out or out[-1].endswith("\n") else "\n") + "locale.th.label=\\u0e44\\u0e17\\u0e22\n")
    return "".join(out).encode("iso-8859-1")


def thai_base(english: bytes) -> bytes:
    """Thai texts first, then every English line whose key Thai does not have (so nothing goes missing)."""
    thai = THAI.read_bytes().decode("iso-8859-1")
    keys = {l.partition("=")[0] for l in thai.splitlines() if "=" in l and not l.startswith("#")}
    extra = [l for l in english.decode("iso-8859-1").splitlines()
             if "=" in l and not l.lstrip().startswith("#") and l.partition("=")[0] not in keys]
    text = thai.rstrip("\n") + "\n" + ("# English texts not in i18n/messages_th.properties\n" + "\n".join(extra) + "\n" if extra else "")
    return text.encode("iso-8859-1")


def thai_config(data: bytes) -> bytes:
    """application.yml: default locale Thai, and Thai in the supported list (once)."""
    text = data.decode("utf-8")
    text = re.sub(r"(\n\s+defaultLocale: )'en'", r"\1'th'", text, count=1)
    text = re.sub(r"(\n\s+supportedLocales: \[)(?![^\]]*'th')", r"\1'th', ", text, count=1)
    return text.encode("utf-8")


def rebrand_class(data: bytes) -> bytes:
    """Rename "OpenBoxes" in a compiled page template's (gsp_*.class) text constants, e.g. the default tab
    title <g:layoutTitle default="OpenBoxes"/>. Walks the class file's constant pool and rewrites only UTF-8
    constants (they are referred to by index, never by byte offset, so a longer string is safe)."""
    if data[:4] != b"\xca\xfe\xba\xbe":
        return data
    count = struct.unpack(">H", data[8:10])[0]
    out = bytearray(data[:10])
    i, n = 10, 1
    sizes = {3: 4, 4: 4, 5: 8, 6: 8, 7: 2, 8: 2, 9: 4, 10: 4, 11: 4, 12: 4, 15: 3, 16: 2, 17: 4, 18: 4, 19: 2, 20: 2}
    while n < count:
        tag = data[i]
        if tag == 1:
            length = struct.unpack(">H", data[i + 1:i + 3])[0]
            raw = data[i + 3:i + 3 + length]
            if b"OpenBoxes" in raw and b"/" not in raw:   # text, not a class or method name
                raw = WORD.sub(BRAND, raw.decode("utf-8", "surrogatepass")).encode("utf-8", "surrogatepass")
            out += bytes([1]) + struct.pack(">H", len(raw)) + raw
            i += 3 + length
        else:
            size = sizes[tag]
            out += data[i:i + 1 + size]
            i += 1 + size
        n += 2 if tag in (5, 6) else 1   # long and double take two slots
    out += data[i:]
    return bytes(out)


def main(war: str) -> None:
    tmp = war + ".branding"
    changed = 0
    with zipfile.ZipFile(war) as src, zipfile.ZipFile(tmp, "w") as dst:
        names = set(src.namelist())
        # the English texts: the release's base file, or (already branded once) the moved copy
        english = rebrand_messages(src.read(EN_PATH if EN_PATH in names else BASE_PATH))
        for info in src.infolist():
            if info.filename in (THAI_PATH, EN_PATH):
                continue   # re-added below
            data = src.read(info.filename)
            new = data
            if info.filename in FILES:
                new = FILES[info.filename].read_bytes()
            elif info.filename == BASE_PATH:
                new = thai_base(english)
            elif re.fullmatch(r"WEB-INF/classes/messages(_[A-Za-z_]+)?\.properties", info.filename):
                new = rebrand_messages(data)
            elif BRAND_CSS_TARGET.fullmatch(info.filename):
                # once; the font @import goes first (browsers ignore an @import after other rules), the rest last
                if BRAND_CSS_MARK not in data:
                    lines = BRAND_CSS.read_bytes().splitlines(keepends=True)
                    imports = b"".join(l for l in lines if l.startswith(b"@import"))
                    rest = b"".join(l for l in lines if not l.startswith(b"@import"))
                    head = b""
                    if data.startswith(b"@charset"):   # @charset must stay the very first rule
                        head, _, data_rest = data.partition(b";")
                        head, data = head + b";\n", data_rest.lstrip(b"\n")
                    new = head + imports + data.rstrip(b"\n") + b"\n" + rest
            elif info.filename == "WEB-INF/classes/application.yml":
                new = thai_config(data)
            elif info.filename.startswith("WEB-INF/classes/gsp_") and info.filename.endswith(".class") and b"OpenBoxes" in data:
                new = rebrand_class(data)
            changed += new != data
            dst.writestr(info, new, compress_type=info.compress_type)
        dst.writestr(THAI_PATH, rebrand_messages(THAI.read_bytes()), compress_type=zipfile.ZIP_DEFLATED)
        dst.writestr(EN_PATH, english, compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, war)
    print(f"branded {war}: {changed} files changed")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(HERE / "openboxes-kgarden.war"))
