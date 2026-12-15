"""
reaction_lane_probe.py - DEED REACTIONS P2: THE MIND LANE (plan
~/.claude/plans/deed-reactions.md section 6; brief deed-reactions-p2-brief.md),
through the real doors, with a STUBBED completion (no model).

Pins:
  A. REGISTRY   the four kinds are registered; a kind registered from outside
                (P3's way) is asked, built and applied like the rest
  B. THE QUEUE  a thin soul is never queued; the player, the dead and an infant
                never; no model reachable = no queue; deduped; ONE decision per
                soul per game day; the realm's daily cap holds; an entry older
                than its days is dropped and the RULES stance stands
  C. STANCE     a betrothed bride (a subject) is queued by deeds.learn, an
                ordinary friend is not, a thin kinswoman is not; the model's
                stance REPLACES the rules one (stance_by 'mind', why 'mind');
                her regard of the arranger and the already-fired echo move by
                the DIFFERENCE only; a second identical answer moves nothing
                (never a double echo); an OFF-LIST stance is ignored while the
                act still runs; speak_of_it teaches an intimate present
                ('told'); the line is shown only with the lord in the room
  D. PROMPT     the system text is the orchestrator's, verbatim; the user
                message carries the headings in order and omits an empty
                section; the offered words are the only ones accepted
  E. GO TO THEM go_to_them seeks the arranger through the idle engine's hunt
                door (_begin_search), and is skipped (said so) with no keep
  F. WITNESS    an enriched eyewitness is routed off the rules lane to the mind
                lane (a thin one keeps the rules die); the model's choice is
                executed through deed_witness.resolve(choice=...); a choice not
                offered falls to the rules die; a stale witness entry is
                resolved by the rules
  G. TRYST      a thin bride rolls by her stance on the wedding; an enriched one
                asks the model: carry_on keeps the tie and stamps NO Adulterer
                (the adultery law does, at the next consummation), end_it cuts
                the tie and mints affair_ended (also for a world-gen pair with
                no open affair deed); the player is never decided for, and is
                never taught an affair a lover ended - she tells him by word
  H. SKIM       an enriched steward is asked about next month; 'skim' takes coin,
                'keep_faith' takes none even for a dishonest roll; the thin
                steward's honesty roll reads his opinion of the lord
  I. KUZU 10    no NULL string in the KNOWS_DEED stance columns after a mind
                stance
  K. REVIEW     (Argon P2 review folds) a neutral rules stance the mind
                upgrades still echoes, once; an heir who flips grieving <->
                approving has the hurt applied / taken back; heirs and jilt
                subjects are offered their own words; strong ties are asked; a
                forge wedding queues nothing and its odds read the soul's regard;
                a wedding asks once (tryst carries the stance); the skim decision
                survives a reload and the look-ahead asks a month early; a
                thin steward's honesty follows his opinion NOW; a confront that
                cannot open falls back to telling; lines show only when the act
                spoke to someone present; the request log is bounded

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe reaction_lane_probe
"""
import datetime
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import deed_witness as dw  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_audit as fa  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import life_deeds  # noqa: E402
from db import npc_scene  # noqa: E402
from db import reaction_lane as rl  # noqa: E402
from db import religion_mechanics as rm  # noqa: E402
from db import schema  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# the stub model: an answer per soul NAME, and a log of what was asked
# ---------------------------------------------------------------------------

class Stub:
    def __init__(self):
        self.script = {}            # a name that appears in the prompt -> dict
        self.calls = []
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        user = kw["messages"][1]["content"]
        self.calls.append(user)
        ans = {"reasoning": "weighed it", "stance": "neutral",
               "act": "say_nothing", "line": ""}
        for name, a in self.script.items():
            if name in user:
                ans = dict(ans, **a)
        msg = types.SimpleNamespace(content=json.dumps(ans))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=msg)])


STUB = Stub()
_n = {"i": 0}


def soul(conn, tag, year, age=30, gender="Male", room="", traits=(),
         thin=False):
    _n["i"] += 1
    cid = f"rlp_{tag}_{_n['i']}"
    insert_placeholder_char(conn, cid, f"Nm{_n['i']} of {tag}",
                            datetime.date(year - age, 3, 3), gender,
                            roles=["Resident"], visible_traits=list(traits))
    if not thin:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                     {"c": cid})
    if room:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room})
    return cid


def edge(conn, table, a, b, score=None):
    if score is None:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table}]->(y)", {"a": a, "b": b})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                     {"a": a, "b": b, "s": int(score)})


def score(conn, table, a, b):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                  f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


def st(conn, cid, did):
    return deeds.stance_of(conn, cid, did)


def pick_forts(conn):
    got = rows(conn,
               "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' "
               "AND s.type = 'Structure' AND r.type = 'Room' "
               "RETURN f.id, r.id ORDER BY f.id, r.id")
    if not got:
        return []
    fort, room = got[0]
    inside = {r[0] for r in rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..5]->"
              "(l:LocationNode) RETURN l.id", {"f": fort})}
    for (rid,) in rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' "
                             "RETURN l.id ORDER BY l.id"):
        if rid not in inside:
            return [(fort, room), ("", rid)]
    return [(fort, room)]


def has_trait(conn, cid, trait):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.hidden_traits",
            {"c": cid})
    return bool(r) and trait in (r[0] or [])


def pump(conn, now, live=None, skip=()):
    """One pump of the lane, as idle_engine._start_reaction + apply_pending do
    it, without a slot: take, claim, ask (the stub), apply."""
    got = rl.take(conn, now, skip)
    if got is None:
        return None
    entry, packet = got
    rl.claim(entry, now)
    rl.run_job(STUB, entry, packet)
    return rl.apply_pending(conn, live)


# ---------------------------------------------------------------------------

def section_registry(conn, year, here, now):
    print("\nA. the registry")
    check("A the four kinds are registered",
          {"stance", "witness", "tryst", "skim"} <= set(rl.KINDS),
          str(sorted(rl.KINDS)))
    seen = {}

    def build(conn_, entry, now_):
        seen["built"] = entry["payload"]
        return {"system": rl.SYSTEM,
                "user": rl.compose([("WHAT HAS COME TO YOU", "a thing")], [],
                                   [("nod", "nod")]),
                "stances": [], "acts": [("nod", "nod")], "nothing": "nod"}

    def apply(conn_, entry, answer, live):
        seen["applied"] = answer["act"]
        return {"ok": True}
    rl.register("probe_kind", build, apply, key=lambda p: p["k"])
    s = soul(conn, "reg", year, 30, "Male", here)
    check("A a kind registered from outside (P3's way) is queued",
          rl.request(conn, s, "probe_kind", {"k": "one"}, now))
    STUB.script = {"a thing": {"act": "nod"}}
    out = pump(conn, now)
    check("A ...and built, asked and applied like the rest",
          seen.get("built") == {"k": "one"} and seen.get("applied") == "nod"
          and out and out[0][0] == "probe_kind", str((seen, out)))


