"""Print the solved controls of named people (which ones sit at the bound?)."""
import json
import pathlib
import sys

OUT = pathlib.Path(__file__).resolve().parent.parent / "out" / "shape2"
d = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
want = [w.lower() for w in sys.argv[1:]]
for r in d["rows"]:
    if want and not any(w in r["name"].lower() for w in want):
        continue
    big = {k: v for k, v in r["locals"].items() if abs(v) >= 0.3}
    print("    ", {g: r[g] for g in ("cm", "kg", "chest", "shoulder", "upperarm", "calf")})
    print(f"{r['name'][:30]:30s} h {r['h_param']:+.2f} w {r['w_param']:+.2f}  thigh {r['thigh']} hips {r['hips']} waist {r['waist']}")
    print("    ", " ".join(f"{k.replace('-incr','')}={v:+.2f}" for k, v in sorted(big.items())))
