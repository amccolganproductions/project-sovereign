"""
Castle style probe — how a castle LOOKS (db/castle_style.py) is one pure,
deterministic resolver, and it rides the Keep lot at SERVE time only.

THE CONTRACT THIS PINS
----------------------
Every castle used to be the same ashlar with a random 1-of-3 tint. The style
resolver now reads the lord's rank and wealth, where the castle stands, and
the realm's map colour, and the settlement endpoint attaches the result to the
Keep lot as `style`. Three things must hold for that to stay true:

  S1  determinism: the same fort answers the same style, call after call and
      on a fresh connection (no rng state, no hash() salt, no dict order).
  S2  rank and wealth map as designed: kings and dukes crisp ashlar; a count
      squared rubble with ashlar dressings (full dressings when rich); rough
      rubble for the landless, a poor count and a count's border keep. The
      "... Castle" step castle_tier() adds comes back off as wealth.
  S3  region maps as designed: upland granite (a high coast too), coast
      limestone, the low river vales red sandstone, the rest sandstone.
  S4  the banner is the POLITICAL OVERLAY's map colour, bit for bit: the
      palette is parsed out of game/src/world/PoliticalOverlay.ts and the
      hash checked against values computed by its own JavaScript.
  S5  every fort of the world resolves to a complete, valid style.
  S6  SERVE time only: /api/world/settlement/<fort> carries `style` on the
      Keep lot, and the cached layout on disk never does — its bytes are the
      same before and after the request (castle_grounds' identity law).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe castle_style_probe
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import castle_style as cs  # noqa: E402

DB_PATH = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


forts = [r[0] for r in rows(
    "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
if not forts:
    print("SKIP: this world has no Fortification")
    sys.exit(0)

# --- S1: determinism ----------------------------------------------------------
sample = forts[:: max(1, len(forts) // 12)][:12]
first = {f: cs.castle_style(conn, f, None) for f in sample}
again = {f: cs.castle_style(conn, f, None) for f in sample}
check("S1 the same fort answers the same style twice",
      all(json.dumps(first[f], sort_keys=True) == json.dumps(again[f], sort_keys=True) for f in sample))
conn2 = kuzu.Connection(db)
fresh = {f: cs.castle_style(conn2, f, None) for f in sample}
check("S1b and on a fresh connection",
      all(json.dumps(first[f], sort_keys=True) == json.dumps(fresh[f], sort_keys=True) for f in sample))
plan = {"tier": 2, "style": {"tint": [1.07, 1.0, 0.88]}}
check("S1c a plan's tier and tint are read the same way every time",
      json.dumps(cs.castle_style(conn, forts[0], plan), sort_keys=True)
      == json.dumps(cs.castle_style(conn, forts[0], dict(plan)), sort_keys=True))

# --- S2: rank and wealth ---------------------------------------------------------
BASE = {"county": "c1", "duchy": "d1", "kingdom": "k1", "elevation": 0.4,
        "sea_px": None, "mountain": False, "river": False, "border": False}


def style_for(rank, rich=False, **over):
    return cs.resolve_style("loc_probe_fort", {**BASE, **over}, rank, rich)


check("S2a a king's castle is crisp ashlar", style_for(4)["masonry"] == "ashlar")
check("S2b a duke's castle is crisp ashlar", style_for(3)["masonry"] == "ashlar")
s = style_for(2)
check("S2c a count's is squared rubble with ashlar dressings",
      s["masonry"] == "squared_rubble" and s["dressing"] == "some", f"{s['masonry']}/{s['dressing']}")
s = style_for(2, rich=True)
check("S2d a rich count's is fully dressed",
      s["masonry"] == "squared_rubble" and s["dressing"] == "full" and s["wealth"] == "rich",
      f"{s['masonry']}/{s['dressing']}/{s['wealth']}")
s = style_for(2, mountain=True)
check("S2e a poor count (mountain, no sea, no river) builds rough rubble",
      s["masonry"] == "rough_rubble" and s["wealth"] == "poor", f"{s['masonry']}/{s['wealth']}")
check("S2f a count's border keep is rough rubble", style_for(2, border=True)["masonry"] == "rough_rubble")
check("S2g a landless keep is rough rubble", style_for(1)["masonry"] == "rough_rubble")
check("S2h a rich border count keeps his dressings",
      style_for(2, rich=True, border=True)["masonry"] == "squared_rubble")
check("S2i rank comes off the plan, the Castle step back off as wealth",
      cs.rank_of(None, "x", {"tier": 3}, "Tonsea Castle") == (2, True)
      and cs.rank_of(None, "x", {"tier": 3}, "Tonsea Keep") == (3, False)
      and cs.rank_of(None, "x", {"tier": 5}, "Great Castle") == (4, True),
      f"{cs.rank_of(None, 'x', {'tier': 3}, 'Tonsea Castle')}")

# --- S3: region ------------------------------------------------------------------
reg = lambda **o: cs.region_of({**BASE, **o})  # noqa: E731
check("S3a high ground is upland granite",
      reg(elevation=0.72) == "upland" and style_for(2, elevation=0.72)["stone"] == "granite")
check("S3b a county against the mountains is upland above 0.3",
      reg(elevation=0.4, mountain=True) == "upland" and reg(elevation=0.25, mountain=True) != "upland")
check("S3c a fort by the sea is coast limestone",
      reg(sea_px=12.0) == "coast" and style_for(2, sea_px=12.0)["stone"] == "limestone")
check("S3d a high sea cliff stays granite", reg(elevation=0.75, sea_px=8.0) == "upland")
check("S3e a county that only borders a distant sea is not coast", reg(sea_px=60.0) != "coast")
check("S3f a river county is a red-sandstone vale",
      reg(river=True) == "vale" and style_for(2, river=True)["stone"] == "red_sandstone")
check("S3g low ground is a vale too", reg(elevation=0.1) == "vale")
check("S3h the rest of the lowland is sandstone",
      reg() == "lowland" and style_for(2)["stone"] == "sandstone")
up, low = style_for(2, elevation=0.72), style_for(2)
check("S3i an upland castle weathers mossier than a lowland one",
      up["weathering"]["moss"] > low["weathering"]["moss"])

# --- S4: the realm's map colour -------------------------------------------------
overlay = os.path.join(os.path.dirname(__file__), "..", "..", "game", "src", "world", "PoliticalOverlay.ts")
try:
    src = open(overlay, encoding="utf-8").read()
    block = src[src.index("const REALM_PALETTE"):]
    block = block[:block.index("];")]
    ts_palette = [tuple(float(x) for x in m) for m in re.findall(r"\[([\d.]+),\s*([\d.]+),\s*([\d.]+)\]", block)]
    check("S4a the palette is the political overlay's", ts_palette == [tuple(c) for c in cs.REALM_PALETTE],
          f"{len(ts_palette)} TS colours")
    check("S4b the overlay still hashes realms the way castle_style mirrors",
          "((h ^ id.charCodeAt(i)) * 16777619) >>> 0" in src and "h % REALM_PALETTE.length" in src)
except (OSError, ValueError) as exc:
    check("S4a the palette is the political overlay's", False, f"cannot read {overlay}: {exc}")
# Computed by PoliticalOverlay.ts's own realmColor hash under node.
JS = {"loc_031db3ad-231b-4ad3-ab6a-673489ce28e6": 1377792458, "loc_b1ab6a96-0000": 2405068100,
      "k": 3993778408, "": 2166136261, "loc_Kingdom_1": 1524462312}
check("S4c the hash matches JavaScript's, double-precision multiply and all",
      all(cs.realm_hash(k) == v for k, v in JS.items()),
      str({k: cs.realm_hash(k) for k in JS}))

# --- S5: every fort of the world --------------------------------------------------
KEYS = {"version", "rank", "wealth", "border", "region", "stone", "masonry", "dressing", "stone_tint",
        "dressing_tint", "limewash", "limewash_tint", "roof", "roof_tint", "cone", "cone_tint",
        "weathering", "banner"}
bad = []
styles = {}
for f in forts:
    st = cs.castle_style(conn, f, None)
    styles[f] = st
    ok = (KEYS <= set(st) and st["stone"] == cs.REGION_STONE[st["region"]]
          and st["masonry"] in ("ashlar", "squared_rubble", "rough_rubble")
          and all(0.0 <= v <= 1.0 for v in st["weathering"].values())
          and all(0.0 <= c <= 1.0 for c in st["stone_tint"] + st["dressing_tint"])
          and (st["limewash_tint"] is not None) == st["limewash"])
    if not ok:
        bad.append(f)
check("S5a every fort resolves to a complete, valid style", not bad, f"{len(bad)} bad: {bad[:3]}")
check("S5b every fort with a county flies a banner",
      all(styles[f]["banner"] for f in forts if cs.site_facts(conn, f)["county"]))
washed = sum(1 for st in styles.values() if st["limewash"])
check("S5c limewash is a minority", 0 < washed < len(forts) * 0.4 or len(forts) < 5,
      f"{washed}/{len(forts)}")
print(f"  regions {sorted({s['region'] for s in styles.values()})}, "
      f"masonry {sorted({s['masonry'] for s in styles.values()})}, limewashed {washed}/{len(forts)}")

# --- S6: serve time, never the cache ----------------------------------------------
import world_api  # noqa: E402
from db.generate_on_demand import layout_path  # noqa: E402

def _keep_of(payload):
    """The Keep lot as served: on layout['buildings'] for a grounds fort, or on the castle feature
    (features[kind=='castle'].keep) for an estate fort (PLAN_ESTATES E5a, world_api._town_castle_view)."""
    lay = payload.get("layout") or {}
    k = next((b for b in lay.get("buildings") or [] if b.get("name") == "Keep"), None)
    if k is not None:
        return k
    return next((f.get("keep") for f in lay.get("features") or []
                 if isinstance(f, dict) and f.get("kind") == "castle" and isinstance(f.get("keep"), dict)), None)


world_api._conn = conn
fort = forts[0]
payload = world_api.world_settlement(fort)
keep = _keep_of(payload)
check("S6a the settlement payload's Keep lot carries the style",
      keep is not None and isinstance(keep.get("style"), dict) and KEYS <= set(keep["style"]))
path = layout_path(fort)
before = open(path, "rb").read() if os.path.exists(path) else b""
check("S6b the cached layout holds no style",
      before != b"" and all("style" not in b for b in json.loads(before).get("buildings", [])))
payload2 = world_api.world_settlement(fort)
after = open(path, "rb").read() if os.path.exists(path) else b""
check("S6c the cache's bytes are the same after serving it again", before == after and before != b"")
keep2 = _keep_of(payload2) or {}
check("S6d and the style served is the same style",
      json.dumps(keep2.get("style"), sort_keys=True) == json.dumps((keep or {}).get("style"), sort_keys=True))
from db.castle_plan import load_cached_plan  # noqa: E402
check("S6e the served style is the resolver's own for that fort and plan",
      json.dumps(keep2.get("style"), sort_keys=True)
      == json.dumps(cs.castle_style(conn, fort, load_cached_plan(fort)), sort_keys=True))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
