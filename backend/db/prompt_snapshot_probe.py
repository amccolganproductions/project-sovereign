"""
Prompt snapshot probe - PROMPT EDITOR v2, phase P0b. THE GATE FOR EVERY LIFT.

Later phases MOVE the fixed wording of the dialogue prompt's dynamic sections out of
backend/main.py into templates. The rule of that epic: NO PROMPT BYTE CHANGES. This probe
proves it. It drives `main.run_dialogue_generation` once per SCENARIO with a fake model
client that records what it is sent, and keeps the system prompt and the user prompt of
each scenario byte for byte (`<name>.system.txt`, `<name>.user.txt`).

    SNAP_MODE=write   make / refresh the baseline (in SNAP_DIR)
    SNAP_MODE=check   (default) compare against the baseline; any byte difference fails,
                      with the scenario, the first differing line and ~5 lines of context
    SNAP_DIR          where the baseline lives (default <repo root>/logs/prompt-editor/snap,
                      the root resolved from THIS file, so a worktree uses its own logs/)

Every run builds the whole set TWICE in-process and fails if the two builds differ (a
prompt that is not deterministic cannot gate anything).

THE GUARDS (a gate that passes on empty output would let a broken lift through):
  * every scenario must have called the model, and its user prompt must be >= 500 chars
    and its system prompt >= 2000 chars;
  * the souls used already carry a soul sheet (ensure_soul writes nothing): the cast's
    `soul` / `values` / `outlook` columns are compared before and after and must not move;
  * COVERAGE: every one of the 67 dialogue sections the Flash inventory (out1.json) found
    is listed with whether ANY scenario's prompt contains it; the uncovered ones are
    printed at the end. Coverage is REPORTED, not failed - a section that cannot be staged
    honestly is lifted with an explicit per-function equivalence check instead.

Nothing is written into a prompt by hand: every section appears because the state it reads
was staged (a held pose, a follow tail, a council floor, a memory row...) or because the
caller kwarg that drives it (reach_ask, order_proposal, act_note...) was passed, exactly as
the live callers pass them.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_snapshot_probe
"""
import os as _os_gate
if not _os_gate.environ.get("SNAP_MODE"):
    print("SKIP: " + 'the prompt-move gate: run with SNAP_MODE=write before moving prompt text and SNAP_MODE=check after (it compares against a baseline in logs/, so a wording edit makes it red by design).')
    raise SystemExit(0)
import difflib
import json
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
import parley_session  # noqa: E402
import dialogue_prompts as dp  # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import when as _when         # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


conn = main.conn

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(os.path.dirname(_HERE))
SNAP_DIR = os.environ.get("SNAP_DIR") or os.path.join(
    _REPO, "logs", "prompt-editor", "snap")
SNAP_MODE = (os.environ.get("SNAP_MODE") or "check").strip().lower()
def _main_checkout(repo):
    marker = os.sep + ".claude" + os.sep + "worktrees" + os.sep
    return repo.split(marker)[0] if marker in repo else repo


INVENTORY = os.environ.get("SNAP_INVENTORY") or next(
    (p for p in (os.path.join(_REPO, "logs", "prompt-editor", "out1.json"),
                 os.path.join(_main_checkout(_REPO), "logs", "prompt-editor",
                              "out1.json")) if os.path.exists(p)),
    os.path.join(_REPO, "logs", "prompt-editor", "out1.json"))
MIN_USER, MIN_SYSTEM = 500, 2000


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# The fake model: records what it is sent, answers one minimal valid turn.
# (Shape copied from prompt_editor_api.FakeClient; `_is_fake_preview` marks it
# for the preview-safety rules of that epic.)
# ---------------------------------------------------------------------------
_TURN = {"thought": "t", "acts": [], "speech": "Aye.", "beat": "",
         "feelings": [], "mood": None, "voice": "normal", "leave_room": False,
         "order": None, "resolve": None, "order_response": None,
         "note_to_self": None, "stated_facts": {}, "change_clothing": None}


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Completions:
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        if kw.get("stream"):
            return iter(())
        user = next((m.get("content") or "" for m in kw.get("messages") or []
                     if m.get("role") == "user"), "")
        if "A DECISION IS ASKED OF YOU" in user:
            # a decision turn answers {accept, note}; (answered in the parley
            # schema it reaches main.py's `re.search` before `re` is bound -
            # a latent UnboundLocalError this probe found, not fixed here)
            return _Resp(json.dumps({"accept": True, "note": "Aye."}))
        return _Resp(json.dumps(_TURN))


