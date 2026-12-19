"""Offline probe for Epic C phase C7 Part 6: blackmail as a WORLD mechanism, off the player's screen.

The per-part probes (blackmail_core / _parley / _letters / _scene) guard each file. This one guards what they leave:
the ledger's column and round trip; an NPC holder pressing an NPC (co-located: settled at once by the keyed rule;
remote: a real signed courier letter); the daily pass being keyed and cursor-guarded (the same days on the same
world leave the same ledger; a day run twice does nothing); NO cap on repeat demands and the weariness of paying
again; a favour owed and later redeemed for ONE council vote; a refusal exposed by WORD (a spouse at another keep does
not learn it instantly); the extorted deed when overheard (minted once); the NPC-death and heir purges; the
covering-line kinds registered with the exact Opus notes; total coin conserved throughout.

Fixtures of its own on a pristine world copy (an unplayed world holds no secrets). SOVEREIGN_NO_LLM=1.
A check that cannot run says so: SKIP is printed and listed (never a quiet pass); a fixture that fails to form FAILS.

Run:  backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe blackmail_probe
"""
from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []
SKIPPED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def skip(name: str, why: str) -> None:
    """A check that structurally cannot run here says so; it is listed, never counted as a pass."""
    SKIPPED.append(name)
    print(f"SKIP {name} - {why}")


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def _knows(conn, cid, did) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _total_money(conn) -> int:
    from db import probe_harness as ph
    a = ph.rows(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0]
    b = ph.rows(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0][0]
    return int(a or 0) + int(b or 0)


def _signature(conn) -> list:
    """The ledger's decisions, id-free, for comparing two runs of the same days."""
    from db import blackmail
    st = blackmail.load_state(conn)
    return sorted((r["from_cid"], r["to_cid"], r["deed_id"], r["demand_kind"], int(r["amount"]), r["status"], r["via"],
                   int(r["extort_n"])) for r in st["demands"].values())


def _stage(conn, ph, pg, tag):
    """Cast + secrets on a world copy: two keeps, A (here) and B (far). None when the world has under two."""
    from db import deeds, drama_engine, purse
    forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                              "RETURN f.id ORDER BY f.id ASC LIMIT 3")]
    if len(forts) < 2:
        return None
    A, B = forts[0], forts[1]
    g_date, _ = drama_engine.game_clock(conn)
    yr = int((g_date or datetime.date(1066, 9, 15)).year)
    adult = datetime.date(yr - 30, 3, 3)
    t0 = int(drama_engine.now_abs(conn) or 561_000_000)
    names = {"k": "Holder", "t": "Pressed", "x": "Lover", "sp": "Spouse", "fk": "FarHolder", "ft": "FarPressed",
             "v": "Voter", "ear": "Ear"}
    ids = {k: f"ch_bmp_{tag}_{k}" for k in names}
    pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult,
                                        "gender": "Female" if k in ("x", "sp") else "Male",
                                        "roles": ["Courtier"]} for k, n in names.items()])
    where = {"k": A, "t": A, "x": A, "sp": B, "fk": B, "ft": A, "v": A, "ear": A}
    for k, loc in where.items():
        _place(conn, ids[k], loc)
    for k in ("k", "fk"):                       # the holders are the sort to press: grasping, no love lost
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Greedy', 'Deceitful']", {"c": ids[k]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Craven']", {"c": ids["t"]})
    for a, b in (("t", "sp"), ("sp", "t")):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": ids[a], "b": ids[b]})
    for k in ("t", "ft"):
        purse.transfer(conn, None, ("char", ids[k]), 600, "probe_seed")
    d_near = deeds.record(conn, "intimacy", ids["t"], partner_ids=[ids["x"]], facts=["married_other"], minute=t0 - 5000)
    d_far = deeds.record(conn, "intimacy", ids["ft"], partner_ids=[ids["x"]], facts=["married_other"], minute=t0 - 5000)
    deeds.learn(conn, ids["k"], d_near, "told", t0 - 4000, queue=False)
    deeds.learn(conn, ids["fk"], d_far, "told", t0 - 4000, queue=False)
    return dict(ids, A=A, B=B, t0=t0, d_near=d_near, d_far=d_far)