def section_queue(conn, year, here, pid, now):
    print("\nB. the queue")
    rl.reset()
    thin = soul(conn, "thin", year, 30, "Male", here, thin=True)
    check("B a thin soul is never queued",
          not rl.request(conn, thin, "probe_kind", {"k": "t"}, now))
    check("B the player is never queued",
          bool(pid) and not rl.request(conn, pid, "probe_kind", {"k": "p"}, now))
    infant = soul(conn, "babe", year, 0, "Male", here)
    check("B an infant is never queued",
          not rl.request(conn, infant, "probe_kind", {"k": "i"}, now))
    dead = soul(conn, "dead", year, 40, "Male", here)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true",
                 {"c": dead})
    check("B the dead are never queued",
          not rl.request(conn, dead, "probe_kind", {"k": "d"}, now))
    a = soul(conn, "qa", year, 30, "Male", here)
    day0 = (now // 1440 + 10) * 1440 + 600
    check("B an enriched adult is queued",
          rl.request(conn, a, "probe_kind", {"k": "a1"}, day0))
    check("B ...once (deduped per soul, kind and key)",
          not rl.request(conn, a, "probe_kind", {"k": "a1"}, day0))
    old = rl.CLIENT_OVERRIDE
    rl.CLIENT_OVERRIDE = None
    check("B no model reachable = nothing queued (the rules stand)",
          not rl.request(conn, a, "probe_kind", {"k": "nomodel"}, now))
    rl.CLIENT_OVERRIDE = old
    # one decision per soul per game day
    rl.request(conn, a, "probe_kind", {"k": "a2"}, day0)
    first = pump(conn, day0)
    second = pump(conn, day0 + 30)
    check("B ONE decision per soul per game day",
          bool(first) and second is None, str((first, second)))
    third = pump(conn, day0 + 1440)
    check("B ...and the next day it asks the next",
          bool(third), str(third))
    # the realm's daily cap
    rl.reset()
    cap0 = rl.DAILY_CAP
    rl.DAILY_CAP = 2
    souls = [soul(conn, f"cap{i}", year, 30, "Male", here) for i in range(4)]
    day1 = (now // 1440 + 20) * 1440 + 600
    for i, s in enumerate(souls):
        rl.request(conn, s, "probe_kind", {"k": f"c{i}"}, day1)
    got = [pump(conn, day1 + i) for i in range(4)]
    check("B the realm cap holds (2 of 4 asked today)",
          sum(1 for g in got if g) == 2, str(got))
    nxt = pump(conn, day1 + 1440)
    check("B ...and the cap resets with the day", bool(nxt), str(nxt))
    rl.DAILY_CAP = cap0
    check("B the shipped cap is 40", cap0 == 40)
    # stale
    rl.reset()
    s = soul(conn, "stale", year, 30, "Male", here)
    rl.request(conn, s, "probe_kind", {"k": "old"}, now)
    got = rl.take(conn, now + 4 * 1440)
    check("B an entry older than three days is dropped, nothing asked",
          got is None and not rl.pending(s), str(got))


def section_p3_kinds(conn, year, here, pid, now):
    """The kinds P3 (db/contracts.py) registers - the `# P2:` hooks wired:
    'proposal' (accept / refuse), 'contract_answer' (accept / appeal),
    'appeal_answer' (hold_firm / relent / bargain), 'night' (again /
    once_was_enough). The flows through the real contract are contract_probe's
    (section ML); here the lane's discipline on them."""
    print(chr(10) + "B2. the contract kinds (P3's hooks)")
    import inspect
    from db import contracts
    rl.reset()
    kinds = ("proposal", "contract_answer", "appeal_answer", "night")
    check("B2 the four contract kinds are registered", set(kinds) <= set(rl.KINDS),
          str(sorted(rl.KINDS)))
    check("B2 every builder asks with the lane's own system text (no other prompt)",
          all("rl.SYSTEM" in inspect.getsource(f) for f in (
              contracts._build_proposal, contracts._build_contract_answer,
              contracts._build_appeal_answer, contracts._build_night)))
    thin = soul(conn, "p3thin", year, 30, "Male", here, thin=True)
    rich = soul(conn, "p3rich", year, 30, "Male", here)
    other = soul(conn, "p3oth", year, 30, "Female", here)
    pay = lambda c: {"night": "n|probe", "soul": c, "other": other}   # noqa: E731
    check("B2 a thin soul is never queued for any contract kind (the rules answer)",
          not any(rl.request(conn, thin, k, {"iid": "i", "cid": thin,
                                              "appellant": thin, "ruler": thin,
                                              "seq": 0, "night": "n",
                                              "soul": thin, "other": other}, now)
                  for k in kinds))
    check("B2 the player is never queued for any contract kind",
          bool(pid) and not any(rl.request(conn, pid, k, {
              "iid": "i", "cid": pid, "appellant": pid, "ruler": pid, "seq": 0,
              "night": "n", "soul": pid, "other": other}, now) for k in kinds)
          and not contracts._ask_mind(conn, pid, "night", pay(pid)))
    check("B2 an enriched soul is queued once for a night",
          contracts._ask_mind(conn, rich, "night", pay(rich))
          and not contracts._ask_mind(conn, rich, "night", pay(rich)))
    old = rl.CLIENT_OVERRIDE
    rl.CLIENT_OVERRIDE = None
    check("B2 no model reachable: not queued (the rules answer at the hook)",
          not contracts._ask_mind(conn, rich, "night", {
              "night": "n|probe2", "soul": rich, "other": other}))
    rl.CLIENT_OVERRIDE = old
    got = rl.take(conn, now + 4 * 1440)
    check("B2 a stale contract entry is dropped and the RULES strike on a world "
          "without that match is a harmless no-op (idempotent)",
          got is None and not rl.pending(rich)
          and contracts.strike_rules(conn, "proposal", {"iid": "nope"}) == {"ok": False}
          and contracts.strike_rules(conn, "night", {"night": "n|probe",
                                                      "soul": rich})["ok"] is False)
    rl.reset()


def section_stance(conn, year, here, there, today, now, pid):
    print("\nC. the stance - upgraded, the numbers by the difference only")
    rl.reset()
    STUB.calls = []
    groom = soul(conn, "groom", year, 50, "Male", here)
    bride = soul(conn, "bride", year, 18, "Female", here)
    lover = soul(conn, "lover", year, 20, "Male", there, thin=True)
    father = soul(conn, "father", year, 45, "Male", here)    # arranger 1
    lord2 = soul(conn, "lord2", year, 55, "Male", there, thin=True)
    mother = soul(conn, "mother", year, 42, "Female", here)  # enriched kin
    sister = soul(conn, "sister", year, 20, "Female", there, thin=True)
    friend = soul(conn, "friend", year, 19, "Female", here)  # enriched friend
    for k in (bride, sister):
        edge(conn, "IS_PARENT_OF", father, k)
        edge(conn, "IS_PARENT_OF", mother, k)
    for x, y in ((father, mother), (mother, father)):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                     {"a": x, "b": y})
    edge(conn, "IS_LOVER", bride, lover)
    edge(conn, "IS_LOVER", lover, bride)
    edge(conn, "ATTRACTION_TO", bride, groom, -80)
    edge(conn, "OPINION_OF", bride, groom, -50)
    edge(conn, "ATTRACTION_TO", groom, bride, 90)
    edge(conn, "IS_FRIEND", friend, bride)
    for c in (mother, sister, friend):
        edge(conn, "OPINION_OF", c, father, 0)
        edge(conn, "OPINION_OF", c, lord2, 0)
    edge(conn, "OPINION_OF", bride, father, 0)
    wed = datetime.date.fromordinal(today + 60)
    rm.betroth(conn, groom, bride, wed, deed=True, arrangers=(father, lord2))
    did = (one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                     "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id",
               {"b": bride}) or [""])[0]
    check("C the betrothal stood", bool(did))
    check("C the bride (a subject) is queued for the mind lane",
          any(e["kind"] == "stance" for e in rl.pending(bride)))
    check("C the groom (a subject) is queued too",
          any(e["kind"] == "stance" for e in rl.pending(groom)))
    check("C the mother (kin of the subject, enriched) is queued",
          any(e["kind"] == "stance" for e in rl.pending(mother)))
    deeds.learn(conn, friend, did, "told", queue=False)
    check("C an ordinary FRIEND is not asked (no strong tie)",
          not rl.pending(friend))
    check("C a THIN kinswoman is never queued (her sister)",
          not rl.pending(sister) and not rl.pending(lover))
    check("C the arrangers took a stance of nothing and are not asked",
          not rl.pending(father) and not rl.pending(lord2))
    sb0 = st(conn, bride, did)
    check("C the bride's rules stance is written first (unwilling, by rule)",
          sb0.get("stance") == "unwilling" and sb0.get("stance_by") == "rule",
          str(sb0))
    reg0 = score(conn, "OPINION_OF", bride, father)
    ech0 = score(conn, "OPINION_OF", mother, father)
    check("C ...her regard of the arranger fell the full way (-PARTY_MOVE)",
          reg0 == -deeds.PARTY_MOVE, str(reg0))
    check("C ...and the mother's echo is on record (echo_day set)",
          st(conn, mother, did).get("echo_day", 0) > 0
          and ech0 == int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_KIN)),
          str((ech0, st(conn, mother, did))))
    # the model's answers
    STUB.script = {
        "of bride": {"stance": "reluctant", "act": "speak_of_it",
                     "line": "It is not what I wished."},
        "of groom": {"stance": "delighted", "act": "say_nothing"},
        "of mother": {"stance": "against", "act": "say_nothing"},
    }
    # the lord is NOT in the room: the line is dropped
    live = {"fort_id": "f", "locations": {bride: here, pid: there},
            "roster": [], "player_id": pid, "events_out": [], "now_min": now}
    talk0 = len(npc_scene._talk["lines"])
    day = now + 30
    out = pump(conn, day, live)
    # the order of the queue is by age then id: ask until all three are done
    out2 = pump(conn, day + 1, live)
    out3 = pump(conn, day + 2, live)
    done = {c for k, c, _r in (out or []) + (out2 or []) + (out3 or [])}
    check("C three souls were asked, one a pump", len(done) == 3, str(done))
    sb = st(conn, bride, did)
    check("C the bride's stance is now the MODEL's (mind, why 'mind')",
          sb.get("stance") == "reluctant" and sb.get("stance_by") == "mind"
          and sb.get("stance_why") == "mind", str(sb))
    want_reg = int(round(deeds.PARTY_MOVE * deeds.PARTY_VALUE["reluctant"]))
    check("C ...her regard of the arranger moved by the DIFFERENCE only",
          score(conn, "OPINION_OF", bride, father) == want_reg,
          f"{score(conn, 'OPINION_OF', bride, father)} want {want_reg}")
    want_ech = int(round(deeds.ECHO_BASE * deeds.PARTY_VALUE["reluctant"]
                         * deeds.ECHO_KIN))
    check("C ...and the mother's already-fired echo by the difference only",
          score(conn, "OPINION_OF", mother, father) == want_ech,
          f"{score(conn, 'OPINION_OF', mother, father)} want {want_ech}")
    before = (score(conn, "OPINION_OF", bride, father),
              score(conn, "OPINION_OF", mother, father),
              score(conn, "OPINION_OF", mother, lord2))
    deeds.set_mind_stance(conn, bride, did, "reluctant")
    after = (score(conn, "OPINION_OF", bride, father),
             score(conn, "OPINION_OF", mother, father),
             score(conn, "OPINION_OF", mother, lord2))
    check("C the same answer twice moves nothing (never a double echo)",
          before == after, f"{before} -> {after}")
    sg = st(conn, groom, did)
    check("C an OFF-LIST stance ('delighted') is ignored: the rules one stands",
          sg.get("stance_by") == "rule", str(sg))
    sm = st(conn, mother, did)
    check("C the mother's onlooker stance is the model's too (against)",
          sm.get("stance") == "against" and sm.get("stance_by") == "mind",
          str(sm))
    check("C speak_of_it taught the friend present ('told')",
          deeds.via_of(conn, friend, did) == "told")
    check("C the lord elsewhere hears no line (dropped, no canned fallback)",
          len(npc_scene._talk["lines"]) == talk0)
    # the line IS shown when the lord is in the room
    live2 = dict(live, locations={bride: here, pid: here})
    check("C a spoken line shows when the lord is in the room",
          rl.show_line(conn, live2, bride, "Nothing to say.")
          and len(npc_scene._talk["lines"]) == talk0 + 1)
    check("C ...and never when he is not",
          not rl.show_line(conn, live, bride, "Nothing to say.")
          and not rl.show_line(conn, live2, bride, ""))
    # a stale entry leaves the rules stance
    rl.reset()
    rl.request(conn, groom, "stance", {"deed_id": did, "via": "did",
                                       "rule": "x", "why": ""}, now)
    got = rl.take(conn, now + 5 * 1440)
    check("C a stale stance entry is dropped and the rules stance stands",
          got is None and st(conn, groom, did).get("stance_by") == "rule")
    return bride, groom, father, lord2, did, here