class FakeClient:
    _is_fake_preview = True

    def __init__(self):
        self.completions = _Completions()
        self.chat = type("C", (), {"completions": self.completions})()


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
# the keep room, as fade_probe stages it (the player has no live location on a fresh copy)
from db import noble_travel  # noqa: E402
_fort = noble_travel._fort_of(pid)
_keeps = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": _fort})
_keep_id = next((k[0] for k in _keeps if "Keep" in (k[1] or "")),
                _keeps[0][0] if _keeps else None)
main.travel_to_room(main.TravelRequest(room_id=_keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a room", bool(ROOM))
NOW = de.now_abs(conn)

_SKIP_ROLES = {"Player", "Shadow"}
_all_rows = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
    "AND coalesce(c.is_placeholder,false)=false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.roles, c.soul, c.visible_traits, c.gender "
    "ORDER BY c.id")
SHEETED = [dict(id=r[0], name=r[1], roles=list(r[2] or []),
                traits=list(r[4] or []), gender=r[5] or "")
           for r in _all_rows if '"reactions"' in (r[3] or "")]
check("0b. the world has souls with a sheet already written", len(SHEETED) >= 8)


def _pick(pred, used=(), fallback=True):
    for s in SHEETED:
        if s["id"] not in used and pred(s):
            return s
    if fallback:
        for s in SHEETED:
            if s["id"] not in used:
                return s
    return None


_used = set()


def pick(pred, fallback=True):
    s = _pick(pred, _used, fallback)
    if s:
        _used.add(s["id"])
    return s


def has(*names):
    return lambda s: any(n in s["roles"] for n in names)


def is_commoner(s):
    return (not set(s["roles"]) & {"Ruler", "Household", "Resident", "Steward",
                                   "Chancellor", "Marshal", "Captain of the Guard",
                                   "Concubine"}
            and not any(w in s["name"] for w in ("Count", "Countess", "King",
                                                 "Sir ", "Dame ", " of ")))


CAST = {
    "commoner": pick(is_commoner),
    "servant": pick(has("Page", "Hall Servant", "Lady-in-waiting")),
    "knight": pick(has("Household Knight")),
    "ruler": pick(has("Ruler")),
    "chair": pick(has("Chancellor", "Steward", "Marshal")),
    "pair": pick(has("Concubine", "Courtier", "Lady-in-waiting")),
    "council2": pick(has("Captain of the Guard", "Marshal", "Steward")),
    "fool": pick(lambda s: bool({"Imbecile", "Unintelligent"} & set(s["traits"]))),
    "woman": pick(lambda s: s["gender"] == "Female" and "Ruler" not in s["roles"]),
}
ABSENT = None   # a soul NOT in the room, named in the talk (set below)
print("cast:", {k: (v or {}).get("name") for k, v in CAST.items()})

_cast_ids = [v["id"] for v in CAST.values() if v]


def _sheet_cols():
    out = {}
    for cid in _cast_ids:
        r = rows("MATCH (c:Character {id: $i}) RETURN c.soul, c.values, c.outlook",
                 {"i": cid})
        out[cid] = [json.dumps(x, default=str, sort_keys=True) for x in r[0]]
    return out


COLS_BEFORE = _sheet_cols()

# an absent soul the talk can name: alive, not in any scene room, first name
# unique among the living so the mention scan finds exactly one person
_first_counts = {}
for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
              "AND coalesce(c.is_placeholder,false)=false RETURN c.name"):
    f = (r[0] or "").split(" ")[0].lower()
    _first_counts[f] = _first_counts.get(f, 0) + 1
for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
              "AND coalesce(c.is_placeholder,false)=false "
              "AND NOT 'Player' IN c.roles AND 'Ruler' IN c.roles "
              "RETURN c.id, c.name ORDER BY c.id"):
    f = (r[1] or "").split(" ")[0].lower()
    if r[0] not in _cast_ids and r[1] and len(f) >= 4 and _first_counts.get(f) == 1:
        ABSENT = {"id": r[0], "name": r[1], "first": r[1].split(" ")[0]}
        break
if ABSENT is None:
    for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
                  "AND coalesce(c.is_placeholder,false)=false "
                  "AND NOT 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id"):
        f = (r[1] or "").split(" ")[0].lower()
        if r[0] not in _cast_ids and len(f) >= 5 and _first_counts.get(f) == 1:
            ABSENT = {"id": r[0], "name": r[1], "first": r[1].split(" ")[0]}
            break
print("absent:", ABSENT)


def reset_world_state():
    """Everything a scenario may have staged, undone - each scenario starts
    from the same clean hand."""
    ie.clear_held_poses()
    for cid in _cast_ids:
        ie._notes.pop(cid, None)
    main.active_parley_members = {pid}
    main.turns_since_last_speech = {}
    main.pending_join_requests = set()
    main.session_history = []
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.is_whispering = False
    while _UNDO:
        _UNDO.pop()()
    _send_home()
    try:
        main.parley_plot_ask = None
    except Exception:
        pass
    for k in list(parley_session._formal.keys()):
        if k in _FORMAL0:
            parley_session._formal[k] = _FORMAL0[k]
        else:
            parley_session._formal.pop(k, None)


