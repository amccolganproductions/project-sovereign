"""Town castle walls probe (PLAN_CT2 T4b): a town castle unwalled at birth shows its ring once its walls work is done.

Open item closed: "A town castle unwalled at birth shows no ring after its walls are built" (finance_works.after_built
now calls generate_on_demand.raise_castle_walls for the county's seat fort). Pure fixture, no world database: a castle
fixture unwalled at birth stands in for the town castle (castle_link, the cached plan and the layout store are stubbed in
generate_on_demand), its town wall's shared arc laid along one stretch of the reserved line.

  W1  before the work: `reserved_curtain` on the layout (the palisade's line), no curtain_level;
  W2  raise_castle_walls: curtain_level stamped, reserved_curtain gone, the ring's lots APPENDED flagged `town_ring`, no
      existing slot moved (names, order, structure ids);
  W3  the ring is kept whole and the lots on the shared arc are FLAGGED `on_arc` (world_api._town_castle_view drops them
      only while the town's wall is BUILT, and palisade.for_town draws the arc); towers matched at w/2 + 1.0;
  W5  raise_built_walls: a county whose works hold walls raises an unvisited town's castle at first serve;
  W4  a second finish changes nothing; a plan with a curtain of its own, and a fort no town lays out, answer False.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_castle_walls_probe
"""
import contextlib
import copy
import io
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_WORLD_DIR", tempfile.mkdtemp())

from shapely.geometry import LineString, Point  # noqa: E402

from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import generate_on_demand as god  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def unwalled_fixture():
    fx = cfx.load()
    for f in fx["forts"]:
        env = dict(f["envelope"])
        with contextlib.redirect_stdout(io.StringIO()):
            p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(f["setting"]["tier"])), {}, envelope=env,
                              site_src={"setting": f["setting"], "joint": f["town_joint"]})
            lay = cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=env)
        if not p.get("curtain") and lay.get("reserved_curtain") and not lay.get("reserved_curtain_fallback"):
            return f["id"], p, lay
    return None, None, None


class Store:
    """The layout file and plan cache of one fort, and the town link, stubbed into generate_on_demand."""

    def __init__(self, fid, plan, lay, feat):
        self.fid, self.plan, self.lay, self.feat = fid, plan, lay, feat
        self._o = (god.castle_link, god.ensure_poi_grounds_layout, god.save_layout, god.load_cached_layout)
        import db.castle_plan as _cp
        self._cp = _cp
        self._lp = _cp.load_cached_plan

    def __enter__(self):
        god.castle_link = lambda c, n: ({"town_id": "t", "fort_id": self.fid, "feat": self.feat} if n == self.fid and self.feat else None)
        god.ensure_poi_grounds_layout = lambda c, n: (self.lay, False)
        god.save_layout = lambda n, d: setattr(self, "lay", d)
        god.load_cached_layout = lambda n: self.lay
        self._cp.load_cached_plan = lambda n: self.plan
        return self

    def __exit__(self, *a):
        god.castle_link, god.ensure_poi_grounds_layout, god.save_layout, god.load_cached_layout = self._o
        self._cp.load_cached_plan = self._lp


fid, plan, lay0 = unwalled_fixture()
if fid is None:
    print("FAIL no unwalled fixture castle")
    sys.exit(1)
S = float(lay0["size"])
check("W1 unwalled before", "reserved_curtain" in lay0 and not lay0.get("curtain_level"))
before = [(b["name"], b.get("structure_id")) for b in lay0["buildings"]]
feat0 = {"x": 0.0, "z": 0.0, "turn_deg": 0.0, "lots": [], "fort_id": fid}

# the whole ring, no arc
with Store(fid, copy.deepcopy(plan), copy.deepcopy(lay0), dict(feat0)) as st:
    check("W2 raise_castle_walls true", god.raise_castle_walls(None, fid) is True)
    lay = st.lay
    check("W2 curtain stamped, reserved line gone", bool(lay.get("curtain_level")) and "reserved_curtain" not in lay)
    check("W2 ring appended, no slot moved",
          [(b["name"], b.get("structure_id")) for b in lay["buildings"][:len(before)]] == before
          and len(lay["buildings"]) > len(before) and all(b.get("town_ring") for b in lay["buildings"][len(before):]))
    full = len(lay["buildings"]) - len(before)
    snap = copy.deepcopy(lay)
    check("W4 second finish changes nothing", god.raise_castle_walls(None, fid) is False and st.lay == snap)

# the same with the town wall's arc laid along one wall run of the ring
runs = [b for b in lay["buildings"][len(before):] if b.get("name") == "Curtain Wall"]
check("W3 fixture ring has wall runs", bool(runs))
if runs:
    r = runs[0]
    import math
    a = math.radians(float(r["angle"]))
    cx, cz = r["x"] - S / 2.0, r["z"] - S / 2.0       # the run's centre in the town's metres (feat at the grounds' centre)
    h = float(r["w"]) / 2.0 + 2.0
    arc = [[cx - math.cos(a) * h, cz - math.sin(a) * h], [cx + math.cos(a) * h, cz + math.sin(a) * h]]
    feat = dict(feat0, shared={"arc": arc})
    with Store(fid, copy.deepcopy(plan), copy.deepcopy(lay0), feat) as st:
        god.raise_castle_walls(None, fid)
        ring = st.lay["buildings"][len(before):]
        al = LineString(arc)
        pts = [Point(b["x"] - S / 2.0, b["z"] - S / 2.0) for b in ring]
        flagged = [b for b in ring if b.get("on_arc")]
        check("W3 the whole ring is kept (served filtered: a dormant town wall draws nothing)", len(ring) == full, f"{len(ring)} of {full}")
        check("W3 the run on the arc is flagged on_arc, the rest is not", 0 < len(flagged) < len(ring), f"{len(flagged)} of {len(ring)}")
        # a tower sits w/2 inside the arc: matched at w/2 + 1.0, never at 1.5 m
        tl = LineString([[0, 3.5], [10, 3.5]])
        check("W3 tower 3.5 m off the arc is on it", god._on_arc({"shape": "tower", "w": 7.0}, tl, Point(5, 0)))
        check("W3 wall 3.5 m off the arc is not", not god._on_arc({"shape": "wall", "w": 7.0}, tl, Point(5, 0)))

# a plan with its own curtain, and a fort no town lays out
with Store(fid, dict(plan, curtain=True), copy.deepcopy(lay0), dict(feat0)):
    check("W4 a castle walled at birth: False", god.raise_castle_walls(None, fid) is False)
with Store(fid, copy.deepcopy(plan), copy.deepcopy(lay0), None):
    check("W4 no town link: False", god.raise_castle_walls(None, fid) is False)

# W5 an unvisited town: raise_built_walls reads the county's works and raises (stubbed county row)
import db.finance_works as fw  # noqa: E402
with Store(fid, copy.deepcopy(plan), copy.deepcopy(lay0), dict(feat0)) as st:
    _o = fw._one
    fw._one = lambda c, q, p=None: ['{"works": {"built": {"walls": {"level": 1}}}}']
    check("W5 built walls raised on first serve", god.raise_built_walls(None, fid) is True and bool(st.lay.get("curtain_level")))
    fw._one = lambda c, q, p=None: ['{"works": {"built": {}}}']
    st.lay = copy.deepcopy(lay0)
    check("W5 no walls built: untouched", god.raise_built_walls(None, fid) is False and "reserved_curtain" in st.lay)
    fw._one = _o

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
