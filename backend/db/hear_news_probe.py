"""
hear_news_probe.py - Epic C6 W3: a carrier's report AT HOME waits for the lord to ASK
("Hear his news", ruling c6b.2 A), through C3's one door - and a spy's blade finds him
asleep as a FIGHT, not a death.

  A. HELD, NOT WALKED UP: a report that reaches the lord's seat is HELD by his councillor
     (word ask_only); the household pass never sets the bearer walking, the lord knows
     NOTHING, and chip_menu carries the tidings badge and the pending_news entry.
  B. ASKED, HEARD, COMMITTED: the `hear_news` chip (main._deed_chips) hands the
     word over and the carrier commits at that moment - report, intent, the deed ('told'),
     the NAME of a secret's subject - and the badge goes.
  C. THE LETTER FRAME is its own payload field (letter_frame), not the first fact.
  D. A CAUGHT OR DEAD SOURCE never brings his own notice: a prisoner and a dead man are
     not the bearer; the steward holds it or a letter goes by whoever has a tie.
  E. THE SPYMASTER'S TURN FACTS reach finance_facts.chest_facts (one line each, no empties).
  F. A WAKING SPY AMBUSH: a queued blade against the lord is woken INTO a fight
     (spy_staff.pop_waking_ambush), never a death asleep.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe hear_news_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import carriers, deeds, diplomacy, drama_engine, plots, realm_knowledge as rk, word  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


ph.assert_single_identity()
conn = main.conn
P, seat = ph.world_ids(conn)
if not (P and seat):
    print("SKIP: no player or seat in this world.")
    sys.exit(0)
rk.ensure_schema(conn)
plots.ensure_schema(conn)
deeds.ensure_schema(conn)
conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
rk.invalidate()
locations = main.character_locations
today = rk.today_ord(conn)
forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                          "RETURN f.id ORDER BY f.id")]
far = [f for f in forts if f != seat]
rooms = ph.fort_room_chain(conn, seat, want=2)
if not far or not rooms:
    print("SKIP: no second fort or no room in the seat.")
    sys.exit(0)
B = far[0]


def place(cid, loc, room=None):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": loc})
    if room:
        locations[cid] = room


yr = int((drama_engine.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
adult = datetime.date(yr - 30, 3, 3)
names = {"src": "Srcman", "cnl": "Counciller", "tgt": "Targeta", "ldr": "Leadera", "pri": "Prisonerx",
         "dead": "Deadman", "atk": "Blademan"}
ids = {k: f"ch_hn_{k}" for k in names}
pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult, "gender": "Male",
                                    "roles": ["Courtier"]} for k, n in names.items()])
for k in ("cnl", "ldr", "tgt", "atk"):
    place(ids[k], seat)
for k in ("src", "pri", "dead"):
    place(ids[k], B)
for k in ("src", "cnl", "pri", "dead", "atk"):
    for a, b in ((P, ids[k]), (ids[k], P)):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": a, "b": b})
place(P, seat, rooms[0])
t0 = drama_engine.now_abs(conn)
for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing','ripe'] RETURN p.id"):
    plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)

sv = rk.Survey(conn, P)
mine = sorted(sv.held.get(P) or [])
serves = set()
for t in mine:
    serves.update(sv.chain_up(t))
tops = [t for t in sorted(sv.tier_name) if sv.realm_top(t) == t and t not in mine and t not in serves
        and sv.holder.get(t) and sv.tier(t) == rk.UNKNOWN]
if len(tops) < 2:
    print("SKIP: fewer than two realms the lord knows nothing of.")
    sys.exit(0)
sub, other = tops[0], tops[1]


def knows_name(a, b):
    return bool(ph.rows(conn, "MATCH (x:Character {id: $a})-[:KNOWS_NAME]->(y:Character {id: $b}) RETURN y.id",
                        {"a": a, "b": b}))


def knows_deed(cid, did):
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                        {"c": cid, "d": did}))


def secret_deed():
    pl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["ldr"], target_id=ids["tgt"],
                           court_id=B, started_min=t0, ripe_min=t0 + 99999,
                           detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
    return f"deed_plot_begun_{pl}"


def report(source, tag, mil, secrets=(), level="sure"):
    pl = {"known": True, "figures": {"mil": mil, "gold": 50},
          "intent": {"level": level, "attacker_top": sub, "target_top": other, "stage": "ready",
                     "cause": "claim", "signs": ["chest"]},
          "secrets": list(secrets), "deed_ids": [s["deed_id"] for s in secrets],
          "facts": [f"{word.tok(source)} saw the host muster at the court ({tag})."]}
    return carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=source,
                                    viewer_cid=P, recipient_cid=ids["cnl"], from_fort=B, to_fort=seat,
                                    sent_day=today, subject_top=sub, payload=pl)


# ===================================================================== A. held, not walked up
did = secret_deed()
secret = {"about_cid": ids["tgt"], "kind": "plot", "deed_id": did}
it = report(ids["src"], "a", 17, [secret])
carriers.daily_step(conn, it["arrive_day"])
c1 = carriers.get(conn, it["id"])
w = ((word._load(conn, c1["word_id"]) or {}).get("word")) if c1["word_id"] else {}
check("A.1 at home the councillor HOLDS it: staged, a word event, ask_only", c1["state"] == "staged"
      and w.get("ask_only") is True and w.get("scope") == word.HOUSEHOLD and w.get("bearer") == ids["cnl"], str((c1, w)))
check("A.2 the lord knows NOTHING yet (no report, no intent, no deed, no name)",
      rk.report_of(conn, P, sub, it["arrive_day"]) is None and rk.intent_of(conn, P, sub, it["arrive_day"]) is None
      and not knows_deed(P, did) and not knows_name(P, ids["tgt"]))
# make the news due NOW and run the household pass: ask_only must not send the bearer walking
det = word._load(conn, c1["word_id"])
det["news_at"] = 0
word._save(conn, c1["word_id"], det)
word._hold["min"] = -10 ** 9
word.deliver_pass(conn, events=[], locations=locations)
check("A.3 the household pass does NOT walk him up with it (ask_only): nobody carries, the word is pending",
      not word.carrying_state() and (word._load(conn, c1["word_id"])["word"]["state"] == "pending"),
      str((word.carrying_state(), word._load(conn, c1["word_id"])["word"].get("state"))))
# the control: the same word without the flag IS walked up (the test is not vacuous)
# CONTRACT CHANGE (opening pace, user 11-24; deliberate): on the world's first days a plain household
# word waits for its paced visit (opening_pace_probe); this control is about ask_only, so the gate is open.
from db import opening_pace as _op  # noqa: E402
_gate0 = _op.gate
_op.gate = lambda *a, **k: True
det = word._load(conn, c1["word_id"])
det["word"]["ask_only"] = False
word._save(conn, c1["word_id"], det)
word._hold["min"] = -10 ** 9
word.deliver_pass(conn, events=[], locations=locations)
st_ctl = word._load(conn, c1["word_id"])["word"]["state"]
check("A.4 control: without ask_only the same word sets out to the lord (so A.3 means something)",
      st_ctl in ("carrying", "delivered") or bool(word.carrying_state()), str((st_ctl, word.carrying_state())))
# put it back: held, and any walk-up begun is called off
det = word._load(conn, c1["word_id"])
det["word"]["ask_only"] = True
det["word"]["state"] = "pending"
word._save(conn, c1["word_id"], det)
with word._LOCK:
    word._carrying.clear()

main.active_parley_members.clear()
main.active_parley_members.add(ids["cnl"])
menu = main.chip_menu_payload(P)
check("A.5 chip_menu carries the tidings badge for the holder", menu.get("tidings", {}).get(ids["cnl"], {}).get("count") == 1,
      str(menu.get("tidings")))
check("A.6 ...and the existing pending_news entry (the 'Hear his news' chip)",
      any(e["cid"] == ids["cnl"] and e["count"] == 1 for e in menu.get("pending_news") or []), str(menu.get("pending_news")))

# ===================================================================== B. asked, heard, committed
now = (drama_engine.now_abs(conn) // 1440) * 1440 + 11 * 60
LORD = {"id": P, "name": "The Lord", "roles": ["Player"]}
out = {}
res = main._deed_chips(conn, LORD, [{"id": ids["cnl"], "name": "probe Counciller", "roles": []}],
                                  [{"verb": "hear_news", "target_cid": ids["cnl"]}], "", now, out=out)
check("B.1 the chip hands the word over (heard_news with the facts)",
      (out.get("heard_news") or {}).get("target_cid") == ids["cnl"] and (out.get("heard_news") or {}).get("facts"),
      str((out, res[2])))
day = now // 1440
check("B.2 the carrier COMMITTED at the moment of hearing: report, intent, deed ('told')",
      carriers.get(conn, it["id"])["state"] == "committed"
      and (rk.report_of(conn, P, sub, day) or {}).get("figures", {}).get("mil") == 17
      and (rk.intent_of(conn, P, sub, day) or {}).get("level") == "sure" and knows_deed(P, did),
      str((carriers.get(conn, it["id"])["state"], rk.report_of(conn, P, sub, day))))
check("B.3 the lord now knows the NAME of the secret's subject", knows_name(P, ids["tgt"]))
check("B.4 the badge is gone", not carriers.tidings_for(conn, P).get(ids["cnl"]))
out2 = {}
main._deed_chips(conn, LORD, [{"id": ids["cnl"], "name": "probe Counciller", "roles": []}],
                            [{"verb": "hear_news", "target_cid": ids["cnl"]}], "", now, out=out2)
check("B.5 asked again, there is no fresh word (nothing heard twice)", not out2.get("heard_news"))

# ===================================================================== C. the frame is its own field
it_far = carriers.dispatch_report(conn, kind="spy_report", source_kind="agent", source_cid=ids["src"], viewer_cid=P,
                                  recipient_cid=P, from_fort=B, to_fort=seat, sent_day=today + 30, subject_top=other,
                                  payload={"known": True, "facts": [f"{word.tok(ids['src'])} counted the tents."]})
place(P, B, None)
locations.pop(P, None)
carriers.daily_step(conn, it_far["arrive_day"])
cf = carriers.get(conn, it_far["id"])
wf = ((word._load(conn, cf["word_id"]) or {}).get("word")) if cf.get("word_id") else {}
check("C.1 away: a far letter whose FRAME is its own field, the facts untouched",
      wf.get("scope") == word.FAR and "his man in that place" in (wf.get("frame") or "")
      and all("his man in that place" not in f for f in wf.get("facts") or []) and len(wf.get("facts") or []) == 1,
      str(wf))
pl_payload = word._letter_payload(conn, ids["src"], P, ["a fact"], B, frame="the frame")
check("C.2 word's letter payload carries `frame` apart from `facts`",
      pl_payload.get("frame") == "the frame" and pl_payload["facts"] == ["a fact"]
      and "frame" not in word._letter_payload(conn, ids["src"], P, ["a fact"], B))
place(P, seat, rooms[0])

# ===================================================================== D. caught / dead source never bears his notice
conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
             "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: 0, ransom: 0}]->(t)",
             {"c": ids["pri"], "t": sub})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ids["dead"]})
for tag, src in (("prisoner", ids["pri"]), ("dead man", ids["dead"])):
    n = carriers.dispatch_report(conn, kind="spy_report", source_kind="agent", source_cid=src, viewer_cid=P,
                                 recipient_cid=P, from_fort=B, to_fort=seat, sent_day=today + 60,
                                 subject_top=other, payload={"known": True, "facts": ["The agent was taken."]})
    carriers.daily_step(conn, n["arrive_day"])
    cn = carriers.get(conn, n["id"])
    wn = ((word._load(conn, cn["word_id"]) or {}).get("word")) if cn.get("word_id") else {}
    check(f"D.{tag}: never the {tag} as bearer or sender",
          cn["state"] in ("staged", "letter", "void") and src not in (wn.get("bearer"), wn.get("sender")), str((cn, wn)))

# ===================================================================== E. the spymaster's turn facts
spy = ids["cnl"]
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Courtier', 'Spymaster'], c.council_of = $p",
             {"c": spy, "p": P})
from db import finance_facts  # noqa: E402
lines = finance_facts.chest_facts(conn, spy)
check("E.1 the spymaster's chest_facts carry his staff line", any(l.startswith("You keep ") for l in lines), str(lines))
check("E.2 no empty lines", all(l.strip() for l in lines))

# ===================================================================== F. a waking spy ambush
from db import finance_engine as fe  # noqa: E402
from db import spy_staff  # noqa: E402
state = fe._load_state(conn)
check("F.0 nothing queued, nothing waiting", not spy_staff.ambush_waiting(conn, state))
from db import household_roles as _hr  # noqa: E402
# the blade is a live agent of the owner's, stationed at the court the lord is in (a stale one is dropped)
state.setdefault("spy_agents", {})["probe_agent"] = {
    "id": "probe_agent", "cid": ids["atk"], "owner_pid": ids["ldr"], "state": "awaiting_orders",
    "dest_fort": _hr.fort_of(conn, P) or seat, "target_tid": "", "task": "kill"}
state.setdefault("pending_player_ambush", []).append(
    {"agent_id": "probe_agent", "attacker_cid": ids["atk"], "owner_pid": ids["ldr"], "day": today, "surprise": "a"})
fe._save_state(conn, state)
check("F.1 a queued blade is waiting", spy_staff.ambush_waiting(conn))
evs = []
res = spy_staff.pop_waking_ambush(conn, P, rooms[0], now, locations=locations, events_out=evs)
check("F.2 he is woken INTO a fight (ok, a fight state), the blade leaves the queue",
      bool(res and res.get("ok")) and not spy_staff.ambush_waiting(conn), str(res))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
_op.gate = _gate0                      # the probe leaves the gate as it found it
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
sys.exit(0)