_FORMAL0 = dict(parley_session._formal)
_UNDO = []      # callables that put back what a scenario staged (run in reverse)


def patch(obj, name, value):
    """Stand a stand-in for a state LOADER (a file / module record the live game
    keeps) for the length of one scenario; put the original back afterwards."""
    orig = getattr(obj, name)
    setattr(obj, name, value)
    _UNDO.append(lambda: setattr(obj, name, orig))


_HOME = {}      # cid -> where they stood before a scenario first moved them (or None)
_placed = set()


def put_in_room(cids):
    for c in cids:
        if c not in _HOME:
            _HOME[c] = main.character_locations.get(c)
        _placed.add(c)
        move_engine._write_both(c, ROOM)


def _send_home():
    """Return everyone a scenario brought into the room to where they stood
    (or off the map, for a soul who stood nowhere), so a scenario's bystanders
    never leak into the next one."""
    for c in list(_placed):
        home = _HOME.get(c)
        if home:
            if main.character_locations.get(c) != home:
                move_engine._write_both(c, home)
        else:
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"id": c})
            main.character_locations.pop(c, None)
    _placed.clear()


def line(name, text, ago, speaker_id=None, voice=None, to=None):
    return (name, _when.said(text, at=NOW - ago, speaker_id=speaker_id,
                             voice=voice, to=to))


class MockSess:
    """The shape prompt_catalog._MockSess gives a preview, with the chair a
    parameter and the fields the council sections read."""
    def __init__(self, members, formal=False, chair_id=None, whispering=False):
        self.formal = bool(formal)
        self.members = set(members)
        self.chair_id = chair_id
        self.turns_since = {}
        self.spoke_count = {}
        self.decided = ()
        self.votes = None
        self.whispering = whispering
        self.player_whispering = whispering
        self.stances = {}
        self.poses = {}
        self.history = []
        self.scene_tone = None


def _mask_unordered(text):
    """THE TWO MASKS. Two places in the prompt are built from Kuzu rows whose
    ORDER is not stable (seen: the same soul, the same process, two builds, and
    across processes), so no lift can be blamed for the order and a byte gate
    would flap:
      1. the 'Your Kin' line ('RETURN DISTINCT' sibling/child queries): its
         names are compared SORTED;
      2. the bullets under 'SECTION 4: ACQUAINTANCES ...' (a score sort whose
         ties come back in either order): that run of bullet lines is compared
         SORTED.
    Everything else - every fixed word, every other line - is byte for byte."""
    out, run, in_s4 = [], [], False
    for ln in text.split(chr(10)):
        if in_s4:
            if ln.strip():
                run.append(ln)
                continue
            out.extend(sorted(run))
            run, in_s4 = [], False
        if ln.startswith("  * Your Kin: "):
            ln = "  * Your Kin: " + ", ".join(
                sorted(ln[len("  * Your Kin: "):].split(", ")))
        out.append(ln)
        if ln.startswith("SECTION 4: ACQUAINTANCES"):
            in_s4 = True
    out.extend(sorted(run))
    return chr(10).join(out)


def run_scenario(spec):
    """Stage `spec`, call run_dialogue_generation once, return (system, user)."""
    reset_world_state()
    npc_id = spec["npc"]["id"]
    cast = [npc_id] + [c["id"] for c in spec.get("others", []) if c]
    put_in_room(cast)
    main.active_parley_members = {pid, npc_id} | set(
        spec.get("members", []))
    if spec.get("joiner"):
        # she has only just stepped in: the talk is the lord's with someone else
        _other = next(c["id"] for c in spec["others"] if c)
        main.active_parley_members = {pid, _other}
    main.turns_since_last_speech = {m: 0 for m in main.active_parley_members
                                    if m != pid}
    player, npcs = main.fetch_characters(conn)
    npc = next((n for n in npcs if n["id"] == npc_id), None)
    if npc is None:
        raise RuntimeError(f"{spec['name']}: {npc_id} not in the player's room")
    hist = spec["history"](npc) if callable(spec.get("history")) else (
        spec.get("history") or [])
    sess = None
    if spec.get("stage"):
        sess = spec["stage"](npc, player, npcs)
    fake = FakeClient()
    kw = dict(spec.get("kw") or {})
    if sess is not None:
        kw["sess"] = sess
    try:
        main.run_dialogue_generation(
            fake, npc, hist, conn, [player] + npcs, **kw)
    finally:
        reset_world_state()
    sysmsg = usermsg = None
    for c in fake.completions.calls:
        msgs = c.get("messages") or []
        s = next((m["content"] for m in msgs if m["role"] == "system"), None)
        u = next((m["content"] for m in msgs if m["role"] == "user"), None)
        if s is not None and u is not None:
            sysmsg, usermsg = s, u
    return (_mask_unordered(sysmsg) if sysmsg else sysmsg,
            _mask_unordered(usermsg) if usermsg else usermsg,
            len(fake.completions.calls))


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------
def talk(npc, extra_names=()):
    """A short talk between the lord and `npc`; the lord names an absent soul."""
    nm = npc["name"]
    pn = "Duke"
    lines = [
        line(pn, "Good morrow. I came to ask how the house fares.", 3000, pid),
        line(nm, "The house fares as it must, my lord.", 2900, npc["id"]),
        line(pn, "And what of the winter stores, and the tithe?", 2800, pid),
        line(nm, "The stores are thin but they will hold until spring.", 2700,
             npc["id"]),
    ]
    if ABSENT:
        lines.append(line(
            pn, f"Have you had any word from {ABSENT['first']} of late?", 600,
            pid))
        lines.append(line(
            nm, "None that I would swear to, my lord.", 540, npc["id"]))
    lines.append(line(pn, "Then tell me plainly what you make of all this.",
                      60, pid, to=nm))
    return lines


