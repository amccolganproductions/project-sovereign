"""
Prompt-lift equivalence probe, phase P5 (PROMPT EDITOR v2): the dialogue-prompt sections that
OTHER modules build (dialogue_dynamic_ext.py, "ddx").

THE LAW UNDER TEST: a lift changes NO prompt byte. P5 moved the fixed prose of scene_context
(scene_prompt_block), trait_play (play_block), lifecycle_engine (pregnancy_prompt_line),
religion_catalog (faith_moral_block), soul (soul_block, taste_cue), war_engine (context_block,
letter_war_block, score_sentence), council_session (tally_block), deeds (known_block),
post_engine (letter_thread_block), deed_menu (menu_prompt_lines, blackmail_target_note) and
jealousy_heat (prompt_line) out of code into plain-literal templates in ddx, filled by ddx.fill.

HOW IT PROVES IT. `run_cases(ns)` calls every one of those builders with every argument
combination the callers use (every branch of every section, including the ones the snapshot
probe cannot stage: the road / wild / intrusion scenes, the war news, the garments / accused /
blackmail lines, every faith in the catalog...) and returns {label: the string}. The GOLDEN file
(prompt_lift_ext_golden.json beside this probe) holds what the PRE-LIFT code produced for those
same cases; this probe asserts the lifted code's output equals it, byte for byte.

    (default)                       check: run_cases(lifted modules) == golden
    LIFT_EXT_GOLDEN=write           regenerate the golden from the PRE-LIFT sources, read with
                                    `git show <LIFT_EXT_OLD_REV>:backend/<file>` (default 9e97ed7b,
                                    the commit before P5), AND assert the lifted code equals it

The data the builders read (the world, the war rows, the letters) is replaced by fixtures
patched onto the module under test, so the probe needs no particular world.

Also checked: every ddx template is a plain string literal, is registered once, its {slot} set is
the declared one, it has no edge whitespace; no module imports a ddx constant by name (R6); and an
EDIT to a template reaches the next call.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_lift_ext_probe
"""
import os as _os_gate
if not _os_gate.environ.get("PROMPT_LIFT_EQUIV"):
    print("SKIP: " + 'a one-time proof that the prompt-editor lift moved no prompt byte; it compares against the pre-lift wording, so it goes red once the author edits a template. Set PROMPT_LIFT_EQUIV=1 to prove a new lift.')
    raise SystemExit(0)
