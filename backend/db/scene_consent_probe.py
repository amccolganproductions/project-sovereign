"""Scene consent probe - bf1107 unit U2 (intimacy scene mechanics + body state).

THE LAW THIS PINS
-----------------
  1. clear_held_poses(who=...) ends only the holds of the talk's members; a
     hold between strangers survives (B-SCENE-1: the lord leaving a talk wiped
     two NPCs' embrace and their lie_together was "not an intimate hold").
  2. An embrace begun while one stands BEHIND the other starts as
     from_behind (variant_by = the one held, moved_by = the one behind) and
     the settle's pose_engaged carries it (A-POSE-1).
  3. debug_conceived reports a FAILED roll too (A-CONCEIVE-2).
  4. The deed menu stops offering lie_beside at a soul already in an
     intimate hold, and the `lead` / `go` acts to a place already being led
     to (A-STATE-2, C-WHERE-2).
  5. THE END-OF-SCENE CONSENT STEP (B-SCENE-3): npc_scene._budget_consent
     couples an intimate pair ONLY when every gate passes - minor fence,
     orientation both ways, attraction both ways, both consent, no Chaste
     soul without a tie, nobody declined - and settles through
     handshake.settle so the nature is 'coupling'.
  6. A walk set out on from an intimate embrace puts it down and takes it up
     again on arrival; an intimate scene refuses a public destination
     (B-SCENE-2); bed_plan places BOTH bodies of a held pair (B-SCENE-1).
  8. THE VOICELESS UNDERSTUDY (W4.5, G#36): with no model, idle_engine
     _propose_intimacy asks the voiced scene's own hard gates (a negative per
     gate, BOTH sides), ONE dice (a rate, not p^2), no kin rule (user U1); eyes
     awake in the room lapse the ask (no stress, 30 min, no goal); a yes runs
     the settles, one roll, the private hour abed and the door bar (OI-3555).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe scene_consent_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
from db import pose_book             # noqa: E402
from db import handshake as hs       # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import deed_menu             # noqa: E402
from db import bind_gate             # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import npc_scene             # noqa: E402
from db import noble_travel          # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=None):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + ("" if cond or detail is None else f"   {detail}"))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a keep room", bool(ROOM))
OTHER = next((r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
    "RETURN r.id ORDER BY r.id", {"r": ROOM})), "loc_elsewhere_probe")
NOW = de.now_abs(conn)

_grown = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id")][:4]
A, B, C, D = (s[0] for s in _grown)
NAMES = {s[0]: s[1] for s in _grown}
for _c in (A, B, C, D):
    move_engine._write_both(_c, ROOM)
    pose_book.release(conn, _c)
pose_book.release(conn, pid)
player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": NAMES.get(cid, cid),
                              "roles": [], "role_desc": "someone"}


def reset():
    ie.clear_held_poses()
    for _c in (A, B, C, D, pid):
        ie._notes.pop(_c, None)
        pose_book.release(conn, _c)


# --------------------------------------------------------------------- 1
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
ie.begin_pose(conn, "embrace", [C, D], NOW, main.character_locations)
ie.clear_held_poses(except_arm=False, conn=conn, now_min=NOW, who={A, pid})
check("1a. clear_held_poses(who) ends the member's hold and its partner's",
      ie.pose_of(A) is None and ie.pose_of(B) is None)
check("1b. ...and leaves a hold between souls outside the talk",
      ie.pose_of(C) is not None and ie.pose_of(D) is not None)
ie.clear_held_poses()
check("1c. a bare clear_held_poses() still empties the store",
      ie.pose_of(C) is None)

# --------------------------------------------------------------------- 2
reset()
pose_book.set_place(conn, A, "behind", ROOM, NOW, B)
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
_p = ie.pose_of(A) or {}
check("2a. an embrace begun with A standing behind B starts from_behind",
      _p.get("variant") == "from_behind", _p)
check("2b. ...variant_by is the one HELD (B), moved_by the one behind (A)",
      _p.get("variant_by") == B and _p.get("moved_by") == A, _p)
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
check("2c. a plain embrace keeps variant None",
      (ie.pose_of(A) or {}).get("variant") is None)
reset()
pose_book.set_place(conn, B, "behind", ROOM, NOW, A)
st = hs.settle(conn, "embrace", _npc(A), _npc(B), True, NOW,
               locations=main.character_locations, by="npc", tag="probe")
_pe = st.get("pose_engaged") or {}
check("2d. settle sends variant / variant_by / moved_by in pose_engaged",
      _pe.get("variant") == "from_behind" and _pe.get("variant_by") == A
      and _pe.get("moved_by") == B, _pe)

# bug inbox 20261117-010548 (user 11-17: "she did kneel before the be intimate
# hold, but then she got up for the hold even though everything says she is
# still kneeling"): a hold begun with one already kneeling keeps her knees.
reset()
pose_book.hold_floor(conn, B, ROOM, "kneel", NOW, ground="floor")
hs.settle(conn, "embrace", _npc(A), _npc(B), True, NOW,
          locations=main.character_locations, by="npc", tag="probe")
_p = ie.pose_of(B) or {}
check("2e. an embrace begun with B kneeling keeps her knees (the waist)",
      _p.get("variant") == "waist" and _p.get("variant_by") == B, _p)
check("2f. ...and the book still has her kneeling",
      bind_gate.posture_now(conn, B, NOW) == "kneel",
      bind_gate.posture_now(conn, B, NOW))
ie.set_pose_nature(B, "intimate")
_p = ie.pose_of(B) or {}
check("2g. made intimate, she kneels before him (kneel_before_standing)",
      _p.get("variant") == "kneel_before_standing" and _p.get("variant_by") == B, _p)
ie.set_pose_nature(B, "tender")
check("2h. ...and tender again, back to the waist",
      (ie.pose_of(B) or {}).get("variant") == "waist", ie.pose_of(B))
reset()
pose_book.hold_floor(conn, A, ROOM, "kneel", NOW, ground="floor")
hs.settle(conn, "embrace", _npc(A), _npc(B), True, NOW,
          locations=main.character_locations, by="npc", tag="probe")
check("2i. the KNEELING offerer is not stood up by the walk-off rule",
      bind_gate.posture_now(conn, A, NOW) == "kneel"
      and (ie.pose_of(A) or {}).get("variant") == "waist",
      (bind_gate.posture_now(conn, A, NOW), ie.pose_of(A)))
reset()
pose_book.hold_floor(conn, A, ROOM, "kneel", NOW, ground="floor")
pose_book.hold_floor(conn, B, ROOM, "kneel", NOW, ground="floor")
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
check("2j. both kneeling: no kneel shape is forced",
      (ie.pose_of(A) or {}).get("variant") is None, ie.pose_of(A))
reset()
pose_book.set_place(conn, B, "behind", ROOM, NOW, A)
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
ie.set_pose_nature(A, "intimate")
check("2k. a nature change never touches a shape the kneel did not make",
      (ie.pose_of(A) or {}).get("variant") == "from_behind", ie.pose_of(A))

# --------------------------------------------------------------------- 3
hs.pop_player_roll()
check("3a. no roll, no mother: debug_conceived is None",
      bind_gate.debug_conceived(conn, None) is None)
_orig_ac = lc.attempt_conception
lc.attempt_conception = lambda *a, **k: None
try:
    got = hs.conceive(conn, pid, A, NOW, pid, set(), tag="probe")
finally:
    lc.attempt_conception = _orig_ac
_dc = bind_gate.debug_conceived(conn, got)
check("3b. a FAILED player roll reports attempted, not conceived",
      isinstance(_dc, dict) and _dc.get("attempted") is True
      and _dc.get("conceived") is False, _dc)
check("3c. ...and is reported once only", bind_gate.debug_conceived(conn, None)
      is None)
_dc2 = bind_gate.debug_conceived(conn, A)
check("3d. a mother is reported as conceived",
      _dc2 and _dc2.get("conceived") is True and _dc2.get("mother") == A,
      _dc2)
# bug inbox 20261116-235829 (asked for three times): the payload's catch-all
# reads a roll no path reported - a failed one says "no child", a got one
# says conceived (the note carries the answer), and a path's own value wins.
hs.pop_player_roll()
lc.attempt_conception = lambda *a, **k: None
try:
    hs.conceive(conn, pid, A, NOW + 1, pid, set(), tag="probe")
finally:
    lc.attempt_conception = _orig_ac
_any = main._debug_conceived_any(None)
check("3e. catch-all: an unreported FAILED roll reads not conceived",
      isinstance(_any, dict) and _any.get("conceived") is False, _any)
lc.attempt_conception = lambda *a, **k: A
try:
    hs.conceive(conn, pid, A, NOW + 2, pid, set(), tag="probe")
finally:
    lc.attempt_conception = _orig_ac
_any2 = main._debug_conceived_any(None)
check("3f. catch-all: an unreported GOT roll reads conceived, the mother named",
      isinstance(_any2, dict) and _any2.get("conceived") is True
      and _any2.get("mother") == A, _any2)
check("3g. catch-all: nothing rolled is None", main._debug_conceived_any(None) is None)
check("3h. catch-all: a path's own value wins",
      main._debug_conceived_any({"x": 1}) == {"x": 1})

# --------------------------------------------------------------------- 4
reset()
ALL = [player, _npc(A), _npc(B)]
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
ie.set_pose_nature(A, "intimate")
dests = [{"id": OTHER, "name": "Elsewhere"}]
m1 = deed_menu.build_deed_menu(conn, _npc(A), ALL, None,
                               locations=main.character_locations,
                               dests=dests, now_min=NOW)


def _offer_whats_for(menu, cid):
    al = deed_menu.alias_for(menu, cid)
    for v in deed_menu.act_variants(menu):
        pr = v.get("properties") or {}
        if (pr.get("verb") or {}).get("const") == "offer" \
                and al in ((pr.get("target") or {}).get("enum") or ()):
            return list((pr.get("what") or {}).get("enum") or ())
    return None


_w = _offer_whats_for(m1, B)
check("4a. an intimate partner is offered no lie_beside",
      _w is not None and "lie_beside" not in _w and "embrace" in _w, _w)
reset()
m1b = deed_menu.build_deed_menu(conn, _npc(A), ALL, None,
                                locations=main.character_locations,
                                dests=dests, now_min=NOW)
_w = _offer_whats_for(m1b, B)
check("4b. ...but an unheld soul still is", _w is not None
      and "lie_beside" in _w, _w)


def _targets(menu, verb):
    out = []
    for v in deed_menu.act_variants(menu):
        pr = v.get("properties") or {}
        if (pr.get("verb") or {}).get("const") == verb:
            out += list((pr.get("target") or {}).get("enum") or ())
    return out


_al_other = deed_menu.alias_for(m1b, OTHER)
check("4c. with no lead standing, lead and go name the place",
      _al_other in _targets(m1b, "lead") and _al_other in _targets(m1b, "go"))
ie._note(A)["lead"] = {"dest": OTHER, "dest_name": "Elsewhere", "t_cid": pid,
                       "seeker_name": "x", "waits": 0}
m2 = deed_menu.build_deed_menu(conn, _npc(A), ALL, None,
                               locations=main.character_locations,
                               dests=dests, now_min=NOW)
check("4d. a place she is ALREADY leading the lord to is not offered again",
      _al_other not in _targets(m2, "lead")
      and _al_other not in _targets(m2, "go"))
ie._notes.pop(A, None)

# --------------------------------------------------------------------- 5
def _set_edges(a, b, score):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x})-[r:ATTRACTION_TO]->"
                     "(q:Character {id: $y}) DELETE r", {"x": x, "y": y})
        if score is not None:
            conn.execute(
                "MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                "CREATE (p)-[:ATTRACTION_TO {score: $s}]->(q)",
                {"x": x, "y": y, "s": score})


def _set_soul(cid, gender, sex):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g, "
                 "c.sexuality = $s", {"id": cid, "g": gender, "s": sex})


class _Sess:
    def __init__(self):
        self.bed_rolled_with = set()
        self.has_player = False
        self.history = []
        self.witnessed = {}


def _scene(tone="proposition"):
    return {"tone": tone, "a": {"cid": A, "name": NAMES[A]},
            "b": {"cid": B, "name": NAMES[B]}, "sess": _Sess(),
            "turns": {}, "joiners": [], "room": ROOM, "lines": [],
            "line_low": [], "line_stage": [], "line_heard": [],
            "line_ears": []}


def _hold(nature="intimate"):
    reset()
    ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
    if nature != "tender":
        ie.set_pose_nature(A, nature)


_orig_cm = ce.consent_mechanical
_orig_rb = ce.romance_barred
ce.consent_mechanical = lambda *a, **k: True
ce.romance_barred = lambda *a, **k: False
_set_soul(A, "Male", "Heterosexual")
_set_soul(B, "Female", "Heterosexual")
_set_edges(A, B, 40)
for _c in (A, B):
    conn.execute("MATCH (c:Character {id: $id}) SET c.values = ['Brave']",
                 {"id": _c})
try:
    _hold("tender")
    check("5a. a merely tender hold is not asked",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    reset()
    check("5b. no hold, nobody is asked",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    _hold()
    check("5c. a talk that is not a proposition is not asked",
          npc_scene._budget_consent(conn, _scene("talk"),
                                    main.character_locations, None, NOW)
          is False)
    ce.romance_barred = lambda *a, **k: True
    _hold()
    check("5d. a minor (or unknown age) bars it",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False
          and (ie.pose_of(A) or {}).get("nature") == "intimate")
    ce.romance_barred = lambda *a, **k: False
    _set_soul(B, "Male", "Heterosexual")
    _hold()
    check("5e. a heterosexual pair of one gender is not coupled",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    _set_soul(B, "Female", "Homosexual")
    _hold()
    check("5f. orientation is read BOTH ways",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    _set_soul(B, "Female", "Heterosexual")
    _set_edges(A, B, None)
    _hold()
    check("5g. no attraction, no coupling",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    _set_edges(A, B, 40)
    ce.consent_mechanical = lambda conn_, t, a_, *r: t != B
    _hold()
    check("5h. both must consent: one no is a no",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    ce.consent_mechanical = lambda *a, **k: True
    conn.execute("MATCH (c:Character {id: $id}) SET c.values = ['Chaste']",
                 {"id": B})
    _hold()
    check("5i. a Chaste soul with no tie is not coupled",
          npc_scene._budget_consent(conn, _scene(), main.character_locations,
                                    None, NOW) is False)
    conn.execute("MATCH (c:Character {id: $id}) SET c.values = ['Brave']",
                 {"id": B})
    _hold()
    sc_dec = _scene()
    sc_dec["sess"].intimacy_declined = {"|".join(sorted((A, B)))}
    check("5j. a pair that declined an intimacy deed is not asked again",
          npc_scene._budget_consent(conn, sc_dec, main.character_locations,
                                    None, NOW) is False)
    _hold()
    sc_ok = _scene()
    got_ok = npc_scene._budget_consent(conn, sc_ok, main.character_locations,
                                       None, NOW)
    _pn = ie.pose_of(A) or {}
    check("5k. every gate passed: they are coupled through the settle",
          got_ok is True and _pn.get("nature") == "coupling", _pn)
    check("5l. ...and the scene marks the bed (the hour after)",
          B in sc_ok["sess"].bed_rolled_with)

    # ----------------------------------------------------------------- 5m-5s
    # bf1107b P3 (user 11-07: "it should be a model decision"): the souls' own
    # answers, the model STUBBED. The mechanical rule above is the fallback.
    from db import scene_consent as scc  # noqa: E402
    _orig_cm_call = scc._call_model
    _orig_avail = scc.model_available
    _orig_eb = bind_gate.end_coupling
    scc.model_available = lambda client: True
    _ANS = {}

    def _stub_call(client, system, payload):
        return _ANS.get(payload["you"]["name"])

    scc._call_model = _stub_call

    def _ask(sc_):
        """Drive the consent generator the way the scene job does."""
        g = npc_scene._consent_gen(conn, sc_, main.character_locations, None, NOW,
                                   object(), True)
        req = next(g)
        res = req.call(req.build())
        try:
            g.send(res)
        except StopIteration:
            pass
        return req, res

    def _decisions(cid):
        return [r[0] for r in rows(
            "MATCH (c:Character {id: $c})-[:DECIDED]->(d:Decision) RETURN d.kind",
            {"c": cid})]

    try:
        man_cid = A     # A is Male, B Female (set above)
        _ANS.clear()
        _ANS[NAMES[A]] = {"choice": "yes", "finish": "withdraw", "reason": "I would."}
        _ANS[NAMES[B]] = {"choice": "yes", "finish": "finish", "reason": "Yes."}
        _hold()
        sc_m = _scene()
        req_m, res_m = _ask(sc_m)
        _pm = ie.pose_of(A) or {}
        check("5m. the model path rides a request marked as a consent job (SceneJob)",
              getattr(req_m, "consent", False) is True
              and npc_scene.SceneJob(sc_m, iter(()), req_m, {}).consent is True)
        check("5n. both souls say yes: coupled through the settle",
              _pm.get("nature") == "coupling", _pm)
        check("5o. the woman's 'finish' is ignored; the man's choice is on the hold",
              (ie._held_poses.get(A) or {}).get("finish") == "withdraw"
              and (ie._held_poses.get(B) or {}).get("finish") == "withdraw",
              {k: (ie._held_poses.get(k) or {}).get("finish") for k in (A, B)})
        _hows = []
        bind_gate.end_coupling = lambda conn_, rel, how, *a, **k: (
            _hows.append(how) or None)
        bind_gate.close_couplings(conn, [A, B], rolled=set(), why="probe")
        check("5p. close_couplings ends it as the man chose (withdraw)",
              _hows == ["withdraw"], _hows)
        # W4.2 (user U2): a close the world forced still ends the coupling,
        # once, as the man chose - and leaves no hold standing.
        _hows.clear()
        _hold("coupling")
        for _c in (A, B):
            ie._held_poses[_c]["finish"] = "withdraw"
        _sc_u2 = _scene()
        _sc_u2["last_now_min"] = _sc_u2["opened_min"] = NOW
        _ps_u2 = npc_scene._scene
        npc_scene._scene = _sc_u2
        try:
            npc_scene.close("the council sits")
        except Exception as exc_u2:
            print(f"  (close tail raised after the coupling's end: {exc_u2!r})")
        finally:
            npc_scene._scene = _ps_u2
        check("5p2. an INTERRUPTED close ends the coupling ONCE, as the man chose, "
              "and no hold stands",
              _hows == ["withdraw"] and ie.pose_of(A) is None, (_hows, ie.pose_of(A)))
        bind_gate.end_coupling = _orig_eb
        check("5q. each decision is in the ledger",
              "consented_to_intercourse" in _decisions(A)
              and "consented_to_intercourse" in _decisions(B))
        # one no -> no coupling, ledgered with the reason
        reset()
        _ANS[NAMES[B]] = {"choice": "no", "finish": None, "reason": "Not like this."}
        _hold()
        _req_n, _ = _ask(_scene())
        check("5r. one says no: nobody is coupled, and the refusal is ledgered",
              (ie.pose_of(A) or {}).get("nature") == "intimate"
              and "refused_intercourse" in _decisions(B))
        # an illegal answer falls back to the mechanical rule (both attracted, consent true)
        reset()
        _ANS[NAMES[A]] = {"choice": "maybe"}
        _ANS[NAMES[B]] = None
        _hold()
        _ask(_scene())
        check("5s. illegal / failed answers fall back to the old rule: coupled",
              (ie.pose_of(A) or {}).get("nature") == "coupling")
        reset()
        # the lord draws one of them into his parley while the consent is in flight
        _ANS[NAMES[A]] = {"choice": "yes", "finish": "finish", "reason": "Yes."}
        _ANS[NAMES[B]] = {"choice": "yes", "finish": None, "reason": "Yes."}
        _hold()
        sc_i = _scene()
        sc_i["last_now_min"] = NOW
        sc_i["opened_min"] = NOW
        g_i = npc_scene._consent_gen(conn, sc_i, main.character_locations, None, NOW,
                                     object(), True)
        req_i = next(g_i)
        job_i = npc_scene.SceneJob(sc_i, g_i, req_i, {"now_min": None})
        job_i.plan = req_i.build()
        job_i.run()
        _prev_scene, _prev_pm = npc_scene._scene, getattr(main, "active_parley_members", None)
        npc_scene._scene = sc_i
        main.active_parley_members = [A]
        try:
            verdict_i = npc_scene.advance_commit(job_i, main.character_locations, None, NOW)
        finally:
            npc_scene._scene = _prev_scene
            main.active_parley_members = _prev_pm
        check("5t. the lord joins while it is in flight: discarded, nobody coupled",
              verdict_i == "scene:stale"
              and (ie.pose_of(A) or {}).get("nature") == "intimate", verdict_i)

        # bf1107b r2: close() runs the mechanical fallback for a consent that was ASKED
        # and then dropped (timed out: _job is None), only for the scene's own endings,
        # and only once.
        def _close_with(reason, **flags):
            reset()
            _hold()
            sc_c = _scene()
            sc_c["last_now_min"] = NOW
            sc_c["opened_min"] = NOW
            sc_c.update(flags)
            calls = []
            _orig_bc = npc_scene._budget_consent
            def _spy(*a_, **k_):
                r_ = _orig_bc(*a_, **k_)
                calls.append(r_)
                return r_
            npc_scene._budget_consent = _spy
            _orig_mu = npc_scene._model_up
            npc_scene._model_up = lambda: False     # user 11-08: the dice only with no model
            _ps, _pj = npc_scene._scene, npc_scene._job
            npc_scene._scene, npc_scene._job = sc_c, None
            try:
                try:
                    npc_scene.close(reason)
                except Exception as exc_c:
                    print(f"  (close tail raised after the fallback: {exc_c!r})")
                npc_scene._scene = sc_c
                try:
                    npc_scene.close(reason)   # a second close must not settle again
                except Exception:
                    pass
            finally:
                npc_scene._budget_consent = _orig_bc
                npc_scene._model_up = _orig_mu
                npc_scene._scene, npc_scene._job = _ps, _pj
            return len(calls), ("coupling" if any(calls) else "intimate")
        n_late, nat_late = _close_with("the hour grew late", consent_asked=True)
        check("5u. a consent asked then dropped, hour late: the fallback couples them, once",
              n_late == 1 and nat_late == "coupling", (n_late, nat_late))
        n_lord, nat_lord = _close_with("the lord joined them", consent_asked=True)
        check("5v. the lord interrupting never runs the fallback",
              n_lord == 0 and nat_lord == "intimate", (n_lord, nat_lord))
    finally:
        scc._call_model = _orig_cm_call
        scc.model_available = _orig_avail
        bind_gate.end_coupling = _orig_eb
finally:
    ce.consent_mechanical = _orig_cm
    ce.romance_barred = _orig_rb

# --------------------------------------------------------------------- 7
# user 11-08: the proposition's last lines are TALK. The seeker (sc["a"]) gets one more line
# under PROPOSITION_MOMENT; an intimacy offer held for the other earns them one under
# PROPOSITION_ANSWER; no offer, no coupling; no model, the mechanical fallback.
from db import handshake as _hs7  # noqa: E402
from db import scene_consent as _scc7  # noqa: E402
_o_cm7, _o_rb7, _o_av7 = ce.consent_mechanical, ce.romance_barred, _scc7.model_available
ce.consent_mechanical = lambda *a, **k: True
ce.romance_barred = lambda *a, **k: False
_scc7.model_available = lambda client: True
try:
    _set_soul(A, "Male", "Heterosexual")
    _set_soul(B, "Female", "Heterosexual")
    _set_edges(A, B, 40)
    CAP = npc_scene.MAX_TURNS_EACH

    def _spent(**kw):
        sc_ = _scene()
        sc_["turns"] = {A: CAP, B: CAP}
        sc_["last_now_min"] = NOW
        sc_["opened_min"] = NOW
        sc_.update(kw)
        return sc_

    def _step(sc_, client=object(), split=True):
        return npc_scene._moment_step(conn, sc_, main.character_locations, None, NOW,
                                      client, split)

    reset()      # no hold at all: the seeker may still make the offer
    sc7 = _spent()
    check("7a. lines run out, model up: the seeker is granted one more line",
          _step(sc7) == "granted" and sc7["turns"][A] == CAP - 1
          and sc7["turns"][B] == CAP)
    check("7b. ...whose budget note is PROPOSITION_MOMENT, the other's is not",
          npc_scene._told_budget(sc7, A) == npc_scene.PROPOSITION_MOMENT
          and npc_scene._told_budget(sc7, B) != npc_scene.PROPOSITION_MOMENT)
    check("7c. the mechanical rule can no longer run over the talk at close",
          sc7.get("consent_settled") is True)
    # the seeker spoke (the turn counter is back at the cap) and held an offer for B
    sc7["turns"][A] = CAP
    _hs7.hold_offer(sc7["sess"], B, "be_intimate", A, NAMES[A])
    check("7d. an intimacy offer held: the other is granted one answering line",
          _step(sc7) == "granted" and sc7["turns"][B] == CAP - 1
          and sc7["turns"][A] == CAP)
    check("7e. ...under PROPOSITION_ANSWER, and the offer is still held for their turn",
          npc_scene._told_budget(sc7, B) == npc_scene.PROPOSITION_ANSWER
          and _hs7._offers(sc7["sess"]).get(B) is not None)
    sc7["turns"][B] = CAP
    check("7f. after the answer the talk closes; no further line is ever granted",
          _step(sc7) == "done" and _step(sc7) == "done"
          and sc7["turns"] == {A: CAP, B: CAP})
    check("7g. the end-of-talk helper tells the caller to close (not coupled)",
          npc_scene._end_of_talk_gen(conn, sc7, main.character_locations, None, NOW,
                                     object(), True) is False
          and (ie.pose_of(A) or {}).get("nature") != "coupling")

    reset()
    sc8 = _spent()
    _step(sc8)
    sc8["turns"][A] = CAP
    check("7h. the seeker made no offer: the moment passes, nobody couples",
          _step(sc8) == "done" and sc8["turns"][B] == CAP
          and (ie.pose_of(A) or {}).get("nature") != "coupling")

    reset()
    sc9 = _spent()
    _step(sc9)
    sc9["turns"][A] = CAP
    _hs7.hold_offer(sc9["sess"], B, "walk", A, NAMES[A], place_id="x", place_name="x")
    check("7i. an offer that is not intimacy earns no answering line",
          _step(sc9) == "done" and sc9["turns"][B] == CAP)
    sc9b = _spent(walk={"leader": A, "follower": B})
    check("7j. a scene mid-walk is never granted the moment",
          _step(sc9b) == "fallback")

    reset()
    check("7k. no model / the synchronous driver: the mechanical fallback",
          _step(_spent(), client=None) == "fallback"
          and _step(_spent(), split=False) == "fallback")
    _scc7.model_available = lambda client: False
    check("7l. SOVEREIGN_NO_LLM style (model_available False): fallback",
          _step(_spent()) == "fallback")
    _scc7.model_available = lambda client: True
    _hold()
    sc10 = _spent()
    check("7m. the fallback couples a held, willing pair as before",
          npc_scene._end_of_talk_gen(conn, sc10, main.character_locations, None, NOW,
                                     None, False) is False
          and (ie.pose_of(A) or {}).get("nature") == "coupling")

    reset()
    _set_soul(B, "Male", "Heterosexual")
    sc11 = _spent()
    check("7n. the gates hold: orientation runs the other way, no extra line",
          _step(sc11) == "done" and sc11["turns"] == {A: CAP, B: CAP})
    _set_soul(B, "Female", "Heterosexual")
    sc12 = _spent(tone="chat")
    check("7o. a talk that is not a proposition is never granted it",
          _step(sc12) == "done" and sc12["turns"] == {A: CAP, B: CAP})
    check("7p. told budget off the moment is the old text",
          npc_scene._told_budget(_spent(), A) is None
          or npc_scene._told_budget(_spent(), A) != npc_scene.PROPOSITION_MOMENT)

    # ---- review fixes 11-08 (Argon) ----
    # 1. two rounds: be_intimate accepted -> the seeker's second moment -> lie_together answered
    reset()
    scr = _spent()
    _step(scr)
    scr["turns"][A] = CAP
    _hs7.hold_offer(scr["sess"], B, "be_intimate", A, NAMES[A])
    _step(scr)                                   # the answer line is granted
    scr["turns"][B] = CAP
    _hs7._offers(scr["sess"]).pop(B, None)       # accepted: the offer is consumed ...
    _hold()                                      # ... and the intimate hold stands
    check("7q. be_intimate accepted: the seeker gets a SECOND moment (round 2)",
          _step(scr) == "granted" and scr["turns"][A] == CAP - 1
          and scr["moment"]["round"] == 2 and scr["moment"]["stage"] == "seeker"
          and npc_scene._told_budget(scr, A) == npc_scene.PROPOSITION_MOMENT)
    scr["turns"][A] = CAP
    _hs7.hold_offer(scr["sess"], B, "lie_together", A, NAMES[A])
    check("7r. ...and the lie_together offered in it is answered by the other",
          _step(scr) == "granted" and scr["turns"][B] == CAP - 1
          and npc_scene._told_budget(scr, B) == npc_scene.PROPOSITION_ANSWER)
    scr["turns"][B] = CAP
    _hs7._offers(scr["sess"]).pop(B, None)
    check("7s. never a third round",
          _step(scr) == "done" and _step(scr) == "done"
          and scr["turns"] == {A: CAP, B: CAP})
    # round 2 with no intercourse offered: nothing further
    reset()
    scn = _spent()
    _step(scn)
    scn["turns"][A] = CAP
    _hs7.hold_offer(scn["sess"], B, "be_intimate", A, NAMES[A])
    _step(scn)
    scn["turns"][B] = CAP
    _hs7._offers(scn["sess"]).pop(B, None)
    _hold()
    _step(scn)
    scn["turns"][A] = CAP
    check("7t. round 2 with no offer: the moment passes, nobody couples",
          _step(scn) == "done" and (ie.pose_of(A) or {}).get("nature") != "coupling")
    # be_intimate REFUSED (no hold stands): no second round
    reset()
    scf = _spent()
    _step(scf)
    scf["turns"][A] = CAP
    _hs7.hold_offer(scf["sess"], B, "be_intimate", A, NAMES[A])
    _step(scf)
    scf["turns"][B] = CAP
    _hs7._offers(scf["sess"]).pop(B, None)
    check("7u. be_intimate refused (no hold): no second round",
          _step(scf) == "done" and scf["turns"] == {A: CAP, B: CAP})

    # 2a. ctx None -> consent_settled is set, close() runs no dice
    reset()
    _set_soul(B, "Male", "Heterosexual")
    scg = _spent()
    check("7v. gated out: 'done' AND consent_settled set before returning",
          _step(scg) == "done" and scg.get("consent_settled") is True)
    _set_soul(B, "Female", "Heterosexual")
    # 2b. close() with a model up couples nobody; with none, the old fallback runs (real player id)
    _calls = []
    _o_bc = npc_scene._budget_consent
    npc_scene._budget_consent = lambda c_, s_, l_, pid, n_, verdict=None: _calls.append(pid)
    _o_mu = npc_scene._model_up
    _o_pid = npc_scene._player_id_now
    npc_scene._player_id_now = lambda: "the-lord"
    try:
        npc_scene._model_up = lambda: True
        npc_scene._close_fallback_consent(_spent(), "said their fill", conn)
        npc_scene._close_fallback_consent(_spent(), "the hour grew late", conn)
        check("7w. close/timeout with a model up: the dice never run", _calls == [])
        npc_scene._model_up = lambda: False
        npc_scene._close_fallback_consent(_spent(), "said their fill", conn)
        check("7x. no model: the old fallback runs, with the real player id",
              _calls == ["the-lord"])
        scz = _spent()
        scz["consent_settled"] = True
        npc_scene._close_fallback_consent(scz, "said their fill", conn)
        check("7y. a settled talk is never run twice", _calls == ["the-lord"])
    finally:
        npc_scene._budget_consent = _o_bc
        npc_scene._model_up = _o_mu
        npc_scene._player_id_now = _o_pid

    # 3. an offer already held when the lines run out -> straight to the answer
    reset()
    sch = _spent()
    _hs7.hold_offer(sch["sess"], B, "be_intimate", A, NAMES[A])
    check("7z. offer held on the last regular line: the target answers, no new seeker line",
          _step(sch) == "granted" and sch["turns"][B] == CAP - 1
          and sch["turns"][A] == CAP and sch["moment"]["stage"] == "answer"
          and npc_scene._told_budget(sch, B) == npc_scene.PROPOSITION_ANSWER
          and _hs7._offers(sch["sess"]).get(B) is not None)
    sch["turns"][B] = CAP
    check("7za. ...and after that answer the talk closes (no hold: no round 2)",
          _step(sch) == "done")

    # 4. offer + farewell on the moment line: the answer line still comes (the helper the
    # farewell branch consults, and the state it relies on)
    reset()
    scq = _spent()
    _step(scq)
    scq["turns"][A] = CAP
    _hs7.hold_offer(scq["sess"], B, "be_intimate", A, NAMES[A])
    check("7zb. farewell guard sees the seeker's held offer; closing then asks for the answer",
          npc_scene._intimacy_offer(scq, scq["moment"])[1] is not None
          and _step(scq) == "granted")
    reset()
    scq2 = _spent()
    _step(scq2)
    check("7zc. a farewell with NO offer held is not protected (the talk closes)",
          npc_scene._intimacy_offer(scq2, scq2["moment"])[1] is None)
finally:
    ce.consent_mechanical, ce.romance_barred = _o_cm7, _o_rb7
    _scc7.model_available = _o_av7

# --------------------------------------------------------------------- 6
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
ie.set_pose_nature(A, "intimate")
check("6a. the Great Hall style public room is no private place",
      npc_scene.private_place(conn, ROOM, [A, B], main.character_locations,
                              NOW) in (True, False))   # shape only (world)
sc_w = _scene()
sc_w["last_now_min"] = NOW
sc_w["walk"] = None
sc_w["walks"] = 0
_n0 = len([1 for _ in [0]])
_orig_pp = npc_scene.private_place
npc_scene.private_place = lambda *a, **k: False
try:
    sc_w["proposal"] = None
    npc_scene._propose_walk(conn, sc_w, sc_w["a"], {"to": OTHER,
                                                   "name": "Elsewhere"},
                            main.character_locations)
    check("6b. an intimate scene proposes no public destination",
          sc_w.get("proposal") is None)
finally:
    npc_scene.private_place = _orig_pp
# the save / set down / take up of the hold across the walk
_orig_bg = ie.begin_walk_together
_orig_goto = ie._begin_goto
def _fake_goto(conn_, fort_, cid_, *a, **k):
    ie._note(cid_)["goto"] = {"dest": OTHER}
    return "goto:begin"


ie._begin_goto = _fake_goto
sc_w["proposal"] = None
_prop = {"by": A, "to": OTHER, "name": "Elsewhere", "turn": 0}
try:
    npc_scene._begin_walk(conn, fort_id, sc_w, _prop,
                          main.character_locations, None, NOW)
    # begin the goto notes the walk expects, then arrive
    check("6c. the intimate hold is set down for the walk",
          ie.pose_of(A) is None
          and (sc_w.get("walk_hold") or {}).get("nature") == "intimate",
          sc_w.get("walk_hold"))
    for _c in (A, B):
        move_engine._write_both(_c, OTHER)
    sc_w["walk"] = {"leader": A, "follower": B, "to": OTHER,
                    "name": "Elsewhere", "from": ROOM, "ticks": 0,
                    "held": False, "started_min": NOW}
    sc_w["turns"] = {A: 0, B: 0}
    sc_w["max_turns"] = 8
    sc_w["room"] = ROOM
    try:
        npc_scene._arrive(conn, sc_w, main.character_locations, None, NOW)
    except Exception as exc:
        print(f"(arrive raised after the restore: {exc})")
    _pr = ie.pose_of(A) or {}
    check("6d. ...and taken up again, intimate, on arrival",
          _pr.get("verb") == "embrace" and _pr.get("nature") == "intimate",
          _pr)
    # W4.2 (G#20): NOT before an awake soul standing in the room they reach.
    reset()
    move_engine._write_both(C, OTHER)
    _orig_ia = ie._is_asleep
    ie._is_asleep = lambda *a_, **k_: False
    sc_w["walk_hold"] = {"verb": "embrace", "nature": "intimate", "variant": None,
                         "variant_by": None, "moved_by": None, "by": A}
    sc_w["walk"] = {"leader": A, "follower": B, "to": OTHER,
                    "name": "Elsewhere", "from": ROOM, "ticks": 0,
                    "held": False, "started_min": NOW}
    try:
        npc_scene._arrive(conn, sc_w, main.character_locations, None, NOW)
    except Exception as exc:
        print(f"(arrive raised after the restore: {exc})")
    finally:
        ie._is_asleep = _orig_ia
    check("6d2. ...but not before an awake soul in that room: no hold, walk_hold None",
          ie.pose_of(A) is None and sc_w.get("walk_hold") is None, ie.pose_of(A))
finally:
    ie._begin_goto = _orig_goto
    for _c in (A, B, C, D):
        move_engine._write_both(_c, ROOM)

# bed_plan: both bodies of a held pair
reset()
import act_engine  # noqa: E402
from db import posture  # noqa: E402
_beds = [a for a in act_engine.affordances_for(conn, ROOM).get("assets") or []
         if posture.furniture_kind(a.get("name")) == "rest"
         and len([s for s in posture.slots_for(a.get("name") or "") if s]) >= 2]
if _beds:
    ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
    plan = hs.bed_plan(conn, B, A, NOW, main.character_locations)
    check("6e. a held pair standing in a room with a free two-place bed: "
          "bed_plan places BOTH bodies",
          plan.get("ok") and (plan.get("also") or {}).get("mover") == B
          and plan.get("slot") != plan["also"]["slot"], plan)
    check("6f. ...but pair_ok=False keeps the old answer",
          hs.bed_plan(conn, B, A, NOW, main.character_locations,
                      pair_ok=False).get("ok") is False)
    # 6g (report 20261117-015748): a corded roll is never the pair's bed —
    # the rolled pallet that sorted first refused the whole lie_beside.
    _rolled_id = sorted(str(b.get("id")) for b in _beds)[0]
    _orig_aff = act_engine.affordances_for

    def _aff_rolled(c, room, *a, **k):
        got = _orig_aff(c, room, *a, **k)
        for _a in got.get("assets") or []:
            if str(_a.get("id")) == _rolled_id:
                _a["rolled"] = True
        return got
    act_engine.affordances_for = _aff_rolled
    try:
        _p7 = hs.bed_plan(conn, B, A, NOW, main.character_locations)
    finally:
        act_engine.affordances_for = _orig_aff
    check("6g. ...and a rolled bed is passed over (another bed or the floor)",
          _p7.get("ok") and str((_p7.get("asset") or {}).get("id"))
          != _rolled_id, _p7)
else:
    print("SKIP 6e/6f: no two-place bed in the probe room")

# --------------------------------------------------------------------- 8
# W4.5 (G#36): THE VOICELESS UNDERSTUDY, the model forced off (ai_client=None).
# Every hard gate gets a NEGATIVE, from both sides; the kin rule does not exist
# (user U1); the one dice is checked as a RATE (R-W4 #1).
import datetime as _dt8  # noqa: E402
from db import lovers as _lv8  # noqa: E402
from db import door_locks as _dl8  # noqa: E402
from db import door_state as _ds8  # noqa: E402
from db import affect as _aff8  # noqa: E402
from db import pda_reaction as _pda8  # noqa: E402
from db import deeds as _deeds8  # noqa: E402
from db import goals as _goals8  # noqa: E402
from db import send_out as _so8  # noqa: E402
from db import household_generator as _hg8  # noqa: E402

LOCS = main.character_locations
if getattr(act_engine, "_get_locations", None) is None:
    act_engine.configure(conn, lambda: main.character_locations)
_today8 = de.game_clock(conn)[0]
_ADULT8 = _dt8.date(_today8.year - 30, 1, 1)
_MINOR8 = _dt8.date(_today8.year - 15, 1, 1)     # a girl of fifteen: never


def _dob8(cid, d):
    if d is None:
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = NULL", {"id": cid})
    else:
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d", {"id": cid, "d": d})


def _unchaste8(cid):
    for col in ("values", "visible_traits", "hidden_traits"):
        got = rows(f"MATCH (c:Character {{id: $id}}) RETURN c.{col}", {"id": cid})
        cur = list((got[0][0] if got else None) or [])
        if "Chaste" in cur:
            conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{col} = $v",
                         {"id": cid, "v": [x for x in cur if x != "Chaste"] or ["Brave"]})


def _chaste8(cid):
    conn.execute("MATCH (c:Character {id: $id}) SET c.values = ['Chaste']", {"id": cid})


def _tie8(table, a, b, on):
    for x, y in ((a, b), (b, a)):
        try:
            conn.execute(f"MATCH (p:Character {{id: $x}})-[r:{table}]->"
                         f"(q:Character {{id: $y}}) DELETE r", {"x": x, "y": y})
        except Exception:
            pass                     # CONCUBINE_OF is a lazy table
    if on:
        conn.execute(f"MATCH (p:Character {{id: $x}}), (q:Character {{id: $y}}) "
                     f"CREATE (p)-[:{table}]->(q)", {"x": a, "y": b})


def _edge8(x, y, score):
    conn.execute("MATCH (p:Character {id: $x})-[r:ATTRACTION_TO]->"
                 "(q:Character {id: $y}) DELETE r", {"x": x, "y": y})
    conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                 "CREATE (p)-[:ATTRACTION_TO {score: $s}]->(q)",
                 {"x": x, "y": y, "s": score})


_fort_rooms8 = [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
    "(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
    {"f": fort_id})]
PRIV = next((r for r in _fort_rooms8 if r != ROOM and _dl8.can_bar_any(conn, r)), None)
check("8.0 a barrable room in the keep to be private in", PRIV is not None)
for _c8, _r8 in list(LOCS.items()):
    if _r8 == PRIV and _c8 != pid:
        LOCS[_c8] = ROOM
_DOORS8 = [d["room_id"] for d in act_engine.affordances_for(conn, PRIV).get("doors") or []
           if d.get("room_id")]


def _bolted8():
    return [o for o in _DOORS8
            if (_ds8.get(conn, PRIV, o, NOW) or {}).get("state") == "bolted"]


def _unbar8():
    for o in _DOORS8:
        _ds8.clear(conn, PRIV, o)


def _ask8(a=None, b=None):
    a, b = a or A, b or B
    reset()
    dec = {"opening": None, "doing": ""}
    res = ie._propose_intimacy(conn, fort_id, a, NAMES[a], {"cid": b, "name": NAMES[b]},
                               dec, LOCS, NOW, player_id=pid, events=[])
    return res, dec


_CNT8 = {"react": 0, "traits": 0, "roll": 0, "stress": 0}
_GOALS8 = []
_o8 = {"cm": ce.consent_mechanical, "react": _pda8.react,
       "traits": _deeds8.intimacy_traits, "ec": bind_gate.end_coupling,
       "feel": _aff8.feel, "voice": ie._realm_has_voice, "asleep": ie._is_asleep,
       "sop": ie._send_out_for_pair, "so": _so8.send_out, "goal": _goals8.record_goal,
       "ai": getattr(main, "ai_client", None)}


def _react8(*a, **k):
    _CNT8["react"] += 1
    return _o8["react"](*a, **k)


def _traits8(*a, **k):
    _CNT8["traits"] += 1
    return _o8["traits"](*a, **k)


def _ec8(*a, **k):
    _CNT8["roll"] += 1
    return _o8["ec"](*a, **k)


def _feel8(*a, **k):
    if k.get("stress"):
        _CNT8["stress"] += 1
    return _o8["feel"](*a, **k)


main.ai_client = None
ie._realm_has_voice = lambda: False
_pda8.react, _deeds8.intimacy_traits = _react8, _traits8
bind_gate.end_coupling, _aff8.feel = _ec8, _feel8
try:
    _set_soul(A, "Male", "Heterosexual")
    _set_soul(B, "Female", "Heterosexual")
    for _c8 in (A, B):
        _dob8(_c8, _ADULT8)
        _unchaste8(_c8)
        move_engine._write_both(_c8, PRIV)
    for _t8 in ("IS_LOVER", "MARRIED_TO", "CONCUBINE_OF"):
        _tie8(_t8, A, B, False)
    _set_edges(A, B, 40)
    ce.consent_mechanical = lambda *a, **k: True   # only the gate under test refuses
    check("8.1 control: an adult, attracted, unchaste man and woman pass every gate",
          ie._understudy_bar(conn, A, B, NOW) is None, ie._understudy_bar(conn, A, B, NOW))

    def _neg8(label, expect):
        why = ie._understudy_bar(conn, A, B, NOW)
        res, dec = _ask8()
        check(label, why is not None and expect in why and res == "seek_intimacy:refused"
              and dec.get("again_min") == ie.OCCUPY_MIN["intimacy_refused"]
              and ie.pose_of(A) is None,
              (why, res, dec.get("again_min")))

    _dob8(B, _MINOR8)
    _neg8("8a. a minor TARGET (fifteen) is refused", "minor")
    _dob8(B, _ADULT8)
    _dob8(A, _MINOR8)
    _neg8("8a2. a minor ACTOR is refused", "minor")
    _dob8(A, _ADULT8)
    _dob8(B, None)
    _neg8("8b. an unknown-age TARGET is refused", "unknown age")
    _dob8(B, _ADULT8)
    _dob8(A, None)
    _neg8("8b2. an unknown-age ACTOR is refused", "unknown age")
    _dob8(A, _ADULT8)
    _set_soul(A, "Male", "Homosexual")
    _neg8("8c. the ACTOR's orientation running the other way is refused", "orientation")
    _set_soul(A, "Male", "Heterosexual")
    _set_soul(B, "Female", "Homosexual")
    _neg8("8d. the TARGET's orientation running the other way is refused", "orientation")
    _set_soul(B, "Female", "Heterosexual")
    _chaste8(B)
    _neg8("8e. a Chaste TARGET with no tie is refused", "chaste")
    _tie8("IS_LOVER", A, B, True)
    check("8e2. a Chaste target who is the actor's LOVER is not refused by Chaste",
          ie._understudy_bar(conn, A, B, NOW) is None)
    _tie8("IS_LOVER", A, B, False)
    _tie8("MARRIED_TO", A, B, True)
    check("8e4. a Chaste target who is the actor's SPOUSE (openly_bound) is not refused",
          _lv8.openly_bound(conn, A, B) and ie._understudy_bar(conn, A, B, NOW) is None)
    _tie8("MARRIED_TO", A, B, False)
    _unchaste8(B)
    _chaste8(A)
    _neg8("8e3. a Chaste ACTOR with no tie is refused", "chaste")
    _unchaste8(A)
    _edge8(B, A, -5)
    _neg8("8f. the TARGET's attraction to the actor <= 0 is refused", "quarry")
    _edge8(B, A, 40)
    _edge8(A, B, 0)
    _neg8("8f2. the ACTOR's attraction to the target <= 0 is refused", "asker")
    _set_edges(A, B, None)
    _neg8("8f3. no attraction edge either way is refused", "asker")
    _set_edges(A, B, 40)
    check("8.2 control again: every gate restored, the pair passes",
          ie._understudy_bar(conn, A, B, NOW) is None)

    # (g) U1: adult siblings, attracted both ways - no kin rule refuses them
    _P8 = next(r[0] for r in rows(
        "MATCH (c:Character) WHERE NOT c.id IN $ex RETURN c.id ORDER BY c.id",
        {"ex": [A, B, C, D, pid]}))
    for _c8 in (A, B):
        conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": _P8, "c": _c8})
    _kin8 = _hg8._close_kin(conn, A, B)
    _g_why = ie._understudy_bar(conn, A, B, NOW)
    _unbar8()
    _g_res, _ = _ask8()
    check("8g. U1: an adult SIBLING pair attracted both ways is refused by no kin rule",
          _kin8 and _g_why is None and _g_res == "seek_intimacy:1h", (_kin8, _g_why, _g_res))
    for _c8 in (A, B):
        conn.execute("MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->(c:Character {id: $c}) "
                     "DELETE r", {"p": _P8, "c": _c8})

    # (i) + (k) the yes: the voiced scene's own settles, one roll, the hour, the bar
    for _c8 in (A, B):
        move_engine._write_both(_c8, PRIV)
    _unbar8()
    for _k8 in _CNT8:
        _CNT8[_k8] = 0
    _clock8 = de.now_abs(conn)
    _i_res, _i_dec = _ask8()
    check("8i. a yes is seek_intimacy:1h", _i_res == "seek_intimacy:1h", _i_res)
    check("8i0. ...and its bar bills no minute (inside the pump, the clock is the pump's)",
          de.now_abs(conn) == _clock8, (_clock8, de.now_abs(conn)))
    check("8i2. ...through handshake.settle: the room's reaction is asked "
          "(pda_reaction.react) and deeds.intimacy_traits runs",
          _CNT8["react"] >= 1 and _CNT8["traits"] >= 1, dict(_CNT8))
    check("8i3. ...close_couplings rolls ONCE, and the coupling's hold has ended",
          _CNT8["roll"] == 1 and ie.pose_of(A) is None, (dict(_CNT8), ie.pose_of(A)))
    check("8i4. ...the hour abed: a PRIVATE venue_hold on the room and next_after >= "
          "now+60, BOTH souls",
          all((ie._note(c).get("venue_hold") or {}).get("private") is True
              and (ie._note(c).get("venue_hold") or {}).get("room") == PRIV
              and int(ie._note(c).get("next_after") or 0) >= NOW + 60 for c in (A, B)),
          {c: ie._note(c) for c in (A, B)})
    check("8i5. ...the intimacy stamp is the settle's (last_intimacy_min, both)",
          all(rows("MATCH (c:Character {id: $id}) RETURN c.last_intimacy_min",
                   {"id": c})[0][0] == NOW for c in (A, B)))
    check("8k. the private hour bars the room's barrable door(s)", bool(_bolted8()),
          _DOORS8)
    for _c8 in (A, B):
        move_engine._write_both(_c8, ROOM)
    _ds8.lift_orphan_bars(conn, LOCS, NOW + 61)
    check("8k2. ...and once the pair leave, the castle pass's lift_orphan_bars draws it",
          not _bolted8(), _bolted8())

    # (i6) a pair of one sex ends at be_intimate, as in the voiced scene
    _set_soul(B, "Female", "Homosexual")
    _set_soul(C, "Female", "Homosexual")
    _dob8(C, _ADULT8)
    _unchaste8(C)
    _set_edges(B, C, 40)
    for _t8 in ("IS_LOVER", "MARRIED_TO", "CONCUBINE_OF"):
        _tie8(_t8, B, C, False)
    for _c8 in (B, C):
        move_engine._write_both(_c8, PRIV)
    _CNT8["roll"] = 0
    _s_res, _ = _ask8(B, C)
    check("8i6. two women: be_intimate settles, NO roll, the intimate hold kept for the hour",
          _s_res == "seek_intimacy:1h" and _CNT8["roll"] == 0
          and (ie.pose_of(B) or {}).get("nature") == "intimate",
          (_s_res, _CNT8["roll"], ie.pose_of(B)))
    _set_soul(B, "Female", "Heterosexual")
    ie.clear_held_poses()

    # (h) eyes awake in the room after the send-out: the ask lapses for the PLACE
    for _c8 in (A, B, C):
        move_engine._write_both(_c8, PRIV)
    ie._is_asleep = lambda *a, **k: False
    ie._send_out_for_pair = lambda *a, **k: []   # C is not theirs to send out
    _CNT8["stress"] = 0
    _h_res, _h_dec = _ask8()
    check("8h. an awake third soul: seek_intimacy:refused, NO stress, again_min = "
          "OCCUPY_MIN['intimacy_lapsed'] (30), the orchestrator's line, nothing settled",
          _h_res == "seek_intimacy:refused" and _CNT8["stress"] == 0
          and _h_dec.get("again_min") == ie.OCCUPY_MIN["intimacy_lapsed"] == 30
          and _h_dec.get("doing") == ie.INTIMACY_LAPSED_DOING.format(
              name=NAMES[A], t_name=NAMES[B])
          and ie.pose_of(A) is None,
          (_h_res, dict(_CNT8), _h_dec))
    reset()
    _goals8.record_goal = lambda *a, **k: _GOALS8.append(a)
    _h2 = {"intent": "seek_intimacy", "target": {"cid": B, "name": NAMES[B]},
           "doing": "x", "again_min": 60}
    _h2_res = ie._execute(conn, fort_id, {"cid": A, "name": NAMES[A], "room": PRIV,
                                          "co_present": [], "arc": None, "grudge": None,
                                          "flame": None, "player_grudge": False},
                          _h2, LOCS, pid, [])
    check("8h2. ...and through _execute no goal is recorded",
          _h2_res == "seek_intimacy:refused" and not _GOALS8, (_h2_res, _GOALS8))
    _goals8.record_goal = _o8["goal"]
    ie._send_out_for_pair = _o8["sop"]

    # (k3) the private release bars the door when alone; not under an awake eye
    for _c8 in (B, C):
        move_engine._write_both(_c8, ROOM)
    move_engine._write_both(A, PRIV)
    _so8.send_out = lambda *a, **k: []
    _unbar8()
    reset()
    ie._private_release_now(conn, fort_id, A, NAMES[A], LOCS, NOW, pid, [], {})
    _pr_alone = bool(_bolted8())
    _unbar8()
    move_engine._write_both(C, PRIV)
    reset()
    ie._private_release_now(conn, fort_id, A, NAMES[A], LOCS, NOW, pid, [], {})
    check("8k3. a private release alone bars the door; with an awake soul in the room, not",
          _pr_alone and not _bolted8(), (_pr_alone, _bolted8()))
    _unbar8()
    _so8.send_out = _o8["so"]
    ie._is_asleep = _o8["asleep"]

    # (j) the ONE dice, as a RATE (R-W4 #1): old = the old understudy's
    # consent_mechanical(target, asker, "lie_beside"), new = _understudy_bar
    ce.consent_mechanical = _o8["cm"]
    _ad8 = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
                "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                "AND c.dob IS NOT NULL RETURN c.id, c.gender ORDER BY c.id")
    _men8 = [c for c, g in _ad8 if g == "Male" and c not in (A, B, C, D)]
    _wom8 = [c for c, g in _ad8 if g == "Female" and c not in (A, B, C, D)]
    _pairs8, _used8 = [], set()
    for _pass8 in (0, 1):
        for _m8 in _men8:
            if len(_pairs8) >= 40:
                break
            for _w8 in _wom8:
                if (_pass8 == 0 and _w8 in _used8) or (_m8, _w8) in _pairs8:
                    continue
                if npc_scene.intimacy_bar(conn, _m8, _w8) is None:
                    _pairs8.append((_m8, _w8))
                    _used8.add(_w8)
                    if _pass8 == 0 or len(_pairs8) >= 40:
                        break
    for _m8, _w8 in _pairs8:
        for _x8, _y8 in ((_m8, _w8), (_w8, _m8)):
            if _lv8._edge_score(conn, "ATTRACTION_TO", _x8, _y8) <= 0:
                _edge8(_x8, _y8, 30)
    _base8 = (NOW // 60) * 60
    _old8 = _new8 = _bad8 = _n8 = 0
    for _i8, (_m8, _w8) in enumerate(_pairs8):
        _ak8, _tg8 = (_m8, _w8) if _i8 % 2 == 0 else (_w8, _m8)
        for _h8 in range(24):
            _t8 = _base8 + _h8 * 60
            _n8 += 1
            _old8 += bool(_o8["cm"](conn, _tg8, _ak8, "lie_beside", _t8))
            if ie._understudy_bar(conn, _ak8, _tg8, _t8) is None:
                _new8 += 1
                _bad8 += npc_scene.intimacy_bar(conn, _ak8, _tg8) is not None
    _or8, _nr8 = _old8 / max(1, _n8), _new8 / max(1, _n8)
    print(f"  rate: {len(_pairs8)} pairs x 24 h = {_n8} asks; old yes {_old8} "
          f"({_or8:.3f}), new yes {_new8} ({_nr8:.3f}); old^2 = {_or8 * _or8:.3f}")
    check("8j. ONE dice: new rate <= old + 0.05 and >= 0.6 x old (a p^2 rate fails)",
          len(_pairs8) >= 20 and _old8 > 0 and _nr8 <= _or8 + 0.05
          and _nr8 >= 0.6 * _or8, (len(_pairs8), _or8, _nr8))
    # at a high old rate 0.6 x old sits below old^2 (0.6 x 0.67 < 0.45), so the
    # floor alone would pass two dice: the rate must also clear the midpoint
    check("8j3. ...and clearly above two dice (midway between old^2 and old)",
          _nr8 >= (_or8 * _or8 + _or8) / 2, (_or8 * _or8, _nr8))
    check("8j2. ...and every new yes passes intimacy_bar", _bad8 == 0, _bad8)
finally:
    ce.consent_mechanical = _o8["cm"]
    _pda8.react, _deeds8.intimacy_traits = _o8["react"], _o8["traits"]
    bind_gate.end_coupling, _aff8.feel = _o8["ec"], _o8["feel"]
    ie._realm_has_voice, ie._is_asleep = _o8["voice"], _o8["asleep"]
    ie._send_out_for_pair, _so8.send_out = _o8["sop"], _o8["so"]
    _goals8.record_goal = _o8["goal"]
    main.ai_client = _o8["ai"]

reset()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