def _plain(npc):
    return talk(npc)


def stage_council(npc, player, npcs):
    others = [n["id"] for n in npcs if n["id"] != npc["id"]]
    seated = frozenset([pid, npc["id"]] + others)
    parley_session._formal.update({
        "live": True, "mode": parley_session.MODE_COUNCIL,
        "chair_id": npc["id"], "seated": seated,
        "motion": "Whether the winter tithe should be eased for the poorest tenants",
        "phase": parley_session.PHASE_DEBATE, "room_id": ROOM})
    s = MockSess(seated, formal=True, chair_id=npc["id"])
    s.spoke_count = {npc["id"]: 2}
    return s


def stage_hold(npc, player, npcs):
    ie.begin_pose(conn, "embrace", [pid, npc["id"]], NOW, main.character_locations)
    ie.set_pose_nature(pid, "intimate")
    return None


def stage_follow(npc, player, npcs):
    ie._notes.setdefault(npc["id"], {})["follow"] = {
        "is_player": True, "t_cid": pid}
    return None


def stage_whisper(npc, player, npcs):
    return MockSess({pid, npc["id"]}, whispering=True)


def stage_background(npc, player, npcs):
    other = next((n for n in npcs if n["id"] != npc["id"]), None)
    s = MockSess({npc["id"]} | ({other["id"]} if other else set()))
    s.scene_tone = None
    return s


def stage_wish(npc, player, npcs):
    from db import address_pref
    address_pref.set_wish(conn, npc["id"], "Call me by my name, not my title.",
                          pid, NOW)
    _UNDO.append(lambda: address_pref.clear_wish(conn, npc["id"]))


def stage_entry_reason(npc, player, npcs):
    main.parley_entry_reason[npc["id"]] = "you were sent for by the lord's page"
    _UNDO.append(lambda: main.parley_entry_reason.pop(npc["id"], None))


def stage_bound_servant(npc, player, npcs):
    old = rows("MATCH (c:Character {id: $i}) RETURN coalesce(c.serves_cid, '')",
               {"i": npc["id"]})[0][0]
    conn.execute("MATCH (c:Character {id: $i}) SET c.serves_cid = $s",
                 {"i": npc["id"], "s": pid})
    _UNDO.append(lambda: conn.execute(
        "MATCH (c:Character {id: $i}) SET c.serves_cid = $s",
        {"i": npc["id"], "s": old}))


def stage_continuity(npc, player, npcs):
    other = next(n for n in npcs if n["id"] != npc["id"])
    fr = rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
              "(r:LocationNode {id: $r}) WHERE p.type = 'Fortification' "
              "RETURN p.id", {"r": ROOM})
    patch(de, "_recent_chats", {
        "minute": NOW - 5, "fort": fr[0][0] if fr else None,
        "chats": [{"room": ROOM, "a": {"cid": npc["id"]},
                   "b": {"cid": other["id"]},
                   "lines": ["We were speaking of the grain, and of the "
                             "price the miller asks."],
                   "kind": "chat", "stage": [], "event_id": None}]})


def stage_road(npc, player, npcs):
    import travel_api
    patch(travel_api, "_load_pending", lambda: {
        "row": {"char_id": pid, "party": {}}, "to_name": "Winchester",
        "depart_at": travel_api._abs_now() + 600, "secret": False})


