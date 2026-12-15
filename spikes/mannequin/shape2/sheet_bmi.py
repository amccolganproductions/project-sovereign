"""How do the sheets' kilos sit against their words? BMI by body_fat and body_shape."""
import collections
import json
import pathlib

people = json.loads((pathlib.Path(__file__).resolve().parent / "people_raw.json").read_text(encoding="utf-8"))
by = collections.defaultdict(list)
for p in people:
    ph = p["physique"]
    if p["age_years"] < 16:
        continue
    bmi = ph["weight_kg"] / (ph["height_cm"] / 100) ** 2
    by[("fat", ph["body_fat"])].append(bmi)
    by[("shape", ph["body_shape"])].append(bmi)
    by[("sex", p["sex"])].append(ph["height_cm"])
    print(f"{p['name'][:24]:24s} {p['sex'][0]} {p['age_years']:4.0f}y {ph['height_cm']}cm {ph['weight_kg']}kg BMI {bmi:4.1f} "
          f"fat={ph['body_fat']:9s} shape={ph['body_shape']:7s} waist={ph['waist']:7s} hips={ph['hips']:7s} arms={ph['arms']}")
print()
for k in sorted(by):
    v = by[k]
    print(k, f"n={len(v)} min {min(v):.1f} mean {sum(v)/len(v):.1f} max {max(v):.1f}")
