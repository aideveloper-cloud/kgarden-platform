#!/usr/bin/env python3
"""Show OpenBoxes as K Garden's warehouse system (KGF-Warehouse) in a built WAR, in place.

    python3 poc/openboxes/brand-war.py poc/openboxes/openboxes-kgarden.war

* the header logo (assets/openboxes_logo_40x40.jpg, what `openboxes.logo.url` points at) and both
  favicons become the KGF mark (brand/);
* "OpenBoxes" in the screen texts (messages*.properties, used by the pages and the React screens) and in
  the compiled page templates (gsp_*.class: the browser tab title, the footer) becomes "KGF-Warehouse";
  "Powered by OpenBoxes" becomes "K Garden & Fence".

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
    "WEB-INF/classes/assets/openboxes_logo_40x40.jpg": HERE / "brand/kgf-mark-40.jpg",
    "WEB-INF/classes/assets/favicon.ico": HERE / "brand/favicon.ico",
    "images/favicon.ico": HERE / "brand/favicon.ico",
}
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
    return "".join(out).encode("iso-8859-1")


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
        for info in src.infolist():
            data = src.read(info.filename)
            new = data
            if info.filename in FILES:
                new = FILES[info.filename].read_bytes()
            elif re.fullmatch(r"WEB-INF/classes/messages(_[A-Za-z_]+)?\.properties", info.filename):
                new = rebrand_messages(data)
            elif info.filename.startswith("WEB-INF/classes/gsp_") and info.filename.endswith(".class") and b"OpenBoxes" in data:
                new = rebrand_class(data)
            changed += new != data
            dst.writestr(info, new, compress_type=info.compress_type)
    os.replace(tmp, war)
    print(f"branded {war}: {changed} files changed")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(HERE / "openboxes-kgarden.war"))
