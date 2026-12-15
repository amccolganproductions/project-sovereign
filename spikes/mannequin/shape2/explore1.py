import pathlib
import re

import anny

src = pathlib.Path(anny.__file__).parent
print("anny file", anny.__file__)
for f in src.rglob("*.py"):
    t = f.read_text(encoding="utf-8", errors="ignore")
    if "collapse" in t:
        print(f.name, sorted(set(re.findall(r"[a-z_]*collapse\d+pc", t)))[:30])
for f in src.rglob("*.py"):
    t = f.read_text(encoding="utf-8", errors="ignore")
    if "class Anthropometry" in t:
        i = t.index("class Anthropometry")
        print(f, "\n", t[i:i + 4000])