def section_prompt():
    print("\nD. the prompt")
    sysmsg = rl.SYSTEM
    check("D the system text opens as the orchestrator wrote it",
          sysmsg.startswith("You are deciding how one person in a medieval "
                            "world takes something that has just come to "
                            "them, and what, if anything, they do about it."))
    check("D ...and ends in the JSON shape",
          sysmsg.endswith('Reply with JSON only: {"reasoning": "...", '
                          '"stance": "...", "act": "...", "line": "..."}'))
    check("D ...with the stance/act rule and the third-person reasoning",
          "Choose ONE stance from the list of stances and ONE act from the "
          "list of acts. If no act suits them, choose the one that means "
          "doing nothing." in sysmsg
          and "in the third person" in sysmsg)
    user = next((u for u in STUB.calls if "STANCES" in u), "")
    heads = [h for h in ("WHO YOU ARE", "WHAT HAS COME TO YOU",
                         "THE PEOPLE IN IT", "YOUR FIRST FEELING", "STANCES",
                         "ACTS") if h in user]
    check("D the user message carries every heading, in order",
          heads == ["WHO YOU ARE", "WHAT HAS COME TO YOU", "THE PEOPLE IN IT",
                    "YOUR FIRST FEELING", "STANCES", "ACTS"]
          and [user.index(h) for h in heads] == sorted(
              user.index(h) for h in heads), user[:300])
    check("D ...the offered stance words and acts are listed",
          "unwilling" in user and "say_nothing - " in user)
    only = rl.compose([("WHO YOU ARE", ""), ("WHAT HAS COME TO YOU", "x")],
                      [], [("a", "b")])
    check("D a section with nothing in it is omitted",
          "WHO YOU ARE" not in only and "STANCES" not in only
          and "WHAT HAS COME TO YOU\nx" in only)
    ans = rl.parse({"stance": "Unwilling", "act": "go to them",
                    "line": "  hi  "},
                   {"stances": ["unwilling"], "acts": [("go_to_them", "x")]})
    check("D the answer is held to the offered words (case and spaces mended)",
          ans["stance"] == "unwilling" and ans["act"] == "go_to_them"
          and ans["line"] == "hi")
    ans = rl.parse({"stance": "zzz", "act": "zzz"},
                   {"stances": ["a"], "acts": [("b", "x")]})
    check("D ...an unoffered one is blank", ans["stance"] == "" and
          ans["act"] == "")


def section_go_to(conn, year, here, now, pid, bride, father, did):
    print("\nE. go_to_them")
    rl.reset()
    STUB.script = {"of bride": {"stance": "unwilling", "act": "go_to_them"}}
    calls = []
    real = ie._begin_search

    def fake(conn_, fort_id, cid, name, target, decision, locations, roster,
             player_id, events_out, now_min, **kw):
        calls.append((cid, target))
        return "search:begin"
    ie._begin_search = fake
    try:
        # a second bride-side entry: re-request the bride's stance for a deed
        # she already took by rule (the 'mind' replaced it above, so use a
        # fresh betrothal-like deed through the registry's own gate)
        cast = []
        did2 = deeds.record(conn, "assault", father, victim_id=bride,
                            place_id=here, minute=now, origin="probe")
        deeds.learn(conn, bride, did2, "saw", now, queue=False)
        check("E an assaulted enriched victim is queued by learn itself",
              any(e["payload"]["deed_id"] == did2 for e in rl.pending(bride)))
        roster = [{"cid": bride, "name": "Bride", "age": 18,
                   "is_placeholder": False, "role_key": None,
                   "traits": set()}]
        live = {"fort_id": "F", "locations": {bride: here, father: here},
                "roster": roster, "player_id": pid, "events_out": [],
                "now_min": now}
        day = now + 40
        out = pump(conn, day, live)
        user = STUB.calls[-1]
        check("E go_to_them is offered to a victim (a doer to find)",
              "go_to_them - " in user, user[-400:])
        check("E ...and the hunt begins for the DOER through _begin_search",
              bool(calls) and calls[0][0] == bride
              and calls[0][1].get("cid") == father, str((calls, out)))
        # with no keep: skipped
        rl.reset()
        did3 = deeds.record(conn, "assault", father, victim_id=bride,
                            place_id=here, minute=now + 1, origin="probe")
        deeds.learn(conn, bride, did3, "saw", now + 1, queue=False)
        rl.request(conn, bride, "stance", {"deed_id": did3, "via": "saw",
                                           "rule": "aggrieved",
                                           "why": "victim"}, now + 1)
        del calls[:]
        pump(conn, day + 5, None)
        check("E with no live keep the walk is skipped, the stance still lands",
              not calls)
        # an infant-aged soul / a child gets no act
        kid = soul(conn, "kid", year, 8, "Female", here)
        did4 = deeds.record(conn, "assault", father, victim_id=kid,
                            place_id=here, minute=now + 2, origin="probe")
        rl.reset()
        deeds.learn(conn, kid, did4, "told", now + 2, queue=False)
        pk = rl.take(conn, day + 10)
        check("E a child under 12 is asked, offered only the act of nothing",
              pk is not None and [a for a, _w in pk[1]["acts"]]
              == ["say_nothing"], str(pk and pk[1]["acts"]))
    finally:
        ie._begin_search = real