def run_probe() -> None:
    from db import blackmail, deeds, instrument_cover, matters, plots, purse
    from db import council_division as cdiv
    from db import placeholder_generator as pg
    from db import post_engine as pe
    from db import probe_harness as ph
    from db import heir_session

    work = tempfile.mkdtemp(prefix="blackmail_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = db2 = conn2 = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "blackmail_probe"))
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        pe.ensure_schema(conn)
        blackmail.ensure_schema(conn)
        ph.assert_single_identity()
        ph.wire(conn)

        # ============================================ 1. the column (Kuzu law 10) and the round trip
        raw = ph.rows(conn, "MATCH (g:GameState) RETURN g.blackmail_state")
        check("GameState.blackmail_state exists and reads a str, never None", bool(raw) and isinstance(raw[0][0], str), str(raw))
        st = blackmail.load_state(conn)
        check("an empty column loads as the default ledger", isinstance(st, dict) and st["demands"] == {} and st["holds"] == {})
        st["holds"]["k|t|d"] = {"knower": "k", "target": "t", "deed_id": "d", "refused_count": 3, "complied_count": 2}
        st["cursor_day"] = 7
        blackmail.save_state(conn, st)
        again = blackmail.load_state(conn)
        raw2 = ph.rows(conn, "MATCH (g:GameState) RETURN g.blackmail_state")[0][0]
        check("save_state/load_state round-trips the ledger and writes a non-empty str",
              isinstance(raw2, str) and raw2 != "" and again["holds"]["k|t|d"]["refused_count"] == 3 and again["cursor_day"] == 7,
              str(raw2)[:120])
        st = blackmail.load_state(conn)
        st["holds"], st["cursor_day"] = {}, 0
        blackmail.save_state(conn, st)
        skip("main._rebind_conn keeps the ledger", "needs the booted app; the HTTP scenario boots main and reads the ledger through every endpoint")

        # ============================================ 2. the covering lines
        check("both blackmail kinds are registered covering-line kinds",
              all(k in instrument_cover.COVER_KINDS for k in ("blackmail_demand", "blackmail_reply"))
              and tuple(instrument_cover.BLACKMAIL_KINDS) == ("blackmail_demand", "blackmail_reply")
              and "blackmail_demand" in instrument_cover._KIND_WORDS and "blackmail_reply" in instrument_cover._KIND_WORDS)
        check("the sender's note is Opus's text, exactly",
              instrument_cover.BLACKMAIL_LETTER_NOTE_SENDER ==
              "Write one short covering line, in your own voice and the plain English of 1066, to go above the terms set out "
              "below - as veiled or as blunt as you are. Do not repeat the terms; they follow it.")
        check("the reply's note is Opus's text, exactly (with {answer_words})",
              instrument_cover.BLACKMAIL_LETTER_NOTE_REPLY ==
              "You have chosen to {answer_words}. Write one short line, in your own voice and the plain English of 1066, to go "
              "with that answer. Do not restate the demand.")
        check("answer words: comply -> 'pay what is asked', refuse -> 'refuse it'",
              instrument_cover._ANSWER_WORDS == {"comply": "pay what is asked", "refuse": "refuse it"})
        snap = {"kind": "blackmail_reply", "name": "A", "station": "a lord", "lord": "B", "regard": "you dislike him",
                "personality": "", "seal": "terms", "answer_words": "pay what is asked"}
        sysm, _usr = instrument_cover._blackmail_prompts(snap)
        sysd, _u2 = instrument_cover._blackmail_prompts(dict(snap, kind="blackmail_demand"))
        check("the prompts carry the right note for each kind",
              "You have chosen to pay what is asked." in sysm and "as veiled or as blunt as you are" in sysd
              and "as veiled or as blunt" not in sysm)

        # ============================================ 3. the cast
        cast = _stage(conn, ph, pg, "a")
        if cast is None:
            check("world has two keeps", False, "fewer than two Fortifications")
            return
        K, T, X, SP, FK, FT, V, EAR = (cast[k] for k in ("k", "t", "x", "sp", "fk", "ft", "v", "ear"))
        t0, d_near, d_far = cast["t0"], cast["d_near"], cast["d_far"]
        check("the holder KNOWS the secret, so it is leverage over the doer", any(
            h["deed_id"] == d_near and h["target_cid"] == T for h in blackmail.blackmailable_deeds(conn, K)))
        m0 = _total_money(conn)
        seeded = 0

        # ============================================ 4. NPC vs NPC off screen, by the keyed rule
        day0 = t0 // 1440
        for i in range(1, 41):          # a keyed roll each day: run until both holders have pressed (or 40 days)
            blackmail.daily_pass(conn, day0 + i, [])
            led = blackmail.load_state(conn)["demands"]
            if any(r["from_cid"] == K for r in led.values()) and any(r["from_cid"] == FK for r in led.values()):
                break
        led = blackmail.load_state(conn)["demands"]
        near = [r for r in led.values() if r["from_cid"] == K and r["to_cid"] == T]
        far = [r for r in led.values() if r["from_cid"] == FK and r["to_cid"] == FT]
        check("a co-located NPC holder presses by the keyed rule within 40 days", bool(near), str(list(led.values()))[:300])
        if near:
            n = near[0]
            check("...in person, and SETTLED at once by the keyed rule (no player referee)",
                  n["via"] == "in_person" and n["status"] in ("complied", "refused"), str(n))
        check("total world coin is conserved through the pass", _total_money(conn) == m0, f"{m0} -> {_total_money(conn)}")
        check("a remote NPC holder presses by courier within 40 days", bool(far), str(list(led.values()))[:300])
        if far:
            f = far[0]
            lt = pe.load_letter(conn, f["letter_id"]) if f.get("letter_id") else None
            check("a remote NPC demand rides as a REAL signed letter (not settled by fiat)",
                  f["via"] == "letter" and lt is not None and bool(lt.get("signed")) and lt.get("blackmail_demand") == f["id"], str(f)[:300])
            if f["status"] == "in_flight":
                check("...and while it rides the pressed has lost nothing", int(purse.balance(conn, ("char", FT))) == 600)
            else:
                skip("the pressed loses nothing while the letter rides", f"the demand already moved on: {f['status']}")

        # ============================================ 5. the daily pass is keyed and cursor-guarded
        before = _signature(conn)
        cur = int(blackmail.load_state(conn)["cursor_day"])
        blackmail.daily_pass(conn, cur, [])
        blackmail.daily_pass(conn, cur - 1, [])
        check("a day already run does nothing a second time (cursor-guarded)", _signature(conn) == before)
        db2, conn2 = ph.open_world(ph.fresh_world(work, src, "blackmail_probe_b"))
        deeds.ensure_schema(conn2)
        plots.ensure_schema(conn2)
        pe.ensure_schema(conn2)
        blackmail.ensure_schema(conn2)
        ph.wire(conn2)
        cast2 = _stage(conn2, ph, pg, "a")
        blackmail.configure(conn2)
        for i in range(1, 41):
            blackmail.daily_pass(conn2, int(cast2["t0"]) // 1440 + i, [])
            if i in (13, 29):                          # an interleaved read must change nothing
                blackmail.load_state(conn2)
        sig_b = _signature(conn2)
        blackmail.configure(conn)
        # the first world stopped early once both had pressed; run it out to day 40 for a like-for-like comparison
        for i in range(1, 41):
            blackmail.daily_pass(conn, day0 + i, [])
        sig_a = _signature(conn)
        check("the same 40 days from the same world leave the same ledger (keyed rolls, no live clock)",
              sig_a == sig_b and len(sig_b) >= 1, f"{sig_a[:3]} vs {sig_b[:3]}")
        # CATCH-UP EQUIVALENCE: world_clock's jump calls tick_engine.run_day_passes ONCE with the day it landed on, and
        # every engine in there "replays each missed day itself". So 40 single-day passes must equal ONE pass at day 40.
        db3, conn3 = ph.open_world(ph.fresh_world(work, src, "blackmail_probe_c"))
        try:
            deeds.ensure_schema(conn3)
            plots.ensure_schema(conn3)
            pe.ensure_schema(conn3)
            blackmail.ensure_schema(conn3)
            ph.wire(conn3)
            cast3 = _stage(conn3, ph, pg, "a")
            blackmail.configure(conn3)
            # a fresh ledger's cursor is 0 and a first-ever pass runs only its own day, and a jump replays at most
            # CATCHUP_MAX_DAYS (30): so run the first 10 days singly (as the other world did), then ONE 30-day jump
            d3 = int(cast3["t0"]) // 1440
            for i in range(1, 11):
                blackmail.daily_pass(conn3, d3 + i, [])
            blackmail.daily_pass(conn3, d3 + 40, [])          # ONE call: the 30-day jump
            sig_jump = _signature(conn3)
            check("catch-up equivalence: 40 single-day passes == ONE pass on the 40th day (a jump replays missed days)",
                  sig_jump == sig_b, f"jump={sig_jump[:4]} single_days={sig_b[:4]}")
        finally:
            blackmail.configure(conn)
            try:
                conn3.close()
                db3.close()
            except Exception:
                pass

        # ============================================ 6. no cap: repeats, escalation and weariness
        d_rep = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 3000)
        deeds.learn(conn, K, d_rep, "told", t0 - 2500, queue=False)
        for r in list(blackmail.load_state(conn)["demands"].values()):
            if r["status"] in blackmail.UNRESOLVED and r["from_cid"] == K and r["to_cid"] == T:
                blackmail._store(conn, r, status="lapsed")
        purse.transfer(conn, None, ("char", T), 3000, "probe_seed")
        seeded += 3000
        blackmail._set_fear_floor(conn, T, K, 90)
        now = t0 + 10_000_000
        counts, opin = [], []
        k0, t_0 = int(purse.balance(conn, ("char", K))), int(purse.balance(conn, ("char", T)))
        for n in range(1, 7):
            res = blackmail.open_demand(conn, K, T, d_rep, "coin", via="in_person", now_min=now + n * 1000, amount=20)
            if not res.get("ok"):
                counts.append(str(res))
                break
            counts.append(res["demand"]["extort_n"])
            blackmail.settle_response(conn, res["demand"]["id"], "comply", now + n * 1000 + 5)
            opin.append(blackmail._score(conn, "OPINION_OF", T, K))
        check("six demands on one secret all open and count 1..6 (no cap)", counts == [1, 2, 3, 4, 5, 6], str(counts))
        check("each payment moved exact pence through the purse (6 x 20)",
              int(purse.balance(conn, ("char", K))) == k0 + 120 and int(purse.balance(conn, ("char", T))) == t_0 - 120,
              f"{k0}->{purse.balance(conn, ('char', K))}")
        check("the secret is still known after six payments", _knows(conn, K, d_rep))
        check("the payments bred bitterness: opinion of the blackmailer only fell", len(opin) == 6
              and all(b <= a for a, b in zip(opin, opin[1:])) and opin[-1] < opin[0], str(opin))
        check("the pressed has come to hate him (a rival edge)", bool(ph.rows(
            conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN a.id", {"a": T, "b": K})))
        hold = blackmail.load_state(conn)["holds"].get(blackmail._hold_key(K, T, d_rep)) or {}
        check("the ledger counts the payments", int(hold.get("complied_count", 0)) == 6, str(hold))
        probe_rec = blackmail.open_demand(conn, K, T, d_rep, "coin", via="in_person", now_min=now + 99_000, amount=20)["demand"]
        hk = blackmail._hold_key(K, T, d_rep)
        st = blackmail.load_state(conn)
        st["holds"][hk]["complied_count"] = 0
        blackmail.save_state(conn, st)
        fresh_pick = blackmail.npc_decide_response(conn, probe_rec)
        st = blackmail.load_state(conn)
        st["holds"][hk]["complied_count"] = 12
        blackmail.save_state(conn, st)
        weary_pick = blackmail.npc_decide_response(conn, probe_rec)
        check("weariness: the same demand never paid before -> comply; paid twelve times -> refuse",
              fresh_pick == "comply" and weary_pick == "refuse", f"{fresh_pick} / {weary_pick}")
        blackmail._store(conn, probe_rec, status="lapsed")
        st = blackmail.load_state(conn)
        st["holds"][hk]["complied_count"] = 6
        blackmail.save_state(conn, st)
        check("coin conserved through the repeats (only the seed added)", _total_money(conn) == m0 + seeded,
              f"{m0}+{seeded} vs {_total_money(conn)}")

        # ============================================ 7. a refusal is exposed by WORD, never instantly
        d_aff = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 2000)
        deeds.learn(conn, K, d_aff, "told", t0 - 1900, queue=False)
        res = blackmail.open_demand(conn, K, T, d_aff, "coin", via="in_person", now_min=now + 200_000, amount=30)
        check("a fresh secret may be pressed", res.get("ok"), str(res))
        n_letters = len(pe.all_letters(conn))
        k1, t1 = int(purse.balance(conn, ("char", K))), int(purse.balance(conn, ("char", T)))
        out = blackmail.settle_response(conn, res["demand"]["id"], "refuse", now + 200_010)
        check("the refusal settles", out.get("ok") and out["status"] == "refused", str(out))
        check("no coin moves on a refusal", int(purse.balance(conn, ("char", K))) == k1 and int(purse.balance(conn, ("char", T))) == t1)
        check("the betrayed spouse (another keep) does NOT know it the moment he refuses (speed of word)",
              not _knows(conn, SP, d_aff))
        exposure = [l for l in pe.all_letters(conn) if l.get("blackmail_exposure")]
        check("...the news is on the road: an exposure letter is sealed for her",
              len(pe.all_letters(conn)) > n_letters and any(l.get("recipient_cid") == SP for l in exposure),
              str([(l.get("recipient_cid"), l.get("id")) for l in exposure]))

        # ============================================ 8. overheard -> the extorted deed, once
        d_ear = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 1500)
        deeds.learn(conn, K, d_ear, "told", t0 - 1400, queue=False)
        r8 = blackmail.open_demand(conn, K, T, d_ear, "coin", via="in_person", now_min=now + 300_000, amount=15)["demand"]
        e1 = blackmail.record_extorted(conn, r8, learners=[EAR], now_min=now + 300_001)
        e2 = blackmail.record_extorted(conn, blackmail.get_demand(conn, r8["id"]), learners=[EAR], now_min=now + 300_002)
        deed = deeds.get(conn, e1) or {}
        check("an overheard demand is the deed 'extorted' (crime extortion)",
              deed.get("kind") == "extorted" and deed.get("crime_key") == "extortion", str(deed)[:200])
        check("minted once per demand (the same id twice)", bool(e1) and e1 == e2)
        check("the one who stood by learned it", _knows(conn, EAR, e1))
        blackmail._store(conn, blackmail.get_demand(conn, r8["id"]), status="lapsed")

        # ============================================ 9. a favour owed, redeemed for ONE council vote
        d_fav = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 1000)
        deeds.learn(conn, K, d_fav, "told", t0 - 900, queue=False)
        rf = blackmail.open_demand(conn, K, T, d_fav, "favour", via="in_person", now_min=now + 400_000)
        check("a favour demand opens", rf.get("ok"), str(rf))
        if rf.get("ok"):
            blackmail.settle_response(conn, rf["demand"]["id"], "comply", now + 400_010)
            owed = blackmail.load_state(conn)["favours"].get(f"{T}|{K}")
            check("complying records a debt owed to the holder", bool(owed), str(blackmail.load_state(conn)["favours"]))
            tid_rows = ph.rows(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id ASC LIMIT 1")
            title = str(tid_rows[0][0]) if tid_rows else "title_probe"
            spec = {"kind": "dismiss_officer", "args": {"office": "steward", "cid": "ch_nobody_bmp"}}
            other = {"kind": "dismiss_officer", "args": {"office": "marshal", "cid": "ch_nobody_bmp"}}
            mkey = matters.motion_key(spec["kind"], spec["args"])
            before = cdiv.supporter_cast(conn, K, title, spec, T, seated=[T])
            # redeem_favour only takes a motion truly before a council the debtor sits on (C7 review fix);
            # this staged motion is on no real agenda, so present it as the one live motion for this call
            _vm = blackmail._vote_motions
            blackmail._vote_motions = lambda _c, _cr, _d: [{"title_id": title, "motion_key": mkey,
                                                             "line": "to put him out"}]
            try:
                red = blackmail.redeem_favour(conn, K, T, now_min=now + 400_100, title_id=title, motion_key=mkey,
                                              motion_line="to put him out", vote_side="against")
            finally:
                blackmail._vote_motions = _vm
            check("the debt is cashed in for a vote and spent", red.get("ok") and red.get("what") == "vote"
                  and f"{T}|{K}" not in blackmail.load_state(conn)["favours"], str(red))
            after = cdiv.supporter_cast(conn, K, title, spec, T, seated=[T])
            elsewhere = cdiv.supporter_cast(conn, K, title, other, T, seated=[T])
            check("the redeemed favour bends that ONE motion and no other",
                  after == "against" and elsewhere != "against", f"before={before} after={after} other={elsewhere}")
            check("a spent favour cannot be redeemed twice", not blackmail.redeem_favour(
                conn, K, T, now_min=now + 400_200, title_id=title, motion_key=mkey).get("ok"))
            cdiv.settle_fiscal_ex(conn, K, title, spec, False, "decree", seated=[T])
            check("the motion settling spends the bind", blackmail.bound_vote_of(conn, T, title, spec) is None)

        # ============================================ 10. death and succession purge the ledger
        d_dead = deeds.record(conn, "intimacy", V, partner_ids=[X], facts=["married_other"], minute=t0 - 800)
        deeds.learn(conn, FK, d_dead, "told", t0 - 700, queue=False)
        rd = blackmail.open_demand(conn, FK, V, d_dead, "coin", via="in_person", now_min=now + 500_000, amount=10)
        check("a demand stands before the blackmailer dies", rd.get("ok") and rd["demand"]["status"] == "open", str(rd))
        st = blackmail.load_state(conn)
        st["votes"][f"{V}|title_x|mk"] = {"bm_id": "bm_x", "by": FK, "voter": V, "title_id": "title_x", "motion_key": "mk",
                                          "motion_line": "", "side": "for", "deed_id": d_dead, "day": 1}
        st["silences"][f"{V}|d_s"] = {"bm_id": "bm_x", "by": FK, "silenced": V, "silence_deed_id": "d_s",
                                      "held_deed_id": d_dead, "day": 1}
        st["favours"][f"{V}|{FK}"] = {"bm_id": "bm_x", "debtor": V, "creditor": FK, "deed_id": d_dead, "day": 1}
        st["holds"]["hold_x"] = {"knower": FK, "target": V, "deed_id": d_dead}
        blackmail.save_state(conn, st)
        blackmail.on_character_death(conn, FK)
        st = blackmail.load_state(conn)
        check("an NPC blackmailer's death lapses his open demand",
              rd.get("ok") and st["demands"][rd["demand"]["id"]]["status"] == "lapsed")
        check("...and clears his bound votes, silences, favours owed him and his holds",
              not [1 for v in st["votes"].values() if v["by"] == FK] and not [1 for v in st["silences"].values() if v["by"] == FK]
              and not [1 for v in st["favours"].values() if v["creditor"] == FK] and "hold_x" not in st["holds"], str(st)[:300])
        pid = ph.world_ids(conn)[0]
        d_pl = deeds.record(conn, "intimacy", V, partner_ids=[X], facts=["married_other"], minute=t0 - 600)
        deeds.learn(conn, pid, d_pl, "told", t0 - 500, queue=False)
        rp = blackmail.open_demand(conn, pid, V, d_pl, "coin", via="in_person", now_min=now + 600_000, amount=10)
        check("the lord's own demand stands before he dies", rp.get("ok"), str(rp))
        if rp.get("ok"):
            # a DEPOSED (living) lord keeps his leverage (C8): the succession reset leaves it
            heir_session._drop_blackmail(conn, pid)
            check("a living lord who loses the seat keeps his demands",
                  blackmail.get_demand(conn, rp["demand"]["id"])["status"] != "lapsed")
            # the dead lord's die with him (death_engine marks is_dead before the succession reset)
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": pid})
            heir_session._drop_blackmail(conn, pid)
            check("heir succession lapses the dead lord's demands",
                  blackmail.get_demand(conn, rp["demand"]["id"])["status"] == "lapsed")
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": pid})

        # ============================================ 11. *_unknown witnesses cannot blackmail or expose
        from db import drama_engine as de_unk
        yr_u = int((de_unk.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
        UW, UT = "ch_bmp_unk_w", "ch_bmp_unk_t"
        pg.insert_placeholder_chars(conn, [
            {"char_id": UW, "name": "probe Glimpser", "dob": datetime.date(yr_u - 30, 3, 3), "gender": "Male", "roles": ["Courtier"]},
            {"char_id": UT, "name": "probe Pilferer", "dob": datetime.date(yr_u - 25, 3, 3), "gender": "Male", "roles": ["Courtier"]},
        ])
        _place(conn, UW, cast["A"]); _place(conn, UT, cast["A"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Deceitful']", {"c": UW})
        purse.transfer(conn, None, ("char", UT), 120, "probe_seed"); seeded += 120
        d_unk = deeds.record(conn, "theft", UT, victim_id=pid, fort_id=cast["A"], minute=t0 - 500,
                             origin="opening", facts=["pence:1188"], teach_doers=True)
        u_day = int(blackmail.load_state(conn)["cursor_day"]) + 1
        bad_u, bad_e = [], []
        for idx_u, uvia in enumerate(("told_unknown", "pieced_unknown", "saw_unknown")):
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r", {"c": UW, "d": d_unk})
            deeds.learn(conn, UW, d_unk, uvia, t0 - 400, queue=False, belief="believed")
            if (any(r[2] == d_unk for r in blackmail._knower_candidates(conn, [UW], UT))
                    or any(r[0] == UW and r[2] == d_unk for r in blackmail._knower_candidates(conn, None, UT, kinds_only=True))
                    or any(h["deed_id"] == d_unk for h in blackmail.blackmailable_deeds(conn, UW))
                    or blackmail.blackmailable_deeds(conn, UW, UT, prefetched_rows=[(UW, UT, d_unk, t0 - 500, uvia, "believed")])
                    or blackmail.validate_letter_demand(conn, UW, UT, {"deed_id": d_unk, "demand": "coin", "amount": 10})[0]
                    or blackmail.open_demand(conn, UW, UT, d_unk, "coin", via="in_person", now_min=now + 700_000, amount=10).get("ok")
                    or blackmail.hold_leverage(conn, UW, d_unk, [UT], now + 700_000)
                    or any(s["deed_id"] == d_unk for s in blackmail._silence_candidates(conn, UT, UW, include_prose=False))):
                bad_u.append(uvia)
            blackmail.daily_pass(conn, u_day + idx_u, [])
            kn_now = {r[0] for r in ph.rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id", {"d": d_unk})}
            ex_dir = blackmail._expose(conn, {"id": f"bm_unk_{idx_u}", "from_cid": UW, "to_cid": UT, "deed_id": d_unk}, now + 700_000)
            if (any(r["from_cid"] == UW for r in blackmail.load_state(conn)["demands"].values())
                    or kn_now - {UW, UT} or ex_dir["exposed"] or ex_dir["pressed"]):
                bad_e.append((uvia, sorted(kn_now - {UW, UT}), ex_dir))
        check("*_unknown witness (saw/told/pieced_unknown) is excluded from candidates, blackmailable_deeds, leverage, silence and demands",
              not bad_u, str(bad_u))
        check("*_unknown witness produces 0 blackmail demands and 0 exposures across daily_pass / _expose",
              not bad_e, str(bad_e))
        # Control: upgrading saw_unknown -> saw restores normal blackmail eligibility and fires a demand
        deeds.learn(conn, UW, d_unk, "saw", t0 - 300, queue=False)
        ctrl_pre = (deeds.via_of(conn, UW, d_unk) == "saw"
                    and any(r[2] == d_unk for r in blackmail._knower_candidates(conn, [UW], UT))
                    and any(h["deed_id"] == d_unk and h["target_cid"] == UT for h in blackmail.blackmailable_deeds(conn, UW, UT))
                    and any(s["deed_id"] == d_unk for s in blackmail._silence_candidates(conn, UT, UW, include_prose=False)))
        for j in range(3, 6):
            blackmail.daily_pass(conn, u_day + j, [])
            if any(r["from_cid"] == UW and r["to_cid"] == UT and r["deed_id"] == d_unk for r in blackmail.load_state(conn)["demands"].values()):
                break
        ctrl_dems = [r for r in blackmail.load_state(conn)["demands"].values() if r["from_cid"] == UW and r["to_cid"] == UT and r["deed_id"] == d_unk]
        check("control: upgrading saw_unknown -> saw restores eligibility and fires a daily_pass demand",
              ctrl_pre and bool(ctrl_dems), f"pre={ctrl_pre} via={deeds.via_of(conn, UW, d_unk)} dems={ctrl_dems}")
        check("total world coin: only the seeds were ever added", _total_money(conn) == m0 + seeded,
              f"{m0}+{seeded} vs {_total_money(conn)}")
    finally:
        for c_, d_ in ((conn2, db2), (conn, db)):
            try:
                if c_ is not None:
                    c_.close()
            except Exception:
                pass
            try:
                if d_ is not None:
                    d_.close()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped (cannot run here: {SKIPPED})")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
