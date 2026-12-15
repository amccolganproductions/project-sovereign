"""
decisions_probe.py - THE DECISION LEDGER, SECOND PASS (user 11-05: "maybe everyone should have a
'what you've decided lately' block ... 'You sought out Peter' is just a canned server line").
The model is STUBBED (ruler_mind._call_model): never a live model in a probe.

  I  IDLE decisions land in the ledger as DATA with the model's own reasoning line: the intent
     is the kind, the target and the outcome the data; a routine hour and a deferred turn are
     not decisions; a DEMOTED intent is kept ('did not come to pass'); the real _execute path
     of a talk whose partner left writes the row - and NO canned first-person memory
     ('I sought out ...', 'I searched for ...', 'I meant to ...') is written or left in the
     source; the parley prompt / letter dossier block shows the decision
  S  SERVER decisions: a span pursuit (the aim is the reason, the lord's own slot is not kept), an
     NPC's reply / chosen silence, a petition brought, a stand-in's decision, a visit proposal /
     answer / stay answer / farewell verdict / come-anyway; a decision between two strangers far
     away is NOT kept
  D  DEFERRAL: an in-view choice never waits on the model on the tick (the call returns at once
     with the model still running), asks once, holds the instrument one pass, applies the stored
     ruling the next pass (the reason in the ledger), falls back to the server's pick when the
     model never answers / answers illegally, never resurrects a vanished instrument, and a
     request thread with a person waiting (synchronous) still asks inline
  B  the ledger stays bounded

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe decisions_probe
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import (alliances, decisions, diplomacy as dp, drama_engine as de,  # noqa: E402
                idle_engine as ie, petitions, post_engine, regency, ruler_mind, span_engine,
                span_pursuits, visits, word)
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = m.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = span_engine.player_id(conn)
d0 = regency._today(conn).toordinal()
check("0 the world has a player", bool(pid))

npcs = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                           "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")]
check("0 the world has souls to decide", len(npcs) >= 8, str(len(npcs)))
decisions.ensure_schema(conn)


def line_of(cid, needle, days=30, limit=40):
    return [x for x in decisions.recent(conn, cid, limit=limit, days=days, today=d0)
            if needle in x]


def clear(cid):
    conn.execute("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) DETACH DELETE x", {"c": cid})
    decisions._VER[0] += 1


# =================================================================== I. the idle half
fort, _staff = pick_fort(conn)
roster = de._load_roster(conn, fort)
now_min = (de.now_abs(conn) // 1440) * 1440 + 11 * 60
subject = next(mm for mm in roster if not mm["is_placeholder"])
other_m = next(mm for mm in roster if mm["cid"] != subject["cid"] and not mm["is_placeholder"])
S, O = subject["cid"], other_m["cid"]
clear(S)
dday = de.date_of_abs(now_min).toordinal()

_ie_src = open(ie.__file__, encoding="utf-8").read()
check("I0 the canned first-person act lines are gone from the source",
      not hasattr(ie, "_demoted_memory") and not hasattr(ie, "_PHYSICIAN_MEMORY")
      and "I sought out" not in _ie_src and "I searched for" not in _ie_src
      and "I meant to go and find" not in _ie_src and "I tried to keep close" not in _ie_src
      and "I brought the lord to" not in _ie_src)

dec = {"reasoning": "He owes me an answer and I will have it.", "doing": "x"}
ie._ledger_turn(conn, S, "seek_person", "seek_person", {"cid": O, "name": "Peter"},
                "seek:found", dec, now_min)
li = line_of(S, "sought out")
check("I1 a seek is a ledger row: kind, who, the outcome, and her OWN reasoning",
      len(li) == 1 and "with: Peter" in li[0] and "outcome: seek - found" in li[0]
      and "reason: He owes me an answer and I will have it." in li[0], str(li))
check("I1b the dated line has no first-person voice of the server's",
      li and not any(w in li[0] for w in ("I sought", "I searched", "I meant")), str(li))

ie._ledger_turn(conn, S, "work", "work", None, "work:done", {"reasoning": "duty"}, now_min)
ie._ledger_turn(conn, S, "brood", "brood", None, "brood", {"reasoning": "gloom"}, now_min)
ie._ledger_turn(conn, S, "eat", "eat", None, "goto:begin", {"reasoning": "hungry"}, now_min)
ie._ledger_turn(conn, S, "seek_person", "seek_person", {"cid": O, "name": "Anne"},
                "deferred", dec, now_min)
check("I2 a routine hour (work / brood / eat) and a deferred turn are not decisions",
      len(decisions.recent(conn, S, limit=40, days=30, today=d0)) == 1,
      str(decisions.recent(conn, S, limit=40, days=30, today=d0)))

ie._ledger_turn(conn, S, "confront_person", "confront_person", {"is_player": True, "name": "Hugh"},
                "brood", {"reasoning": "He wronged my kin."}, now_min)
lc = line_of(S, "confronted")
check("I3 a DEMOTED intent is kept as what she meant, outcome 'did not come to pass'; the lord "
      "is 'the lord'",
      len(lc) == 1 and "with: the lord" in lc[0] and "did not come to pass" in lc[0]
      and "reason: He wronged my kin." in lc[0], str(lc))
kinds = {}
for intent, applied in (("write_letter", "write_letter:sealed"), ("gossip", "gossip:told"),
                        ("proselytise", "proselytise:asked"), ("begin_plot", "plot:begun"),
                        ("ask_to_stay_longer", "ask:made"), ("follow_person", "follow:begin"),
                        ("seek_company", "goto:begin")):
    ie._ledger_turn(conn, S, intent, intent, {"cid": O, "name": "Edith"}, applied,
                    {"reasoning": f"why {intent}"}, now_min + 1)
for needle in ("wrote letter", "told news", "preached", "begin plot", "ask to stay longer",
               "followed", "sought company"):
    kinds[needle] = bool(line_of(S, needle))
check("I4 the letter / gossip / proselytise / plot / visit-ask / follow / company verbs each keep "
      "a row", all(kinds.values()), str(kinds))

ie._ledger_turn(conn, S, "unwind", "unwind", None, "unwind:done",
                {"reasoning": "I will keep to the chapel until noon.",
                 "resolve": {"place": "the Chapel", "minutes": 120, "because": "to pray"}}, now_min)
lr = line_of(S, "resolved")
check("I5 a self-given word (a real choice of where to spend the hours) is kept, with her reason",
      len(lr) == 1 and "to_stay: the Chapel" in lr[0] and "for_minutes: 120" in lr[0]
      and "reason: I will keep to the chapel until noon." in lr[0], str(lr))

# the real _execute path: a talk whose partner left during the think is demoted to brood
locs = {mm["cid"]: "elsewhere_room" for mm in roster[:10]}
room = ie._schedule_room(conn, fort, S, subject, now_min)
for mm in roster[:10]:
    locs[mm["cid"]] = room
locs[pid] = room
locs[O] = room + "_elsewhere"
clear(S)
res = ie._execute(conn, fort, {"cid": S, "name": subject["name"], "room": room, "co_present": [],
                               "arc": None, "grudge": None, "flame": None, "player_grudge": False},
                  {"intent": "talk", "target": {"cid": O, "name": other_m["name"]},
                   "reasoning": "I would hear how he fares.",
                   "doing": f"{subject['name']} falls into talk with {other_m['name']}.",
                   "again_min": 30}, locs, pid, [])
_bnow = de.now_abs(conn)
_mem = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
            {"id": f"mem_will_{S}_{de.date_of_abs(_bnow).toordinal()}_{_bnow % 1440}"})
lt = line_of(S, "talked with")
check("I6 _execute (the real path): the demoted talk is in the ledger with her reasoning, "
      "and NO canned first-person memory was written for it",
      res == "brood" and len(lt) == 1 and other_m["name"] in lt[0]
      and "reason: I would hear how he fares." in lt[0] and not _mem, f"{res} {lt} {_mem}")

# the dialogue prompt reads the ledger
blk = decisions.block(conn, S, today=dday)
dossier = ""
try:
    dossier = m.letter_dossier(conn, S, pid) or ""
except Exception as exc:
    print(f"(letter_dossier unavailable: {exc})")
check("I7 the soul's block (parley prompt, letter dossier, idle context) carries the decision",
      blk and blk[0] == decisions.HEADER and any("talked with" in x for x in blk)
      and (decisions.HEADER in dossier or not dossier), str(blk[:3]))
src = open(os.path.join(os.path.dirname(ie.__file__), "..", "main.py"), encoding="utf-8").read()
check("I8 the parley prompt (main) and the idle context (idle_engine) read the block",
      "_dec_w" in src and "decided_lately" in _ie_src and "_dec.block" in _ie_src)

# =================================================================== S. the server half
# the cast: a stranger pair far away, and a soul the lord has met
met = {r[0] for r in rows("MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character) RETURN b.id",
                          {"p": pid})}
friend = next((c for c in npcs if c in met and c not in (S, O)), None)
strangers = [c for c in npcs if c not in met and c not in (S, O)
             and not ruler_mind.known_to_player(conn, c)][:2]
if friend is None:
    friend = next(c for c in npcs if c not in (S, O) and c not in strangers)
    for a, b in ((pid, friend), (friend, pid)):
        try:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:HAS_MET]->(b)", {"a": a, "b": b})
        except Exception:
            pass
check("S0 the cast: a soul the lord has met and two strangers",
      ruler_mind.known_to_player(conn, friend) and len(strangers) == 2, str(strangers))
SA, SB = strangers
for c in (friend, SA, SB):
    clear(c)

# span pursuit
rec = {"actor": friend, "actor_is_lord": False, "pursuit": "befriend", "actual_pursuit": "befriend",
       "target": SA, "band": "partial_success", "day": d0, "skipped": False}
span_pursuits.keep_decision(conn, rec, {"source": "model", "aim": "I mean to win his goodwill."})
sp = line_of(friend, "pursuit")
check("S1 a span pursuit: kind, the pursuit, toward whom, the outcome, and the aim as her reason",
      len(sp) == 1 and "pursuit: befriend" in sp[0] and "outcome: partial success" in sp[0]
      and "reason: I mean to win his goodwill." in sp[0], str(sp))
span_pursuits.keep_decision(conn, dict(rec, actor=pid, actor_is_lord=True), None)
check("S1b the lord's own slot is not a soul's decision",
      not decisions.recent(conn, pid, today=d0, limit=5, days=30))

# an NPC's reply / chosen silence
orig = {"recipient_cid": friend, "sender_cid": pid, "signed": True, "id": "probe_letter"}
post_engine._keep_reply_decision(conn, orig, "chose silence", "")
post_engine._keep_reply_decision(conn, dict(orig, id="probe_letter2"), "wrote back",
                                 "I said I would come at Michaelmas.")
rl = line_of(friend, "reply letter")
check("S2 a reply and a chosen silence each keep a row (the gist is his own summary)",
      len(rl) == 2 and any("outcome: chose silence" in x for x in rl)
      and any("wrote: I said I would come at Michaelmas." in x for x in rl), str(rl))
post_engine._keep_reply_decision(conn, {"recipient_cid": SA, "sender_cid": SB, "signed": True,
                                        "id": "probe_far"}, "chose silence", "")
check("S3 a reply between two strangers far away keeps nothing",
      not decisions.recent(conn, SA, today=d0, limit=5, days=30))

# a petition brought
petitions.open_petition(conn, "advancement", friend, d0, pid=pid, check=False)
pt = line_of(friend, "petition brought")
check("S4 a petitioner keeps that he came, and what he asked", len(pt) == 1
      and "a place in your household" not in pt[0] and "household" in pt[0], str(pt))

# the stand-in's decision
regency.record_decision(conn, friend, "granted Edda's petition for a place")
ss = line_of(friend, "stand in decision")
check("S5 a stand-in remembers his decision in the lord's name", len(ss) == 1, str(ss))

# visits
vid = visits.create(conn, friend, pid, "friendship", d0 + 10, 4, "guest")
visits.note_answer(conn, vid, friend, "no", 0)
check("S6 a visit answer is kept",
      bool(line_of(friend, "visit answer")) or bool(line_of(friend, "visit_answer")),
      str(decisions.recent(conn, friend, today=d0, limit=10, days=30)))
visits._keep(conn, friend, "visit_proposed", {"to": "the lord", "purpose": "friendship"},
             others=[pid])
v = visits._load(conn, vid)
visits._apply_stay(conn, v, {"kind": "extend", "days": 3, "by": "lord"},
                   {"accept": False, "regard_delta": 0, "line": "I must ride home.",
                    "source": "model", "reason_true": None})
sa = line_of(friend, "stay answered")
check("S7 a stay answer keeps the ask, the answer and what he said",
      len(sa) == 1 and "refused" in sa[0] and "said: I must ride home." in sa[0], str(sa))
v = visits._load(conn, vid)
try:
    v["state"] = "staying"
    visits.apply_verdict(conn, v, "insulted", "I was kept waiting in the cold.", "model")
except Exception as exc:
    print(f"(apply_verdict raised: {exc})")
vj = line_of(friend, "visit judged")
check("S8 a farewell verdict is kept, with the guest's own gist as the reason",
      len(vj) == 1 and "verdict: insulted" in vj[0]
      and "reason: I was kept waiting in the cold." in vj[0], str(vj))
real_call = visits._call_model
visits._call_model = lambda system, payload, max_tokens=240: {"come": True, "reasoning": "I will not be turned from his gate."}
v = visits._load(conn, vid)
v["state"] = "proposed"
v["proposer"] = "guest"
visits._write(conn, v)
visits.come_anyway(conn, vid)
visits._call_model = real_call
ca = line_of(friend, "come anyway")
check("S9 come-anyway keeps the choice and his reasoning",
      len(ca) == 1 and "ride in unbidden" in ca[0] and "reason: I will not be turned from his gate." in ca[0],
      str(ca))
n_far = len(decisions.recent(conn, SA, today=d0, limit=40, days=30))
visits._keep(conn, SA, "visit_proposed", {"to": "a neighbour"}, others=[SB])
check("S10 a decision between two strangers far away keeps nothing",
      len(decisions.recent(conn, SA, today=d0, limit=40, days=30)) == n_far)

# =================================================================== D. the deferral
STUB = {"calls": [], "reply": None, "gate": threading.Event(), "entered": threading.Event()}
real_model_call = ruler_mind._call_model


def stub_call(system, payload, max_tokens=240, timeout=None):
    STUB["calls"].append(payload)
    STUB["entered"].set()
    STUB["gate"].wait(timeout=30)
    return STUB["reply"]


ruler_mind._call_model = stub_call
ruler_mind.model_available = lambda: True
ruler_mind.RULER_CHOICE_SYS = "probe"
real_lord_place, real_seats = word.lord_place, ruler_mind._seats
RULER = next(c for c in npcs if c not in (S, O, friend, SA, SB))
word.lord_place = lambda c, p, locations=None: "fort_of_" + str(RULER)
ruler_mind._seats = lambda c, cid: {"fort_of_" + str(cid)}


def fresh(reply=None, gate=False):
    ruler_mind.reset()
    STUB["calls"].clear()
    STUB["reply"] = reply
    STUB["gate"] = threading.Event()
    STUB["entered"] = threading.Event()
    if gate:
        STUB["gate"].set()


def jobs():
    for t in threading.enumerate():
        if t.name == "ruler-choice":
            t.join(timeout=10)


opts = [{"id": "accept", "label": "accept", "server_p": 0.9},
        {"id": "refuse", "label": "refuse", "server_p": 0.1}]
fresh({"choice": "refuse", "reason": "I trust neither his house nor his word."})
t0 = time.monotonic()
r1 = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="d1", server_pick="accept")
took = time.monotonic() - t0
STUB["entered"].wait(timeout=5)
check("D1 the tick never waits: choose() returns at once, held, with the model still running",
      r1["held"] and r1["source"] == "server" and took < 1.0 and len(STUB["calls"]) == 1
      and not STUB["gate"].is_set(), f"{r1} took={took:.2f}")
r2 = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="d1", server_pick="accept")
check("D2 asked once: the next call while the model runs is still held, no second call",
      r2["held"] and len(STUB["calls"]) == 1)
STUB["gate"].set()
jobs()
r3 = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="d1", server_pick="accept")
check("D3 the next pass applies the stored ruling, with its reason",
      not r3["held"] and r3["choice"] == "refuse" and r3["source"] == "model"
      and r3["reason"] == "I trust neither his house nor his word." and len(STUB["calls"]) == 1,
      str(r3))
check("D3b ruling_choice reads a ruling that is in", ruler_mind.ruling_choice("alliance_offer", "d1") == "refuse"
      and ruler_mind.ruling_choice("alliance_offer", "nope") is None)

# the instrument path: dp.daily_step holds a riding offer and answers it the next day
real = (alliances.alliance_p, alliances.offer_why, alliances.consent, alliances.title_name)
alliances.alliance_p = lambda *a, **k: 1.0
alliances.offer_why = lambda *a, **k: ""
alliances.consent = lambda *a, **k: True
fresh({"choice": "refuse", "reason": "The Duke's envoy was discourteous at my table."})
sent = dp.send(conn, "alliance_offer", friend, RULER,
               {"ta": "", "tb": "", "ask": False, "via": "letter", "marriage": [], "cover": ""},
               d0, from_title="", to_title="")
iid = sent["id"]
dp.edit_instrument(conn, iid, lambda i, s: i.update(arrive_day=d0 + 1))
st = dp.load_state(conn)
st["cursor"] = d0
dp.save_state(conn, st)
dp.daily_step(conn, d0 + 1)
STUB["entered"].wait(timeout=5)
inst = dp.load_state(conn)["instruments"][iid]
check("D4 the day pass HELD the offer: still riding, not answered, one model call asked",
      inst["state"] == "riding" and not inst.get("answer") and len(STUB["calls"]) == 1,
      str(inst.get("state")))
STUB["gate"].set()
jobs()
dp.daily_step(conn, d0 + 2)
inst = dp.load_state(conn)["instruments"][iid]
check("D5 the next pass answered it with the model's choice (refused) and no second call",
      inst["state"] == "answered" and inst.get("answer") == "refused" and len(STUB["calls"]) == 1,
      f"{inst.get('state')} {inst.get('answer')} calls={len(STUB['calls'])}")
check("D6 ...and the ruler's ledger holds it with the model's own reason",
      any("alliance answered" in x and "reason: The Duke's envoy was discourteous at my table." in x
          for x in decisions.recent(conn, RULER, today=d0 + 2, limit=40, days=30)),
      str(decisions.recent(conn, RULER, today=d0 + 2, limit=3, days=30)))

# a vanished instrument is not resurrected
fresh({"choice": "refuse", "reason": "unused"})
sent2 = dp.send(conn, "alliance_offer", friend, RULER,
                {"ta": "", "tb": "", "ask": False, "via": "letter", "marriage": [], "cover": ""},
                d0 + 3, from_title="", to_title="")
iid2 = sent2["id"]
dp.edit_instrument(conn, iid2, lambda i, s: i.update(arrive_day=d0 + 4))
st = dp.load_state(conn)
st["cursor"] = d0 + 3
dp.save_state(conn, st)
n_rows_before = len(decisions.recent(conn, RULER, today=d0 + 6, limit=40, days=30))
dp.daily_step(conn, d0 + 4)
STUB["entered"].wait(timeout=5)
dp.void(conn, iid2, "probe: the offer was withdrawn")
STUB["gate"].set()
jobs()
dp.daily_step(conn, d0 + 5)
inst2 = dp.load_state(conn)["instruments"][iid2]
check("D7 an offer voided while the ruling was out is NOT resurrected or answered",
      inst2["state"] == "void" and not inst2.get("answer")
      and len(decisions.recent(conn, RULER, today=d0 + 6, limit=40, days=30)) == n_rows_before,
      str(inst2.get("state")))
alliances.alliance_p, alliances.offer_why, alliances.consent, alliances.title_name = real

# fallback: the model never answers in time / answers illegally / fails
fresh(None)
STUB["gate"].clear()
ruler_mind.HOLD_MAX_S = 0.3
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="t1", server_pick="accept")
time.sleep(0.5)
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="t1", server_pick="accept")
check("D8 no ruling in time: the server's pick stands (and a late answer is dropped)",
      not r["held"] and r["choice"] == "accept" and r["source"] == "server", str(r))
STUB["reply"] = {"choice": "refuse", "reason": "late"}
STUB["gate"].set()
jobs()
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="t1", server_pick="accept")
check("D8b ...the late answer does not overturn it today", r["choice"] == "accept", str(r))
ruler_mind.HOLD_MAX_S = 45.0
fresh({"choice": "burn the castle", "reason": "because"}, gate=True)
ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="i1", server_pick="accept")
jobs()
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="i1", server_pick="accept")
check("D9 an illegal choice from the model: the server's pick", r["choice"] == "accept"
      and r["source"] == "server" and not r["held"], str(r))
fresh(None, gate=True)
ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="f1", server_pick="refuse")
jobs()
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="f1", server_pick="refuse")
check("D10 a failed model call: the server's pick, not held for ever", r["choice"] == "refuse"
      and not r["held"], str(r))
# a choice the server no longer offers
fresh({"choice": "refuse", "reason": "r"}, gate=True)
ruler_mind.choose(conn, RULER, "declare_war", opts, {}, ref="l1", server_pick="accept")
jobs()
r = ruler_mind.choose(conn, RULER, "declare_war", [{"id": "accept", "label": "a", "server_p": 1.0},
                                                   {"id": "none", "label": "n", "server_p": 0.0}],
                      {}, ref="l1", server_pick="accept")
check("D11 a ruling whose choice is no longer legal falls back to the server's pick",
      r["choice"] == "accept" and r["source"] == "server", str(r))
# synchronous: a person waiting
fresh({"choice": "refuse", "reason": "asked inline"}, gate=True)
with ruler_mind.synchronous():
    r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="s1", server_pick="accept")
check("D12 a request thread with a person waiting asks inline (synchronous)",
      not r["held"] and r["choice"] == "refuse" and r["reason"] == "asked inline", str(r))
# no model, out of view
ruler_mind.model_available = lambda: False
fresh({"choice": "refuse", "reason": "x"}, gate=True)
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="n1", server_pick="accept")
check("D13 no model: never held, no call", not r["held"] and r["choice"] == "accept"
      and not STUB["calls"])
ruler_mind.model_available = lambda: True
word.lord_place = lambda c, p, locations=None: "fort_elsewhere"
fresh({"choice": "refuse", "reason": "x"}, gate=True)
r = ruler_mind.choose(conn, RULER, "alliance_offer", opts, {}, ref="n2", server_pick="accept")
check("D14 out of view: never held, no call", not r["held"] and not STUB["calls"])
word.lord_place = lambda c, p, locations=None: "fort_of_" + str(RULER)
# a one-shot event retried once its ruling is in
fresh({"choice": "accept", "reason": "ok"})
ran = []
ruler_mind.choose(conn, RULER, "visit_answer", opts, {}, ref="v1", server_pick="refuse")
ruler_mind.retry_when_ready("visit_answer", "v1", lambda: ran.append(1))
check("D15 a retry waits while the ruling is out", ruler_mind.drain(conn) == 0 and not ran)
STUB["gate"].set()
jobs()
check("D16 ...and runs once it is in", ruler_mind.drain(conn) == 1 and ran == [1])

# a HELD choice survives a restart (GameState.ruler_holds): simulate the reload by clearing the
# in-memory dicts and the connection's loaded flag, then reading the column back
replayed = []
ruler_mind.register_handler("probe.replay", lambda c, a: replayed.append(a))
fresh({"choice": "refuse", "reason": "held"})          # gate shut: the ruling stays pending
r = ruler_mind.choose(conn, RULER, "visit_answer", opts, {}, ref="rs1", server_pick="accept")
ruler_mind.retry_when_ready("visit_answer", "rs1", lambda: None, conn=conn,
                            handler="probe.replay", args={"visit_id": "v9", "decider": ""})
col = rows("MATCH (g:GameState) RETURN g.ruler_holds")[0][0]
check("D17 a held choice and its retry are written to GameState.ruler_holds",
      r["held"] and col and '"rs1"' in col and "probe.replay" in col, str(col)[:200])
ruler_mind.reset()                                     # the process dies: memory is gone
conn.__dict__.pop("_sov_rm_loaded", None)
STUB["gate"].set()                                     # (lets the dead job's thread end)
jobs()
check("D18 after the restart nothing is in memory", not ruler_mind._RETRY
      and not ruler_mind._RULINGS)
check("D19 a retry still inside the hold window waits (the ruling is still out)",
      ruler_mind.drain(conn) == 0 and not replayed and len(ruler_mind._RETRY) == 1
      and ruler_mind._RULINGS[("visit_answer", "rs1")]["state"] == "pending")
ruler_mind.HOLD_MAX_S = 0.0                            # HOLD_MAX_S has passed since it was asked
time.sleep(0.05)
check("D20 ...and once HOLD_MAX_S has passed the retry re-runs with its saved args",
      ruler_mind.drain(conn) == 1 and replayed == [{"visit_id": "v9", "decider": ""}])
r = ruler_mind.choose(conn, RULER, "visit_answer", opts, {}, ref="rs1", server_pick="accept")
check("D21 ...and the dead job's ruling gives way to the server's pick", not r["held"]
      and r["choice"] == "accept" and r["source"] == "server", str(r))
ruler_mind.HOLD_MAX_S = 45.0
col = rows("MATCH (g:GameState) RETURN g.ruler_holds")[0][0]
check("D22 a drained retry is no longer saved", "probe.replay" not in (col or ""), str(col)[:200])
# a ruling that had COME IN before the close is used after it
fresh({"choice": "refuse", "reason": "settled"}, gate=True)
ruler_mind.choose(conn, RULER, "visit_answer", opts, {}, ref="rs2", server_pick="accept")
jobs()
ruler_mind.save(conn)
ruler_mind.reset()
conn.__dict__.pop("_sov_rm_loaded", None)
r = ruler_mind.choose(conn, RULER, "visit_answer", opts, {}, ref="rs2", server_pick="accept")
check("D23 a done ruling saved before the close is used after the reload",
      not r["held"] and r["choice"] == "refuse" and r["source"] == "model"
      and r["reason"] == "settled" and len(STUB["calls"]) == 1, str(r))
import importlib
importlib.import_module("db.visits")
check("D24 the visit answer handler is registered for the reload",
      "visits.apply_npc_answer" in ruler_mind._HANDLERS)

# =================================================================== B. bounds
for i in range(decisions.KEEP_PER_SOUL + 6):
    decisions.record(conn, friend, "pursuit", {"what": f"matter {i}"}, day=d0, minute=i)
n_rows = rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) RETURN count(x)",
              {"c": friend})[0][0]
check("B1 the ledger stays bounded per soul", n_rows <= decisions.KEEP_PER_SOUL, str(n_rows))
nulls = rows("MATCH (x:Decision) WHERE x.kind IS NULL OR x.data IS NULL OR x.reason IS NULL "
             "OR x.cid IS NULL RETURN x.id")
check("B2 no NULL string column in any ledger row", not nulls, str(nulls[:3]))

# =================================================================== clean up
word.lord_place, ruler_mind._seats = real_lord_place, real_seats
ruler_mind._call_model = real_model_call
ruler_mind.RULER_CHOICE_SYS = ""
ruler_mind.reset()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