def section_witness(conn, year, here, now, pid):
    print("\nF. the witness")
    rl.reset()
    fort = deeds._fort_of_place(conn, here)
    thief = soul(conn, "thief", year, 30, "Male", here)
    victim = soul(conn, "wvictim", year, 30, "Male", here, thin=True)
    wit = soul(conn, "wit", year, 30, "Male", here)
    wit_thin = soul(conn, "witthin", year, 30, "Male", here, thin=True)
    base = now + 100
    did = deeds.record(conn, "theft", thief, victim_id=victim, place_id=here,
                       fort_id=fort or "", minute=base, origin="probe")
    deeds.learn(conn, wit, did, "saw", base, queue=False)
    deeds.learn(conn, wit_thin, did, "saw", base, queue=False)
    member = {"cid": wit, "name": "W", "age": 30, "is_placeholder": False}
    check("F an enriched eyewitness is routed to the mind lane",
          rl.want_witness(conn, member, did, base)
          and bool(rl.pending(wit)))
    rl.reset()
    rl.request(conn, wit, "stance", {"deed_id": did, "via": "saw",
                                     "rule": "x", "why": ""}, base)
    rl.want_witness(conn, member, did, base)
    check("F the witness decision swallows a duplicate stance entry",
          [e["kind"] for e in rl.pending(wit)] == ["witness"],
          str(rl.pending(wit)))
    rl.reset()
    rl.want_witness(conn, member, did, base)
    check("F a thin eyewitness is not (the rules die keeps him)",
          not rl.want_witness(conn, dict(member, cid=wit_thin,
                                         is_placeholder=True), did, base))
    STUB.script = {"of wit": {"act": "leverage", "stance": "against",
                              "line": "I shall remember this."}}
    day = base + 5
    live = {"fort_id": fort, "locations": {wit: here, thief: here, pid: here},
            "roster": [], "player_id": pid, "events_out": [], "now_min": day}
    user_acts = None
    out = pump(conn, day, live)
    user = STUB.calls[-1]
    user_acts = user[user.index("ACTS"):]
    check("F the offered acts are the witness's own (leverage, silent, tell...)",
          all(a in user_acts for a in ("tell - ", "leverage - ", "silent - ")),
          user_acts)
    res = out[0][2] if out else {}
    check("F the model's choice (leverage) was EXECUTED through resolve()",
          res.get("choice") == "leverage" and res.get("memory"), str(res))
    sw = st(conn, wit, did)
    check("F ...and his stance on the deed is the model's",
          sw.get("stance_by") == "mind", str(sw))
    # an act not offered falls to the rules die
    rl.reset()
    did2 = deeds.record(conn, "theft", thief, victim_id=victim, place_id=here,
                        fort_id=fort or "", minute=base + 10, origin="probe")
    deeds.learn(conn, wit, did2, "saw", base + 10, queue=False)
    rl.want_witness(conn, member, did2, base + 10)
    STUB.script = {"of wit": {"act": "burn_it_down", "stance": "against"}}
    out = pump(conn, day + 20, live)
    res = out[0][2] if out else {}
    check("F an act that was not offered falls to the rules die",
          res.get("choice") in dw.deeds.CHOICES, str(res))
    # silent
    rl.reset()
    did3 = deeds.record(conn, "theft", thief, victim_id=victim, place_id=here,
                        fort_id=fort or "", minute=base + 20, origin="probe")
    deeds.learn(conn, wit, did3, "saw", base + 20, queue=False)
    rl.want_witness(conn, member, did3, base + 20)
    STUB.script = {"of wit": {"act": "silent"}}
    out = pump(conn, day + 40, live)
    res = out[0][2] if out else {}
    check("F the model's 'silent' is executed as silence",
          res.get("choice") == "silent", str(res))
    # a stale witness entry is resolved by the rules
    rl.reset()
    did4 = deeds.record(conn, "theft", thief, victim_id=victim, place_id=here,
                        fort_id=fort or "", minute=base + 30, origin="probe")
    deeds.learn(conn, wit, did4, "saw", base + 30, queue=False)
    rl.want_witness(conn, member, did4, base + 30)
    called = []
    real = dw.resolve
    dw.resolve = lambda *a, **k: called.append((a, k)) or {"choice": "silent"}
    try:
        got = rl.take(conn, base + 30 + 2 * 1440)
    finally:
        dw.resolve = real
    check("F a stale witness entry is resolved by the RULES die (no choice)",
          got is None and len(called) == 1 and not called[0][1].get("choice"),
          str(called))
    # the idle lane: enriched routed, thin resolved
    rl.reset()
    ie._notes.pop(wit, None)
    ie._notes.pop(wit_thin, None)
    for w_, d_ in ((wit, did), (wit_thin, did)):
        ie._note(w_)["deed_witness"] = [{"deed_id": d_, "minute": day,
                                         "tries": 0}]
    ros = [{"cid": wit, "name": "W", "age": 30, "is_placeholder": False,
            "role_key": None, "traits": set()},
           {"cid": wit_thin, "name": "T", "age": 30, "is_placeholder": True,
            "role_key": None, "traits": set()}]
    # a fresh deed so neither has been decided
    did5 = deeds.record(conn, "theft", thief, victim_id=victim, place_id=here,
                        fort_id=fort or "", minute=day - 5, origin="probe")
    deeds.learn(conn, wit, did5, "saw", day - 5, queue=False)
    deeds.learn(conn, wit_thin, did5, "saw", day - 5, queue=False)
    for w_ in (wit, wit_thin):
        ie._note(w_)["deed_witness"] = [{"deed_id": did5, "minute": day - 5,
                                         "tries": 0}]
    locs = {wit: here, wit_thin: here, pid: here, thief: here}
    taken = ie._deed_witness_lane(conn, fort, locs, ros, pid, [], day)
    check("F the idle lane ROUTES the enriched witness (queued) and resolves "
          "the thin one by rules",
          bool(rl.pending(wit)) and taken is True
          and not (ie._notes.get(wit) or {}).get("deed_witness")
          and not (ie._notes.get(wit_thin) or {}).get("deed_witness"),
          str((rl.pending(wit), taken, ie._notes.get(wit))))
    for w_ in (wit, wit_thin):
        ie._notes.pop(w_, None)


def make_affair(conn, a, b, minute, room):
    did = deeds.affair_of(conn, a, b, minute=minute, place_id=room)
    return did