import ast
import datetime
import json
import os
import re
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, "..")
sys.path.insert(0, BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402,F401  (the game's import order, so every module resolves as in play)
import dialogue_dynamic_ext as ddx  # noqa: E402

PASS = FAIL = 0
GOLDEN_PATH = os.path.join(HERE, "prompt_lift_ext_golden.json")
OLD_REV = os.environ.get("LIFT_EXT_OLD_REV", "9e97ed7b")

# module name -> (import path, file under backend/)
MODS = {
    "scene_context": ("scene_context", "scene_context.py"),
    "trait_play": ("db.trait_play", "db/trait_play.py"),
    "lifecycle_engine": ("db.lifecycle_engine", "db/lifecycle_engine.py"),
    "religion_catalog": ("db.religion_catalog", "db/religion_catalog.py"),
    "soul": ("db.soul", "db/soul.py"),
    "war_engine": ("db.war_engine", "db/war_engine.py"),
    "council_session": ("db.council_session", "db/council_session.py"),
    "deeds": ("db.deeds", "db/deeds.py"),
    "post_engine": ("db.post_engine", "db/post_engine.py"),
    "deed_menu": ("db.deed_menu", "db/deed_menu.py"),
    "jealousy_heat": ("db.jealousy_heat", "db/jealousy_heat.py"),
}


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label}  {detail}")


def new_modules():
    import importlib
    return {k: importlib.import_module(v[0]) for k, v in MODS.items()}


def old_modules(rev):
    """The PRE-LIFT sources, exec'd into fresh module objects (their own state, so the live
    modules are untouched)."""
    out = {}
    for k, (_imp, rel) in MODS.items():
        src = subprocess.run(["git", "show", f"{rev}:backend/{rel}"], capture_output=True,
                             cwd=BACKEND, check=True).stdout.decode("utf-8")
        m = types.ModuleType("old_" + k)
        m.__file__ = os.path.join(BACKEND, *rel.split("/"))
        exec(compile(src, m.__file__, "exec"), m.__dict__)
        out[k] = m
    return out


class Patch:
    """Set attributes on modules for a block of cases; put them back."""

    def __init__(self, *triples):
        self.t = triples

    def __enter__(self):
        self.saved = [(m, n, getattr(m, n)) for (m, n, _v) in self.t]
        for (m, n, v) in self.t:
            setattr(m, n, v)

    def __exit__(self, *a):
        for (m, n, v) in self.saved:
            setattr(m, n, v)


# ---------------------------------------------------------------------------
# the cases
# ---------------------------------------------------------------------------

def scene_cases(ns, out):
    sc = ns["scene_context"]
    player = {"name": "Lord Aldric", "titles": ["Count of Frost", "Baron of Ash"], "is_noble": True}
    commoner = {"name": "Hob", "titles": [], "is_noble": False}
    noble = {"name": "Sir Gwyn", "titles": [], "is_noble": True}
    npc = {"id": "n1", "name": "Edda"}

    def base(**kw):
        d = dict(room_name="Great Hall", structure_name="Frostholm Keep", settlement_name="Frostholm",
                 is_outdoors=False, room_type="Room", room_role="", road_role=None, journey=None,
                 objects=[], rooms_here=[], minute=600, date=None, residents=[], room_sleepers=[],
                 is_public_building=False, player_is_resident=False, is_private_home=False,
                 intrusion=None, arrived_uninvited=False, wild_building=False)
        d.update(kw)
        return d

    jr = {"to_name": "Dunmere", "day": 2, "days": 5}
    res = [{"id": "n1", "name": "Edda"}, {"id": "n2", "name": "Orm"}, {"id": "n3", "name": "Ket"}]
    scenes = {
        "camp": base(road_role="camp", journey=jr),
        "camp_nodest": base(road_role="camp", journey={}),
        "bridge": base(road_role="column", journey=dict(jr, halt={"kind": "bridge", "name": "Stonebridge"})),
        "kingsroad": base(road_role="column", journey=dict(jr, halt={"kind": "road", "name": "Hollow Bar"})),
        "pass": base(road_role="column", journey=dict(jr, halt={"kind": "pass", "name": "Wolf Pass"})),
        "halt_nodest": base(road_role="column", journey={"halt": {"kind": "pass", "name": "Wolf Pass"}}),
        "highway": base(road_role="column", journey=jr),
        "highway_nodest": base(road_role="column", journey=None),
        "highway_other_role": base(road_role="rider", journey=jr),
        "wild_building": base(room_role="wild", structure_name="Old Mill", settlement_name="Tonsea",
                              wild_building=True),
        "wild_building_same": base(room_role="wild", structure_name="Tonsea", settlement_name="Tonsea",
                                   wild_building=True),
        "wild_near": base(room_role="wild", structure_name="Tonsea Riverbank", settlement_name="Tonsea"),
        "wild_plain": base(room_role="wild", structure_name="Tonsea Riverbank", settlement_name=""),
        "wild_noname": base(room_role="wild", structure_name="", settlement_name="", room_name=""),
        "outdoors": base(is_outdoors=True, room_name="the Bailey"),
        "structure_room": base(room_type="Structure", room_name="Keep [1]", settlement_name="Frostholm"),
        "structure_room_nosettle": base(room_type="Structure", room_name="The Great Keep", settlement_name=""),
        "oneroom": base(room_name="Shack", structure_name="Fishing Shack", settlement_name="Tonsea"),
        "oneroom_nosettle": base(room_name="Shack", structure_name="Fishing Shack", settlement_name=""),
        "room_of": base(room_name="Solar", settlement_name="Frostholm"),
        "room_of_nosettle": base(room_name="Chapel", settlement_name=""),
        "plain": base(room_name="Cellar", structure_name="", settlement_name=""),
        "plain_noname": base(room_name="", structure_name="", settlement_name=""),
        "objects": base(objects=["A Long Table", "Hearth", "Stool", "Bench", "Chest", "Shelf", "Rug",
                                 "Lamp", "Ninth Thing", "Tenth Thing"]),
        "bare": base(objects=[], rooms_here=[]),
        "bare_but_rooms": base(objects=[], rooms_here=["Solar", "Cellar", "Chapel"]),
        "rooms_many": base(objects=["Bed"], rooms_here=[f"Room {i}" for i in range(13)]),
        "public": base(is_public_building=True),
        "home": base(residents=res + [{"id": f"x{i}", "name": f"R{i}"} for i in range(5)],
                     is_private_home=True),
        "home_hall_sleepers": base(residents=res, room_sleepers=res[:2], room_role="hall", is_private_home=True),
        "home_chamber_sleepers": base(residents=res, room_sleepers=res + [{"id": "z", "name": "Zed"}] * 3,
                                      room_role="bedroom", is_private_home=True),
        "player_resident": base(residents=res, is_private_home=True, player_is_resident=True),
        "road_camp_home": base(road_role="camp", journey=jr, residents=res, is_private_home=True),
        "intrusion_bed": base(residents=res, is_private_home=True, intrusion="bedroom", minute=120),
        "intrusion_bed_day": base(residents=res, is_private_home=True, intrusion="bedroom", minute=800,
                                  arrived_uninvited=True),
        "intrusion_home": base(residents=res, is_private_home=True, intrusion="home", arrived_uninvited=True),
        "intrusion_home_present": base(residents=res, is_private_home=True, intrusion="home"),
        "intrusion_resident_player": base(residents=res, is_private_home=True, intrusion="home",
                                          player_is_resident=True),
        "dated": base(date=datetime.date(1066, 3, 5), minute=1300),
    }
    for sn, sc_d in scenes.items():
        for pn, pl in (("lord", player), ("commoner", commoner), ("noble", noble)):
            for nn, np_ in (("neutral", None), ("npc", npc)):
                for it in (True, False):
                    if pn != "lord" and not sn.startswith("intrusion"):
                        continue
                    out[f"scene/{sn}/{pn}/{nn}/{'time' if it else 'notime'}"] = \
                        sc.scene_prompt_block(sc_d, pl, np_, include_time=it)
    # the NPC's own place in a home: resident in a hall (sleeps here), resident sleeping, resident, guest
    for tag, scn in (
            ("hall", base(residents=res, room_sleepers=[res[0]], room_role="hall", is_private_home=True)),
            ("bed", base(residents=res, room_sleepers=[res[0]], room_role="bedroom", is_private_home=True)),
            ("roof", base(residents=res, room_sleepers=[], is_private_home=True)),
            ("guest", base(residents=res[1:], room_sleepers=[], is_private_home=True)),
            ("guest_public", base(residents=res[1:], is_private_home=True, is_public_building=True))):
        out[f"scene/npc_{tag}"] = sc.scene_prompt_block(scn, player, npc)


def trait_cases(ns, out):
    tp = ns["trait_play"]
    vis = sorted(tp.VISIBLE)
    hid = sorted(tp.HIDDEN)
    combos = [([], []), (vis[:1], []), ([], hid[:1]), (vis[:3], hid[:2]), (vis, hid),
              (vis[:2] + ["NoSuchTrait"], hid[:1] + ["NoSuchHidden"]), (["NoSuchTrait"], []),
              (None, None), ([], None)]
    for i, (v, h) in enumerate(combos):
        for person in ("second", "third"):
            out[f"trait/{i}/{person}"] = tp.play_block(v, h, person=person)
    for t in vis:
        out[f"trait/vis/{t}"] = tp.play_block([t], [], "second") + tp.play_block([t], [], "third")
    for t in hid:
        out[f"trait/hid/{t}"] = tp.play_block([], [t], "second") + tp.play_block([], [t], "third")


def pregnancy_cases(ns, out):
    le = ns["lifecycle_engine"]
    D = datetime.date

    def preg(months, known=False, suspects=False, shows=False, by="c9"):
        return {"months": months, "days_gone": months * 30, "due": D(1067, 1, 1), "since": D(1066, 1, 1),
                "by": by, "suspects": suspects, "known": known, "shows": shows}
    cases = [
        ("none", None, None, None),
        ("known_shows", preg(7, known=True, shows=True), None, "Godric"),
        ("known_shows_nofather", preg(7, known=True, shows=True, by=""), None, "Godric"),
        ("known_hidden", preg(4, known=True), None, "Godric"),
        ("known_hidden_nofather", preg(4, known=True, by=""), None, None),
        ("known_father_row_missing", preg(5, known=True), None, None),
        ("suspect_trust", preg(2, suspects=True), 90, "Godric"),
        ("suspect_trust_nofather", preg(2, suspects=True, by=""), 90, "Godric"),
        ("suspect_guard", preg(2, suspects=True), 5, "Godric"),
        ("suspect_notrustfn", preg(2, suspects=True), "NOFN", "Godric"),
        ("suspect_badtrust", preg(2, suspects=True), "RAISE", "Godric"),
        ("unaware0", preg(0), None, "Godric"),
        ("unaware1", preg(1), None, "Godric"),
        ("unaware2", preg(2), None, "Godric"),
    ]
    for label, p, trust, father in cases:
        def _one(conn, q, params=None, _f=father):
            return [_f] if _f else None

        def _preg(conn, cid, day_ord=None, _p=p):
            return _p
        if trust == "NOFN":
            fn = None
        elif trust == "RAISE":
            def fn():
                raise RuntimeError("no trust")
        elif trust is None:
            fn = None
        else:
            def fn(_t=trust):
                return _t
        with Patch((le, "pregnancy_of", _preg), (le, "_one", _one)):
            out[f"preg/{label}"] = le.pregnancy_prompt_line(None, "c1", fn)


def faith_cases(ns, out):
    rc = ns["religion_catalog"]
    for rid in sorted(rc.CATALOG):
        out[f"faith/{rid}"] = rc.faith_moral_block(rid)
        out[f"faith/{rid}/by_name"] = rc.faith_moral_block(rc.CATALOG[rid]["name"])
    out["faith/unknown"] = rc.faith_moral_block("rel_nonexistent_zz")


def soul_cases(ns, out):
    so = ns["soul"]
    reactions = {k: f"reaction to {k}" for k in so.SITUATIONAL}
    unr = {k: f"tell at {k}" for k in so.UNRAVELLING_KEYS}
    full = {"reactions": dict(reactions, anger="hot"), "unravelling": unr, "likes": ["sour cream", "the dice game"],
            "dislikes": ["the curd of sour milk"], "wound": "A brother lost at sea.",
            "identity_question": "Am I a coward?", "public_face": "Brisk and cheerful.",
            "private_face": "Weary.", "never_would": "Break a guest-oath."}
    sparse = {"reactions": {"pressure": "tight"}, "unravelling": {"fraying": "snaps"}}
    only_likes = {"reactions": reactions, "unravelling": unr, "likes": ["bees"]}
    only_dislikes = {"reactions": reactions, "unravelling": unr, "dislikes": ["wet wool"]}
    npcs = {
        "vals": {"values": ["Honest", "Brave", "Generous"], "visible_traits": ["Craven", "Greedy"]},
        "vals_noshort": {"values": ["Honest"], "visible_traits": ["Honest"]},
        "novals": {"values": [], "visible_traits": []},
        "none": {},
    }
    for sn, sh in (("full", full), ("sparse", sparse), ("likes", only_likes), ("dislikes", only_dislikes),
                   ("noreact", {"likes": ["x"]}), ("empty", {}), ("none", None)):
        for nn, npc in npcs.items():
            out[f"soul/block/{sn}/{nn}"] = so.soul_block(sh, npc)
    texts_cases = [
        ["Would you like a game of dice?"], ["A bowl of sour milk curd, my lady."],
        ["nothing relevant"], [""], [], None,
        ["a game of dice", "and sour cream with the curd"], ["bees and dice and sour curd and wet wool"],
    ]
    for i, tx in enumerate(texts_cases):
        for sn, sh in (("full", full), ("likes", only_likes), ("dislikes", only_dislikes),
                       ("empty", {}), ("notdict", "x")):
            out[f"soul/taste/{i}/{sn}"] = so.taste_cue(sh, tx)


def war_cases(ns, out):
    we = ns["war_engine"]
    from db import lieges
    today = datetime.date(1066, 6, 1)

    def war(score, holy=False, status="raging", atk="R1", dfn="R2", an="Kingdom of Wessex",
            dn="Duchy of Normandy", delivery=0):
        return {"status": status, "score": score, "holy": holy, "attacker_title": atk, "defender_title": dfn,
                "detail": json.dumps({"atk_name": an, "def_name": dn, "delivery_day": delivery})}
    sets = {
        "none": [],
        "one_young": [war(0)],
        "one_holy": [war(15, holy=True)],
        "three": [war(45), war(-15, holy=True), war(-45)],
        "norage": [war(15, status="truce")],
        "not_delivered": [war(15, delivery=10 ** 7)],
        "realms": [war(45, atk="R1", dfn="R3"), war(-45, atk="R4", dfn="R2", holy=True),
                   war(15, atk="R5", dfn="R6"), war(-15, atk="R7", dfn="R8"), war(0, atk="R9", dfn="R10")],
        "county_names": [war(12, an="County of Ash", dn="Kingdom of Frost")],
    }
    realm_of = {"w": "R1", "r": "R2", "other": "R99"}
    for name, ws in sets.items():
        with Patch((we, "active_wars", lambda conn, _w=ws: _w),
                   (we, "_one", lambda conn, q, p=None: [today]),
                   (we, "_realm_top_of_soul", lambda conn, cid: realm_of.get(cid)),
                   (lieges, "realm_top_title", lambda conn, t: t)):
            out[f"war/context/{name}"] = we.context_block(None)
            out[f"war/context_brief/{name}"] = we.context_block(None, brief=True)
            out[f"war/letter/{name}/w_r"] = we.letter_war_block(None, "w", "r")
            out[f"war/letter/{name}/r_w"] = we.letter_war_block(None, "other", "r")
            out[f"war/letter/{name}/o_o"] = we.letter_war_block(None, "other", "other")
    for s in (0, 9, -9, 10, 39, 40, 41, -10, -39, -40, -41, 100, -100):
        out[f"war/score/{s}"] = we.score_sentence(s, "Wessex", "Normandy")


def council_cases(ns, out):
    cs = ns["council_session"]
    rows = [("Aldwin", "Steward", 0, 0), ("Berta", "Chancellor", 3, 0), ("Corm", "Marshal", 5, 1),
            ("Dagny", "", 2, 4), ("Eirik", "Chaplain", 7, 2)]
    for ri, r in enumerate((rows, rows[:1], [], rows * 4)):
        for chair in (None, "Aldwin", "Corm", "Nobody"):
            for dec in ((), ["Walls to be mended", "", "A very long matter " * 10], ["a", "b", "c", "d", "e", "f"]):
                for votes in (None, {}, {"x": "for", "y": "FOR", "z": "against"},
                              {"x": "abstain", "y": "maybe"}, {"a": "for", "b": "for", "c": "against",
                                                              "d": "abstain"}):
                    out[f"council/{ri}/{chair}/{len(dec)}/{json.dumps(votes, sort_keys=True)}"] = \
                        cs.tally_block(r, dec, votes, chair)


def deeds_cases(ns, out):
    de = ns["deeds"]
    for i, lines in enumerate(([], ["Aldric struck Orm at the well."], ["one", "two", "three {x} {braces}"])):
        with Patch((de, "known_lines", lambda *a, _l=lines, **k: _l)):
            out[f"deeds/known/{i}"] = de.known_block(None, "k1", ("p1",), "talk", None)
    # WHAT IS LAID AT YOUR DOOR (11-22): the header, and the two 'who knows'
    # words charges_lines puts after each wrong (rendered here so B3 reaches them)
    ddx_ = ns.get("ddx") or __import__("dialogue_dynamic_ext")
    for i, lines in enumerate(([], [f"Aldric struck Orm. {ddx_.DYN_CHARGES_LORD_KNOWS} {ddx_.DYN_MENU_ACCUSED_TRUE}",
                                    f"Orm lay with Edda. {ddx_.DYN_CHARGES_OTHERS_KNOW} {ddx_.DYN_MENU_ACCUSED_FALSE}"])):
        with Patch((de, "charges_lines", lambda *a, _l=lines, **k: _l)):
            out[f"deeds/charges/{i}"] = de.charges_block(None, "k1")


def post_cases(ns, out):
    pe = ns["post_engine"]
    mk = lambda i, s, r, **kw: dict({"id": f"l{i}", "sender_cid": s, "recipient_cid": r,
                                      "sent_minute": 1440 * (i + 3) + 600, "body": f"Body of letter {i}.",
                                      "gist": f"Gist {i}", "state": "read"}, **kw)
    sets = {
        "none": [],
        "one": [mk(1, "a", "b")],
        "five": [mk(i, "a" if i % 2 else "b", "b" if i % 2 else "a") for i in range(5)],
        "long_body": [mk(1, "a", "b", body="word " * 400), mk(2, "b", "a")],
        "no_minute": [mk(1, "a", "b", sent_minute=None), mk(2, "b", "a", sent_minute=0)],
        "no_gist": [mk(1, "a", "b", gist=""), mk(2, "b", "a", gist=None, body="First sentence here. And more.")],
        "empty_body_gist": [mk(1, "a", "b", body="", gist="Only a gist"), mk(2, "b", "a", body="   ")],
        "unread_room": [mk(1, "a", "b", state="delivered_room"), mk(2, "b", "a")],
    }
    for name, ls in sets.items():
        for as_cid in ("a", "b"):
            with Patch((pe, "thread_letters", lambda *a, _l=ls, **k: _l),
                       (pe, "_thread_name", lambda conn, viewer, other: "Lady Maud")):
                out[f"post/thread/{name}/{as_cid}"] = pe.letter_thread_block(None, "a", "b", as_cid)


def menu_cases(ns, out):
    dm = ns["deed_menu"]
    hints = sorted(dm._DOOR_HINTS)
    base = {
        "stations": [{"id": "st1", "label": "the bed", "verbs": ["lie", "sit"]},
                     {"id": "st2", "label": "the hearth", "verbs": ["warm"]}],
        "people": [{"id": "p1", "label": "Edda"}, {"id": "p2", "label": "Orm"}],
        "doors": [{"id": "d1", "label": "the oak door", "state": "shut", "hints": hints[:2]},
                  {"id": "d2", "label": "the postern", "state": "locked", "hints": ["nonsense"]},
                  {"id": "d3", "label": "the gate", "state": "open"}],
        "places": [{"id": "pl1", "label": "the solar"}, {"id": "pl2", "label": "the cellar"}],
        "garments": [{"id": "g1", "phrase": "a wool cloak", "place": "torso", "worn": False},
                     {"id": "g2", "phrase": "a linen shirt", "place": "torso", "worn": True}],
        "tellable_deeds": [{"id": "t1", "line": "Orm stole the grain."}, {"id": "t2", "line": "Edda lied."}],
        "alias_of": {"p1": "A1", "st1": "S1", "t1": "T1", "g1": "G1", "d1": "D1", "pl1": "PL1"},
        "names": {"x9": "Wulf"},
    }

    def m(**kw):
        d = json.loads(json.dumps(base))
        d.update(kw)
        return d
    menus = {
        "empty": {},
        "full": m(),
        "road_held": m(road_held=True),
        "no_people": m(people=[]),
        "all_worn": m(garments=[{"id": "g2", "phrase": "a linen shirt", "place": "torso", "worn": True}]),
        "ask_name": m(ask_about_name="Wulf"),
        "ask_about_id": m(ask_about="x9"),
        "ask_about_raw": m(ask_about="zz"),
        "minor": m(speaker_minor=True),
        "put_true": m(put_to={"id": "t1", "line": "You stole the grain.", "true": True}),
        "put_false": m(put_to={"id": "t2", "line": "You lied.", "true": False}),
        "put_bad": m(put_to={"line": "x"}),
    }
    bp = {"id": "bm1", "from_name": "Wulf", "deed_line": "that you struck Orm", "demand_line": "ten marks",
          "extort_n": 1, "can_comply": True}
    for n in (1, 2, 3, 5, 10, 11, 20):
        menus[f"bm_target_n{n}"] = m(blackmail_put=dict(bp, extort_n=n))
    menus["bm_cannot"] = m(blackmail_put=dict(bp, can_comply=False, why_cannot="you have no coin"))
    menus["bm_cannot_nowhy"] = m(blackmail_put=dict(bp, can_comply=False, extort_n=3))
    menus["bm_bare"] = m(blackmail_put={"id": "bm2"})
    menus["bm_holder"] = m(blackmail_pressing={"id": "bm3", "demand_line": "ten marks",
                                               "deed_line": "that he struck Orm"})
    menus["bm_holder_bare"] = m(blackmail_pressing={"id": "bm3"})
    menus["answer_plot"] = m(answer_plot={"asker": "Wulf"})
    for k, menu in menus.items():
        res = dm.menu_prompt_lines(menu)
        for part in sorted(res):
            out[f"menu/{k}/{part}"] = res[part]
        if menu.get("blackmail_put"):
            out[f"menu/{k}/note"] = dm.blackmail_target_note(menu["blackmail_put"])


def jealousy_cases(ns, out):
    jh = ns["jealousy_heat"]
    datas = {
        "none": [],
        "one_known": [{"beloved": "b", "beloved_name": "Edda", "rival": "r", "rival_name": "Orm",
                       "band": "stirred", "heat": 40}],
        "one_unknown": [{"beloved": "b", "beloved_name": "Edda", "rival": "r", "rival_name": "",
                         "band": "burning", "heat": 65}],
        "noname": [{"beloved": "b", "beloved_name": "", "rival": "", "rival_name": "",
                    "band": "consumed", "heat": 90}],
        "weird_band": [{"beloved": "b", "beloved_name": "Edda", "rival": "r", "rival_name": "Orm",
                        "band": "mystery", "heat": 90}],
        "three": [{"beloved": f"b{i}", "beloved_name": f"B{i}", "rival": "r", "rival_name": "Orm",
                   "band": ("stirred", "burning", "consumed")[i], "heat": 50} for i in range(3)],
    }
    for name, d in datas.items():
        with Patch((jh, "prompt_data", lambda conn, soul, _d=d: _d)):
            out[f"jealousy/{name}"] = jh.prompt_line(None, "s1")


def run_cases(ns):
    out = {}
    for fn in (scene_cases, trait_cases, pregnancy_cases, faith_cases, soul_cases, war_cases,
               council_cases, deeds_cases, post_cases, menu_cases, jealousy_cases):
        fn(ns, out)
    return out


# ---------------------------------------------------------------------------
# registry / template hygiene
# ---------------------------------------------------------------------------

_SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def hygiene():
    print("\n=== A  ddx templates and registry =====================")
    src = open(os.path.join(BACKEND, "dialogue_dynamic_ext.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id.startswith("DYN_"):
            consts[node.targets[0].id] = node.value
    check("A1 ddx holds templates", len(consts) > 100, str(len(consts)))
    check("A2 every DYN_ is a plain string literal (no f-string, no + of names, no .format)",
          all(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in consts.values()),
          str([k for k, v in consts.items() if not isinstance(v, ast.Constant)]))
    reg = ddx.EXT_REGISTRY
    ids = [e["id"] for e in reg]
    cs = [e["const"] for e in reg]
    check("A3 registry ids are unique", len(ids) == len(set(ids)),
          str(sorted(i for i in ids if ids.count(i) > 1)))
    check("A4 each template is registered exactly once", sorted(cs) == sorted(consts),
          str(sorted(set(consts) ^ set(cs))))
    # (a non-string DYN_ - the C7b topic-words dict - is A2's to report, not a crash here)
    bad_edge = [c for c in consts if isinstance(getattr(ddx, c), str)
                and getattr(ddx, c) != getattr(ddx, c).strip()]
    check("A5 no template has whitespace at its edges", not bad_edge, str(bad_edge))
    bad_slots = []
    for e in reg:
        tok = set(_SLOT.findall(getattr(ddx, e["const"])))
        if tok != set(e["slots"]):
            bad_slots.append((e["const"], sorted(tok), list(e["slots"])))
    check("A6 each declared slot set equals the {slot} tokens in its template", not bad_slots, str(bad_slots))
    miss = [e["id"] for e in reg if not all(e.get(k) for k in ("id", "name", "group", "const", "when", "module"))]
    check("A7 each entry has id / name / group / const / when / module", not miss, str(miss))
    check("A8 module field names where the template lives",
          all(e["module"] == "dialogue_dynamic_ext" for e in reg))
    # R6: nobody imports a ddx constant by name
    offenders = []
    for root, _d, files in os.walk(BACKEND):
        if ".venv" in root or "__pycache__" in root or ".probe_cache" in root:
            continue
        for f in files:
            if f.endswith(".py"):
                try:
                    t = open(os.path.join(root, f), encoding="utf-8").read()
                except Exception:
                    continue
                if re.search(r"from\s+dialogue_dynamic_ext\s+import\s+(?!fill\b)", t) and f != "prompt_lift_ext_probe.py":
                    offenders.append(f)
    check("A9 no module imports a ddx constant by name (R6: read through the module)", not offenders,
          str(offenders))
    # a slot value that itself holds {another} is never re-filled
    out = ddx.fill(ddx.DYN_SOUL_WOUND, wound="{x} and {wound}")
    check("A10 a slot value containing '{...}' is left as written", out == "* The old hurt that shaped you: {x} and {wound}", out)


def edit_reaches_next_turn(ns):
    print("\n=== C  an edit to a template reaches the next call =====================")
    sc = ns["scene_context"]
    scene = dict(room_name="Inn", structure_name="", settlement_name="", is_outdoors=False, room_type="Room",
                 room_role="", road_role=None, journey=None, objects=[], rooms_here=["x"], minute=600, date=None,
                 residents=[], room_sleepers=[], is_public_building=True, player_is_resident=False,
                 is_private_home=False, intrusion=None, arrived_uninvited=False)
    player = {"name": "L", "titles": [], "is_noble": False}
    before = sc.scene_prompt_block(scene, player)
    saved = ddx.DYN_SCENE_PUBLIC
    ddx.DYN_SCENE_PUBLIC = "- EDITED PUBLIC LINE"
    try:
        after = sc.scene_prompt_block(scene, player)
    finally:
        ddx.DYN_SCENE_PUBLIC = saved
    check("C1 a public-building edit appears in the next scene block",
          "- EDITED PUBLIC LINE" in after and "- EDITED PUBLIC LINE" not in before)
    again = sc.scene_prompt_block(scene, player)
    check("C2 ...and the restore returns the original bytes", again == before)


def main_():
    global FAIL
    hygiene()
    new = new_modules()
    print("\n=== B  lifted code == pre-lift code, case by case =====================")
    got = run_cases(new)
    check("B0 the case set is large and not all empty", len(got) > 800 and sum(1 for v in got.values() if v) > 600,
          f"{len(got)} cases, {sum(1 for v in got.values() if v)} non-empty")
    if os.environ.get("LIFT_EXT_GOLDEN") == "write":
        old = old_modules(OLD_REV)
        gold = run_cases(old)
        with open(GOLDEN_PATH, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(gold, fh, ensure_ascii=False, indent=0, sort_keys=True)
        print(f"  golden written from {OLD_REV}: {len(gold)} cases -> {GOLDEN_PATH}")
    gold = json.load(open(GOLDEN_PATH, encoding="utf-8"))
    check("B1 same case labels as the golden", sorted(gold) == sorted(got),
          str(sorted(set(gold) ^ set(got))[:10]))
    diffs = [k for k in sorted(gold) if k in got and gold[k] != got[k]]
    check(f"B2 all {len(gold)} cases byte-identical to the pre-lift output", not diffs, str(diffs[:10]))
    for k in diffs[:5]:
        print(f"\n--- {k}\nOLD: {gold[k]!r}\nNEW: {got[k]!r}")
    # the coverage of the cases: each lifted template shows up in at least one case's output
    blob = "\n".join(got.values())
    # The ease line (lifted after the golden's rev, 40dff563): soul.strain_line at ease must give
    # the pre-lift EASE_LINE literal byte for byte (its newline kept in code), and is the case
    # that renders DYN_SOUL_EASE for B3. Outside the golden, whose rev has no ease line.
    so = new["soul"]
    ease = so.strain_line({}, 10)
    try:
        _pre = subprocess.run(["git", "show", "40dff563^:backend/db/soul.py"], capture_output=True,
                              cwd=BACKEND, check=True).stdout.decode("utf-8")
        _pre_ease = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(_pre))
                         if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "EASE_LINE")
    except Exception as exc:
        _pre_ease = None
        print(f"  (the pre-lift ease line unread: {exc})")
    check("B2b strain_line at ease == the pre-lift EASE_LINE, byte for byte (and == soul.EASE_LINE)",
          _pre_ease is not None and ease == _pre_ease and so.EASE_LINE == _pre_ease
          and so.strain_line({}, 10, mood="angry") != ease,
          repr(ease))
    blob += "\n" + ease
    # Phase C: inquiry circumstantial laundry finding (DYN_FIND_LAUNDRY) rendered outside the pre-lift golden
    from db import officer_missions as _om_b3
    _lnd_facts = _om_b3._inq_facts(None, {}, [{"k": "laundry", "c": ["c_lord"]}], "c_lord", "c_off")
    blob += "\n" + "\n".join(_lnd_facts)
    # Witch Experience W1C: inquiry physical witchcraft finding (DYN_FIND_WITCHCRAFT) rendered outside the pre-lift golden
    _wch_facts = _om_b3._inq_facts(None, {}, [{"k": "witchcraft", "c": ["c_lord"], "t": "a wax poppet"}], "c_lord", "c_off")
    blob += "\n" + "\n".join(_wch_facts)
    # Confession W1B: sacramental seal hush line (DYN_DEED_HUSH_SEAL) rendered outside the pre-lift golden
    blob += "\n" + ddx.fill(ddx.DYN_DEED_HUSH_SEAL, who="Aldric")
    # Wave 2 rites: wedding objection & homage oath cues rendered outside the pre-lift golden
    _w2_ml = new["deed_menu"].menu_prompt_lines({"wedding_objection": {"groom": "Aldric", "bride": "Edith"}, "homage_oath": {"liege": "King William"}})
    blob += "\n" + _w2_ml.get("people", "")
    # Wave 3 gatherings: active gathering & foul-play plot clue rendered outside the pre-lift golden
    _w3_ml = new["deed_menu"].menu_prompt_lines({"gathering": {
        "kind": "tournament", "title": "Autumn Lists", "phase": "joust_rounds",
        "favour_targets": ["c1"], "warn_targets": ["c1"],
        "plot_clue": {"detail": "a filed lance head", "target_name": "Aldric"},
    }})
    blob += "\n" + _w3_ml.get("people", "")
    unreached = []
    for e in ddx.EXT_REGISTRY:
        # the longest fixed run of the template (between its slots) must appear in some case's output
        runs = [r for r in _SLOT.split(getattr(ddx, e["const"]))[::2] if r]
        longest = max(runs, key=len) if runs else ""
        if longest and longest not in blob:
            unreached.append(e["id"])
    check(f"B3 every one of the {len(ddx.EXT_REGISTRY)} templates is rendered by some case",
          not unreached, str(unreached))
    edit_reaches_next_turn(new)
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main_()