def stage_after_fight(npc, player, npcs):
    import fight_api
    saved = dict(fight_api._LAST_FIGHT)
    fight_api._LAST_FIGHT[pid] = {
        "foe": npc["id"], "talk_opened": True, "talk_closed": False,
        "at": NOW - 3, "mode": "fists", "began": "foe", "goaded": False,
        "winner": "player", "player_yielded": False, "foe_yielded": False}
    _UNDO.append(lambda: (fight_api._LAST_FIGHT.clear(),
                          fight_api._LAST_FIGHT.update(saved)))


def stage_marriage_end(npc, player, npcs):
    from db import marriage_player as mp
    rec = {"initiator": pid, "spouse": npc["id"], "status": "pending",
           "cue": True, "staged_at": NOW, "cry_at": NOW + 1440,
           "how": "divorce"}
    mp._put_decree(conn, rec)
    _UNDO.append(lambda: mp._put_decree(conn, dict(rec, status="cancelled",
                                                   cue=False)))


def stage_drunk(npc, player, npcs):
    from db import temp_traits_engine as tte
    tte.add_temp_trait(conn, npc["id"], "Drunk", 600, NOW)
    _UNDO.append(lambda: tte.remove_temp_trait(conn, npc["id"], "Drunk"))


def stage_pregnant(npc, player, npcs):
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    import datetime as _dt
    due = (today + _dt.timedelta(days=150)).isoformat()
    since = (today - _dt.timedelta(days=130)).isoformat()
    conn.execute("MATCH (c:Character {id: $i}) SET c.pregnant_due = date($d), "
                 "c.pregnant_by = $b, c.pregnant_since = date($s)",
                 {"i": npc["id"], "d": due, "b": pid, "s": since})
    _UNDO.append(lambda: conn.execute(
        "MATCH (c:Character {id: $i}) SET c.pregnant_due = NULL, "
        "c.pregnant_by = '', c.pregnant_since = NULL", {"i": npc["id"]}))


def _setup_letters(npc):
    """Two letters between the lord and `npc`, minted by post_engine's own mint
    and marked read (once, at setup): the LETTERS BETWEEN YOU lane."""
    from db import post_engine as pe
    for sender, to, body, ago in (
            (npc["id"], pid, "The mill is mended and the grain is in, my lord.",
             4000),
            (pid, npc["id"], "Keep the stores close until Candlemas.", 3900)):
        lid = pe.create_letter(conn, sender, to, body, origin="player",
                               sent_minute=NOW - ago)
        if lid:
            pe.set_state(conn, pe.load_letter(conn, lid), "read")


def _taste_history(npc):
    """The talk, with the lord's last line naming one of the soul's own likes
    (read off its sheet) - the taste cue fires on a shared word."""
    sheet = json.loads(rows("MATCH (c:Character {id: $i}) RETURN c.soul",
                            {"i": npc["id"]})[0][0] or "{}")
    like = next((str(x) for x in (sheet.get("likes") or [])
                 if str(x).strip()), "")
    h = talk(npc)
    if like:
        h[-1] = line("Duke", f"Would you take some {like.lower()}, then?", 60,
                     pid, to=npc["name"])
    return h


def _setup_memories(npc):
    """Thirty-odd long-term memories through memory_gen's own writer (once, at
    setup): recent weighty ones fill the top 30, three old faint ones share
    words with the talk - the SUMMONED RECOLLECTIONS lane."""
    from db import memory_gen
    for i in range(33):
        memory_gen.write_moment(
            conn, npc["id"],
            f"A quiet day of the harvest, number {i}, remembered as a plain one.",
            6 + (i % 3), NOW - (6 + i) * 1440)
    for t in ("The winter stores ran short and the tithe was argued over.",
              "A hard winter, when the stores failed before the spring.",
              "The tithe was taken twice that year, and the stores suffered."):
        memory_gen.write_moment(conn, npc["id"], t, 1, NOW - 3000 * 1440)


SCENARIOS = []


def add(name, who, **spec):
    npc = CAST.get(who) if isinstance(who, str) else who
    if npc is None:
        print(f"SKIP scenario {name}: no {who} soul with a sheet on this world")
        return
    spec["name"] = name
    spec["npc"] = npc
    spec.setdefault("history", _plain)
    SCENARIOS.append(spec)


add("commoner", "commoner")
add("servant", "servant")
add("knight", "knight")
add("ruler", "ruler")
add("fool", "fool")
add("council_chair", "chair", others=[CAST["council2"], CAST["ruler"]],
    stage=stage_council)
def _council_member(npc, player, npcs):
    chair = CAST["chair"]["id"]
    seated = frozenset([pid, npc["id"], chair])
    parley_session._formal.update({
        "live": True, "mode": parley_session.MODE_COUNCIL,
        "chair_id": chair, "seated": seated,
        "motion": "", "phase": parley_session.PHASE_MATTER, "room_id": ROOM})
    return MockSess(seated, formal=True, chair_id=chair)