def section_tryst(conn, year, here, now, today, pid):
    print("\nG. the tryst")
    rl.reset()
    day = now // 1440
    # a thin bride with a live lover: the rules roll off her stance
    groom = soul(conn, "tg", year, 28, "Male", here, thin=True)
    bride = soul(conn, "tb", year, 24, "Female", here, thin=True)
    lover = soul(conn, "tl", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", bride, lover)
    edge(conn, "IS_LOVER", lover, bride)
    make_affair(conn, bride, lover, now - 5000, here)
    # drive the rules by the odds table directly: unwilling -> 0.7, glad -> 0.05
    out = rl.on_wedding(conn, groom, bride, "", now)
    acts = [a for _l, a in out.get(bride, [])]
    check("G a thin bride rolls by RULES at once (no queue, an act taken)",
          acts and acts[0] in ("carry_on", "end_it") and not rl.pending(bride),
          str(out))
    h = rl._h01(f"tryst|{bride}|{lover}|")
    want = "carry_on" if h < rl.TRYST_ODDS["neutral"] else "end_it"
    check("G ...off her stance (neutral with none on record: 0.3), keyed",
          acts[0] == want, f"{acts} want {want}")
    check("G ...carry_on KEPT the tie and stamped no Adulterer (the adultery "
          "law does that at the next consummation); end_it cut the tie",
          (not has_trait(conn, bride, "Adulterer")
           and not has_trait(conn, lover, "Adulterer")
           and bool(one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                              "(b:Character {id: $b}) RETURN b.id",
                        {"a": bride, "b": lover}))) if want == "carry_on"
          else not one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                             "(b:Character {id: $b}) RETURN b.id",
                       {"a": bride, "b": lover}))
    # the table itself
    check("G the odds table is the brief's",
          rl.TRYST_ODDS == {"unwilling": 0.7, "reluctant": 0.5,
                            "neutral": 0.3, "dutiful": 0.15, "glad": 0.05})
    # an enriched bride asks the model: carry_on
    g2 = soul(conn, "tg2", year, 28, "Male", here)
    b2 = soul(conn, "tb2", year, 24, "Female", here)
    l2 = soul(conn, "tl2", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", b2, l2)
    edge(conn, "IS_LOVER", l2, b2)
    make_affair(conn, b2, l2, now - 4000, here)
    out = rl.on_wedding(conn, g2, b2, "", now)
    check("G an enriched bride is QUEUED for the model, not rolled",
          out.get(b2) == [(l2, "asked")] and bool(rl.pending(b2)), str(out))
    STUB.script = {"of tb2": {"act": "carry_on", "reasoning": "love"}}
    dayt = now + 100
    res = pump(conn, dayt)
    check("G carry_on: the affair stays and NO Adulterer is stamped (user law)",
          not has_trait(conn, b2, "Adulterer")
          and not has_trait(conn, l2, "Adulterer")
          and bool(one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                             "(b:Character {id: $b}) RETURN b.id",
                       {"a": b2, "b": l2})), str(res))
    # end_it
    g3 = soul(conn, "tg3", year, 28, "Male", here)
    b3 = soul(conn, "tb3", year, 24, "Female", here)
    l3 = soul(conn, "tl3", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", b3, l3)
    edge(conn, "IS_LOVER", l3, b3)
    parent = make_affair(conn, b3, l3, now - 3000, here)
    rl.on_wedding(conn, g3, b3, "", now)
    STUB.script = {"of tb3": {"act": "end_it"}}
    res = pump(conn, dayt + 1)
    ended = one(conn, "MATCH (d:Deed {kind: 'affair_ended'})<-[:INVOLVED_IN]-"
                      "(c:Character {id: $c}) RETURN d.id", {"c": b3})
    check("G end_it: the tie is cut and affair_ended is minted",
          not one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                        "(b:Character {id: $b}) RETURN b.id",
                  {"a": b3, "b": l3}) and bool(ended), str((res, ended)))
    check("G ...and neither is an Adulterer",
          not has_trait(conn, b3, "Adulterer"))
    # the player is never decided for
    pl_out = rl.on_wedding(conn, pid, g3, "", now) if pid else {}
    check("G the player is never decided for", pid not in pl_out, str(pl_out))
    # an unoffered act falls to the rules roll
    g4 = soul(conn, "tg4", year, 28, "Male", here)
    b4 = soul(conn, "tb4", year, 24, "Female", here)
    l4 = soul(conn, "tl4", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", b4, l4)
    edge(conn, "IS_LOVER", l4, b4)
    make_affair(conn, b4, l4, now - 2000, here)
    rl.on_wedding(conn, g4, b4, "", now)
    STUB.script = {"of tb4": {"act": "elope"}}
    res = pump(conn, dayt + 2)
    check("G an unoffered act falls to the rules roll",
          res and res[0][2].get("by") == "rules", str(res))
    # the real chain: life_deeds.wedding asks on_wedding
    g5 = soul(conn, "tg5", year, 28, "Male", here, thin=True)
    b5 = soul(conn, "tb5", year, 24, "Female", here, thin=True)
    l5 = soul(conn, "tl5", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", b5, l5)
    edge(conn, "IS_LOVER", l5, b5)
    make_affair(conn, b5, l5, now - 1000, here)
    rm.wed(conn, g5, b5, datetime.date.fromordinal(today), deed=True)
    decided = (has_trait(conn, b5, "Adulterer")
               or not one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                                "(b:Character {id: $b}) RETURN b.id",
                          {"a": b5, "b": l5}))
    check("G the live wedding chain (rm.wed -> life_deeds.wedding) decides it",
          decided)


def section_skim(conn, year, here, now):
    print("\nH. the steward's skim")
    rl.reset()
    steward = soul(conn, "stw", year, 40, "Male", here)
    lord = soul(conn, "lord", year, 45, "Male", here, thin=True)
    conn.execute("CREATE (t:TitleNode {id: 'rlp_t', name: 'rlp_t', tier: "
                 "'Count', gold: 10000, military_strength: 0, "
                 "succession_law: '', polygon: ''})")
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: 'rlp_t'}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lord})
    edge(conn, "OPINION_OF", steward, lord, 30)
    title = {"id": "rlp_t", "tier": "Count", "gold": 10000,
             "holder_cid": lord, "is_player": True}
    # the mind lane is the PLAYER's steward's only (macro-economy, 10-24: an
    # NPC realm's steward keeps the honesty roll and never queues a model ask)
    _npc_state = {"steward": {"rlp_t": {"cid": steward, "stw": 10, "honest": True,
                                        "honest_cid": steward}}}
    fa.month_step(conn, _npc_state, dict(title, is_player=False),
                  {"year": 1066, "month": 10, "coin_render": {"cA": 4000},
                   "steward": {"cid": steward, "stw": 10}, "h01": fe.h01})
    check("H an NPC realm's steward is never asked (the honesty roll stands)",
          not rl.pending(steward), str(rl.pending(steward)))
    rl.reset()

    def ctx(year_=1066, month=10):
        return {"year": year_, "month": month, "coin_render": {"cA": 4000},
                "steward": {"cid": steward, "stw": 10}, "h01": fe.h01}
    # an HONEST roll
    state = {"steward": {"rlp_t": {"cid": steward, "stw": 10, "honest": True,
                                   "honest_cid": steward}}}
    out = fa.month_step(conn, state, title, ctx())
    check("H month_step asks the enriched steward about NEXT month",
          bool(rl.pending(steward)) and rl.pending(steward)[0]["payload"][
              "month"] == "1066-11", str(rl.pending(steward)))
    check("H ...and an honest roll skims nothing this month",
          out["gold_delta"] == 0)
    STUB.script = {"of stw": {"act": "skim"}}
    day = now + 10
    pump(conn, day)
    user = STUB.calls[-1]
    check("H the skim prompt shows his lord, the chest and no stances",
          "your lord" in user and "STANCES" not in user and "ACTS" in user
          and "chest" in user, user[:500])
    check("H the decision is kept for that month",
          rl.skim_choice(steward, "rlp_t", "1066-11") == "skim")
    out = fa.month_step(conn, state, title, ctx(month=11))
    check("H 'skim' takes coin even where the roll was honest",
          out["gold_delta"] < 0 and out["flags"].get("skim"), str(out))
    # keep_faith overrides a dishonest roll
    state2 = {"steward": {"rlp_t": {"cid": steward, "stw": 10, "honest": False,
                                    "honest_cid": steward}}}
    rl.reset()
    rl._skim[(steward, "rlp_t", "1066-12")] = "keep_faith"
    out = fa.month_step(conn, state2, title, ctx(month=12))
    check("H 'keep_faith' takes none though the roll was dishonest",
          out["gold_delta"] == 0 and not out["flags"], str(out))
    rl.reset()
    out = fa.month_step(conn, state2, title, ctx(month=12))
    want_skim = not fa.honest_of(conn, steward, fe.h01, lord)
    check("H with no decision the month's honesty (read NOW, with his "
          "opinion of the lord) decides: he skims iff not honest",
          (out["gold_delta"] < 0) == want_skim, f"{want_skim} {out}")
    # the thin steward: opinion bends the honesty roll
    check("H the honesty roll reads his opinion of the lord (+100: +0.15)",
          abs(fa.honest_p(set(), 100) - (fa.honest_p(set()) + 0.15)) < 1e-9
          and fa.honest_p(set(), -100) < fa.honest_p(set()) - 0.14)
    n_loved = sum(1 for i in range(400) if fa.honest_p(set(), 100) >
                  fe.h01(f"honest|x{i}"))
    n_hated = sum(1 for i in range(400) if fa.honest_p(set(), -100) >
                  fe.h01(f"honest|x{i}"))
    check("H a steward who loves his lord is likelier honest than one who "
          "hates him", n_loved > n_hated + 40, f"{n_loved} vs {n_hated}")
    thin = soul(conn, "thinstw", year, 40, "Male", here, thin=True)
    edge(conn, "OPINION_OF", thin, lord, -100)
    flips = fa.honest_of(conn, thin, fe.h01, lord) in (True, False)
    check("H honest_of takes the lord (a bool, no throw)", flips)
    rl.reset()
    thin_state = {"steward": {}}
    ctx_t = ctx()
    ctx_t["steward"] = {"cid": thin, "stw": 10}
    fa.month_step(conn, thin_state, title, ctx_t)
    check("H a THIN steward is never queued", not rl.pending(thin))


