"""Headless HTTP scenario - THE LORD'S EARSHOT, market against gate (PLAN_EARSHOT P1a).

Real uvicorn on a world copy, no browser, no LLM. The lord stands in the busiest knot of a
town's market (where the street-life endpoint draws its souls) and speaks to the soul at his
elbow; a soul the street draws far off (the "gate NPC", over 100 m away) must get no witnessed
line, be in no line's audience (RoomTranscript), not be in the talk's cast, not be drawn in by
a line aimed at her, and not be called over (/api/parley/invite 404). Then he stands at the
town's gate (its arrival point) and the earshot is counted again. Every talk request runs in a
scope: the log never prints "[earshot] unscoped".

THE CASTLE GATE (P1b): on a world where a town draws its castle (a rule-2 seat; none is generated
yet, so forge one onto a copy and pass it as SOVEREIGN_PROBE_SRC_DB with its assets), the lord
stands by the castle gate: a bailey soul within 20 m hears him, one 40 m in does not, a hail
carries 50 m, and a hailed bailey soul keeps her fort node through the talk and after. Elsewhere
the case prints SKIP.

Usage (main checkout's venv python; the world is a copy, the live game is never touched):
    backend\\.venv\\Scripts\\python.exe backend\\db\\market_gate_scenario.py
Env: SOVEREIGN_PROBE_SRC_DB (a booted world.kuzu, e.g. the probe cache master) and optionally
SOVEREIGN_PROBE_ASSETS (a world's assets dir whose tier3 layouts are copied beside it).
"""
import math
import os
import shutil
import sys
import tempfile
from typing import List

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def _pick_town(work_dir):
    import kuzu
    db = kuzu.Database(os.path.join(work_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        # the most populous town (its residents are anchored in its houses, not on the node)
        res = conn.execute(
            "MATCH (s:LocationNode)-[:CONTAINS*1..2]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE s.type = 'Settlement' AND coalesce(c.is_dead, false) = false "
            "RETURN s.id, count(DISTINCT c) AS n ORDER BY n DESC, s.id")
        return res.get_next()[0] if res.has_next() else None
    finally:
        conn.close()
        db.close()


def main():
    src_db = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = (os.path.join(base, "market_gate_world") if base
            else tempfile.mkdtemp(prefix="market_gate_"))
    try:
        sh.copy_world(src_db, work)
        assets = os.environ.get("SOVEREIGN_PROBE_ASSETS")
        if assets and os.path.isdir(os.path.join(assets, "tier3")):
            shutil.copytree(os.path.join(assets, "tier3"), os.path.join(work, "assets", "tier3"),
                            dirs_exist_ok=True)
        town = _pick_town(work)
        check("substrate: a populated Settlement", bool(town), str(town))
        if not town:
            return
        sh.stage_cypher(work, [("MATCH (g:GameState) SET g.current_time = 720", {})])
        ctown, cfeat = _linked_town(work)
        if ctown:   # its castle's people written, as souls met before (no model mints a sheet here)
            sh.stage_cypher(work, [(q, {"f": cfeat["fort_id"]}) for q in (
                "MATCH (f:LocationNode {id: $f})<-[:LOCATED_IN]-(c:Character) SET c.is_placeholder = false",
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->(:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "SET c.is_placeholder = false")])
        print(f"[scenario] town {town}", flush=True)
        with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True) as srv:
            srv.wait_healthy(timeout_s=240.0)
            run(srv, town)
            castle_case(srv, ctown, cfeat)
            log = srv.log_text()
            check("no unscoped earshot read in the whole run", "[earshot] unscoped" not in log)
    finally:
        finish(work)


def run(srv, town):
    t = srv.get(f"/api/dev/teleport/{town}")
    check("the lord stands in the town street", bool(t.get("ok")), str(t))
    pay = srv.get(f"/api/world/settlement/{town}", timeout=240.0)
    arrival = (pay or {}).get("arrival") or {}
    life = srv.get(f"/api/world/settlement/{town}/life", timeout=120.0)
    people = [p for p in (life or {}).get("people") or [] if not p.get("bailey")]
    check("substrate: the street draws a crowd", len(people) >= 6, str(len(people)))
    if len(people) < 6:
        return

    def d(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])
    xy = {p["id"]: (p["x"], p["z"]) for p in people}
    hub = max(people, key=lambda p: sum(1 for q in people if d(xy[p["id"]], xy[q["id"]]) <= 22.0))
    lord = (hub["x"] + 1.5, hub["z"] + 1.0)
    near = hub["id"]
    far_c = [p for p in people if d(xy[p["id"]], lord) > 100.0]
    check("substrate: a soul the street draws over 100 m off", bool(far_c),
          f"max {max(d(v, lord) for v in xy.values()):.0f} m")
    if not far_c:
        return
    far = min(far_c, key=lambda p: d(xy[p["id"]], (arrival.get("x", 0), arrival.get("z", 0))))["id"]
    # Both WRITTEN (dev/bring clears the placeholder flag; no model mints a sheet here), so the
    # far soul is a real cast candidate on the town node the old room test would have let in.
    for c in (near, far):
        srv.get(f"/api/dev/bring/{c}")
    srv.get(f"/api/world/settlement/{town}/life", timeout=120.0)     # the client's poll
    srv.post("/api/pose", {"x": lord[0], "z": lord[1], "walked": 0, "ref": town})
    e0 = srv.get("/api/dev/earshot", timeout=120.0)
    within22 = sum(1 for v in xy.values() if d(v, lord) <= 22.0)
    print(f"[scenario] MARKET: {len(e0['ids'])} in earshot (served spots within 22 m: {within22}), "
          f"{e0['seen']} seen within 50 m, {len(people)} drawn", flush=True)
    check("market: street mode, the lord placed", e0["mode"] == "street" and e0["lord_xz"])
    check("market: the soul at his elbow is in earshot, the far one is not",
          near in e0["ids"] and far not in e0["ids"])

    def mems(cid):
        return int((srv.get(f"/api/dev/memories/{cid}") or {}).get("count") or 0)
    m_near, m_far = mems(near), mems(far)
    r = srv.post("/api/chat", {"message": "Good morrow. A fine market day.", "to_npc": near},
                 timeout=180.0)
    check("the talk opens with the near soul", bool(r), str(r)[:200])
    print(f"[scenario] the turn: {str(r)[:400]}", flush=True)
    for ln in srv.log_text().splitlines():
        if any(k in ln for k in ("[chat", "materiali", "[earshot]", "Traceback", "Error")):
            print("   log| " + ln[:300], flush=True)
    e1 = srv.get("/api/dev/earshot", timeout=120.0)
    # With no model the turn SETTLES and the close files every witness's record at once (and
    # clears the transcript): what each soul now remembers is the witness book read back.
    print(f"[scenario] after the turn: members {e1['members']}, witnessed {len(e1['witnessed'])}, "
          f"lines {len(e1['heard'])}; memories near {m_near}->{mems(near)}, far {m_far}->{mems(far)}",
          flush=True)
    check("the far soul witnessed no line (none in the book, no record filed)",
          far not in e1["witnessed"] and mems(far) == m_far, str(e1["witnessed"]))
    check("the near soul did", near in e1["witnessed"] or mems(near) > m_near)
    heard = [h for h in e1["heard"] if h is not None]
    check("no line's audience holds the far soul (RoomTranscript ears)",
          bool(heard) and all(far not in h for h in heard), str(heard[-1:]))
    check("the far soul is not in the talk's cast", far not in e1["cast"])
    try:
        srv.post("/api/chat", {"message": "You, by the gate!", "to_npc": far}, timeout=180.0)
    except Exception as exc:
        print(f"[scenario] the far address: {exc}", flush=True)
    e2 = srv.get("/api/dev/earshot", timeout=120.0)
    check("a line aimed at the far soul does not draw her in", far not in e2["members"],
          str(e2["members"]))
    invited = None
    try:
        invited = srv.post("/api/parley/invite", {"npc_id": far, "with_members": [near]},
                           timeout=120.0)
    except Exception as exc:
        invited = f"refused: {exc}"
    check("the far soul cannot be called over", isinstance(invited, str) and "404" in invited,
          str(invited))
    try:
        srv.post("/api/parley/leave", {}, timeout=120.0)
    except Exception:
        pass

    if arrival.get("x") is not None:
        srv.post("/api/pose", {"x": arrival["x"], "z": arrival["z"], "walked": 0, "ref": town})
        g = srv.get("/api/dev/earshot", timeout=120.0)
        print(f"[scenario] GATE: {len(g['ids'])} in earshot, {g['seen']} seen within 50 m",
              flush=True)
        check("gate: the market's talk is out of the gate's earshot",
              near not in g["ids"] or d(xy[near], (arrival["x"], arrival["z"])) <= 22.0)


def _linked_town(work):
    """(P1b) A town whose cached layout lays out its castle (generate_on_demand._town_castle_feat's test)."""
    import glob
    import json
    for f in sorted(glob.glob(os.path.join(work, "assets", "tier3", "*_layout.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                lay = json.load(fh)
        except Exception:
            continue
        feat = next((x for x in lay.get("features") or [] if x.get("kind") == "castle" and "lots" in x
                     and x.get("keep_door") and x.get("fort_id")), None)
        if feat:
            return os.path.basename(f)[:-len("_layout.json")], feat
    return None, None


def castle_case(srv, town, feat):
    """(P1b) At the castle gate of a town that draws its castle: the bailey within 22 m hears him,
    the bailey 40 m in does not; a hail carries 50 m (one 45 m off comes, one past 55 m does not);
    a hailed bailey soul keeps her fort node through the talk and after."""
    if not town:
        print("[scenario] CASTLE GATE: SKIP - no town on this world draws its castle (forge one onto "
              "a copy and pass it as SOVEREIGN_PROBE_SRC_DB)", flush=True)
        return
    fort = feat["fort_id"]
    srv.get(f"/api/dev/teleport/{town}")
    srv.get(f"/api/world/settlement/{town}", timeout=240.0)
    se = feat.get("street_end") or feat.get("gate")
    srv.post("/api/pose", {"x": se[0], "z": se[1], "walked": 0, "ref": town})
    life = srv.get(f"/api/world/settlement/{town}/life", timeout=120.0)
    bl = {p["id"]: (p["x"], p["z"]) for p in (life or {}).get("people") or [] if p.get("bailey")}
    check("castle gate: the town draws its castle's bailey", len(bl) >= 4, str(len(bl)))

    def pick(lord):
        d = {c: math.hypot(x - lord[0], z - lord[1]) for c, (x, z) in bl.items()}
        near = min((c for c in d if 8 <= d[c] <= 20), key=d.get, default=None)
        mid = min((c for c in d if 30 <= d[c] <= 44), key=lambda c: abs(d[c] - 40), default=None)
        ok = min((c for c in d if 40 < d[c] <= 48 and c != mid), key=d.get, default=None)
        far = min((c for c in d if d[c] > 55), key=d.get, default=None)
        return d, near, mid, ok, far
    lord = None
    for off in sorted(((dx, dz) for dx in range(-30, 31, 2) for dz in range(-30, 31, 2)),
                      key=lambda o: math.hypot(*o)):
        d, near, mid, ok, far = pick((se[0] + off[0], se[1] + off[1]))
        if near and mid and ok and far:
            lord = (se[0] + off[0], se[1] + off[1])
            break
    check("castle gate: bailey souls within 20, about 40, 40-48 and past 55 m of a spot by the gate",
          lord is not None)
    if lord is None:
        return
    srv.post("/api/pose", {"x": lord[0], "z": lord[1], "walked": 0, "ref": town})
    print(f"[scenario] CASTLE GATE {lord} ({math.hypot(lord[0] - se[0], lord[1] - se[1]):.0f} m from the gate's "
          f"street end): near {d[near]:.1f} m, mid {d[mid]:.1f} m, hail {d[ok]:.1f} m, far {d[far]:.1f} m", flush=True)
    e = srv.get(f"/api/dev/earshot?cid={near}", timeout=120.0)
    check("castle gate: street mode, the castle linked", e["mode"] == "street" and e["fort"] == fort, str(e["fort"]))
    check("castle gate: the bailey soul within 20 m hears him", near in e["ids"])
    check("castle gate: the one about 40 m in is seen, not heard",
          mid not in e["ids"] and mid in e["seen_ids"])
    inv = {x["cid"] for x in (srv.get("/api/parley/chip_menu") or {}).get("invitable") or []}
    check("castle gate: 'Call someone over' lists the near bailey soul, not the 40 m one",
          near in inv and mid not in inv and inv <= set(e["ids"]), str(sorted(inv)))
    for c, want in ((far, False), (ok, True)):
        try:
            res = srv.post("/api/hail", {"npc_id": c}, timeout=120.0)
        except Exception as exc:
            res = f"refused: {exc}"
        print(f"[scenario] hail {d[c]:.0f} m: {str(res)[:160]}", flush=True)
        check(f"castle gate: a hail {d[c]:.0f} m off is " + ("answered" if want else "refused (409)"),
              (isinstance(res, dict) and res.get("status") == "ok") if want else ("409" in str(res)))
    e2 = srv.get(f"/api/dev/earshot?cid={ok}", timeout=120.0)
    check("castle gate: the hailed bailey soul keeps her fort node and hears him",
          e2["node"] == fort and ok in e2["ids"], f"{e2['node']} {ok in e2['ids']}")
    srv.post("/api/chat", {"message": "A word, if you please.", "to_npc": ok}, timeout=180.0)
    e3 = srv.get(f"/api/dev/earshot?cid={ok}", timeout=120.0)
    check("castle gate: the talk opens with her, on her fort node", ok in e3["members"] and e3["node"] == fort,
          f"{e3['members']} {e3['node']}")
    try:
        srv.post("/api/parley/leave", {}, timeout=120.0)
    except Exception:
        pass
    e4 = srv.get(f"/api/dev/earshot?cid={ok}", timeout=120.0)
    life2 = srv.get(f"/api/world/settlement/{town}/life", timeout=120.0)
    her = next((p for p in (life2 or {}).get("people") or [] if p["id"] == ok), None)
    check("castle gate: after the talk she is home in the bailey (fort node, drawn there)",
          e4["node"] == fort and bool(her and her.get("bailey")), f"{e4['node']} {her and her.get('bailey')}")


def finish(work):
    shutil.rmtree(work, ignore_errors=True)     # the world copy and its log
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
