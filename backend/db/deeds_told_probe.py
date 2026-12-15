"""
deeds_told_probe.py - PASSING ON KNOWLEDGE OF A DEED (user, 2026-10-19).

The lord can TELL what he knows: face to face (the `tell` chip) and by letter
(`deed_ids` on a sealed letter).

  A. justice_api.tellable_deeds leaves out a blameless record deed (a birth),
     the lord's own deed and (in a talk) a deed every listener knows or did;
     it keeps the rest with a neutral sentence, its doers, and `fresh`.
  B. justice_api.tell teaches every listener who is not a doer and does not
     know it, via 'told'; the doer learns nothing; a stale pick is refused;
     the `tell` chip (main._deed_chips) runs the same door and fixes its
     narration.
  C. A letter with a deed sent to an NPC teaches it on hand delivery and on
     collection, once; a doer learns nothing; a refused deed_id refuses the
     whole letter (400); more than three are refused.
  D. A letter the lord does not write, read by him (stolen, snooped), teaches
     him; one he wrote teaches him nothing new.
  E. The reply snapshot carries `made_known`; the reply prompt's user message
     says so; the Letters book entry carries `made_known`.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe deeds_told_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

import justice_api  # noqa: E402
import post_api  # noqa: E402
from db import deed_catalog  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import post_engine as pe  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731
justice_api.configure(conn)
post_api.configure(conn)


def ids_of(listing):
    return {r["deed_id"] for r in listing}


def knows(cid, did):
    return deeds.via_of(conn, cid, did)


def edge_count(cid, did):
    r = rows("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "RETURN count(r)", {"c": cid, "d": did})
    return int(r[0][0]) if r else 0


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 80")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in people
                 if not je._is_noble(conn, c) and c not in titled]
    if len(commoners) < 10:
        print("SKIP: too few commoners")
        return
    (DOER, VICTIM, L1, L2, L3, WIT, R1, R2, SND, DOER2) = commoners[:10]
    now = mp._today_ord(conn) * 1440 + 600
    t0 = now - 2 * 1440

    # ---- A. what is worth telling ------------------------------------------
    print("\nA. what may be told")
    theft = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0, crime_key="theft",
                         deed_id="dt_theft")
    deeds.learn(conn, pid, theft, "saw", t0, feel=False, queue=False)
    # bf1104c W3: a deed whose people he can name none of is not tellable, so the lord
    # knows the names of the two this probe tells
    from db import name_knowledge as _nk
    for _c in (DOER, VICTIM, DOER2):
        _nk.ensure_knows_name(conn, pid, _c, "probe", 0)
    own = deeds.record(conn, "theft", pid, victim_id=VICTIM, fort_id=fort,
                       county_id=county, minute=t0, crime_key="theft",
                       deed_id="dt_own")
    deeds.learn(conn, pid, own, "saw", t0, feel=False, queue=False)
    rec_kind = next((k for k, s in deed_catalog.CATALOG.items()
                     if s.family in deeds.BLAMELESS_FAMILIES), None)
    rec = deeds.record(conn, rec_kind, DOER2, victim_id="", fort_id=fort,
                       county_id=county, minute=t0, deed_id="dt_record") \
        if rec_kind else None
    if rec:
        deeds.learn(conn, pid, rec, "saw", t0, feel=False, queue=False)
    check("A0 stage: a blameless record deed exists and is blameless",
          bool(rec) and deeds.blameless(deeds.get(conn, rec)), str(rec_kind))
    # crime-flow FR11 N11: the lord counts as knowers only those he can know of (who told him, or
    # whom he told); a knower he never met over it is no knower to him. So these two had it FROM him.
    deeds.learn(conn, WIT, theft, "told", t0, source=pid, feel=False, queue=False)
    deeds.learn(conn, L3, theft, "told", t0, source=pid, feel=False, queue=False)

    listing = justice_api.tellable_deeds(conn, pid)
    got = ids_of(listing)
    # an all-stranger deed (he saw it, but can name neither doer nor victim) is not tellable
    _str = [c for c in people if c not in commoners[:10]
            and c not in (DOER, VICTIM, DOER2) and c != pid][:2]
    if len(_str) == 2:
        for _c in _str:
            conn.execute("MATCH (a:Character {id: $p})-[r:KNOWS_NAME]->"
                         "(b:Character {id: $c}) DELETE r", {"p": pid, "c": _c})
        _sd = deeds.record(conn, "theft", _str[0], victim_id=_str[1], fort_id=fort,
                           county_id=county, minute=t0, crime_key="theft",
                           deed_id="dt_strangers")
        deeds.learn(conn, pid, _sd, "saw", t0, feel=False, queue=False)
        check("A1b a deed of two strangers he cannot name is NOT tellable",
              _sd not in ids_of(justice_api.tellable_deeds(conn, pid)))
        _nk.ensure_knows_name(conn, pid, _str[0], "probe", 0)
        check("A1c ...and is once he can name its doer",
              _sd in ids_of(justice_api.tellable_deeds(conn, pid)))
    row = next((r for r in listing if r["deed_id"] == theft), None)
    check("A1 a deed he saw is tellable", theft in got, str(got))
    check("A2 a blameless record deed is not", rec not in got, str(got))
    # The Word (user, 10-26): the lord is never gated on what he tells -
    # his own deed is his to tell.
    check("A3 his own deed is tellable (The Word)", own in got, str(got))
    check("A4 the row: neutral sentence, doers, matter",
          bool(row) and row["text"] and not row["text"].startswith("You ")
          and DOER in row["doers"] and row["matter"] == "a theft",
          str(row))
    # a talk of listeners who all know it, or did it
    talk_all = justice_api.tellable_deeds(conn, pid, [WIT, L3, DOER])
    check("A5 in a talk where every listener knows it or did it: not listed",
          theft not in ids_of(talk_all), str(ids_of(talk_all)))
    talk = justice_api.tellable_deeds(conn, pid, [WIT, L1, L2, DOER])
    trow = next((r for r in talk if r["deed_id"] == theft), None)
    check("A6 a talk with two who do not know it: fresh == 2",
          bool(trow) and trow["fresh"] == 2, str(trow))
    check("A7 the player is never counted as a listener",
          next((r["fresh"] for r in justice_api.tellable_deeds(
              conn, pid, [pid, L1]) if r["deed_id"] == theft), None) == 1)
    check("A8 only the capped count is returned",
          len(listing) <= justice_api.TELLABLE_CAP)

    # ---- B. the tell door --------------------------------------------------
    print("\nB. the tell verb")
    res = justice_api.tell(conn, pid, theft, [WIT, L1, L2, DOER], now)
    check("B1 tell succeeds", res.get("ok"), str(res))
    check("B2 the listeners who did not know it now do, via 'told'",
          knows(L1, theft) == "told" and knows(L2, theft) == "told",
          f"{knows(L1, theft)!r} {knows(L2, theft)!r}")
    check("B3 the doer learns nothing new (knows it as 'did', not 'told')",
          knows(DOER, theft) != "told", knows(DOER, theft))
    check("B4 the one who already knew keeps her own way of knowing",
          knows(WIT, theft) == "told" and WIT not in res.get("learners", []),
          str(res))
    check("B5 learners = exactly the two new knowers",
          sorted(res.get("learners", [])) == sorted([L1, L2]), str(res))
    check("B6 the doer in the talk is named for the note",
          res.get("doers") == [DOER], str(res))
    again = justice_api.tell(conn, pid, theft, [WIT, L1, L2, DOER], now)
    check("B7 telling it twice is refused (nothing new)", not again.get("ok"),
          str(again))
    check("B8 a deed he does not know is refused",
          not justice_api.tell(conn, pid, "dt_nope", [L3], now).get("ok"))
    check("B9 his own deed may be told (The Word)",
          bool(justice_api.tell(conn, pid, own, [L3], now).get("ok")))
    check("B10 a record deed is refused",
          not rec or not justice_api.tell(conn, pid, rec, [L3], now).get("ok"))

    # the chip (main._deed_chips): fixed narration, one a line
    theft2 = deeds.record(conn, "theft", DOER2, victim_id=VICTIM, fort_id=fort,
                          county_id=county, minute=t0 + 1,
                          crime_key="theft", deed_id="dt_theft2")
    deeds.learn(conn, pid, theft2, "saw", t0 + 1, feel=False, queue=False)
    player = {"id": pid, "name": "the lord"}
    npcs = [{"id": c, "name": c} for c in (L1, L2, L3)]
    saved = set(main.active_parley_members)
    try:
        main.active_parley_members.clear()
        main.active_parley_members.update([pid, L1, L3])
        out = {}
        attempt, command, verdicts = main._deed_chips(
            conn, player, npcs, [{"verb": "tell", "deed_id": theft2},
                                 {"verb": "tell", "deed_id": theft2}],
            "", now, out=out)
        v = [x for x in verdicts if x["verb"] == "tell"]
        check("B11 the chip teaches the listeners and names the deed plainly",
              len(v) == 1 and v[0]["outcome"] == "done"
              and v[0]["line"].startswith("*You tell them what you know: ")
              and "You saw" not in v[0]["line"]
              and knows(L1, theft2) == "told" and knows(L3, theft2) == "told"
              and knows(L2, theft2) == "",
              str(verdicts))
        check("B12 ...and fills the carry data (text, learners)",
              bool(out.get("tell")) and sorted(out["tell"]["learners"])
              == sorted([L1, L3]) and out["tell"]["text"], str(out))
        out2 = {}
        _a, _c, v2 = main._deed_chips(
            conn, player, npcs, [{"verb": "tell", "deed_id": "dt_nope"}],
            "", now, out=out2)
        check("B13 a stale tell chip is refused with a verdict",
              any(x["verb"] == "tell" and x["outcome"] == "impossible"
                  for x in v2) and not out2.get("tell"), str(v2))
    finally:
        main.active_parley_members.clear()
        main.active_parley_members.update(saved)

    # ---- C. by letter ------------------------------------------------------
    print("\nC. a letter that makes a deed known")
    theft3 = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                          county_id=county, minute=t0 + 2,
                          crime_key="theft", deed_id="dt_theft3")
    deeds.learn(conn, pid, theft3, "saw", t0 + 2, feel=False, queue=False)
    lt = post_api.letters_tellable()
    check("C1 /api/letters/tellable lists it", theft3 in ids_of(lt["deeds"]),
          str(ids_of(lt["deeds"])))
    refused = False
    try:
        post_api.send_letter(post_api.SendRequest(
            recipient_cid=R1, body="Mark this well.", deed_ids=["dt_nope"]))
    except Exception as exc:
        refused = getattr(exc, "status_code", 0) == 400 and "make that known" \
            in str(getattr(exc, "detail", ""))
    check("C2 a deed_id he cannot tell refuses the letter (400)", refused)
    refused4 = False
    try:
        post_api.send_letter(post_api.SendRequest(
            recipient_cid=R1, body="Too much.",
            deed_ids=[theft, theft2, theft3, "dt_x"]))
    except Exception as exc:
        refused4 = getattr(exc, "status_code", 0) == 400
    check("C3 more than three are refused", refused4)
    own_refused = False
    try:
        post_api.send_letter(post_api.SendRequest(
            recipient_cid=R1, body="Mine.", deed_ids=[own]))
    except Exception as exc:
        own_refused = getattr(exc, "status_code", 0) == 400
    check("C4 his own deed may go in a letter (The Word)", not own_refused)

    sent = post_api.send_letter(post_api.SendRequest(
        recipient_cid=R1, body="Mark this well.", deed_ids=[theft3]))
    lid1 = sent.get("letter_id")
    l1 = pe.load_letter(conn, lid1) if lid1 else None
    check("C5 the sealed letter stores deed_ids on its blob",
          bool(l1) and l1.get("deed_ids") == [theft3], str(l1))
    check("C6 sealing teaches the recipient nothing yet",
          knows(R1, theft3) == "")
    pe._deliver_hand(conn, l1, now, None)
    check("C7 hand delivery teaches the recipient, via 'letter'",
          knows(R1, theft3) == "letter", knows(R1, theft3))
    pe._made_known_to(conn, pe.load_letter(conn, lid1), R1, now + 5)
    check("C8 a second road teaches nothing twice",
          edge_count(R1, theft3) == 1, str(edge_count(R1, theft3)))

    # collection from a chamber drop
    sent2 = post_api.send_letter(post_api.SendRequest(
        recipient_cid=R2, body="And this.", deed_ids=[theft3]))
    l2 = pe.load_letter(conn, sent2["letter_id"])
    bed = pe._bed_of(conn, R2) or pe.place_of_char(conn, R2)
    check("C9 stage: the chamber drop has a room", bool(bed))
    pe._deliver_room(conn, l2, bed, None)
    l2 = pe.load_letter(conn, sent2["letter_id"])
    check("C10 a letter lying in the chamber teaches nothing yet",
          knows(R2, theft3) == "")
    pe._collect(conn, l2, now)
    check("C11 collecting it teaches the recipient",
          knows(R2, theft3) == "letter", knows(R2, theft3))

    # a doer of the deed learns nothing new from a letter about it
    sent3 = post_api.send_letter(post_api.SendRequest(
        recipient_cid=DOER, body="I know what you did.", deed_ids=[theft3]))
    l3 = pe.load_letter(conn, sent3["letter_id"])
    pe._deliver_hand(conn, l3, now, None)
    check("C12 the doer does not 'learn' it from the letter",
          knows(DOER, theft3) != "letter", knows(DOER, theft3))

    # ---- D. whoever reads it learns ------------------------------------------
    print("\nD. a stolen letter teaches its reader")
    theft4 = deeds.record(conn, "theft", DOER2, victim_id=VICTIM, fort_id=fort,
                          county_id=county, minute=t0 + 3,
                          crime_key="theft", deed_id="dt_theft4")
    deeds.learn(conn, SND, theft4, "saw", t0 + 3, feel=False, queue=False)
    stolen = pe.create_letter(conn, SND, R1, "Tell no one.", origin="idle")
    if not stolen:
        stolen = pe.create_letter(conn, SND, R1, "Tell no one.",
                                  origin="player")
    sl = pe.load_letter(conn, stolen)
    sl["deed_ids"] = [theft4]
    pe.save_letter(conn, sl)
    pe._give_item(conn, stolen, pid)
    check("D0 stage: the lord does not know it", knows(pid, theft4) == "")
    rd = post_api.read_letter(stolen)
    if rd.get("refused"):
        print("SKIP D: the room is too dark to read in this world")
    else:
        check("D1 reading a stolen letter teaches the lord, via 'letter'",
              knows(pid, theft4) == "letter", knows(pid, theft4))
    # his own letter teaches him nothing new
    mine = pe.load_letter(conn, lid1)
    pe._give_item(conn, lid1, pid)
    before = knows(pid, theft3)
    try:
        post_api.read_letter(lid1)
    except Exception as exc:
        print(f"[probe] reading his own letter: {exc}")
    check("D2 his own letter leaves what he knew as it was",
          knows(pid, theft3) == before and edge_count(pid, theft3) == 1,
          f"{before!r} -> {knows(pid, theft3)!r}")

    # ---- E. the answer knows; the book shows --------------------------------
    print("\nE. the reply and the book")
    lr = pe.load_letter(conn, lid1)
    snap = pe._reply_snapshot(conn, lr)
    check("E1 the reply snapshot carries made_known (a neutral sentence)",
          isinstance(snap.get("made_known"), list)
          and len(snap["made_known"]) == 1
          and not snap["made_known"][0].startswith("You "),
          str(snap.get("made_known")))
    plain = pe._reply_snapshot(conn, pe.load_letter(conn, stolen))
    check("E2 a letter with no deeds carries an empty list",
          pe._reply_snapshot(conn, dict(lr, deed_ids=[])).get("made_known")
          == [])
    seen = {}

    class _Msg:
        content = '{"no_reply": true}'

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    class _Completions:
        @staticmethod
        def create(**kw):
            seen.update(kw)
            return _Resp()

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    pe._llm_reply(_Client(), snap)
    user = next((m["content"] for m in seen.get("messages", [])
                 if m["role"] == "user"), "")
    check("E3 the reply prompt's user message says what the letter makes known",
          " Their letter also makes known to you: " in user
          and snap["made_known"][0] in user, user[-200:])
    seen.clear()
    pe._llm_reply(_Client(), dict(snap, made_known=[]))
    user2 = next((m["content"] for m in seen.get("messages", [])
                  if m["role"] == "user"), "")
    check("E4 ...and says nothing of it when there is none",
          "makes known" not in user2)
    import statecraft_api
    book = statecraft_api.build_letters_book(conn)
    ents = [e for th in book.get("threads", []) for e in th["letters"]
            if e["id"] == lid1]
    check("E5 the Letters book entry carries made_known",
          bool(ents) and len(ents[0].get("made_known") or []) == 1,
          str(ents))
    plain_ents = [e for th in book.get("threads", []) for e in th["letters"]
                  if e["id"] != lid1 and "made_known" in e]
    check("E6 letters with no deeds carry no made_known key",
          all(pe.load_letter(conn, e["id"]).get("deed_ids")
              for e in plain_ents))


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the probe ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
