"""
doom_deed_probe.py - DEEDS BOOK P7 (WP-B): dooms are deeds; who learns; how it is taken.

Offline, on a COPY of the world (never the live file; no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe doom_deed_probe

Matches town_court_probe.py and case_moot_hearing_probe.py's harness and style. Uses
synthetic fixtures in the player's seat county and keep hall so it holds on any world.

  A. Keep moot records a `judgement` deed (B1): actor = judge, victim = doomed, ref_id = case,
     facts carry reading, doom:<key>, crime:<key>, court:keep; place wording is the keep's
     hall (not "the town's hall"); same doom twice = one deed; pardon after doom = second
     judgement; bind-over = none; rising (ms.rise) records a judgement for chair-doomed cases.
  B. Who learns (B2): everyone standing in the hall holds the `judgement` deed (`saw`, except
     judge `did` and accused excluded per town_court.py:501 / town_court_probe.py:325) AND the
     crime deed (`moot`) for a NON-corporal doom; a soul outside the hall and a thin soul hold
     neither; an innocent accused in the hall learns the crime deed (`moot`).
  C. Doomed's circle & harshness (B3): doomed's disbelieving brother loses strictly more regard
     for the judge than an open brother, who loses more than a believing brother; harsher doom
     (`hang` on theft) amplifies the loss; an unbonded bystander takes no regard move here.
  D. Wronged's circle, too-light halving, both bonds, and acquittal reversal (B3): wronged's
     believing kin gains regard on a punishment (halved when harsh < 0, zero when disbelieving);
     both bonds apply both terms; acquittal reverses the signs for doomed's kin (+) and
     wronged's kin (-).
  E. No double score (B4): a hall witness who saw the hall's `judgement` deed for `stocks` still
     learns the later `public_punishment` deed (`saw`) on another day, but `virtues` does not
     score him a second time; a green-only witness who missed the hall IS scored.
  F. THE CENTRAL CHECK (B3 / B5): two parallel worlds/casts identical in what every soul knows —
     one where the doomed truly committed the crime (`deeds.record`, `INVOLVED_IN`), one where
     the charge rests on an invented tale (`rumours.mint`, `ALLEGED_IN`, `rumour=True`) — yield
     IDENTICAL regard movements (OPINION_OF, TRUST_OF, FEAR_OF, ESTEEM_OF) for every reactor
     on both a punishment and an acquittal.

Never run by an agent that built it (the orchestrator runs it through run_probes.py).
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
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402
import parley_session as ps  # noqa: E402

from db import clergy_gen  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import matters  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import probe_harness  # noqa: E402
from db import rumours  # noqa: E402
from db import town_court as tc  # noqa: E402
from db import virtues  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def score(table, frm, to):
    r = one(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
            {"a": frm, "b": to})
    return int(r[0] or 0) if r else 0


def esteem(frm, to):
    return int(virtues.esteem_row(m.conn, frm, to)["score"])


def snap(cids, target):
    return {c: (score("OPINION_OF", c, target), score("TRUST_OF", c, target),
                score("FEAR_OF", c, target), esteem(c, target)) for c in cids}


def delta(before, after):
    return {c: tuple(a - b for b, a in zip(before[c], after[c])) for c in before}


probe_harness.assert_single_identity()
conn = m.conn
pid, county, fort = mp._player_seat(conn)
if not (pid and county and fort):
    print("SKIP: the player holds no county seat in this world")
    sys.exit(0)

today_row = one("MATCH (g:GameState) RETURN g.current_date")
D0 = (today_row[0].toordinal() if today_row and today_row[0] else 389000) + 1
TODAY_DATE = datetime.date.fromordinal(D0)


def set_abs(minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(minute) // 1440), "t": int(minute) % 1440})
    matters.bump_epoch()


def mk_soul(cid, name, anchor, *, written=True, values=(), age=30):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    insert_placeholder_char(conn, cid, name, generate_dob(age, TODAY_DATE), "Male",
                            is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p, "
                 "c.values = $v, c.visible_traits = [], c.hidden_traits = [], c.gold = 50",
                 {"c": cid, "p": not written, "v": list(values)})
    clergy_gen._locate(conn, cid, anchor)
    return cid


def mk_siblings(parent_id, *children):
    mk_soul(parent_id, f"Parent {parent_id}", fort, age=55)
    for ch in children:
        conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": parent_id, "c": ch})


def mk_friend(a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:IS_FRIEND]->(y)", {"a": a, "b": b})


def mk_case(key, crime, accused, *, victim="", accuser="", deed_id="", minted=None):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=accused, victim_id=victim,
                       accuser_id=accuser, fort_id=fort, county_id=county,
                       minted_minute=int(minted if minted is not None else D0 * 1440),
                       court="hall", state="accused", deed_id=deed_id, detail={})
    je.mark_lord_told(conn, cid, int(minted if minted is not None else D0 * 1440))
    return je.case_of(conn, cid)


deeds.configure(conn)
deeds.ensure_schema(conn)
je.configure(conn)
mp._disarm_told_rule(conn)

moot_day = jm.next_moot_day(D0 + 1)
room_info = ms.moot_room(conn, fort)
HALL = (room_info[0] if room_info else "") or ""
if not HALL:
    print("SKIP: the player's keep has no moot hall room")
    sys.exit(0)
OTHER_ROOM = next((r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' AND r.id <> $h RETURN r.id ORDER BY r.id",
    {"f": fort, "h": HALL})), "ddp_outside_room")

locs = m.character_locations
old_judge = ms.judge_of(conn, fort)
real_ai, real_ans = m.ai_client, m._llama_answers
real_reck, real_mem = m.fire_reckoning, m.close_scene_memories
m.ai_client = None
m._llama_answers = lambda: False
m.fire_reckoning = lambda *a, **k: None
m.close_scene_memories = lambda *a, **k: None

try:
    if old_judge and old_judge != pid:
        ms.dismiss_justice(conn, pid)

    # ===================================================================== A + B
    print("\n--- A & B: keep moot records judgement deed; hall learns judgement + crime ---")
    mp._clear_docket(conn, county)
    day_a = jm.next_moot_day(moot_day + 1)
    t_a = day_a * 1440 + jm.MOOT_HOUR * 60
    set_abs(t_a)

    ACC1 = mk_soul("ddp_acc1", "Alaric Thief", fort)
    ACC2 = mk_soul("ddp_acc2", "Bram Trespass", fort)
    VIC1 = mk_soul("ddp_vic1", "Cora Wronged", fort)
    PL1 = mk_soul("ddp_pl1", "Doran Accuser", fort)
    BYST = mk_soul("ddp_byst", "Edith Hall", fort)
    OUTS = mk_soul("ddp_outs", "Fulk Outside", fort)
    THIN = mk_soul("ddp_thin", "Giles Thin", fort, written=False)

    d_crime1 = deeds.record(conn, "theft", ACC1, victim_id=VIC1, place_id=HALL, fort_id=fort,
                            county_id=county, minute=t_a - 2000, origin="play",
                            deed_id="deed_ddp_crime1", witnesses=())
    d_crime2 = deeds.record(conn, "trespass", ACC2, place_id=HALL, fort_id=fort,
                            county_id=county, minute=t_a - 1900, origin="play",
                            deed_id="deed_ddp_crime2", witnesses=())
    c_bot = mk_case("ddp_bot", "theft", ACC1, victim=VIC1, accuser=PL1,
                    deed_id=d_crime1, minted=t_a - 1500)
    c_rise = mk_case("ddp_rise", "trespass", ACC2, accuser=PL1,
                     deed_id=d_crime2, minted=t_a - 1400)

    conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": ms.event_id(fort, day_a)})
    ev_a = ms.seed_day(conn, fort, day_a)
    sit_a = ms.sitting_of(conn, ev_a)
    ps.set_formal(False)
    locs[pid] = HALL
    for c in (ACC1, ACC2, VIC1, PL1, BYST, THIN):
        locs[c] = HALL
    for cm in ms.cast_of(conn, sit_a):
        locs[cm["cid"]] = HALL
    locs[OUTS] = OTHER_ROOM

    cv = m.moot_convene(m.MootConvene())
    check("A keep moot convenes with the lord judging",
          cv.get("convened") is True and ps.formal_is_court() and ps.formal_judge() == pid
          and tc.is_moot_ev((ps.formal_state() or {}).get("ev_id") or ""), str(cv)[:200])

    # moot_convene calls clear_the_hall, which can move non-cast bystanders out of HALL;
    # stand the hall attendees in HALL right before the doom is spoken (OUTS stays elsewhere).
    for c in (ACC1, ACC2, VIC1, PL1, BYST, THIN):
        locs[c] = HALL
    locs[OUTS] = OTHER_ROOM

    d1 = m.moot_doom(m.MootDoom(verb="doom_bot"))
    did1 = f"deed_judgement_{c_bot['id']}"
    jdeed1 = deeds.get(conn, did1)
    inv1 = deeds.involved(conn, did1) if jdeed1 else []
    check("A keep-moot doom records one `judgement` deed (actor=judge, victim=doomed, ref_id=case)",
          d1.get("ok") is True and bool(jdeed1) and jdeed1["kind"] == "judgement"
          and jdeed1["ref_id"] == c_bot["id"] and jdeed1["place_id"] == HALL
          and jdeed1["victim_id"] == ACC1 and (pid, "actor") in inv1 and (ACC1, "victim") in inv1,
          str((jdeed1, inv1)))
    f1 = set(jdeed1.get("facts") or ()) if jdeed1 else set()
    check("A ...facts carry reading, doom:<key>, crime:<key>, and court:keep",
          {"plain", "doom:bot", "crime:theft", "court:keep"} <= f1, str(f1))

    line_keep = deeds.render_known(conn, BYST, jdeed1, "saw", t_a) if jdeed1 else ""
    line_town = deeds.render_known(
        conn, BYST, dict(jdeed1, facts=["plain", "doom:bot", "court:town"]), "saw", t_a) if jdeed1 else ""
    check("A keep-moot place wording is the keep's hall (not \"the town's hall\"); town court keeps \"the town's hall\"",
          bool(line_keep) and "the town's hall" not in line_keep and "the town's hall" in line_town,
          f"keep={line_keep!r} town={line_town!r}")

    again1 = tc.witness_judgement(conn, ev_a, c_bot, "bot", pid, t_a, locs, HALL)
    n_same = len(rows("MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $r RETURN d.id",
                      {"r": c_bot["id"]}))
    check("A the same doom twice records one deed (idempotent)",
          bool(again1) and again1["deed"] == did1 and n_same == 1, str((again1, n_same)))

    pardon_after = tc.witness_judgement(conn, ev_a, c_bot, "pardon", pid, t_a + 1, locs, HALL)
    pardon_again = tc.witness_judgement(conn, ev_a, c_bot, "pardon", pid, t_a + 2, locs, HALL)
    n_after = len(rows("MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $r RETURN d.id",
                       {"r": c_bot["id"]}))
    p_deed = deeds.get(conn, pardon_after["deed"]) if pardon_after else None
    check("A a pardon after a doom records a second judgement deed (and repeating it stays one)",
          bool(pardon_after) and pardon_after["deed"] != did1
          and pardon_again and pardon_again["deed"] == pardon_after["deed"]
          and n_after == 2 and bool(p_deed) and "mercy" in (p_deed.get("facts") or ())
          and "doom:pardon" in (p_deed.get("facts") or ()), str((pardon_after, n_after)))

    check("A bind-over records no judgement deed",
          tc.witness_judgement(conn, ev_a, c_rise, "bind_over", pid, t_a, locs, HALL) is None
          and not deeds.get(conn, f"deed_judgement_{c_rise['id']}"))

    # B: Who learns for the non-corporal doom `bot`
    check("B hall witnesses (bystander, accuser) hold judgement (`saw`) and crime (`moot`) for non-corporal doom",
          deeds.via_of(conn, BYST, did1) == "saw" and deeds.via_of(conn, PL1, did1) == "saw"
          and deeds.via_of(conn, BYST, d_crime1) == "moot" and deeds.via_of(conn, PL1, d_crime1) == "moot",
          str((deeds.via_of(conn, BYST, did1), deeds.via_of(conn, BYST, d_crime1),
               deeds.via_of(conn, PL1, did1), deeds.via_of(conn, PL1, d_crime1))))
    check("B soul outside the hall and thin soul hold neither judgement nor crime",
          deeds.via_of(conn, OUTS, did1) == "" and deeds.via_of(conn, OUTS, d_crime1) == ""
          and deeds.via_of(conn, THIN, did1) == "" and deeds.via_of(conn, THIN, d_crime1) == "",
          str((deeds.via_of(conn, OUTS, did1), deeds.via_of(conn, OUTS, d_crime1),
               deeds.via_of(conn, THIN, did1), deeds.via_of(conn, THIN, d_crime1))))

    # Innocent accused standing in the hall learns the crime deed via 'moot'
    ACC_INN = mk_soul("ddp_acc_inn", "Hal Innocent", fort)
    locs[ACC_INN] = HALL
    d_tale_b = rumours.mint(conn, "theft", [(ACC_INN, "actor"), (VIC1, "victim")],
                            origin="invented", by=PL1, minute=t_a - 1000, place_id=HALL, fort_id=fort)
    c_inn = mk_case("ddp_inn_b", "theft", ACC_INN, victim=VIC1, accuser=PL1,
                    deed_id=d_tale_b, minted=t_a - 900)
    tc.witness_judgement(conn, ev_a, c_inn, "bot", pid, t_a, locs, HALL)
    check("B innocent accused standing in hall learns the crime (`moot`) while excluded from judgement `saw`",
          deeds.via_of(conn, ACC_INN, d_tale_b) == "moot"
          and deeds.via_of(conn, ACC_INN, f"deed_judgement_{c_inn['id']}") == "",
          str((deeds.via_of(conn, ACC_INN, d_tale_b),
               deeds.via_of(conn, ACC_INN, f"deed_judgement_{c_inn['id']}"))))

    # Rising (`moot_adjourn` -> `ms.rise`): chair dooms the remaining case and records judgement deed
    adj = m.moot_adjourn()
    jd_rise = deeds.get(conn, f"deed_judgement_{c_rise['id']}")
    inv_rise = deeds.involved(conn, f"deed_judgement_{c_rise['id']}") if jd_rise else []
    check("A rising (ms.rise) records a judgement deed for chair-doomed case",
          adj.get("adjourned") is True and bool(jd_rise) and jd_rise["victim_id"] == ACC2
          and any(r == "actor" and c for c, r in inv_rise), str((jd_rise, inv_rise)))

    # ===================================================================== C
    print("\n--- C: doomed's kin, belief, harshness, and unbonded bystander ---")
    t_c = (day_a + 7) * 1440 + jm.MOOT_HOUR * 60
    set_abs(t_c)
    ev_c = ms.event_id(fort, day_a + 7)

    ACC_C = mk_soul("ddp_acc_c", "Ivo Doomed", fort)
    BRO_DIS = mk_soul("ddp_bro_dis", "Jude Disbelieves", fort)
    BRO_OPEN = mk_soul("ddp_bro_open", "Ken Open", fort)
    BRO_BEL = mk_soul("ddp_bro_bel", "Leo Believes", fort)
    UNB = mk_soul("ddp_unb", "Milo Unbonded", fort)
    mk_siblings("ddp_par_c", ACC_C, BRO_DIS, BRO_OPEN, BRO_BEL)

    d_c = deeds.record(conn, "theft", ACC_C, place_id=HALL, fort_id=fort, county_id=county,
                       minute=t_c - 1000, origin="play", deed_id="deed_ddp_c", witnesses=())
    deeds.learn(conn, BRO_DIS, d_c, "told", t_c - 500, feel=False, queue=False, belief="disbelieved")
    deeds.learn(conn, BRO_BEL, d_c, "told", t_c - 500, feel=False, queue=False, belief="believed")
    # BRO_OPEN holds NO edge on d_c -> open
    c_c = mk_case("ddp_c_bot", "theft", ACC_C, deed_id=d_c, minted=t_c - 800)

    c_locs = {pid: HALL, ACC_C: HALL, BRO_DIS: HALL, BRO_OPEN: HALL, BRO_BEL: HALL, UNB: HALL}
    b_c = snap((BRO_DIS, BRO_OPEN, BRO_BEL, UNB), pid)
    tc.witness_judgement(conn, ev_c, c_c, "bot", pid, t_c, c_locs, HALL)
    d_c_res = delta(b_c, snap((BRO_DIS, BRO_OPEN, BRO_BEL, UNB), pid))
    check("C disbelieving brother loses strictly more regard than open, who loses more than believing",
          d_c_res[BRO_DIS][0] < d_c_res[BRO_OPEN][0] < d_c_res[BRO_BEL][0] < 0
          and d_c_res[BRO_DIS][0] == -21 and d_c_res[BRO_OPEN][0] == -13 and d_c_res[BRO_BEL][0] == -6,
          str(d_c_res))
    check("C unbonded bystander with no values takes zero regard move",
          d_c_res[UNB][0] == 0 and d_c_res[UNB][1] == 0, str(d_c_res[UNB]))

    # Harshness: `hang` (class 4) on `theft` (sev 3 -> expected 1, harsh=3 -> x2.5)
    ACC_CH = mk_soul("ddp_acc_ch", "Ned Harsh", fort)
    BRO_H = mk_soul("ddp_bro_h", "Owen HarshBro", fort)
    mk_siblings("ddp_par_ch", ACC_CH, BRO_H)
    d_ch = deeds.record(conn, "theft", ACC_CH, place_id=HALL, fort_id=fort, county_id=county,
                        minute=t_c - 1000, origin="play", deed_id="deed_ddp_ch", witnesses=())
    deeds.learn(conn, BRO_H, d_ch, "told", t_c - 500, feel=False, queue=False, belief="believed")
    c_ch = mk_case("ddp_c_hang", "theft", ACC_CH, deed_id=d_ch, minted=t_c - 800)
    b_ch = snap((BRO_H,), pid)
    tc.witness_judgement(conn, ev_c, c_ch, "hang", pid, t_c, {pid: HALL, ACC_CH: HALL, BRO_H: HALL}, HALL)
    d_ch_res = delta(b_ch, snap((BRO_H,), pid))
    check("C harsh doom (`hang` on theft, harsh=3) hits believing brother harder than `bot` (-16 vs -6)",
          d_ch_res[BRO_H][0] < d_c_res[BRO_BEL][0] and d_ch_res[BRO_H][0] == -16,
          str((d_ch_res[BRO_H], d_c_res[BRO_BEL])))

    # ===================================================================== D
    print("\n--- D: wronged's kin, too-light halving, both bonds, acquittal reversal ---")
    ACC_D = mk_soul("ddp_acc_d", "Piers Culprit", fort)
    VIC_D = mk_soul("ddp_vic_d", "Quin Wronged", fort)
    VK_BEL = mk_soul("ddp_vk_bel", "Ralf Believes", fort)
    VK_OPEN = mk_soul("ddp_vk_open", "Saul Open", fort)
    VK_DIS = mk_soul("ddp_vk_dis", "Tom Disbelieves", fort)
    mk_siblings("ddp_par_vd", VIC_D, VK_BEL, VK_OPEN, VK_DIS)

    d_dm = deeds.record(conn, "murder", ACC_D, victim_id=VIC_D, place_id=HALL, fort_id=fort,
                        county_id=county, minute=t_c - 1000, origin="play",
                        deed_id="deed_ddp_dm", witnesses=())
    deeds.learn(conn, VK_BEL, d_dm, "told", t_c - 500, feel=False, queue=False, belief="believed")
    deeds.learn(conn, VK_OPEN, d_dm, "told", t_c - 500, feel=False, queue=False, belief="heard")
    deeds.learn(conn, VK_DIS, d_dm, "told", t_c - 500, feel=False, queue=False, belief="disbelieved")
    c_dm_hang = mk_case("ddp_dm_hang", "murder", ACC_D, victim=VIC_D, deed_id=d_dm, minted=t_c - 800)
    b_d1 = snap((VK_BEL, VK_OPEN, VK_DIS), pid)
    tc.witness_judgement(conn, ev_c, c_dm_hang, "hang", pid, t_c,
                         {pid: HALL, ACC_D: HALL, VK_BEL: HALL, VK_OPEN: HALL, VK_DIS: HALL}, HALL)
    r_d1 = delta(b_d1, snap((VK_BEL, VK_OPEN, VK_DIS), pid))
    check("D wronged's believing kin gains (+21), open gains half (+10), disbelieving gains 0",
          r_d1[VK_BEL][0] == 21 and r_d1[VK_OPEN][0] == 10 and r_d1[VK_DIS][0] == 0, str(r_d1))

    # Too light: murder (expected 4) doomed to `bot` (class 1 -> harsh=-3 < 0 -> halved)
    VK_LT = mk_soul("ddp_vk_lt", "Ulf Light", fort)
    mk_siblings("ddp_par_vlt", VIC_D, VK_LT)
    deeds.learn(conn, VK_LT, d_dm, "told", t_c - 500, feel=False, queue=False, belief="believed")
    c_dm_lt = mk_case("ddp_dm_lt", "murder", ACC_D, victim=VIC_D, deed_id=d_dm, minted=t_c - 800)
    b_lt = snap((VK_LT,), pid)
    tc.witness_judgement(conn, ev_c, c_dm_lt, "bot", pid, t_c, {pid: HALL, ACC_D: HALL, VK_LT: HALL}, HALL)
    r_lt = delta(b_lt, snap((VK_LT,), pid))
    check("D too-light punishment (`bot` on murder, harsh < 0) halves wronged's kin gain (+10 vs +21)",
          0 < r_lt[VK_LT][0] < r_d1[VK_BEL][0] and r_lt[VK_LT][0] == 10, str(r_lt))

    # Acquittal reverses signs: doomed's brother UP (+21), wronged's kin DOWN (-21 believes / -6 open)
    BRO_ACQ = mk_soul("ddp_bro_acq", "Vane AcqBro", fort)
    VK_ACQ_B = mk_soul("ddp_vka_b", "Wulf AcqBel", fort)
    VK_ACQ_O = mk_soul("ddp_vka_o", "Yorick AcqOpen", fort)
    mk_siblings("ddp_par_ba", ACC_D, BRO_ACQ)
    mk_siblings("ddp_par_va", VIC_D, VK_ACQ_B, VK_ACQ_O)
    deeds.learn(conn, VK_ACQ_B, d_dm, "told", t_c - 500, feel=False, queue=False, belief="believed")
    deeds.learn(conn, VK_ACQ_O, d_dm, "told", t_c - 500, feel=False, queue=False, belief="heard")
    c_acq = mk_case("ddp_acq", "murder", ACC_D, victim=VIC_D, deed_id=d_dm, minted=t_c - 800)
    b_acq = snap((BRO_ACQ, VK_ACQ_B, VK_ACQ_O), pid)
    tc.witness_judgement(conn, ev_c, c_acq, "acquit", pid, t_c,
                         {pid: HALL, ACC_D: HALL, BRO_ACQ: HALL, VK_ACQ_B: HALL, VK_ACQ_O: HALL}, HALL)
    r_acq = delta(b_acq, snap((BRO_ACQ, VK_ACQ_B, VK_ACQ_O), pid))
    # review 11-26: an acquittal no longer reads the reactor's belief (a court that clears a TALE
    # marks its audience 'disbelieved' first, so reading it made a tale and a true deed differ)
    check("D acquittal reverses signs: doomed's kin UP (+21), wronged's kin DOWN alike whatever they believed",
          r_acq[BRO_ACQ][0] == 21 and r_acq[VK_ACQ_B][0] == r_acq[VK_ACQ_O][0] < 0, str(r_acq))

    # Both bonds: kin of BOTH doomed AND wronged applies both terms
    BOTH = mk_soul("ddp_both", "Zed KinOfBoth", fort)
    ACC_BO = mk_soul("ddp_acc_bo", "Ada BothAcc", fort)
    VIC_BO = mk_soul("ddp_vic_bo", "Bea BothVic", fort)
    mk_siblings("ddp_par_both", BOTH, ACC_BO, VIC_BO)
    d_bo = deeds.record(conn, "theft", ACC_BO, victim_id=VIC_BO, place_id=HALL, fort_id=fort,
                        county_id=county, minute=t_c - 1000, origin="play",
                        deed_id="deed_ddp_bo", witnesses=())
    deeds.learn(conn, BOTH, d_bo, "told", t_c - 500, feel=False, queue=False, belief="believed")
    c_bo = mk_case("ddp_bo", "theft", ACC_BO, victim=VIC_BO, deed_id=d_bo, minted=t_c - 800)
    b_bo = snap((BOTH,), pid)
    tc.witness_judgement(conn, ev_c, c_bo, "bot", pid, t_c, {pid: HALL, ACC_BO: HALL, BOTH: HALL}, HALL)
    r_bo = delta(b_bo, snap((BOTH,), pid))
    # bond_doomed 0.7 * 0.3 = -0.21, bond_wronged 0.7 * 1.0 = +0.70 -> net +0.49 -> round(30*0.49) = +15
    check("D both bonds apply both terms (net +15 for believing sibling of both on theft bot)",
          r_bo[BOTH][0] == 15, str(r_bo[BOTH]))

    # ===================================================================== E
    print("\n--- E: no double virtue score when public_punishment follows hall judgement ---")
    t_e = (day_a + 14) * 1440 + jm.MOOT_HOUR * 60
    set_abs(t_e)
    ev_e = ms.event_id(fort, day_a + 14)

    ACC_E = mk_soul("ddp_acc_e", "Corin Stocks", fort)
    W_HALL = mk_soul("ddp_w_hall", "Dina HallAndGreen", fort, values=["Just"])
    W_GREEN = mk_soul("ddp_w_green", "Ewan GreenOnly", fort, values=["Just"])
    d_e = deeds.record(conn, "theft", ACC_E, place_id=HALL, fort_id=fort, county_id=county,
                       minute=t_e - 1000, origin="play", deed_id="deed_ddp_e", witnesses=())
    c_e = mk_case("ddp_stocks", "theft", ACC_E, deed_id=d_e, minted=t_e - 800)

    virtues.reset_tallies()
    e0_hall, e0_green = esteem(W_HALL, pid), esteem(W_GREEN, pid)
    tc.witness_judgement(conn, ev_e, c_e, "stocks", pid, t_e,
                         {pid: HALL, ACC_E: HALL, W_HALL: HALL}, HALL)
    e1_hall, e1_green = esteem(W_HALL, pid), esteem(W_GREEN, pid)
    check("E hall witness is scored on the hall's `judgement` deed; absent witness is not",
          e1_hall > e0_hall and e1_green == e0_green,
          f"hall {e0_hall}->{e1_hall}, green {e0_green}->{e1_green}")

    # Stocks spectacle happens on a LATER day (daily cap cannot mask double-scoring)
    t_e2 = t_e + 2 * 1440
    set_abs(t_e2)
    virtues.reset_tallies()
    pub_did = deeds.record(conn, "public_punishment", pid, victim_id=ACC_E,
                           place_id=HALL, county_id=county, minute=t_e2,
                           facts=["doom:stocks", "crime:theft"], ref_id=c_e["id"],
                           origin="play", crime_key="", deed_id=f"deed_pj_{c_e['id']}",
                           witnesses=())
    deeds.learn(conn, W_HALL, pub_did, "saw", t_e2, queue=False)
    deeds.learn(conn, W_GREEN, pub_did, "saw", t_e2, queue=False)
    e2_hall, e2_green = esteem(W_HALL, pid), esteem(W_GREEN, pid)
    check("E hall witness still learns `public_punishment` (`saw`) but is NOT scored a second time",
          deeds.via_of(conn, W_HALL, pub_did) == "saw" and e2_hall == e1_hall,
          f"via={deeds.via_of(conn, W_HALL, pub_did)} esteem {e1_hall}->{e2_hall}")
    check("E green-only witness who missed the hall IS scored on `public_punishment`",
          deeds.via_of(conn, W_GREEN, pub_did) == "saw" and e2_green > e1_green,
          f"via={deeds.via_of(conn, W_GREEN, pub_did)} esteem {e1_green}->{e2_green}")

    # ===================================================================== F
    print("\n--- F: CENTRAL CHECK - guilty vs tale give IDENTICAL regard movements ---")

    def run_world(tag, *, is_tale, doom_key, day_off):
        t_f = (day_a + day_off) * 1440 + jm.MOOT_HOUR * 60
        set_abs(t_f)
        ev_f = ms.event_id(fort, day_a + day_off)
        acc = mk_soul(f"ddp_f_{tag}_acc", f"Acc {tag}", fort)
        vic = mk_soul(f"ddp_f_{tag}_vic", f"Vic {tag}", fort)
        pl = mk_soul(f"ddp_f_{tag}_pl", f"Pl {tag}", fort)
        r_bro_dis = mk_soul(f"ddp_f_{tag}_bdis", f"BDis {tag}", fort)
        r_bro_open = mk_soul(f"ddp_f_{tag}_bopen", f"BOpen {tag}", fort)
        r_bro_bel = mk_soul(f"ddp_f_{tag}_bbel", f"BBel {tag}", fort)
        r_fr_dis = mk_soul(f"ddp_f_{tag}_fdis", f"FDis {tag}", fort)
        r_vk_bel = mk_soul(f"ddp_f_{tag}_vkbel", f"VKBel {tag}", fort)
        r_vk_open = mk_soul(f"ddp_f_{tag}_vkopen", f"VKOpen {tag}", fort)
        r_vk_dis = mk_soul(f"ddp_f_{tag}_vkdis", f"VKDis {tag}", fort)
        r_byst = mk_soul(f"ddp_f_{tag}_byst", f"Byst {tag}", fort, values=["Just"])

        mk_siblings(f"ddp_f_{tag}_pa", acc, r_bro_dis, r_bro_open, r_bro_bel)
        mk_siblings(f"ddp_f_{tag}_pv", vic, r_vk_bel, r_vk_open, r_vk_dis)
        mk_friend(r_fr_dis, acc)

        if is_tale:
            cdid = rumours.mint(conn, "assault", [(acc, "actor"), (vic, "victim")],
                                origin="invented", by=pl, minute=t_f - 1000,
                                place_id=HALL, fort_id=fort)
        else:
            cdid = deeds.record(conn, "assault", acc, victim_id=vic, place_id=HALL,
                                fort_id=fort, county_id=county, minute=t_f - 1000,
                                origin="play", deed_id=f"deed_ddp_f_{tag}", witnesses=())

        # Identical knowledge held by every reactor on both worlds
        for cid, bel in ((r_bro_dis, "disbelieved"), (r_bro_bel, "believed"),
                         (r_fr_dis, "disbelieved"), (r_vk_bel, "believed"),
                         (r_vk_open, "heard"), (r_vk_dis, "disbelieved")):
            deeds.learn(conn, cid, cdid, "told", t_f - 500, feel=False, queue=False, belief=bel)
        # r_bro_open and r_byst hold NO edge on cdid (open)

        kase = mk_case(f"ddp_f_{tag}", "assault", acc, victim=vic, accuser=pl,
                       deed_id=cdid, minted=t_f - 800)
        reactors = {
            "accused": acc, "bro_dis": r_bro_dis, "bro_open": r_bro_open, "bro_bel": r_bro_bel,
            "friend_dis": r_fr_dis, "vkin_bel": r_vk_bel, "vkin_open": r_vk_open,
            "vkin_dis": r_vk_dis, "bystander": r_byst,
        }
        f_locs = {pid: HALL, pl: HALL, **{c: HALL for c in reactors.values()}}
        virtues.reset_tallies()
        before = snap(reactors.values(), pid)
        res = je.apply_doom(conn, kase, doom_key, by="lord", at_abs=t_f)
        tc.witness_judgement(conn, ev_f, kase, doom_key, pid, t_f, f_locs, HALL)
        after = snap(reactors.values(), pid)
        d = delta(before, after)
        return res.get("ok"), {role: d[cid] for role, cid in reactors.items()}

    ok_rp, real_pun = run_world("rp", is_tale=False, doom_key="gaol", day_off=21)
    ok_tp, tale_pun = run_world("tp", is_tale=True, doom_key="gaol", day_off=28)
    check("F CENTRAL CHECK (punishment `gaol`): real crime vs invented tale give IDENTICAL regard moves",
          ok_rp and ok_tp and real_pun == tale_pun
          and real_pun["bro_dis"][0] < real_pun["bro_open"][0] < real_pun["bro_bel"][0] < 0
          and real_pun["vkin_bel"][0] > real_pun["vkin_open"][0] > real_pun["vkin_dis"][0] == 0
          and real_pun["bystander"][3] > 0,
          f"real={real_pun} tale={tale_pun}")

    ok_ra, real_acq = run_world("ra", is_tale=False, doom_key="acquit", day_off=35)
    ok_ta, tale_acq = run_world("ta", is_tale=True, doom_key="acquit", day_off=42)
    check("F CENTRAL CHECK (acquittal `acquit`): real crime vs invented tale give IDENTICAL regard moves",
          ok_ra and ok_ta and real_acq == tale_acq
          and real_acq["bro_dis"][0] > 0
          and real_acq["vkin_bel"][0] == real_acq["vkin_open"][0] == real_acq["vkin_dis"][0] < 0,
          f"real={real_acq} tale={tale_acq}")

finally:
    m.ai_client, m._llama_answers = real_ai, real_ans
    m.fire_reckoning, m.close_scene_memories = real_reck, real_mem
    if ps.formal_live():
        try:
            m._rise_the_moot(lord_present=True)
        except Exception:
            pass
    ps.set_formal(False)
    if old_judge and old_judge != pid:
        try:
            ms.appoint_justice(conn, pid, old_judge)
        except Exception:
            pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