add("council_member", "council2", others=[CAST["chair"]],
    stage=_council_member)
add("intimate_hold", "pair", stage=stage_hold)
add("offer_touch", "commoner", kw={"reach_ask": {
    "verb": "hug", "actor_name": "Duke Robert"}})
add("offer_walk", "knight", kw={"reach_ask": {
    "verb": "walk", "actor_name": "Duke Robert", "place_name": "the chapel"}})
add("offer_gift", "servant", kw={"reach_ask": {
    "verb": "give", "actor_name": "Duke Robert", "amount": 240}})
add("offer_arm_wrestle", "ruler", kw={"reach_ask": {
    "verb": "arm_wrestle", "actor_name": "Duke Robert", "amount": 120}})
add("offer_intimate", "pair", stage=stage_hold, kw={"reach_ask": {
    "verb": "be_intimate", "actor_name": "Duke Robert"}})
add("outcome_directive", "commoner", kw={
    "outcome_directive": "The lord has struck a bargain with you and you have "
                         "agreed to it; say so in your own way."})
add("order_proposal", "servant", kw={"order_proposal": {
    "do": "fetch", "who_name": "the steward", "who_id": "x"}})
add("act_note", "knight", kw={"act_note": "He laid a hand on your shoulder."})
add("whisper", "commoner", stage=stage_whisper)
add("following", "servant", stage=stage_follow)
add("background_scene", "commoner", others=[CAST["servant"]],
    stage=stage_background, kw={"lane": "background"})
add("decision_ask", "knight", kw={
    "decision_ask": "Duke Robert asks you, face to face, to WALK WITH HIM - to "
                    "keep at his heels as he goes about the keep."})
add("joiner", "commoner", others=[CAST["servant"]], joiner=True)
add("joiner_entry_reason", "servant", others=[CAST["knight"]], joiner=True,
    stage=stage_entry_reason)
add("standing_wish", "knight", stage=stage_wish)
add("bound_servant", "servant", stage=stage_bound_servant)
add("scene_continuity", "commoner", others=[CAST["servant"]],
    stage=stage_continuity)
add("word_of_the_road", "knight", stage=stage_road)
add("after_fight", "commoner", stage=stage_after_fight)
add("marriage_end", "woman", stage=stage_marriage_end)
add("physical_condition", "servant", stage=stage_drunk)
add("pregnant", "woman", stage=stage_pregnant)
add("taste_cue", "commoner", history=_taste_history)
add("system_extra_turn_note", "commoner", kw={
    "system_extra": "SNAP-SYSTEM-EXTRA: a scene-stable block.",
    "turn_note": "SNAP-TURN-NOTE: a per-turn volatile note."})


# ---------------------------------------------------------------------------
# Build the whole set, once
# ---------------------------------------------------------------------------
def build_all():
    out = {}
    for spec in SCENARIOS:
        s, u, n = run_scenario(spec)
        out[spec["name"]] = {"system": s, "user": u, "calls": n}
    return out


def first_diff(a, b, label):
    al, bl = a.split("\n"), b.split("\n")
    for i in range(max(len(al), len(bl))):
        x = al[i] if i < len(al) else None
        y = bl[i] if i < len(bl) else None
        if x != y:
            lo, hi = max(0, i - 5), i + 6
            print(f"   {label}: first difference at line {i + 1}")
            print("   --- baseline / first run")
            for j in range(lo, min(hi, len(al))):
                print(f"   {'>' if j == i else ' '}{j + 1:5d} | {al[j]}")
            print("   +++ now / second run")
            for j in range(lo, min(hi, len(bl))):
                print(f"   {'>' if j == i else ' '}{j + 1:5d} | {bl[j]}")
            return
    print(f"   {label}: differs only in trailing bytes")


def write_set(d, built):
    os.makedirs(d, exist_ok=True)
    for name, v in built.items():
        for part in ("system", "user"):
            with open(os.path.join(d, f"{name}.{part}.txt"), "w",
                      encoding="utf-8", newline="") as f:
                f.write(v[part])


def read_part(d, name, part):
    p = os.path.join(d, f"{name}.{part}.txt")
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8", newline="") as f:
        return f.read()


_setup_letters(CAST["council2"])
_setup_memories(CAST["commoner"])   # staged once: it must not repeat per build
run1 = build_all()
run2 = build_all()

