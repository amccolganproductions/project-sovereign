"""
Outdoor lights probe — the keep's outdoor lights as the settlement tier is
served them, and the keep's windows following their rooms (the room-lighting
epic, WP-OUT; plans/room-lighting-build.md section 9 and review amendment 10).

THE CONTRACT THIS PINS
----------------------
The settlement tier draws a castle from its disk-cached plan with no database
(keep_dims.serve_keep); a keep's rooms materialize only when somebody walks
in. So the fires seen from the bailey must come from a PURE function of the
plan — castle_plan.outdoor_light_spots, the very list the furnisher emits as
the courts', walks' and gate passages' AssetPoints (fittings_probe F7) — or
the outside and the inside would disagree about where a brazier stands.

  O1  serve_keep(plan)["outdoor_lights"] is outdoor_light_spots(plan), spot
      for spot and in its order: the same plan-frame (x, y) — the frame the
      served massing and windows are in — its storey (`z`, the z_level), its
      room, its fitting's name and facing (`yaw`), plus the storey's floor
      over grade (`fy`, keep_dims' storey heights, as a window's) and the
      flame `kind` the client draws it as.
  O2  every court (of castle_plan.SMALL_COURT_M2 or more) has a brazier —
      a small court's one fire needs clear ground off its doors' paths,
      which a curtain ward's sliver of yard may not have: those are counted
      and listed, and must stay under one court in ten; every battlements
      room has a light, and every open roof (wider than
      castle_plan.WALK_MAX_W) a cresset; every gate passage a torch.
  O3  every served light's `cls` is light_state.schedule_class of its room's
      role — courts common, walks and gate passages watch — and its `idx` is
      its rank among its own room's lights in SPOT ORDER (the furnisher's
      asset ids are minted at emit time, after the plan: there is no id to
      sort by here; the schedule only ever distinguishes idx 0, and no
      outdoor class reads it at all).
  O4  every served ROOM window (the Keep lot's `windows`) carries
      `light_cls` == light_state.schedule_class of its room's role and
      `light_idx` 0; a sacred room's window in a christian or abrahamic
      castle names the Sanctuary Lamp the furnisher stands there
      (`light_name`), and no other window names anything; the facade fill
      (Phase W: in `windows` itself, `blind`, no room behind it; the
      retired `facade_windows` served empty) carries no class at all.
  O5  deterministic: served twice (the memo cleared between) -> identical.
  O6  castle_plan.light_class (what a room is OWED) agrees with
      light_state.schedule_class (the runtime's, the ONE authority) for every
      role castle_tier knows and either table names.

Pure plan path (solve_plan, no database). With OUTDOOR_PROBE_PLANS set to a
directory of cached `*_plan.json` (a look bench's world copy, say) the same
checks run on every plan in it too — real archetypes, curtains and all.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe outdoor_lights_probe
"""
import collections
import contextlib
import glob
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import castle_plan as cp  # noqa: E402
from db import keep_dims as kd  # noqa: E402
from db import light_state as ls  # noqa: E402
from db.test_castle_plan import fake_manifest  # noqa: E402

PASSED, FAILED = [], []
_fail_counts = collections.Counter()


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        _fail_counts[name.split(" ")[0]] += 1
        if _fail_counts[name.split(" ")[0]] <= 12:
            print("FAIL " + name + (f" — {detail}" if detail else ""))


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


FAITHS = (None, "rel_sunni", "rel_norse", "rel_orthodox", "rel_atheism")
CASES = [(tier, seed) for tier in (1, 2, 3, 4, 5) for seed in (1, 2, 3)]
KIND_OF = {"Brazier": "brazier", "Cresset": "cresset", "Torch Bracket": "torch"}
seen = collections.Counter()
small_bare = []


def serve(plan):
    kd._SERVED.clear()
    return quiet(kd.serve_keep, plan)


