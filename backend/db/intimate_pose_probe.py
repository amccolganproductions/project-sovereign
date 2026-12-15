"""
Intimate-pose probe (phase A1, 2026-10-09): the server's pose vocabulary —
directional positions, who moved, the nature gate, and a placement while held.

  A   the vocabulary, pure (no world): VARIANTS rows are (do, variant, by);
      ALL_VARIANTS / VARIANT_ROLES / shift_context carry `side` and `spoon`;
      NATURE_MIN + allowed(); the fixed narration templates; mirror_data()
  B   STANDING embrace: shift `behind` -> from_behind, variant_by = the
      partner, moved_by = the mover; shift `away` -> variant_by = the mover;
      `facing` is still an accepted alias of `front`; `beside` -> side;
      clearing a variant clears both variant_by and moved_by
  C   the NATURE GATE: a TENDER kiss + kneel then shift `forward` is refused
      (key 'nature', "Not in this embrace."); an INTIMATE kiss may; an
      intimate embrace + kneel -> kneel_before_standing, a tender one ->
      waist; the offered shift dos are filtered the same way (the player's
      options and the NPC's deed menu)
  D   `place` while held: a same-named shift -> becomes that shift (no
      placement written); a coupling and a place with no counterpart ->
      refused 'held'; a tender hold and a place on a third body -> the hold
      ends, then the body is placed, in the one call
  E   body_truth reports posture "kneel" for the kneeler of waist and of
      kneel_before_standing
  F   SPOON, both directions: the mover curling behind makes the PARTNER
      variant_by (spooned_front); the mover settling in front is variant_by
      (the fence may bar the pair, and then the refusal is 'minor')

A SUCCESSFUL act result carries its line in `history_line` / `lines` (and the
deeds); `narration` is the REFUSAL text only (bind_gate._act_result /
_refused; main.py reads `narration` only for a refusal) - so the narration
checks below read the line, never `narration`, of a success.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe intimate_pose_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import bind_rules as br      # noqa: E402
from db import bind_gate as bg       # noqa: E402
from db import body_truth            # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db.ages import is_infant        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=None):
    """`detail` is what the check actually got; it is printed on a FAIL so the
    next failure is diagnosable without a rerun."""
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)
    if not cond and detail is not None:
        print("     got: " + (detail if isinstance(detail, str)
                              else repr(detail)))


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ===========================================================================
# A. The vocabulary, pure.
# ===========================================================================
check("A1. every VARIANTS row is (do, variant, by) with by mover|partner",
      all(len(r) == 3 and r[2] in ("mover", "partner")
          for rs in br.VARIANTS.values() for r in rs),
      br.VARIANTS)
check("A2. standing: front (the default) | behind | away | beside, in that "
      "order; the old 'facing' stays an accepted alias",
      [r[0] for r in br.VARIANTS["standing"]]
      == ["front", "behind", "away", "beside"]
      and br.VARIANTS["standing"][0] == ("front", None, "mover")
      and br.shift("embrace", None, "facing")["ok"],
      {"dos": [r[0] for r in br.VARIANTS["standing"]],
       "first": br.VARIANTS["standing"][0],
       "facing": br.shift("embrace", None, "facing")})
_st = {d: (v, b) for d, v, b in br.VARIANTS["standing"]}
check("A3. standing directions: behind -> from_behind by the PARTNER; "
      "away -> from_behind by the mover; beside -> side by the mover",
      _st["behind"] == ("from_behind", "partner")
      and _st["away"] == ("from_behind", "mover")
      and _st["beside"] == ("side", "mover"), _st)
_ly = {d: (v, b) for d, v, b in br.VARIANTS["lying"]}
check("A4. lying: beside | behind (spoon, partner) | front (spoon, mover) | "
      "on | under",
      [r[0] for r in br.VARIANTS["lying"]]
      == ["beside", "behind", "front", "on", "under"]
      and _ly["behind"] == ("spoon", "partner")
      and _ly["front"] == ("spoon", "mover")
      and _ly["on"] == ("on_top", "mover")
      and _ly["under"] == ("underneath", "mover"), br.VARIANTS["lying"])
_kn = {d: (v, b) for d, v, b in br.VARIANTS["kneeling"]}
check("A5. kneeling: facing | forward (mover on all fours) | behind "
      "(mover kneels behind, the PARTNER is forward)",
      [r[0] for r in br.VARIANTS["kneeling"]]
      == ["facing", "forward", "behind"]
      and _kn["forward"] == ("kneeling_forward", "mover")
      and _kn["behind"] == ("kneeling_forward", "partner"),
      br.VARIANTS["kneeling"])
check("A6. lap is unchanged: sideways | facing | away, all by the mover",
      br.VARIANTS["lap"] == [("sideways", "lap_sideways", "mover"),
                             ("facing", "lap_facing", "mover"),
                             ("away", "lap_away", "mover")],
      br.VARIANTS["lap"])
check("A7. side and spoon are in ALL_VARIANTS and VARIANT_ROLES, and a "
      "standing embrace with variant None / from_behind / side is "
      "'standing' while spoon / lying / on_top / underneath are 'lying'",
      "side" in br.ALL_VARIANTS and "spoon" in br.ALL_VARIANTS
      and br.VARIANT_ROLES["side"] == ("at_side", "at_side")
      and br.VARIANT_ROLES["spoon"] == ("spooned_front", "spooned_behind")
      and all(br.shift_context("embrace", v, "stand", "stand") == "standing"
              for v in (None, "from_behind", "side"))
      and all(br.shift_context("embrace", v) == "lying"
              for v in ("spoon", "lying", "on_top", "underneath")),
      {"standing": {v: br.shift_context("embrace", v, "stand", "stand")
                    for v in (None, "from_behind", "side")},
       "lying": {v: br.shift_context("embrace", v)
                 for v in ("spoon", "lying", "on_top", "underneath")},
       "all": br.ALL_VARIANTS})
check("A8. NATURE_MIN names exactly the seven intimate shapes",
      br.NATURE_MIN == {k: "intimate" for k in (
          "kneel_before_standing", "kneel_before_seated", "kneeling_forward",
          "on_top", "underneath", "astride", "lap_facing")}, br.NATURE_MIN)
check("A9. allowed(): tender refuses an intimate shape, intimate and "
      "coupling allow it, every other shape is open to a tender hold",
      not br.allowed("kneeling_forward", "tender")
      and br.allowed("kneeling_forward", "intimate")
      and br.allowed("kneeling_forward", "coupling")
      and all(br.allowed(v, "tender") for v in br.ALL_VARIANTS
              if v not in br.NATURE_MIN)
      and br.allowed(None, "tender"),
      [v for v in br.ALL_VARIANTS
       if v not in br.NATURE_MIN and not br.allowed(v, "tender")])
check("A10. shift_dos is filtered by nature (tender kneeling: facing only; "
      "intimate: all three)",
      br.shift_dos("kiss", "kneeling", "kneel", "kneel") == ["facing"]
      and br.shift_dos("kiss", "kneeling", "kneel", "kneel",
                       nature="intimate")
      == ["facing", "forward", "behind"],
      (br.shift_dos("kiss", "kneeling", "kneel", "kneel"),
       br.shift_dos("kiss", "kneeling", "kneel", "kneel",
                    nature="intimate")))
check("A11. bind_rules.shift refuses an above-nature shape with why=nature",
      br.shift("kiss", "kneeling", "forward", "kneel", "kneel")
      == {"ok": False, "context": "kneeling", "why": "nature"}
      and br.shift("kiss", "kneeling", "forward", "kneel", "kneel",
                   nature="intimate")["ok"],
      (br.shift("kiss", "kneeling", "forward", "kneel", "kneel"),
       br.shift("kiss", "kneeling", "forward", "kneel", "kneel",
                nature="intimate")))
_vl = br.variant_line
_lines = {
    "from_behind/held": _vl("from_behind", "Ann", "Bo"),
    "from_behind/holds": _vl("from_behind", "Ann", "Bo", by_mover=False),
    "side": _vl("side", "Ann", "Bo"),
    "spoon/behind": _vl("spoon", "Ann", "Bo", by_mover=False),
    "spoon/front": _vl("spoon", "Ann", "Bo"),
    "kneeling_forward/behind": _vl("kneeling_forward", "Ann", "Bo",
                                   by_mover=False),
    "kneeling_forward/forward": _vl("kneeling_forward", "Ann", "Bo"),
}
check("A12. the fixed narration, exactly",
      _lines == {
          "from_behind/held": "*Ann turns away; Bo holds them from behind.*",
          "from_behind/holds": "*Ann steps behind Bo and draws them close.*",
          "side": "*Ann comes to Bo's side, an arm about their waist.*",
          "spoon/behind": "*Ann curls close behind Bo.*",
          "spoon/front": "*Ann settles back against Bo, who curls close "
                         "behind.*",
          "kneeling_forward/behind": "*Ann kneels close behind Bo.*",
          "kneeling_forward/forward": "*Ann bends forward on their knees, "
                                      "Bo close behind.*"}, _lines)
check("A13. mirror_data carries 3-column variants rows and natureMin",
      all(len(r) == 3 for rs in br.mirror_data()["variants"].values()
          for r in rs)
      and br.mirror_data().get("natureMin") == br.NATURE_MIN,
      {"variants": br.mirror_data()["variants"],
       "natureMin": br.mirror_data().get("natureMin")})
check("A14. the nature refusal is the fixed line",
      br.shift_refusal("nature") == "Not in this embrace.",
      br.shift_refusal("nature"))

# ===========================================================================
# The stage: the player's keep room and three grown souls.
# ===========================================================================
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a keep room", bool(ROOM), ROOM)
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 18 * 365 \
            and (_today - dob).days <= 40 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.pregnant_due IS NULL "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:3]
A, B, C = (s[0] for s in souls)
for _cid in (A, B, C):
    move_engine._write_both(_cid, ROOM)


def _mk(asset_id, name, x):
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": asset_id, "n": name, "x": x, "b": '{"yaw": 0.0}'})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": asset_id})
    return {"id": asset_id, "name": name}


BED = _mk("loc_intimposeprobe_bed", "Probe Bed", 1.0)
ASSETS = [BED]

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, nm):
    return by_id.get(cid) or {"id": cid, "name": nm, "roles": [],
                              "role_desc": "someone"}


nA, nB, nC = (_npc(s[0], s[1]) for s in souls)
NPCS = [nA, nB, nC]
ALL = [player] + NPCS
PNAME, ANAME = player["name"], nA["name"]


def now():
    return de.now_abs(conn)


def reset():
    ie.clear_held_poses()
    for _c in (A, B, C, pid):
        ie._notes.pop(_c, None)
        pose_book.release(conn, _c)
        main.character_locations[_c] = ROOM
    main.parley_stances.clear()
    main.parley_poses.clear()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}


def bind(verb, a, b, nature="tender"):
    ie.begin_pose(conn, verb, [a, b], now(), main.character_locations)
    if nature != "tender":
        ie.set_pose_nature(a, nature)


def pose(cid):
    return ie.pose_of(cid) or {}


def rec(cid):
    return pose_book._load(conn).get(cid) or {}


def tokens(toks):
    out = {}
    res = main._execute_player_tokens(conn, player, NPCS, toks, now(),
                                      out=out)
    return res, out


def truth(cid):
    return body_truth.body_truth(conn, cid, is_player=(cid == pid)) or {}


def shift(actor, do):
    return bg.shift(conn, actor, do, now_min=now())


def place(actor, do, target):
    return bg.place(conn, actor, do, target, now_min=now(), player_id=pid)


def line_of(r):
    """The line a SUCCESSFUL act left: `history_line` (also the one entry of
    `lines`). `narration` is None on a success - it is the refusal text."""
    return (r or {}).get("history_line")


def snap(r=None):
    """What a body-level check actually saw: the act result's salient keys
    and the held / placed state of both bodies."""
    out = {"pose_player": pose(pid), "pose_A": pose(A),
           "rec_player": rec(pid)}
    if r is not None:
        out["result"] = {k: r.get(k) for k in (
            "ok", "refused", "act", "refusal", "narration", "history_line",
            "lines", "place", "place_to")}
    return out


# ===========================================================================
# B. STANDING embrace: who holds whom, who moved.
# ===========================================================================
reset()
bind("embrace", pid, A)
r = shift(player, "behind")
check("B1. standing embrace + shift behind: the mover steps behind and "
      "HOLDS - variant from_behind, variant_by = the PARTNER, moved_by = "
      "the mover",
      r.get("ok") and pose(pid).get("variant") == "from_behind"
      and pose(pid).get("variant_by") == A
      and pose(pid).get("moved_by") == pid
      and pose(A).get("variant_by") == A and pose(A).get("moved_by") == pid,
      snap(r))
_eng = ((r.get("bind") or {}).get("pose_engaged") or {})
check("B2. ...the line is the fixed 'steps behind' line, and the "
      "engaged block on the wire carries moved_by",
      line_of(r) == f"*{PNAME} steps behind {ANAME} and draws them close.*"
      and (r.get("lines") or [None])[-1] == line_of(r)
      and _eng.get("moved_by") == pid and _eng.get("variant_by") == A,
      {"line": line_of(r), "lines": r.get("lines"), "engaged": _eng})
r = shift(nA, "away")
check("B3. ...then A shift away: A turns their back and IS held - "
      "variant_by = the mover (A), moved_by = A",
      r.get("ok") and pose(A).get("variant") == "from_behind"
      and pose(A).get("variant_by") == A and pose(A).get("moved_by") == A,
      snap(r))
check("B4. ...the held-from-behind line when the mover is the held one",
      line_of(r) == f"*{ANAME} turns away; {PNAME} holds them "
      "from behind.*", {"line": line_of(r), "lines": r.get("lines")})
reset()
bind("embrace", pid, A)
shift(player, "away")
check("B5. a fresh standing embrace + shift away: variant_by = the mover",
      pose(pid).get("variant") == "from_behind"
      and pose(pid).get("variant_by") == pid
      and pose(pid).get("moved_by") == pid, snap())
r = shift(player, "beside")
check("B6. shift beside -> side, by the mover, an arm about the waist",
      r.get("ok") and pose(pid).get("variant") == "side"
      and pose(pid).get("variant_by") == pid
      and line_of(r) == f"*{PNAME} comes to {ANAME}'s side, an "
      "arm about their waist.*", snap(r))
check("B6b. ...a side-by-side embrace is still the 'standing' context",
      bg.shift_context_now(conn, pid, now()) == "standing",
      bg.shift_context_now(conn, pid, now()))
r = shift(player, "facing")
check("B7. the old 'facing' do is the alias of front: the shape clears, "
      "and variant_by / moved_by clear WITH it",
      r.get("ok") and not pose(pid).get("variant")
      and not pose(pid).get("variant_by") and not pose(pid).get("moved_by")
      and not pose(A).get("moved_by"), snap(r))
r = shift(player, "sideways")
check("B8. a do the context does not have is refused 'no_shift'",
      r.get("refused") is True and r.get("refusal") == "no_shift", snap(r))
reset()
bind("embrace", pid, A)
bg.face(conn, nA, "away", now_min=now())
check("B9. the `face` act inside a standing embrace stays equivalent to "
      "shift away: from_behind, variant_by = the one who turned",
      pose(A).get("variant") == "from_behind"
      and pose(A).get("variant_by") == A and pose(A).get("moved_by") == A,
      snap())

# ===========================================================================
# C. THE NATURE GATE.
# ===========================================================================
reset()
bind("kiss", pid, A)
tokens([{"verb": "kneel"}])
check("C0. tender kiss + kneel: both kneel (variant kneeling)",
      pose(pid).get("variant") == "kneeling"
      and (pose_book.get(conn, A, now()) or {}).get("verb") == "kneel",
      {**snap(), "book_A": pose_book.get(conn, A, now())})
r = shift(player, "forward")
check("C1. a TENDER kiss, both kneeling, shift forward: refused 'nature' "
      "with the fixed line, the shape unchanged",
      r.get("refused") is True and r.get("refusal") == "nature"
      and r.get("narration") == "Not in this embrace."
      and pose(pid).get("variant") == "kneeling", snap(r))
r = shift(player, "behind")
check("C1b. ...and shift behind (kneeling_forward the other way) likewise",
      r.get("refused") is True and r.get("refusal") == "nature"
      and pose(pid).get("variant") == "kneeling", snap(r))
check("C2. ...the offered dos hide what the hold may not take: facing only",
      bg.shift_options(conn, pid, now()) == ["facing"],
      bg.shift_options(conn, pid, now()))
_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
check("C2b. ...and the held NPC's deed menu offers `shift` with the same "
      "list",
      _m.get("shift_dos") == ["facing"], _m.get("shift_dos"))
ie.set_pose_nature(pid, "intimate")
check("C3. an INTIMATE kiss offers forward and behind too",
      bg.shift_options(conn, pid, now())
      == ["facing", "forward", "behind"],
      bg.shift_options(conn, pid, now()))
_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
check("C3b. ...and so does the NPC's menu",
      _m.get("shift_dos") == ["facing", "forward", "behind"],
      _m.get("shift_dos"))
r = shift(player, "forward")
check("C4. ...and the intimate kiss takes forward: kneeling_forward, the "
      "mover on all fours (variant_by = the mover)",
      r.get("ok") and pose(pid).get("variant") == "kneeling_forward"
      and pose(pid).get("variant_by") == pid
      and pose(pid).get("moved_by") == pid, snap(r))
r = shift(nA, "behind")
check("C5. ...and A shift behind: A kneels close behind - the PARTNER "
      "(the lord) is the forward one, moved_by = A",
      r.get("ok") and pose(pid).get("variant") == "kneeling_forward"
      and pose(pid).get("variant_by") == pid
      and pose(pid).get("moved_by") == A
      and line_of(r) == f"*{ANAME} kneels close behind {PNAME}.*", snap(r))

reset()
bind("embrace", pid, A, nature="intimate")
tokens([{"verb": "kneel"}])
check("C6. an INTIMATE embrace + kneel: kneel_before_standing",
      pose(pid).get("variant") == "kneel_before_standing"
      and pose(pid).get("variant_by") == pid, snap())
tK_intimate = truth(pid)
tK_partner = truth(A)

reset()
bind("embrace", pid, A)
tokens([{"verb": "kneel"}])
check("C7. a TENDER embrace + kneel: waist (the table, unchanged)",
      pose(pid).get("variant") == "waist"
      and pose(pid).get("variant_by") == pid, snap())
tK_tender = truth(pid)

# ===========================================================================
# E. body_truth: the kneeler kneels.
# ===========================================================================
check("E1. waist: the kneeler's posture is 'kneel'",
      tK_tender.get("posture") == "kneel"
      and tK_tender.get("bind_role") == "kneeling_at_waist",
      {"posture": tK_tender.get("posture"),
       "bind_role": tK_tender.get("bind_role")})
check("E2. kneel_before_standing: the kneeler's posture is 'kneel'",
      tK_intimate.get("posture") == "kneel"
      and tK_intimate.get("bind_role") == "kneeling_before",
      {"posture": tK_intimate.get("posture"),
       "bind_role": tK_intimate.get("bind_role")})
check("E3. ...the one stood before is not reported kneeling",
      tK_partner.get("posture") != "kneel", tK_partner.get("posture"))
check("E4. the bind block carries moved_by beside variant_by",
      "moved_by" in (tK_tender.get("bind") or {}), tK_tender.get("bind"))

# ===========================================================================
# D. `place` while held.
# ===========================================================================
reset()
bind("embrace", pid, A)
r = place(player, "behind", A)
check("D1. place behind, held in a standing embrace: it BECOMES the shift - "
      "act shift, no place, nothing written to the book",
      r.get("act") == "shift" and r.get("ok") and r.get("place") is None
      and r.get("place_to") is None
      and not rec(pid).get("place") and not rec(pid).get("place_to"),
      snap(r))
check("D1b. ...the hold took the shape, held by the partner",
      pose(pid).get("variant") == "from_behind"
      and pose(pid).get("variant_by") == A
      and pose(pid).get("moved_by") == pid, snap(r))
r = place(player, "beside", A)
check("D1c. place beside -> shift beside (side)",
      r.get("act") == "shift" and pose(pid).get("variant") == "side"
      and r.get("place") is None, snap(r))
r = place(player, "front", A)
check("D1d. place front -> shift front (the shape clears)",
      r.get("act") == "shift" and not pose(pid).get("variant")
      and r.get("place") is None, snap(r))

reset()
bind("embrace", pid, A, nature="coupling")
r = place(player, "behind", B)
check("D2. a COUPLING + a place with no counterpart (a third body): refused "
      "'held', the coupling stands",
      r.get("refused") is True and r.get("refusal") == "held"
      and bool(pose(pid)) and not rec(pid).get("place"), snap(r))

reset()
bind("embrace", pid, A)
r = place(player, "behind", B)
check("D3. a TENDER hold + a place on a third body: the hold ENDS through "
      "the proper path, then the body is placed - in the one call",
      r.get("ok") and r.get("act") == "place"
      and pose(pid) == {} and pose(A) == {}
      and rec(pid).get("place") == "behind"
      and rec(pid).get("place_to") == B, snap(r))
check("D3b. ...the hold-end line comes first, the placement line last",
      len(r.get("lines") or []) >= 2
      and (r.get("lines") or [""])[-1] == br.place_line(
          "behind", False, PNAME, nB["name"]),
      {"lines": r.get("lines"),
       "expected_last": br.place_line("behind", False, PNAME, nB["name"])})

# ===========================================================================
# F. SPOON, both directions.
# ===========================================================================
check("F1. spoon roles, pure: variant_by is spooned_front, the other "
      "spooned_behind",
      br.role_of("spoon", "x", "x") == "spooned_front"
      and br.role_of("spoon", "x", "y") == "spooned_behind",
      (br.role_of("spoon", "x", "x"), br.role_of("spoon", "x", "y")))
reset()
pose_book.claim(conn, pid, ROOM, BED, "lie", now(), slot="b",
                src="act", assets=ASSETS)
pose_book.claim(conn, A, ROOM, BED, "lie", now(), slot="a",
                src="act", assets=ASSETS)
bind("lie_beside", pid, A)
_barred = ce.romance_barred(conn, pid, A)
check("F2. lying beside is the lying context",
      bg.shift_context_now(conn, pid, now()) == "lying",
      bg.shift_context_now(conn, pid, now()))
r = shift(player, "behind")
if _barred:
    check("F3. (the fence bars this pair) spoon is refused 'minor'",
          r.get("refused") is True and r.get("refusal") == "minor", snap(r))
else:
    check("F3. lying: shift behind - the mover curls behind, the PARTNER is "
          "spooned_front (variant_by), moved_by = the mover",
          r.get("ok") and pose(pid).get("variant") == "spoon"
          and pose(pid).get("variant_by") == A
          and pose(pid).get("moved_by") == pid
          and br.role_of("spoon", pose(pid).get("variant_by"), A)
          == "spooned_front"
          and br.role_of("spoon", pose(pid).get("variant_by"), pid)
          == "spooned_behind"
          and line_of(r) == f"*{PNAME} curls close behind {ANAME}.*",
          snap(r))
    r = shift(player, "front")
    check("F4. lying: shift front - the mover settles in front, the mover "
          "is variant_by (spooned_front)",
          r.get("ok") and pose(pid).get("variant") == "spoon"
          and pose(pid).get("variant_by") == pid
          and br.role_of("spoon", pose(pid).get("variant_by"), pid)
          == "spooned_front"
          and line_of(r) == f"*{PNAME} settles back against "
          f"{ANAME}, who curls close behind.*", snap(r))
    check("F5. ...spoon is still the 'lying' context (more shifts offered)",
          bg.shift_context_now(conn, pid, now()) == "lying",
          bg.shift_context_now(conn, pid, now()))

reset()
ie.clear_held_poses()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