# ---- guards -----------------------------------------------------------------
check("1. at least 14 scenarios were staged", len(run1) >= 14)
for name, v in run1.items():
    ok = (v["calls"] >= 1 and v["system"] and v["user"]
          and len(v["user"]) >= MIN_USER and len(v["system"]) >= MIN_SYSTEM)
    check(f"2. {name}: the model was called and both prompts are real "
          f"(system {len(v['system'] or '')}, user {len(v['user'] or '')})", ok)

# ---- the cast's rows did not move ---------------------------------------------
COLS_AFTER = _sheet_cols()
check("3. no soul sheet / values / outlook was written (the cast is untouched)",
      COLS_BEFORE == COLS_AFTER)

# ---- determinism ----------------------------------------------------------------
det_ok = True
for name in run1:
    for part in ("system", "user"):
        if run1[name][part] != run2[name][part]:
            det_ok = False
            print(f"NONDETERMINISTIC: {name}.{part}")
            first_diff(run1[name][part], run2[name][part], f"{name}.{part}")
check("4. the whole set built twice in-process is byte-identical", det_ok)

# ---- baseline -----------------------------------------------------------------------
if SNAP_MODE == "write":
    write_set(SNAP_DIR, run1)
    # drop stale files of scenarios no longer staged
    keep = {f"{n}.{p}.txt" for n in run1 for p in ("system", "user")}
    for fn in os.listdir(SNAP_DIR):
        if fn.endswith(".txt") and fn not in keep:
            os.remove(os.path.join(SNAP_DIR, fn))
    check(f"5. baseline written: {len(run1)} scenarios in {SNAP_DIR}", True)
else:
    base_names = {fn.rsplit(".", 2)[0] for fn in os.listdir(SNAP_DIR)
                  if fn.endswith(".system.txt")} if os.path.isdir(SNAP_DIR) else set()
    check(f"5a. a baseline exists in {SNAP_DIR}", bool(base_names))
    check("5b. the baseline and this run name the same scenarios",
          base_names == set(run1))
    if base_names != set(run1):
        print("   only in baseline:", sorted(base_names - set(run1)),
              "| only now:", sorted(set(run1) - base_names))
    for name in sorted(set(run1) & base_names):
        same = True
        for part in ("system", "user"):
            base = read_part(SNAP_DIR, name, part)
            if base != run1[name][part]:
                same = False
                print(f"BYTES CHANGED: {name}.{part}")
                first_diff(base or "", run1[name][part], f"{name}.{part}")
        check(f"6. {name}: system and user prompt are byte-identical to the "
              "baseline", same)

# ---------------------------------------------------------------------------
# Coverage: every out1 section, did ANY scenario render it?
# ---------------------------------------------------------------------------
MARKERS = {}   # inventory index -> marker string(s), any of which counts


def _m(i, *ms):
    MARKERS[i] = ms


_m(3, "===================== WHO YOU ARE")
_m(4, "YOUR WITS")
_m(5, "~YOUR POST: You are the bound")
_m(6, "~YOUR POST: You are a sworn knight")
_m(7, "SECTION 1: YOUR PERSONAL PROFILE")
_m(8, "HOW YOUR TRAITS PLAY")
_m(9, "~YOU ARE WITH CHILD")
_m(10, "   - FAITH (")
_m(11, "SECTION 1.2: YOUR SOUL")
_m(12, "~SNAP-SYSTEM-EXTRA")
_m(13, "SECTION 0: THE SCENE")
_m(14, "SECTION 0.6: STATION")
_m(15, "SECTION 0.7: LOCAL KNOWLEDGE")
_m(16, "SECTION 0.75", "SECTION 0.76", "SECTION 0.77", "SECTION 0.78")
_m(17, "SECTION 0.8: AWAY FROM THE KEEP")
_m(18, "SECTION 0.9: WORD OF THE ROAD")
_m(19, "SECTION 0.95: YOUR OWN THREAD")
_m(20, "SECTION 0.96: YOU CHAIR THIS COUNCIL")
_m(21, "NEWS OF THE REALM AT WAR")
_m(22, "FACTS YOU KNOW ABOUT OTHERS")
_m(23, "SECTION 1.1: YOUR OWN CHARACTER PROFILE")
_m(24, "YOUR PROCEDURAL MEMORIES & RECOLLECTIONS")
_m(25, "THE CONVERSATION SO FAR")
_m(26, "THE SITTING SO FAR", "A MOTION IS ON THE FLOOR")
_m(27, "THE MOMENT")
_m(28, "YOUR BODY RIGHT NOW")
_m(29, "Those present, each with the id")
_m(30, "Clothes you could put on")
_m(31, "The doors of this room")
_m(32, "YOUR OWN BODY, HELD")
_m(33, "SOMEONE REACHES FOR YOU", "SOMEONE OFFERS YOU A GIFT",
   "SOMEONE CHALLENGES YOU TO ARM-WRESTLE", "SOMEONE WOULD WALK ON WITH YOU")