def mind_edge(conn, a, b, score_=0):
    """OPINION_OF a->b set to `score_` (made if missing)."""
    if one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                 "(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                     "(y:Character {id: $b}) SET r.score = $s",
                     {"a": a, "b": b, "s": int(score_)})
    else:
        edge(conn, "OPINION_OF", a, b, score_)


def section_review(conn, year, here, there, now, today, pid):
    import inspect
    from db import word
    print("\nK. the review folds")
    rl.reset()
    STUB.script = {}
    # ---- (2) a neutral rules stance the mind upgrades still ECHOES, once
    groom = soul(conn, "kg", year, 40, "Male", here)
    bride = soul(conn, "kb", year, 19, "Female", here)
    father = soul(conn, "kf", year, 45, "Male", here)
    mother = soul(conn, "km", year, 42, "Female", here)
    for k in (bride,):
        edge(conn, "IS_PARENT_OF", father, k)
        edge(conn, "IS_PARENT_OF", mother, k)
    for x, y in ((father, mother), (mother, father)):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                     {"a": x, "b": y})
    edge(conn, "OPINION_OF", mother, father, 0)
    edge(conn, "OPINION_OF", bride, father, 0)
    rm.betroth(conn, groom, bride, datetime.date.fromordinal(today + 90),
               deed=True, arrangers=(father,))
    did = (one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                     "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id",
               {"b": bride}) or [""])[0]
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed "
                 "{id: $d}) SET r.stance = 'neutral', r.stance_by = 'rule', "
                 "r.stance_why = 'match'", {"c": bride, "d": did})
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed "
                 "{id: $d}) SET r.echo_day = 0", {"c": mother, "d": did})
    mind_edge(conn, mother, father, 0)
    mind_edge(conn, bride, father, 0)
    deeds.set_mind_stance(conn, bride, did, "unwilling")
    want = int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_KIN))
    check("K2 a neutral rules stance upgraded to 'unwilling' echoes to the "
          "circle that had not echoed (once, and marked)",
          score(conn, "OPINION_OF", mother, father) == want
          and st(conn, mother, did).get("echo_day", 0) > 0
          and score(conn, "OPINION_OF", bride, father) == -deeds.PARTY_MOVE,
          f"{score(conn, 'OPINION_OF', mother, father)} want {want}; "
          f"{st(conn, mother, did)}")
    deeds.set_mind_stance(conn, bride, did, "unwilling")
    check("K2 ...the same answer again moves nothing (no double echo)",
          score(conn, "OPINION_OF", mother, father) == want)
    deeds.set_mind_stance(conn, bride, did, "reluctant")
    want2 = int(round(deeds.ECHO_BASE * -0.5 * deeds.ECHO_KIN))
    check("K2 ...and a later change moves the (now marked) echo by the "
          "difference only",
          score(conn, "OPINION_OF", mother, father) == want2,
          f"{score(conn, 'OPINION_OF', mother, father)} want {want2}")

    # ---- (7) the heir: grieving <-> approving moves the hurt, once
    killer = soul(conn, "hk", year, 30, "Male", here, thin=True)
    dead = soul(conn, "hd", year, 55, "Male", here, thin=True)
    heir = soul(conn, "hh", year, 28, "Male", here)
    edge(conn, "IS_PARENT_OF", dead, heir)
    did_h = deeds.record(conn, "murder", killer, victim_id=dead,
                         place_id=here, minute=now + 11, origin="probe",
                         heir_id=heir)
    deeds.learn(conn, heir, did_h, "told", now + 11, queue=False)
    sh = st(conn, heir, did_h)
    hurt = score(conn, "OPINION_OF", heir, killer)
    check("K7 the heir took a rules stance (grieving, why heir) and was "
          "wronged as kin", sh.get("stance") == "grieving"
          and sh.get("stance_why") == "heir" and hurt < 0, f"{sh} {hurt}")
    ent = next((e for e in rl.pending(heir) if e["kind"] == "stance"), None)
    pkt = rl.KINDS["stance"].build(conn, ent, now + 12) if ent else None
    check("K7 the heir is queued and offered grieving / neutral / approving",
          pkt is not None
          and set(pkt["stances"]) == {"grieving", "neutral", "approving"},
          str(pkt and pkt["stances"]))
    deeds.set_mind_stance(conn, heir, did_h, "approving")
    check("K7 an heir who APPROVES is not wronged: the hurt is taken back",
          score(conn, "OPINION_OF", heir, killer) == 0,
          str(score(conn, "OPINION_OF", heir, killer)))
    deeds.set_mind_stance(conn, heir, did_h, "grieving")
    check("K7 ...and back to grieving the same hurt falls again",
          score(conn, "OPINION_OF", heir, killer) == hurt)
    deeds.set_mind_stance(conn, heir, did_h, "neutral")
    check("K7 ...grieving -> neutral crosses no line (P1: only approval "
          "cancels it)", score(conn, "OPINION_OF", heir, killer) == hurt)
    check("K7 a jilt's subject is offered glad / neutral / aggrieved",
          rl.stance_choices("neutral", "", "jilt")
          == ["glad", "neutral", "aggrieved"]
          and rl.stance_choices("aggrieved", "jilted", "jilt")
          == ["glad", "neutral", "aggrieved"])
    check("K7 the onlooker scale is unchanged for the rest",
          rl.stance_choices("against", "faith") == ["approving", "neutral",
                                                    "against"]
          and rl.stance_choices("aggrieved", "victim", "crime")
          == ["aggrieved", "neutral"])
    check("K7 a spouse, a claimant, a defender and a mourner are strong ties",
          all(w in deeds.STRONG_WHY for w in ("spouse", "claimant",
                                              "defender", "mourner")))

    # ---- (3) the tryst: no Adulterer stamp; end_it mints for a world-gen pair
    rl.reset()
    s1 = soul(conn, "e1", year, 24, "Female", here)
    l1 = soul(conn, "el1", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", s1, l1)
    edge(conn, "IS_LOVER", l1, s1)
    res = rl.end_it(conn, s1, l1, now + 20)
    ended = one(conn, "MATCH (d:Deed {kind: 'affair_ended'})<-[:INVOLVED_IN]-"
                      "(c:Character {id: $c}) RETURN d.id", {"c": s1})
    check("K3 end_it of a world-gen pair (NO open affair deed) still mints "
          "affair_ended when the tie is cut",
          bool(ended) and res.get("deed") == ended[0]
          and not one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                            "(b:Character {id: $b}) RETURN b.id",
                      {"a": s1, "b": l1}), str((res, ended)))
    res0 = rl.end_it(conn, s1, l1, now + 21)
    check("K3 ...and with no tie there is nothing to end (no second deed)",
          res0.get("deed") is None, str(res0))
    if pid:
        calls = []
        real_send = word.send_word
        word.send_word = lambda conn_, **kw: calls.append(kw) or "ev_probe"
        try:
            sp = soul(conn, "ep", year, 25, "Female", here)
            edge(conn, "IS_LOVER", sp, pid)
            edge(conn, "IS_LOVER", pid, sp)
            res = rl.end_it(conn, sp, pid, now + 30)
        finally:
            word.send_word = real_send
        d_ = res.get("deed")
        check("K3 the lover who ends it with the PLAYER cuts the tie and "
              "mints the deed - the soul knows it, the player does NOT",
              bool(d_) and not one(conn, "MATCH (a:Character {id: $a})-"
                                         "[:IS_LOVER]-(b:Character {id: $b}) "
                                         "RETURN b.id", {"a": sp, "b": pid})
              and deeds.via_of(conn, sp, d_) == "did"
              and deeds.via_of(conn, pid, d_) == "", str(res))
        ok = bool(calls)
        if ok:
            kw = calls[0]
            try:
                inspect.signature(real_send).bind(conn, **kw)
            except TypeError as exc:
                ok = False
                print(f"  send_word signature: {exc}")
            ok = (ok and kw.get("bearer") == sp and kw.get("deed_id") == d_
                  and kw.get("kind") == "affair_ended" and kw.get("facts")
                  and kw.get("subjects") == [sp])
        check("K3 ...and tells him through word.send_word, the soul as "
              "bearer, facts only, carrying the deed", ok, str(calls))
    # ---- (4) the forge: rules only; the odds read the soul's own regard
    fg = soul(conn, "fg", year, 30, "Male", here)
    fb = soul(conn, "fb", year, 24, "Female", here)
    fl = soul(conn, "fl", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", fb, fl)
    edge(conn, "IS_LOVER", fl, fb)
    rl.reset()
    out = rl.on_wedding(conn, fg, fb, "", now + 40, rules_only=True)
    check("K4 rules_only queues nothing for an enriched soul and rolls at once",
          not rl.pending(fb) and out.get(fb)
          and out[fb][0][1] in ("carry_on", "end_it"), str(out))
    sg_bad = soul(conn, "sgb", year, 30, "Male", here, thin=True)
    sg_good = soul(conn, "sgg", year, 30, "Male", here, thin=True)
    sw = soul(conn, "sw", year, 24, "Female", here, thin=True)
    lv1 = soul(conn, "lv1", year, 26, "Male", here, thin=True)
    lv2 = soul(conn, "lv2", year, 26, "Male", here, thin=True)
    for lv in (lv1, lv2):
        edge(conn, "IS_LOVER", sw, lv)
        edge(conn, "IS_LOVER", lv, sw)
    edge(conn, "ATTRACTION_TO", sw, sg_bad, -100)
    edge(conn, "OPINION_OF", sw, sg_bad, -100)
    edge(conn, "ATTRACTION_TO", sw, sg_good, 100)
    edge(conn, "OPINION_OF", sw, sg_good, 100)
    g_bad = rl.guess_wedding_stance(conn, sw, sg_bad)
    g_good = rl.guess_wedding_stance(conn, sw, sg_good)
    check("K4 with no wedding deed the stance is the bond weigher's own "
          "(a hated groom: unwilling; a loved one is not)",
          g_bad == "unwilling" and g_good and g_good != "unwilling",
          f"{g_bad} / {g_good}")
    real_h = rl._h01
    rl._h01 = lambda key: 0.6        # between neutral's 0.3 and unwilling's 0.7
    try:
        a_bad = rl.tryst_rules(conn, sw, lv1, "", now + 41, sg_bad)
        a_good = rl.tryst_rules(conn, sw, lv2, "", now + 41, sg_good)
    finally:
        rl._h01 = real_h
    check("K4 ...so the odds follow her regard: the unwilling bride carries "
          "on (0.7 > 0.6), the willing one ends it", (a_bad, a_good) ==
          ("carry_on", "end_it"), f"{a_bad} {a_good}")

    # ---- (6) a wedding asks once: the tryst carries the stance choice
    rl.reset()
    wg = soul(conn, "wg", year, 30, "Male", here)
    wb = soul(conn, "wb", year, 24, "Female", here)
    wl = soul(conn, "wl", year, 26, "Male", here, thin=True)
    edge(conn, "IS_LOVER", wb, wl)
    edge(conn, "IS_LOVER", wl, wb)
    make_affair(conn, wb, wl, now - 900, here)
    rm.wed(conn, wg, wb, datetime.date.fromordinal(today), deed=True)
    wid = life_deeds.wedding_id(wg, wb)
    kinds = [(e["kind"], e["payload"].get("deed_id")) for e in rl.pending(wb)]
    check("K6 a wed soul in an affair is asked ONE decision: the tryst "
          "(the wedding's own stance entry is dropped)",
          [k for k, _d in kinds] == ["tryst"], str(kinds))
    check("K6 ...while the groom (no lover) keeps his stance entry",
          any(e["kind"] == "stance" and e["payload"]["deed_id"] == wid
              for e in rl.pending(wg)), str(rl.pending(wg)))

    # ---- (5) the skim survives a reload, is asked ahead, reads opinion NOW
    rl.reset()
    stw2 = soul(conn, "s2", year, 40, "Male", here)
    lord_ = soul(conn, "lord2x", year, 45, "Male", here, thin=True)
    conn.execute("CREATE (t:TitleNode {id: 'rlp_t2', name: 'rlp_t2', tier: "
                 "'Count', gold: 10000, military_strength: 0, "
                 "succession_law: '', polygon: ''})")
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: 'rlp_t2'}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lord_})
    edge(conn, "OPINION_OF", stw2, lord_, 10)
    STUB.script = {"of s2": {"act": "skim"}}
    check("K5 an enriched steward is asked about a month",
          rl.ask_steward(conn, stw2, "rlp_t2", lord_, "1066-11", 0))
    pump(conn, now + 50)
    held =(fe._load_state(conn).get("skim_mind") or {})
    check("K5 his decision is kept in finance_state['skim_mind']",
          held.get(f"{stw2}|rlp_t2|1066-11") == "skim", str(held))
    rl.reset()                              # a reload: memory gone
    check("K5 ...and after the reload it is read back from the state",
          rl.skim_choice(stw2, "rlp_t2", "1066-11") is None
          and rl.skim_choice(stw2, "rlp_t2", "1066-11",
                             fe._load_state(conn)) == "skim")
    title2 = {"id": "rlp_t2", "tier": "Count", "gold": 10000,
              "holder_cid": lord_, "is_player": True}

    def ctx2(cid, month):
        return {"year": 1066, "month": month, "coin_render": {"cA": 4000},
                "steward": {"cid": cid, "stw": 10}, "h01": fe.h01}
    st2 = fe._load_state(conn)
    st2["steward"] = {"rlp_t2": {"cid": stw2, "stw": 10, "honest": True,
                                 "honest_cid": stw2}}
    out = fa.month_step(conn, st2, title2, ctx2(stw2, 11))
    check("K5 the month's pass honours the persisted decision (he skims)",
          out["gold_delta"] < 0, str(out))
    # the look-ahead
    rl.reset()
    st3 = {"steward": {"rlp_t2": {"cid": stw2, "stw": 10}}}
    d_now = datetime.date.fromordinal(today)
    late0 = datetime.date(d_now.year, d_now.month, 25).toordinal()
    fa.ask_ahead(conn, dict(st3), late0)
    check("K5 the look-ahead never asks an NPC lord's steward",
          not rl.pending(stw2), str(rl.pending(stw2)))
    rl.reset()
    # ...the player's steward is asked: make this lord the player's stand-in
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Player']",
                 {"c": lord_})
    early = datetime.date(d_now.year, d_now.month, 5).toordinal()
    fa.ask_ahead(conn, st3, early)
    check("K5 (early in the month the look-ahead asks nothing)",
          not rl.pending(stw2))
    late = datetime.date(d_now.year, d_now.month, 25).toordinal()
    fa.ask_ahead(conn, st3, late)
    nxt = rl.month_key_after(d_now.year, d_now.month)
    p3 = rl.pending(stw2)
    check("K5 the weekly look-ahead asks the steward about the NEXT account "
          "before its sweep",
          len(p3) == 1 and p3[0]["kind"] == "skim"
          and p3[0]["payload"]["month"] == nxt, str(p3))
    fa.ask_ahead(conn, st3, late)
    check("K5 ...once a week (a second look the same week asks nothing more)",
          len(rl.pending(stw2)) == 1)
    # a thin steward's honesty follows his opinion of the lord AT EACH MONTH
    thin_s = soul(conn, "ts2", year, 40, "Male", here, thin=True)
    tr = fa._traits_of(conn, thin_s)
    p_hi, p_lo = fa.honest_p(tr, 100), fa.honest_p(tr, -100)
    if p_hi - p_lo > 0.05:
        die = (p_hi + p_lo) / 2.0
        h_ = lambda k: die if k.startswith("honest|") else fe.h01(k)  # noqa
        mind_edge(conn, thin_s, lord_, 100)
        stt = {"steward": {}}
        c1 = ctx2(thin_s, 11)
        c1["h01"] = h_
        o1 = fa.month_step(conn, stt, title2, c1)
        mind_edge(conn, thin_s, lord_, -100)
        c2 = ctx2(thin_s, 12)
        c2["h01"] = h_
        o2 = fa.month_step(conn, stt, title2, c2)
        check("K5 a thin steward who loved his lord in month 1 and hates him "
              "in month 2 turns thief (honesty is NOT frozen at month 1)",
              o1["gold_delta"] == 0 and o2["gold_delta"] < 0,
              f"{o1['gold_delta']} {o2['gold_delta']}")
    else:
        check("K5 (traits clamp the honesty odds flat - flip not testable)",
              True)

    # ---- (8) a confront that cannot open is not dropped
    rl.reset()
    fort = deeds._fort_of_place(conn, here)
    thief = soul(conn, "kth", year, 30, "Male", here, thin=True)
    vic = soul(conn, "kvi", year, 30, "Male", here, thin=True)
    wit = soul(conn, "kwi", year, 30, "Male", here)
    base = now + 500
    member = {"cid": wit, "name": "W", "age": 30, "is_placeholder": False}
    shown = []
    real_show = rl.show_line
    rl.show_line = lambda conn_, live_, cid_, text_: shown.append(
        (cid_, text_)) or True
    try:
        did1 = deeds.record(conn, "theft", thief, victim_id=vic, place_id=here,
                            fort_id=fort or "", minute=base, origin="probe")
        deeds.learn(conn, wit, did1, "saw", base, queue=False)
        rl.want_witness(conn, member, did1, base)
        STUB.script = {"of kwi": {"act": "confront", "line": "How dare you."}}
        live = {"fort_id": fort, "locations": {wit: here, thief: there,
                                               vic: here, pid: here},
                "roster": [], "player_id": pid, "events_out": [],
                "now_min": base + 5}
        out = pump(conn, base + 5, live)
        res = out[0][2] if out else {}
        check("K8 a confront that cannot open (the doer is elsewhere) falls "
              "back to TELLING, not to nothing",
              res.get("choice") == "tell"
              and res.get("fell_back_from") == "confront"
              and deeds.via_of(conn, vic, did1) == "told", str(res))
        check("K9 ...and no line is shown for a confront (nor its fallback)",
              not shown, str(shown))
        # the keep converses (a defer) - held back, retried, then falls
        rl.reset()
        did2 = deeds.record(conn, "theft", thief, victim_id=vic, place_id=here,
                            fort_id=fort or "", minute=base + 10,
                            origin="probe")
        deeds.learn(conn, wit, did2, "saw", base + 10, queue=False)
        rl.want_witness(conn, member, did2, base + 10)
        real_c = dw._confront
        dw._confront = lambda *a, **k: {"confronted": False, "why": "busy",
                                        "defer": True}
        try:
            got1 = pump(conn, base + 600, live)
            got2 = rl.apply_pending(conn, live)
            got3 = rl.apply_pending(conn, live)
            got4 = rl.apply_pending(conn, live)
        finally:
            dw._confront = real_c
        res4 = got4[0][2] if got4 else {}
        check("K8 a deferred confront is retried, and on the LAST try falls "
              "back to telling (the decision is never dropped)",
              not got1 and not got2 and not got3
              and res4.get("choice") == "tell"
              and res4.get("fell_back_from") == "confront", str((got1, got4)))
        # ---- (9) a witness's 'tell' line: only to a wronged soul who is HERE
        rl.reset()
        did3 = deeds.record(conn, "theft", thief, victim_id=vic, place_id=here,
                            fort_id=fort or "", minute=base + 20,
                            origin="probe")
        deeds.learn(conn, wit, did3, "saw", base + 20, queue=False)
        rl.want_witness(conn, member, did3, base + 20)
        STUB.script = {"of kwi": {"act": "tell", "line": "You must know."}}
        del shown[:]
        pump(conn, base + 1200, live)
        check("K9 a witness's 'tell' shows its line when the wronged soul is "
              "in the room with the lord", len(shown) == 1, str(shown))
        rl.reset()
        vic2 = soul(conn, "kvi2", year, 30, "Male", there, thin=True)
        did4 = deeds.record(conn, "theft", thief, victim_id=vic2,
                            place_id=here, fort_id=fort or "",
                            minute=base + 30, origin="probe")
        deeds.learn(conn, wit, did4, "saw", base + 30, queue=False)
        rl.want_witness(conn, member, did4, base + 30)
        live_b = dict(live, locations={wit: here, thief: here, vic2: there,
                                       pid: here})
        del shown[:]
        pump(conn, base + 1800, live_b)
        check("K9 ...and none when the wronged soul is elsewhere (nobody "
              "was spoken to)", not shown, str(shown))
        # speak_of_it: shown only when someone present was told
        lone = soul(conn, "kl", year, 30, "Male", here)
        pal = soul(conn, "kp", year, 30, "Male", here)
        loner = soul(conn, "klo", year, 30, "Male", here)
        edge(conn, "IS_FRIEND", lone, pal)
        edge(conn, "IS_FRIEND", pal, lone)
        ans = {"stance": "", "act": "speak_of_it", "line": "Hear me.",
               "reasoning": "", "stance_ok": False, "act_ok": True}
        live_c = {"fort_id": fort, "locations": {lone: here, loner: here,
                                                 pal: here, pid: here},
                  "roster": [], "player_id": pid, "events_out": [],
                  "now_min": base + 2000}
        del shown[:]
        r1 = rl.KINDS["stance"].apply(
            conn, {"cid": loner, "payload": {"deed_id": did1}}, ans, live_c)
        check("K9 speak_of_it with no one close at hand says nothing aloud",
              not r1["told"] and not shown and not r1["line_shown"], str(r1))
        r2 = rl.KINDS["stance"].apply(
            conn, {"cid": lone, "payload": {"deed_id": did1}}, ans, live_c)
        check("K9 ...with a friend present it tells him and the line shows",
              pal in r2["told"] and len(shown) == 1, str((r2, shown)))
    finally:
        rl.show_line = real_show
        STUB.script = {}
    # ---- (10) the request log is bounded
    for i in range(130):
        rl.ask(STUB, {"system": "s", "user": f"u{i}", "stances": [],
                      "acts": []})
    check("K10 the request log keeps the last 100", len(rl.REQUESTS)
          == rl.REQUESTS_KEEP == 100, str(len(rl.REQUESTS)))
    rl.reset()