def probe_plan(tag, plan):
    sv = serve(plan)
    if sv is None:
        check(f"O1 {tag} serve_keep served the keep", False, "no massing")
        return
    seen["plans"] += 1
    rooms = {r["key"]: r for r in plan["rooms"]}
    lights = sv.get("outdoor_lights")
    check(f"O1 {tag} the keep carries outdoor_lights", isinstance(lights, list), repr(type(lights)))
    lights = lights or []

    # O1: spot for spot
    spots = quiet(cp.outdoor_light_spots, plan, cp.plan_wealth(plan))
    check(f"O1 {tag} one served light per spot", len(lights) == len(spots),
          f"{len(lights)} served vs {len(spots)} spots")
    level_y = kd.shell(plan, sv["dims"])[1]["level_y"]
    for i, (s, L) in enumerate(zip(spots, lights)):
        same = (abs(L["x"] - s["x"]) < 1e-3 and abs(L["y"] - s["y"]) < 1e-3
                and L["z"] == s["z_level"] and L["room"] == s["room_key"] and L["name"] == s["name"]
                and ((L["yaw"] is None) == (s["yaw"] is None))
                and (s["yaw"] is None or abs(L["yaw"] - s["yaw"]) < 1e-3))
        check(f"O1 {tag} light {i} is its spot", same, f"{L} vs {s}")
        check(f"O1 {tag} light {i} stands on its storey's floor",
              abs(L["fy"] - level_y(s["z_level"])) < 1e-3, f"fy {L['fy']} vs {level_y(s['z_level'])}")
        check(f"O1 {tag} light {i} is drawn as its fitting", L["kind"] == KIND_OF.get(s["name"], L["kind"])
              and L["kind"] in ("brazier", "cresset", "torch", "lantern", "lamp", "candle"),
              f"{s['name']} -> {L['kind']}")

    # O2 / O3
    by_room = collections.defaultdict(list)
    for L in lights:
        by_room[L["room"]].append(L)
    for key, r in rooms.items():
        kind = r["kind"]
        here = by_room.get(key, [])
        names = collections.Counter(L["name"] for L in here)
        if kind in cp.COURT_ROLES:
            seen["courts"] += 1
            area = cp._ring_ccw(r)[1].area
            if area >= cp.SMALL_COURT_M2:
                check(f"O2 {tag} {key} court has a brazier", names["Brazier"] >= 1, str(dict(names)))
            elif names["Brazier"] < 1:
                # A SMALL court (a curtain ward's sliver of yard between two
                # doors) owes one fire, but castle_plan._court_fires stands it
                # only on clear ground off every door's path, and a fragment
                # of 20-30 m2 may have none. Counted, not failed: the
                # furnisher's rule, not the serve path's (O1 already holds the
                # served list to the spots).
                seen["small courts with no clear ground"] += 1
                small_bare.append(f"{tag}/{key} {area:.0f} m2")
        if kind == "battlements":
            seen["walks"] += 1
            check(f"O2 {tag} {key} battlements has a light", len(here) >= 1)
            _c, _a, _L, W = cp._axes(cp._ring_ccw(r)[1])
            if W > cp.WALK_MAX_W:
                seen["open roofs"] += 1
                check(f"O2 {tag} {key} open roof has a cresset", names["Cresset"] >= 1, str(dict(names)))
        if kind == "gate_passage":
            seen["gate passages"] += 1
            check(f"O2 {tag} {key} gate passage has a torch", names["Torch Bracket"] >= 1, str(dict(names)))
        for i, L in enumerate(here):
            want = ls.schedule_class(kind)
            check(f"O3 {tag} {key} light {i} class", L["cls"] == want, f"{L['cls']} vs {want}")
            check(f"O3 {tag} {key} light {i} idx is its rank", L["idx"] == i, f"{L['idx']} vs {i}")
    for L in lights:
        role = rooms.get(L["room"], {}).get("kind")
        check(f"O3 {tag} {L['room']} is an outdoor place", role in cp.OUTDOOR_LIGHT_ROLES, str(role))
        if role in cp.COURT_ROLES:
            check(f"O3 {tag} {L['room']} court light is common", L["cls"] == "common", L["cls"])
        elif role in ("battlements", "gate_passage"):
            check(f"O3 {tag} {L['room']} {role} light is watch", L["cls"] == "watch", L["cls"])

    # O4: the windows follow their rooms
    lamp = cp._faith_group(plan.get("faith")) in ("christian", "abrahamic")
    for i, w in enumerate(sv["windows"]):
        if w.get("blind"):
            # (Phase W) the one list carries the facade fill too: blind, no room behind it, no class
            seen["fill windows"] += 1
            check(f"O4 {tag} fill {w.get('id')} carries no class",
                  "light_cls" not in w and "light_idx" not in w and "light_name" not in w, str(w)[:120])
            continue
        role = rooms.get(w["room"], {}).get("kind")
        want = ls.schedule_class(role)
        seen["room windows"] += 1
        check(f"O4 {tag} window {i} ({role}) light_cls", w.get("light_cls") == want,
              f"{w.get('light_cls')} vs {want}")
        check(f"O4 {tag} window {i} light_idx 0", w.get("light_idx") == 0, repr(w.get("light_idx")))
        want_name = "Sanctuary Lamp" if (want == "sacred" and lamp) else None
        check(f"O4 {tag} window {i} ({role}) light_name", w.get("light_name") == want_name,
              f"{w.get('light_name')!r} vs {want_name!r}")
        if want == "none":
            seen["dark-class windows"] += 1

    # O5: deterministic
    again = serve(plan)
    check(f"O5 {tag} outdoor_lights identical served twice",
          json.dumps(again["outdoor_lights"], sort_keys=True) == json.dumps(lights, sort_keys=True))
    check(f"O5 {tag} window classes identical served twice",
          [(w.get("light_cls"), w.get("light_idx"), w.get("light_name")) for w in again["windows"]]
          == [(w.get("light_cls"), w.get("light_idx"), w.get("light_name")) for w in sv["windows"]])
    seen["lights"] += len(lights)


