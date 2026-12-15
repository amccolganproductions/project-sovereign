"""
Keep dims probe — a keep's block heights are ONE helper's (db/keep_dims.py),
grow-only, and ride both tiers' payloads at SERVE time.

THE CONTRACT THIS PINS
----------------------
The settlement tier draws a keep's massing from each block's `h`; the interior
tier stacks its storeys by its own rule. The exterior is the reference (the
castle look, 2026-09-23): a block keeps the plan's height unless the rooms in
it need more, and then it GROWS — in both tiers, because both are served the
same massing. Six things must hold:

  K1  parity: the helper's mirror of the interior's storey rule (LEVEL_HEIGHT,
      WALL_HEIGHT, TALL_WALL, the tall roles and names, the open-air kinds;
      a plan room's role IS what emit_interior writes as `room_role`) and of the
      settlement tier's block tops (a tower's +1.2, a drum's parapet walk)
      is parsed out of InteriorTier.ts and settlementBuildings.ts and agrees.
  K2  grow-only: no block ever comes out lower than the plan's `h`, and a
      block that did not need to grow keeps it exactly (no `h_plan`).
  K3  fit: after growing, every block's rooms fit — the roof deck over its top
      storey (a walk: the walk's floor) is at or under its exterior wall head
      or walk.
  K4  a curtain run keeps one height (a walk counts for every curtain block it
      lies across) and a curtain block holds no room but a walk.
  K5  determinism, and the cached plan is never touched.
  K7  a STANDALONE block (a porch, a gate tower the interior stands among
      its storeys) has no room in it, is no curtain, and rooms cover less than
      STANDALONE_COVER of it; every other block is not standalone.
  K6  SERVE time only, in both payloads: the settlement payload's Keep lot and
      the keep's building payload carry the same heights (and the building
      payload the same castle_style as the lot); the cached layout's bytes are
      unchanged by serving it.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe keep_dims_probe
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

from db import keep_dims as kd  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GAME_SRC = os.path.join(HERE, "..", "..", "game", "src")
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


# --- K1: parity with the two TS files ----------------------------------------------
def read(rel):
    with open(os.path.join(GAME_SRC, rel), "r", encoding="utf-8") as f:
        return f.read()


try:
    it = read(os.path.join("tiers", "InteriorTier.ts"))

    def num(name):
        m = re.search(rf"const {name} = ([0-9.]+);", it)
        return float(m.group(1)) if m else None

    check("K1a LEVEL_HEIGHT / WALL_HEIGHT / TALL_WALL match InteriorTier.ts",
          (num("LEVEL_HEIGHT"), num("WALL_HEIGHT"), num("TALL_WALL"))
          == (kd.LEVEL_HEIGHT, kd.WALL_HEIGHT, kd.TALL_WALL),
          str((num("LEVEL_HEIGHT"), num("WALL_HEIGHT"), num("TALL_WALL"))))
    st = read(os.path.join("render", "interiorStyles.ts"))
    m = re.search(r"export const TALL_ROLES[^=]*= new Set\(\[([^\]]*)\]\)", st)
    roles = sorted(re.findall(r"'([a-z_]+)'", m.group(1))) if m else None
    m2 = re.search(r"export const TALL_NAME = /(.*)/i;", st)
    check("K1b the tall roles and names match interiorStyles.isTallRoom",
          roles == sorted(kd.TALL_ROLES) and bool(m2) and m2.group(1) == kd.TALL_NAME,
          f"{roles} {m2.group(1) if m2 else None!r}")
    uses = re.search(r"rooms\.filter\(\(r\) => tallCastle && isTallRoom\(r\)", it)
    check("K1b2 InteriorTier's tall storeys are isTallRoom's", bool(uses))
    from db.castle_plan import emit_interior as _emit
    import inspect as _inspect
    check("K1b3 emit_interior writes the plan role into the room blob as room_role",
          '"room_role": r["kind"]' in _inspect.getsource(_emit))
    m = re.search(r"export function isOpenAirKind[^{]*\{\s*return ([^;]*);", it)
    open_kinds = sorted(re.findall(r"k === '([a-z_]+)'", m.group(1))) if m else None
    check("K1c the open-air kinds match isOpenAirKind", open_kinds == sorted(kd.OPEN_KINDS), str(open_kinds))
    m = re.search(r"const tallCastle = /([^/]*)/i\.test\(buildingSub\)", it)
    check("K1d a plan-built keep ('Keep') is a tall castle to the interior",
          bool(m) and re.search(m.group(1), "Keep", re.I) is not None)
    sb = read(os.path.join("render", "settlementBuildings.ts"))
    lift = re.findall(r"b\.kind === 'tower' \? b\.h \+ ([0-9.]+) : b\.h", sb)
    check("K1e a tower's body stands b.h + TOWER_LIFT (keepBlock)", lift and all(float(v) == kd.TOWER_LIFT for v in lift),
          str(lift))
    # 77e9eacf (PLAN_T client: a castle served on its real ground...) made the ground argument
    # groundOf(b) (each block on its own bench) instead of `ground`; the b.h + lift is unchanged.
    cyl = re.search(r"drumTower\(wx, wz, \(b\.x2 - b\.x1 \+ \(b\.y2 - b\.y1\)\) / 2, groundOf\(b\), b\.h \+ ([0-9.]+),", sb)
    pb = re.search(r"const pBase = H \+ ([0-9.]+);", sb)
    ph = re.search(r"const pH = ([0-9.]+);", sb)
    got = (float(cyl.group(1)) if cyl else None, (float(pb.group(1)) + float(ph.group(1))) if pb and ph else None)
    check("K1f a drum's walk is b.h + 1.2 + its parapet ring (drumTower)",
          got[0] == kd.TOWER_LIFT and got[1] is not None and abs(got[1] - kd.DRUM_WALK) < 1e-9, str(got))
    # An open roof's pitch is the settlement roof's (openRoof.ts gableRise).
    orf = read(os.path.join("render", "openRoof.ts"))
    pitch_sb = re.search(r"const pitch = Math\.min\(46 \* DEG, Math\.atan\(Math\.min\(6, span \* 0\.45\) / \(span / 2\)\)\);", sb)
    pitch_or = re.search(r"Math\.min\(46 \* \(Math\.PI / 180\), Math\.atan\(Math\.min\(6, span \* 0\.45\) / \(span / 2\)\)\)", orf)
    check("K1g an open roof's pitch mirrors keepBlock's (46 deg, min(6, 0.45 span))", bool(pitch_sb and pitch_or))
    check("K1h InteriorTier's tall storeys leave out keep_dims' open_roof rooms",
          "payload.building.keep_dims?.open_roof" in it
          and bool(re.search(r"isTallRoom\(r\) && !openRoofOf\.has\(r\.id\)", it)))
except (OSError, AttributeError) as exc:
    check("K1 the TS sources are readable", False, str(exc))

# --- the forts, with plans --------------------------------------------------------
forts = [r[0] for r in rows(
    "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
if not forts:
    print("SKIP: this world has no Fortification")
    sys.exit(0)

import world_api  # noqa: E402
from db.castle_plan import load_cached_plan, _plan_path  # noqa: E402
from db.generate_on_demand import layout_path  # noqa: E402

world_api._conn = conn
sample = forts[:: max(1, len(forts) // 8)][:8]
plans = {}
for f in sample:
    try:
        world_api.world_settlement(f)   # builds (and caches) the grounds and the plan
    except Exception as exc:
        print(f"  (no grounds for {f}: {exc})")
        continue
    p = load_cached_plan(f)
    if p and p.get("massing"):
        plans[f] = p
check("K0 the sample has keeps with plan massing", len(plans) >= 3, f"{len(plans)} of {len(sample)}")
if not plans:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

# --- K2/K3/K4 per plan -------------------------------------------------------------
grew = 0
bad2, bad3, bad4 = [], [], []
for f, p in plans.items():
    d = kd.keep_dims(p)
    shell = kd.shell_massing(p, d)
    for i, (b, blk, sb_) in enumerate(zip(p["massing"], d["blocks"], shell)):
        h0 = float(b["h"])
        if blk["h"] < h0 - 1e-9 or sb_["h"] < h0 - 1e-9:
            bad2.append((f, i))
        if blk["grown"]:
            grew += 1
            if sb_.get("h_plan") != b["h"]:
                bad2.append((f, i, "h_plan"))
        elif "h_plan" in sb_ or sb_["h"] != b["h"]:
            bad2.append((f, i, "untouched"))
        if blk["need"] is not None and blk["need"] > kd.exterior_walk(b, blk["h"]) + kd.EPS + 1e-6:
            bad3.append((f, i, blk["need"], kd.exterior_walk(b, blk["h"])))
    rooms_of = kd.assign_rooms(p)
    for i, b in enumerate(p["massing"]):
        if b.get("kind") == "wall" and any(k not in kd.WALK_KINDS for _r, k in rooms_of[i]):
            bad4.append((f, i, "non-walk room in a curtain block"))
    # one height per curtain run: equal-sized touching wall boxes (the builder's
    # own run test, settlementBuildings wallRuns) share h
    walls = [(i, b) for i, b in enumerate(p["massing"]) if b.get("kind") == "wall"]
    for (i, a), (j, b) in zip(walls, walls[1:]):
        same = (abs((a["x2"] - a["x1"]) - (b["x2"] - b["x1"])) < 0.08
                and abs((a["y2"] - a["y1"]) - (b["y2"] - b["y1"])) < 0.08)
        step = ((a["x1"] + a["x2"] - b["x1"] - b["x2"]) ** 2 + (a["y1"] + a["y2"] - b["y1"] - b["y2"]) ** 2) ** 0.5 / 2
        if same and 0.3 <= step <= max(a["x2"] - a["x1"], a["y2"] - a["y1"]) and shell[i]["h"] != shell[j]["h"] \
                and a["h"] == b["h"]:
            bad4.append((f, i, j, "a run split in height"))
check("K2 grow-only: no block lower than the plan's h; an ungrown block untouched", not bad2, str(bad2[:4]))
bad7 = []
standing = 0
for f, p in plans.items():
    d = kd.keep_dims(p)
    cover = kd._room_cover(p)
    for i, (b, blk) in enumerate(zip(p["massing"], d["blocks"])):
        want = blk["top_z"] is None and b.get("kind") != "wall" and cover(b) < kd.STANDALONE_COVER
        if bool(blk.get("standalone")) != want:
            bad7.append((f, i))
        standing += bool(blk.get("standalone"))
check("K7 standalone = roomless, no curtain, rooms cover under STANDALONE_COVER", not bad7, str(bad7[:4]))
print(f"  {standing} standalone blocks")
# K8: a great hall or chapel on its block's top storey opens into its roof —
# it is shipped in open_roof with its block's eaves, and it does not make its
# storey tall (a tall room with a storey over it in its block still does).
bad8 = []
opened = 0
for f, p in plans.items():
    d = kd.keep_dims(p)
    rooms_of = kd.assign_rooms(p)
    want = {}
    for i, rs in rooms_of.items():
        top = max((r.get("z", 0) for r, _k in rs), default=None)
        for r, _k in rs:
            if top is not None and r.get("z", 0) == top and kd.is_tall_room(r):
                want.setdefault(r["key"], i)
    got = {o["key"]: o["block"] for o in d.get("open_roof") or []}
    if got != want:
        bad8.append((f, "keys", sorted(got), sorted(want)))
    for o in d.get("open_roof") or []:
        if abs(o["eaves"] - kd.exterior_walk(p["massing"][o["block"]], d["blocks"][o["block"]]["h"])) > 1e-6:
            bad8.append((f, o["key"], "eaves"))
    ly_open, _g = kd.storey_heights(p, got)
    ly_all, _g2 = kd.storey_heights(p, {})
    open_z = {r["z"] for r in p["rooms"] if r.get("key") in got}
    for z in open_z:
        others = [r for r in p["rooms"] if r.get("z") == z and kd.is_tall_room(r) and r.get("key") not in got]
        pitch_open = ly_open(z + 1) - ly_open(z)
        if not others and abs(pitch_open - kd.LEVEL_HEIGHT) > 1e-9:
            bad8.append((f, z, "open storey not normal", pitch_open))
    opened += len(got)
check("K8 a top-storey great hall or chapel opens into its roof: shipped, eaves, a normal storey",
      not bad8, str(bad8[:3]))
print(f"  {opened} rooms open to their roof")
check("K3 after growing, every block's rooms fit under its wall head / walk", not bad3, str(bad3[:4]))
check("K4 a curtain block holds walks only, and a curtain run keeps one height", not bad4, str(bad4[:4]))
print(f"  {len(plans)} keeps, {sum(len(p['massing']) for p in plans.values())} blocks, {grew} grown")

# --- K5: deterministic, and the plan cache untouched ---------------------------------
f0 = sorted(plans)[0]
before = open(_plan_path(f0), "rb").read()
a = json.dumps(kd.keep_dims(load_cached_plan(f0)), sort_keys=True)
b = json.dumps(kd.keep_dims(load_cached_plan(f0)), sort_keys=True)
kd.shell_massing(load_cached_plan(f0))
check("K5 the same plan answers the same heights, and its cache is untouched",
      a == b and open(_plan_path(f0), "rb").read() == before)

# --- K6: serve time, both payloads ---------------------------------------------------
# A fort whose keep GREW, when the sample has one (so the check has teeth).
f6 = next((f for f in sorted(plans) if any(x["grown"] for x in kd.keep_dims(plans[f])["blocks"])), f0)
lp = layout_path(f6)
lbefore = open(lp, "rb").read()
sp = world_api.world_settlement(f6)
blds = sp["layout"].get("buildings") or []
# Estate forts (PLAN_ESTATES E5a, b39fa2a5 / e86e4662) serve their estate layout under their own
# id, with the Keep lot carried inside features[kind=='castle'].keep rather than layout.buildings.
kidx = next((i for i, x in enumerate(blds) if x.get("name") == "Keep"), None)
cf = None
if kidx is not None:
    keep = blds[kidx]
else:
    cf = next((x for x in sp["layout"].get("features") or []
               if isinstance(x, dict) and x.get("kind") == "castle" and x.get("keep")), None)
    assert cf is not None and cf.get("keep_lot_index") is not None, f"no Keep lot in settlement payload for {f6}"
    kidx = cf["keep_lot_index"]
    keep = cf["keep"]
want = kd.shell_massing(plans[f6])
check("K6a the settlement Keep lot carries keep_dims' massing",
      [m.get("h") for m in keep.get("massing") or []] == [m["h"] for m in want])
check("K6b the cached layout's bytes are unchanged by serving it, and hold the plan's heights",
      open(lp, "rb").read() == lbefore
      and [m.get("h") for m in json.loads(lbefore)["buildings"][kidx].get("massing") or []]
      == [m["h"] for m in plans[f6]["massing"]])
sid = world_api.world_settlement_lot(f6, kidx)["structure_id"]
bp = world_api.world_building(sid)["building"]
check("K6c the keep's building payload carries the same heights",
      [m.get("h") for m in bp.get("massing") or []] == [m["h"] for m in want])
kl = bp.get("keep_lot") or {}
check("K6d ...and the Keep lot as served, at its index, with the lot's own style",
      kl.get("index") == kidx
      and [m.get("h") for m in (kl.get("lot") or {}).get("massing") or []] == [m["h"] for m in want]
      and json.dumps((kl.get("lot") or {}).get("style"), sort_keys=True)
      == json.dumps(keep.get("style"), sort_keys=True)
      and json.dumps(bp.get("style"), sort_keys=True) == json.dumps(keep.get("style"), sort_keys=True))
if cf is None:
    door = sp["doors"].get(keep.get("structure_id") or f"lot:{kidx}") or sp["doors"].get(f"lot:{kidx}")
    check("K6e ...and the settlement payload's door for it",
          door is not None and kl.get("door") is not None
          and abs(door[0] - kl["door"][0]) < 1e-6 and abs(door[1] - kl["door"][1]) < 1e-6,
          f"{door} vs {kl.get('door')}")
else:
    from db.generate_on_demand import castle_to_town
    import math as _math
    sill = (keep.get("door") or {}).get("sill")
    kl_est = (castle_to_town(cf, json.loads(lbefore), (plans[f6].get("site") or {}).get("shift"),
                             kl["door"][0], kl["door"][1])
              if kl.get("door") is not None else None)
    # _town_keep_door overrides kl["door"] when > 1.0 m from the plan entrance (exact to rounding 0.02 m);
    # within 1.0 m _keep_lot_for uses the grown shell's door.
    check("K6e ...and the settlement payload's door for it",
          sill is not None and kl_est is not None
          and _math.hypot(sill[0] - kl_est[0], sill[1] - kl_est[1]) <= 1.05,
          f"{sill} vs {kl_est}")
# Another structure in the same grounds carries no keep exterior.
if cf is None:
    other = next((i for i, x in enumerate(blds) if x.get("name") not in ("Keep",)
                  and x.get("shape") not in ("wall", "tower", "gate", "moat", "well", "garden")), None)
else:
    other = next((x["fort_lot_index"] for x in cf.get("lots") or []
                  if x.get("fort_lot_index") is not None and x.get("name") not in ("Keep",)
                  and x.get("shape") not in ("wall", "tower", "gate", "moat", "well", "garden")), None)
if other is not None:
    try:
        osid = world_api.world_settlement_lot(f6, other)["structure_id"]
        ob = world_api.world_building(osid)["building"]
        check("K6f an outbuilding in the grounds is not handed the keep's massing",
              not ob.get("massing") and not ob.get("keep_lot") and not ob.get("style"))
    except Exception as exc:
        print(f"  (no outbuilding to open: {exc})")

# --- K9: rotated enclosure ranges (bug 20261209-154433) ----------------------------
# An enclosure range whose raw massing rect is the unturned local rect of turned
# rooms (like Northwatch's Great Hall + Screens Passage at yaw=161.6 deg) must be
# assigned those rotated rooms and NEVER marked standalone=True (which buried its
# courtyard doors under a permanent solid exterior KeepShell on Floor 1).
_enc_plan = {
    "archetype": "enclosure",
    "entrance": {"room": "screens", "x": 0.0, "y": 0.0},
    "massing": [
        {"kind": "range", "roof": "gable", "x1": 20.0, "y1": 0.0, "x2": 38.0, "y2": 12.0, "h": 11.2},
    ],
    "rooms": [
        {"key": "great_hall", "name": "Great Hall", "kind": "great_hall", "z": 0,
         "rect": [20.0, 0.0, 34.0, 12.0], "yaw": 161.64, "pivot": [18.0, 14.0]},
        {"key": "screens", "name": "Screens Passage", "kind": "screens", "z": 0,
         "rect": [34.0, 0.0, 38.0, 12.0], "yaw": 161.64, "pivot": [18.0, 14.0]},
    ],
}
_enc_dims = kd.keep_dims(_enc_plan)
_enc_blk = _enc_dims["blocks"][0]
_enc_open = {o["key"] for o in _enc_dims.get("open_roof") or []}
check("K9 rotated enclosure range holds its turned rooms and is never standalone",
      not _enc_blk["standalone"]
      and _enc_blk["top_z"] == 0
      and _enc_blk["rooms"] == ["great_hall", "screens"]
      and "great_hall" in _enc_open,
      str(_enc_blk))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
