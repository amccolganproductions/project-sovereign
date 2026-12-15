"""seekers-loading (bbac6315): the seekers' gate, the held door ask, the council line, the town
layout memo and the keep's signature-gated lodging heal.

1. B gate - idle_engine._ordinary_lord_seek / _lord_ear_taken: an ordinary seek is ordinary, an
   urgent/tell_deed/fetch/visit_ask/preach/hostile one is not; another soul's ordinary hunt for the
   lord takes his ear, a hostile hunt or a fetch does not, nor the seeker's own; a talk of others
   takes it, a talk of the player alone does not.
2. B2 - door_engine._understudy_decision(held=...): an ask held behind a talk of several never
   presses on the die alone; a real urge still presses.
3. B1 - idle_render: the council line by audience (seat / no seat) and lord_knows; an old 3-key
   council_upcoming still renders.
4. C1 - town_layout.plan_v2 memo: equal layouts, independent copies, clear_plan_cache, a copied
   heightfield.
5. C2 - castle_household_assign.assign_castle_rooms: the sig is stored, an unchanged keep skips the
   heal, a death in the keep re-runs it, force always runs it.
Mutations (monkeypatched inside the probe, real files untouched) prove checks 1, 2 and 5 can fail.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe seekers_loading_probe
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="seekers_loading_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "seekers_loading_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


# ---- 1. B gate -------------------------------------------------------------------------------
class _FakeMain:
    def __init__(self, members):
        self.active_parley_members = members


def b_gate(ie, pid):
    """[(name, ok)] for the gate, against whatever ie currently holds."""
    out = []
    out.append(("ordinary decision is ordinary", ie._ordinary_lord_seek({"intent": "seek"})))
    for k in ("urgent", "tell_deed", "fetched_cid", "visit_ask", "preach", "hostile"):
        out.append((f"{k} decision is not ordinary", not ie._ordinary_lord_seek({k: "x"})))
    saved_notes, saved_ml = dict(ie._notes), ie._main_live
    try:
        ie._notes.clear()
        ie._main_live = lambda: _FakeMain([pid])
        ie._notes["c_other"] = {"search": {"is_player": True, "seeker_name": "Other"}}
        out.append(("another's ordinary hunt takes his ear",
                    bool(ie._lord_ear_taken("c_me", pid))))
        out.append(("own search does not take his ear",
                    ie._lord_ear_taken("c_other", pid) is None))
        for k in ("hostile", "fetched_cid"):
            ie._notes["c_other"] = {"search": {"is_player": True, k: "x"}}
            out.append((f"a {k} hunt leaves his ear free", ie._lord_ear_taken("c_me", pid) is None))
        ie._notes.clear()
        out.append(("player alone in talk leaves his ear free",
                    ie._lord_ear_taken("c_me", pid) is None))
        ie._main_live = lambda: _FakeMain([pid, "c_third"])
        out.append(("a talk with ONE soul leaves his ear free (the knock play)",
                    ie._lord_ear_taken("c_me", pid) is None))
        ie._main_live = lambda: _FakeMain([pid, "c_third", "c_fourth"])
        out.append(("a talk of several takes his ear", bool(ie._lord_ear_taken("c_me", pid))))
        ie._main_live = lambda: _FakeMain([pid])
        # (Carbon review) a seeker found at once is a walk-up, not a search
        saved_ap = dict(ie._live_approaches)
        try:
            ie._live_approaches.clear()
            ie._live_approaches["ev_x"] = {"cid": "c_other", "shown": "Other",
                                           "cordial": True,
                                           "deadline": time.monotonic() + 60}
            out.append(("another's walk-up takes his ear",
                        bool(ie._lord_ear_taken("c_me", pid))))
            out.append(("own walk-up does not take his ear",
                        ie._lord_ear_taken("c_other", pid) is None))
            ie._live_approaches["ev_x"]["cordial"] = False
            out.append(("a hostile walk-up leaves his ear free",
                        ie._lord_ear_taken("c_me", pid) is None))
            ie._live_approaches.clear()
            ie._notes["c_other"] = {"door": "door_rec_1"}
            out.append(("a caller at his door takes his ear",
                        bool(ie._lord_ear_taken("c_me", pid))))
            ie._notes.clear()
        finally:
            ie._live_approaches.clear()
            ie._live_approaches.update(saved_ap)
        for fl in ("word", "valet_routine", "valet_intro"):
            ie._notes["c_other"] = {"search": {"is_player": True, "flags": {fl: ["x"]}}}
            out.append((f"a {fl} errand hunt leaves his ear free",
                        ie._lord_ear_taken("c_me", pid) is None))
            out.append((f"a {fl} errand decision is not ordinary",
                        not ie._ordinary_lord_seek({"flags": {fl: ["x"]}})))
        ie._notes.clear()
    finally:
        ie._notes.clear()
        ie._notes.update(saved_notes)
        ie._main_live = saved_ml
    return out


# ---- 2. B2 -----------------------------------------------------------------------------------
def b2(de_mod, ie, fn):
    from db import drama_engine as de
    cid = None
    for i in range(200):
        c, pl = f"c_seek{i}", f"play{i}"
        if de.h01(f"{c}|{pl}|press") < 0.35:
            cid, play = c, pl
            break
    if cid is None:
        return [("found a die-press id", False)]
    rec = {"seeker": cid, "id": play, "fort": "f"}
    saved = dict(ie._notes)
    try:
        ie._notes.clear()
        ie._notes[cid] = {"urge": 0, "thwarts": 0}
        out = [("unheld ask presses on the die", fn(None, rec, "urgency", held=False)["press"]),
               ("held ask does not press on the die", not fn(None, rec, "urgency", held=True)["press"])]
        ie._notes[cid] = {"urge": 4, "thwarts": 0}
        out.append(("held ask with urge 4 still presses", fn(None, rec, "urgency", held=True)["press"]))
    finally:
        ie._notes.clear()
        ie._notes.update(saved)
    return out


def report(tag, results, mutated=False):
    if not mutated:
        for name, ok in results:
            check(f"{tag}: {name}", bool(ok))
    else:
        check(f"{tag}: mutation is caught", not all(ok for _, ok in results))


def run(conn):
    from db import idle_engine as ie
    from db import door_engine as dr
    pid, fort_id = ph.world_ids(conn)

    report("B", b_gate(ie, pid))
    real_ord, real_ear = ie._ordinary_lord_seek, ie._lord_ear_taken
    try:  # mutation: the gate forgets hostile / fetch hunts
        ie._ordinary_lord_seek = lambda d: True
        report("B mutation (all ordinary)", b_gate(ie, pid), mutated=True)
        ie._ordinary_lord_seek = real_ord
        ie._lord_ear_taken = lambda cid, p: ("taken" if any(
            (n or {}).get("search") for oc, n in ie._notes.items() if oc != cid) else None)
        report("B mutation (any hunt takes ear)", b_gate(ie, pid), mutated=True)
    finally:
        ie._ordinary_lord_seek, ie._lord_ear_taken = real_ord, real_ear

    real_ud = dr._understudy_decision
    report("B2", b2(dr, ie, real_ud))
    report("B2 mutation (held ignored)", b2(dr, ie, lambda c, r, s, held=False: real_ud(c, r, s)),
           mutated=True)

    # ---- 3. B1 ---------------------------------------------------------------------------
    from db import idle_render_probe as irp
    seat = "You have a seat at it."
    table = "you say there, at the table"
    noseat = "you have no seat at it"
    told = "The lord has been told of the sitting."
    for cong in (True, False):
        for knows in (True, False):
            cu = {"hour": 15, "room_name": "the Great Hall", "matter": "the mill",
                  "gathering": False, "in_congregation": cong, "lord_knows": knows}
            txt = irp.out_of(irp.ctx(council_upcoming=cu))
            tag = f"B1 cong={cong} knows={knows}"
            check(f"{tag}: council line present", "council sits at" in txt and "the mill" in txt)
            check(f"{tag}: seat line iff seat", (seat in txt) == cong and (table in txt) == cong)
            check(f"{tag}: no-seat line iff no seat", (noseat in txt) == (not cong))
            check(f"{tag}: told line iff told", (told in txt) == knows)
    try:
        txt = irp.out_of(irp.ctx(council_upcoming={"hour": 9, "room_name": "the Hall",
                                                   "matter": "a toll"}))
        check("B1 3-key council_upcoming renders", "council sits at" in txt
              and told not in txt and noseat in txt)
    except Exception as exc:
        check("B1 3-key council_upcoming renders", False, repr(exc))

    # ---- 4. C1 ---------------------------------------------------------------------------
    from db import town_layout as tl
    v2 = None
    for lid, ltype, name, blob_s in ph.rows(conn, (
            "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
            "RETURN l.id, l.type, l.name, l.blob ORDER BY l.id")):
        try:
            b = json.loads(blob_s) if blob_s else {}
        except ValueError:
            continue
        if isinstance(b, dict) and tl.is_v2(b):
            v2 = (lid, tl.kind_for(ltype, b, name or ""), b)
            break
    check("C1 world has a v2 settlement", v2 is not None)
    if v2:
        lid, kind, b = v2
        tl.clear_plan_cache()
        a1 = tl.plan_v2(lid, kind, b)
        a2 = tl.plan_v2(lid, kind, b)
        check("C1 two calls equal", json.dumps(a1, sort_keys=True, default=str)
              == json.dumps(a2, sort_keys=True, default=str))
        check("C1 memo holds the layout", len(tl._PLAN_CACHE) >= 1)
        snap = json.dumps(a2, sort_keys=True, default=str)
        a1["__probe_poison__"] = 1
        for v in a1.values():
            if isinstance(v, list) and v:
                v.clear()
                break
        a3 = tl.plan_v2(lid, kind, b)
        check("C1 mutating a result leaves the next untouched",
              json.dumps(a3, sort_keys=True, default=str) == snap and "__probe_poison__" not in a3)
        tl.clear_plan_cache()
        check("C1 clear_plan_cache empties the memo", len(tl._PLAN_CACHE) == 0)
        l1, h1 = tl.plan_v2(lid, kind, b, heightfield=True)
        l2, h2 = tl.plan_v2(lid, kind, b, heightfield=True)
        check("C1 heightfield is a copy", h1 is not h2 and (not hasattr(h1, "shape")
              or ((h1 == h2).all() if hasattr(h1, "all") else True)))
        if hasattr(h1, "flat") and h1.size:
            h1.flat[0] = h1.flat[0] + 12345
            _l3, h3 = tl.plan_v2(lid, kind, b, heightfield=True)
            check("C1 heightfield write does not reach the memo", h3.flat[0] == h2.flat[0])
        tl.clear_plan_cache()

    # ---- 5. C2 ---------------------------------------------------------------------------
    from db import castle_household_assign as cha
    keep = None
    for sid, bs in ph.rows(conn, (
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id"), {"f": fort_id}):
        if bs and "castle_plan_version" in bs:
            keep = sid
            break
    check("C2 player's keep is plan-built", keep is not None, f"fort {fort_id}")
    if not keep:
        return

    def call(**kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            r = cha.assign_castle_rooms(conn, keep, **kw)
        return r, "[lodging] heal" in buf.getvalue()

    def sig_stored():
        return (json.loads(ph.rows(conn, "MATCH (b:LocationNode {id: $i}) RETURN b.blob",
                                   {"i": keep})[0][0]) or {}).get("lodging_sig")

    r1, h1 = call()
    check("C2 first call returns True", r1 is True)
    check("C2 first call stores lodging_sig", bool(sig_stored()))
    r2, h2 = call()
    check("C2 unchanged keep: True without the heal", r2 is True and not h2)
    real_sig = cha._lodging_signature
    try:
        cha._lodging_signature = lambda *a, **k: uuid.uuid4().hex
        _r, hm = call()
        check("C2 mutation (sig never stable) is caught", hm,
              "the skip check would not notice a broken signature")
    finally:
        cha._lodging_signature = real_sig
    call()  # settle the stored sig after the mutation's write
    r3, h3 = call(force=True)
    check("C2 force=True runs the heal", r3 is True and h3)
    dead = ph.rows(conn, (
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $k}) "
        "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1"), {"k": keep})
    check("C2 keep has a living sleeper", bool(dead))
    if dead:
        call()
        _r, quiet = call()
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dead[0][0]})
        r4, h4 = call()
        check("C2 a death in the keep re-runs the heal", r4 is True and h4 and not quiet)

    # Point 5c-i: bedded resident stepping out & back skips heal; unbedded noble stepping in heals
    def _mv(cid, lid):
        conn.execute("MATCH (c:Character {id: $c})-[l:LOCATED_IN]->(:LocationNode) DELETE l", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": lid})

    p_bed = ph.rows(conn, "MATCH (:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $k}) RETURN r.id ORDER BY r.id LIMIT 1", {"p": pid, "k": keep})
    out_loc = ph.rows(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village', 'County'] RETURN l.id ORDER BY l.id LIMIT 1")
    r_out = h_out = r_back = h_back = None
    if p_bed and out_loc:
        _mv(pid, p_bed[0][0]); call()
        _mv(pid, out_loc[0][0]); r_out, h_out = call()
        _mv(pid, p_bed[0][0]); r_back, h_back = call()
    check("C2 bedded player stepping out & back skips heal",
          bool(p_bed and out_loc) and r_out is True and not h_out and r_back is True and not h_back,
          f"out=({r_out},{h_out}) back=({r_back},{h_back})")
    tree_ids = {fort_id, keep} | {x for row in ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) OPTIONAL MATCH (s)-[:CONTAINS]->(r:LocationNode) RETURN s.id, r.id", {"f": fort_id}) for x in row if x}
    busy = {r[0] for rel in ("SLEEPS_AT", "LOCATED_IN") for r in ph.rows(conn, f"MATCH (c:Character)-[:{rel}]->(l:LocationNode) WHERE l.id IN $t RETURN c.id", {"t": sorted(tree_ids)})}
    ext_nob = next((cid for cid, hid, srv in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_noble, false) = true AND coalesce(c.is_dead, false) = false AND c.id <> $p RETURN c.id, coalesce(c.home_id, ''), coalesce(c.serves_cid, '') ORDER BY c.id", {"p": pid}) if cid not in busy and hid not in tree_ids and srv not in busy), None)
    r_in = h_in = quiet_in = None
    if ext_nob and p_bed:
        conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": ext_nob})
        call(); _r, quiet_in = call()
        _mv(ext_nob, p_bed[0][0]); r_in, h_in = call()
    check("C2 unbedded noble stepping into keep triggers heal",
          bool(ext_nob and p_bed) and r_in is True and h_in and not quiet_in,
          f"nob={ext_nob} in=({r_in},{h_in}) quiet={quiet_in}")

    # ---- first pulse (2026-12-04): the alternatives line's own sites pass -------------------
    from db import sites as _st, finance_facts as _ff, council_session as _cs
    cty = ph.rows(conn, "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1")
    cty = cty[0][0] if cty else ""
    _st.end_pass(conn)
    line = _ff.work_alternatives_line(conn, pid, cty)
    check("FP alternatives line closes the sites pass it opened", _st._pass(conn) is None)
    _st.begin_pass(conn, None)
    outer = _st._pass(conn)
    line2 = _ff.work_alternatives_line(conn, pid, cty)
    check("FP an already-open monthly pass is left open", _st._pass(conn) is outer)
    _st.end_pass(conn)
    check("FP the line reads the same inside and outside a pass", line == line2,
          f"{line[:80]!r} vs {line2[:80]!r}")
    # the pass is the opening thread's own (Neon review): another thread never sees it
    import threading as _th
    _st.begin_pass(conn, None)
    seen_other = []
    t = _th.Thread(target=lambda: seen_other.append(_st._pass(conn)))
    t.start(); t.join()
    check("FP a sites pass is invisible to another thread", seen_other == [None])
    check("FP ...and visible to its own", _st._pass(conn) is not None)
    _st.end_pass(conn)
    # the opening-works matter asks the docket for the opening adapter alone
    from db import matters as _mt
    seen = []
    real_build = _mt.build
    from db import opening_works as _ow
    real_ens, real_live = _ow.ensure, _ow.live
    try:
        # a standing proposal, so the path reaches the docket on any world
        _ow.ensure = lambda *a, **k: None
        _ow.live = lambda *a, **k: {"title_id": "", "county_id": cty, "key": "mill"}
        _mt.build = lambda c, p=None, write=False, skip=(), light=False: (
            seen.append(tuple(skip)) or ([], [], {}))
        import datetime as _dt
        _cs._opening_works_matter(conn, fort_id, _dt.date(1300, 1, 1), pid)
    except Exception as exc:
        print(f"  (opening works matter raised: {exc})")
    finally:
        _mt.build = real_build
        _ow.ensure, _ow.live = real_ens, real_live
    names = {n for n, _f in _mt.ADAPTERS}
    check("FP the opening-works matter skips every adapter but the opening one",
          bool(seen) and all(set(s) == names - {"opening"} for s in seen),
          f"skips seen: {[len(s) for s in seen]}")


if __name__ == "__main__":
    sys.exit(main())