for tier, seed in CASES:
    fort = f"out_{tier}_{seed}"
    faith = FAITHS[(tier + seed) % len(FAITHS)]
    plan = quiet(cp.solve_plan, fort, fake_manifest(tier, seed), {}, faith_id=faith)
    # (the grammar names the chapel for the faith but does not stamp it —
    # fittings_probe does the same, so the other faiths' chapels are seen)
    if faith:
        plan["faith"] = faith
    probe_plan(f"T{tier}s{seed}", plan)

plans_dir = os.environ.get("OUTDOOR_PROBE_PLANS")
if plans_dir:
    files = sorted(glob.glob(os.path.join(plans_dir, "*_plan.json")))
    print(f"  [O*] {len(files)} cached plans from {plans_dir}")
    for fn in files:
        with open(fn, "r", encoding="utf-8") as f:
            plan = json.load(f)
        probe_plan(os.path.basename(fn)[:12] + "/" + str(plan.get("archetype") or "?"), plan)

# O6: the two class tables agree
try:
    from db.castle_tier import ROOM_ROLES
except Exception:
    ROOM_ROLES = ()
roles = set(ROOM_ROLES) | set(cp.LIGHT_CLASS_OF) | set(ls._CLASS_BY_ROLE)
for role in sorted(roles):
    check(f"O6 {role} castle_plan.light_class == light_state.schedule_class",
          cp.light_class(role) == ls.schedule_class(role), f"{cp.light_class(role)} vs {ls.schedule_class(role)}")
check("O6 an unknown role is common both ways",
      cp.light_class("no_such_role") == ls.schedule_class("no_such_role") == "common")

print("  seen: " + ", ".join(f"{k} {v}" for k, v in sorted(seen.items())))
if small_bare:
    print("  small courts the furnisher found no clear ground in: " + "; ".join(small_bare))
# Most courts, small ones included, do get their fire: a fragment is the
# exception, never the rule.
check("O2 nine courts in ten have a brazier",
      seen["small courts with no clear ground"] * 10 <= seen["courts"],
      f"{seen['small courts with no clear ground']} of {seen['courts']} bare")
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if not seen["courts"] or not seen["open roofs"] or not seen["room windows"]:
    print("FAIL the cases saw no court, open roof or window — the probe checked too little")
    sys.exit(1)
sys.exit(1 if FAILED else 0)