_m(34, "~his plot against")
_m(35, "YOUR MOOD RIGHT NOW")
_m(36, "YOUR HEART RIGHT NOW")
_m(37, "A WORD YOU GAVE YOURSELF")
_m(38, "THE STRAIN ON YOU")
_m(39, "YOUR VOICE RIGHT NOW")
_m(40, "YOUR FEET RIGHT NOW")
_m(41, "YOUR CURRENT PHYSICAL & BIOLOGICAL CONDITIONS")
_m(42, "SECTION 1.5: WHAT JUST HAPPENED")
_m(43, "WHAT JUST HAPPENED, MOMENTS AGO: you and")
_m(44, "YOUR MARRIAGE IS BEING ENDED")
_m(45, "MOMENTS AGO you were mid-conversation")
_m(46, "~SUMMONED RECOLLECTIONS")
_m(47, "SOMEONE ABSENT WAS JUST NAMED")
_m(48, "WHAT YOU KNOW OF OTHERS' DEEDS")
_m(49, "LETTERS BETWEEN YOU AND")
_m(50, "WHAT YOU COULD TELL THEM")
_m(51, "WHAT YOU ARE ACCUSED OF")
_m(52, "~demands")
_m(53, "NOTE: You have only just stepped into this talk")
_m(54, "HOW YOU CAME INTO THIS TALK")
_m(55, "~SNAP-TURN-NOTE")
_m(56, "WHERE YOUR FEET CAN TAKE YOU")
_m(57, "EMPTY ROOMS")
_m(58, "THE LAST EXCHANGES")
_m(59, "WHAT THE LORD HAS JUST DONE")
_m(60, "THE VOICE IS YOURS")
_m(61, "A SCENE, NOT A SPEECH")
_m(62, "HOW THEY WOULD BE ADDRESSED")
_m(63, "A WORD PUT TO YOU")
_m(64, "WHAT TOUCHES YOUR OWN TASTES THIS TURN")
_m(65, "Then, in character and obeying every rule above")
_m(66, "A DECISION IS ASKED OF YOU")

try:
    with open(INVENTORY, "r", encoding="utf-8") as f:
        items = json.load(f)["structured_output"]["items"]
except Exception as exc:
    items = []
    print(f"COVERAGE: inventory {INVENTORY} not readable ({exc}); the "
          "inventory lives in the main checkout's logs/prompt-editor/")

if items:
    # Sections 0-24 (and system_extra, 12) ride the cached SYSTEM message; 25 on
    # ride the volatile USER message. A marker is looked for ONLY in its own half
    # (the static rules text names several user headers, and would fake a hit),
    # at the start of a line, unless it is written with a leading "~" (contained
    # anywhere on a line).
    def _in(text, marker):
        if marker.startswith("~"):
            return marker[1:] in text
        mk = marker.lstrip()
        return any(ln.lstrip().startswith(mk) for ln in text.split(chr(10)))

    # the three static blocks: their opening words, searched in the system half
    MARKERS[0] = ("~" + dp.DLG_STATIC_CRITICAL[:60],)
    MARKERS[1] = ("~" + dp.DLG_STATIC_RULES_HEAD[:60],)
    MARKERS[2] = ("~" + dp.DLG_STATIC_SCHEMA_HEAD[:60],)
    covered, uncovered = [], []
    for i, it in enumerate(items):
        ms = MARKERS.get(i)
        half = "system" if i <= 24 else "user"
        hit = [n for n, v in run1.items()
               if ms and any(_in(v[half] or "", m) for m in ms)]
        (covered if hit else uncovered).append((i, it["name"], it["where"], hit))
    print("\n================ COVERAGE (out1.json sections) ================")
    for i, name, where, hit in covered:
        print(f"  covered   [{i:2d}] {name}  ({len(hit)} scenario(s): "
              f"{', '.join(hit[:4])}{'...' if len(hit) > 4 else ''})")
    print(f"\nCOVERED {len(covered)} of {len(items)} sections.")
    print(f"UNCOVERED {len(uncovered)}:")
    for i, name, where, _ in uncovered:
        print(f"  UNCOVERED [{i:2d}] {name}  ({where})  marker: "
              f"{MARKERS.get(i)}")
    # a sanity bar on the harness itself (not a lift gate): the always-present
    # sections must be there or the corpus is empty
    check("7. the always-present sections are covered (corpus is real)",
          all(any(i == k for k, *_ in covered) for i in (0, 1, 2, 3, 13, 25, 58, 65)))

print(f"\nPASSED {len(PASSED)}  FAILED {len(FAILED)}")
for f_ in FAILED:
    print("  FAILED:", f_)
if FAILED:
    sys.exit(1)