def section_dossier(conn):
    print("\nJ. the dossier (a written soul)")
    row = one(conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_placeholder, "
                    "false) AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
                    "AND coalesce(c.soul, '') <> '' RETURN c.id "
                    "ORDER BY c.id LIMIT 1")
    if not row:
        print("SKIP J no written soul in this world")
        return
    text = rl.who_you_are(conn, row[0], "against")
    check("J WHO YOU ARE is the idle prompt's builder over the soul sheet "
          "(traits and what they make you do, values, the old hurt)",
          "Your traits" in text or "Your nature" in text, text[:300])
    check("J ...it is second person and carries no stage direction",
          text.count("\n") >= 1 and "{" not in text, text[:200])
    if os.environ.get("RLP_SHOW"):
        print(text)


def section_null(conn, bride, did):
    print("\nI. Kuzu law 10")
    bad = one(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                    "WHERE r.stance IS NULL OR r.stance_by IS NULL "
                    "OR r.stance_why IS NULL RETURN count(r)", {"d": did})
    check("I no NULL in the KNOWS_DEED stance columns after a mind stance",
          bad is not None and int(bad[0]) == 0, str(bad))


def main():
    print("=== reaction lane probe (deed reactions P2) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        de.ensure_schema(conn)
        deeds.configure(conn)
        schema.ensure_migrations(conn)
        rl.CLIENT_OVERRIDE = STUB
        d0, _m0 = de.game_clock(conn)
        check("the world has a clock", d0 is not None)
        if d0 is None:
            finish()
        year, today = d0.year, d0.toordinal()
        now = int(de.now_abs(conn))
        forts = pick_forts(conn)
        check("two forts with rooms to stage in", len(forts) == 2, str(forts))
        if len(forts) < 2:
            finish()
        here, there = forts[0][1], forts[1][1]
        pid = (one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0]
        section_registry(conn, year, here, now)
        section_queue(conn, year, here, pid, now)
        bride, groom, father, lord2, did, hr = section_stance(
            conn, year, here, there, today, now, pid)
        section_prompt()
        section_go_to(conn, year, here, now, pid, bride, father, did)
        section_witness(conn, year, here, now, pid)
        section_tryst(conn, year, here, now, today, pid)
        section_skim(conn, year, here, now)
        section_review(conn, year, here, there, now, today, pid)
        section_dossier(conn)
        section_null(conn, bride, did)
        section_p3_kinds(conn, year, here, pid, now)
        if os.environ.get("RLP_SHOW"):
            for u in STUB.calls:
                if any(k in u for k in ("of bride", "of tb2", "of stw",
                                        "of wit")):
                    print("-" * 70)
                    print(u)
    finally:
        rl.CLIENT_OVERRIDE = None
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
