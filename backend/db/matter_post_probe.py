"""
matter_post_probe.py - a matter answered BY LETTER (bug inbox 11-04, bf1104 WP-A; db/matter_post.py).

The user: answering a matter from the Matters window must not change the world instantly and
invisibly - the answer goes in a letter to the matter's person and takes effect when it ARRIVES.

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe matter_post_probe

  A  a petition by letter keeps its matter id on the letter (the Letters window can answer it)
  B  the Matters window's grant on a petitioner who is not in the room is refused 'by_letter'
     with the petitioner as letter_to and a plain prefill line - and NOTHING happened
  C  sealed in a letter (POST /api/letter/send `matters`, an empty page allowed): the petition
     still stands, the card is on_road with every verb disabled, the regard is unmoved
  D  answering twice is refused: a second letter, the book's own verb, the parley chip
  E  the petition does not lapse while the answer rides (petitions.daily)
  F  the letter reaches the petitioner (post_engine._deliver_hand): the grant lands then - the
     petition is gone, his regard rose, the letter marks the answer landed
  G  a letter RETURNED puts its answer back on the docket (verbs live again, petition stands)
  H  a self-dispatching kind (a blackmail demand, refused): acts at once, the lord's words ride
     in its own reply letter, no second letter is minted
  I  an addressee in the lord's room: the grant acts at once (face to face)
  J  GET /api/letters/matters_for/{cid} lists the open matter for its addressee only
  K  an answer that reaches its soul and does NOT land leaves the lord a word on the open
     matter (answer_failed: who, why, when), bounded to 14 days, cleared by answering again
  L  a letter carrying answers that is purloined, or whose addressee died, puts them back on
     the docket (the take hook's function; _collect turns the letter round)
  M  a letter carrying answers with a blank page queues no reply; the reply is told what was
     decided (made_known)
  N  the docket's count leaves out a matter whose answer is on the road
"""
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def opinion(conn, a, b):
    r = rows(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                   "RETURN r.score", {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def main_():
    import main as m
    import post_api
    from fastapi import HTTPException
    from db import matters, matter_post, petitions, post_engine as pe, bearer
    from db import deeds, blackmail

    conn = m.conn
    pid = matters.player_id(conn)
    if not pid:
        check("0.1 a lord to answer", False)
        return _end()
    # the probe's pen: no dark room, no drunken hand (the editor is the needs epic's)
    post_api._too_dark = lambda _pid: False
    try:
        import line_editor
        line_editor.edit_if_needed = lambda *a, **k: {"changed": False, "line": ""}
    except Exception:
        pass
    locs = m.character_locations
    here = matter_post._room_of(conn, pid, locs)
    if not here:
        r = rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id "
                       "ORDER BY l.id LIMIT 1", {"p": pid})
        here = r[0][0] if r else ""
        if here:
            locs[pid] = here
    check("0.1 the lord stands somewhere", bool(here), str(here))
    if not here:
        return _end()
    today = matters._today(conn)
    now = today * 1440 + 600

    # the cast: living adults with a place, NOT in the lord's room
    cand = [r[0] for r in rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id <> $p "
              "AND coalesce(c.is_dead, false) = false AND coalesce(c.council_of, '') = '' "
              "RETURN DISTINCT c.id ORDER BY c.id", {"p": pid})]
    cast = []
    for c in cand:
        if matter_post._room_of(conn, c, locs) == here:
            continue
        try:
            if not pe.place_of_char(conn, c):
                continue
            if blackmail._is_minor_or_unknown(conn, c):
                continue            # an adult of known age (a blackmailer must be one)
        except Exception:
            continue
        cast.append(c)
        if len(cast) >= 5:
            break
    check("0.2 five grown souls away from the lord", len(cast) >= 5, str(len(cast)))
    if len(cast) < 5:
        return _end()
    X, Y, Z, K, W = cast
    # This probe is about letters carrying answers, not who may ask: its cast are
    # souls of the keep, and bf1104c's still_valid lapses an advancement from a
    # soul already of the household - stubbed as petitions_probe does.
    petitions._already_of_household = lambda *a, **k: False
    ms = matters.load_matters_state(conn)
    ms["petitions"] = []
    ms.pop("matter_post", None)
    matters.save_matters_state(conn, ms)
    matters.bump_epoch()

    def card(mid, light=True):
        return next((x for x in matters.build(conn, pid, write=False, light=light)[0]
                     if x["id"] == mid), None)

    # ================================================================ A
    print("\n--- A: the petition's letter keeps its matter ---")
    P = petitions.open_petition(conn, "advancement", X, today, check=False)
    check("A.1 a petition opened", bool(P), str(P))
    if not P:
        return _end()
    lid_in = P.get("letter") or ""
    lt_in = pe.load_letter(conn, lid_in) if lid_in else None
    check("A.2 it came as the petitioner's letter, carrying its matter id",
          bool(lt_in) and P["id"] in (lt_in.get("matter_ids") or []),
          str((lt_in or {}).get("matter_ids")))
    bearer.release_letter(conn, lid_in)            # the lord has read it
    lt_in = pe.load_letter(conn, lid_in) if lid_in else None
    check("A.3 reading it (the hold released) keeps the ids",
          bool(lt_in) and P["id"] in (lt_in.get("matter_ids") or []))
    lm = matter_post.matters_on_letter(conn, pid, lt_in or {})
    check("A.4 the letter's view offers the open matter with its letter_to",
          len(lm) == 1 and lm[0]["id"] == P["id"] and (lm[0].get("letter_to") or {}).get("cid") == X,
          str(lm)[:300])

    # ================================================================ B
    print("\n--- B: the book refuses to act unseen ---")
    op0 = opinion(conn, X, pid)
    r = matters.act(conn, None, P["id"], "grant", {}, by_letter=True)
    check("B.1 a grant from the book comes back by_letter",
          r.get("ok") is False and r.get("reason") == "by_letter", str(r))
    check("B.2 letter_to names the petitioner", (r.get("letter_to") or {}).get("cid") == X, str(r))
    check("B.3 a plain prefill line in the lord's own voice", bool(r.get("prefill")), str(r))
    check("B.4 nothing happened: the petition stands", petitions.petition_by_id(conn, P["id"]) is not None)
    check("B.5 nothing happened: his regard is unmoved", opinion(conn, X, pid) == op0)
    c = card(P["id"], light=False)
    check("B.6 the card says who a decision must reach (letter_to)",
          bool(c) and (c.get("letter_to") or {}).get("cid") == X and not c.get("on_road"), str(c and c.get("letter_to")))

    # ================================================================ C
    print("\n--- C: sealed in a letter ---")
    from post_api import SendRequest
    n_before = len([l for l in pe.all_letters(conn) if l.get("sender_cid") == pid])
    res = post_api.send_letter(SendRequest(recipient_cid=X, body="",
                                           matters=[{"matter_id": P["id"], "verb": "grant"}]))
    lid = res.get("letter_id") or ""
    letter = pe.load_letter(conn, lid) if lid else None
    check("C.1 the letter sealed (an empty page: the plain line stands for it)",
          res.get("status") == "ok" and bool(letter) and bool((letter or {}).get("body")), str(res)[:300])
    check("C.2 the letter carries the answer",
          bool(letter) and [a.get("matter_id") for a in letter.get("matter_answers") or []] == [P["id"]])
    check("C.3 the petition still stands under the rider", petitions.petition_by_id(conn, P["id"]) is not None)
    check("C.4 his regard is unmoved", opinion(conn, X, pid) == op0)
    c = card(P["id"])
    check("C.5 the card is on the road, every verb disabled with why",
          bool(c) and bool(c.get("on_road")) and all(not v["enabled"] for v in c["verbs"])
          and all(v["why_not"] for v in c["verbs"]), str(c and c.get("on_road")))
    _lst = matters.build(conn, pid, write=False, light=True)[0]
    _sm = matters._summarise(_lst, today)
    _waiting = [x for x in _lst if x["kind"] != "sentence" and not x["tabled"]
                and not (x.get("deferred_until") or 0) > today and not x.get("on_road")]
    check("N.1 the docket count leaves out the matter whose answer rides",
          _sm["count"] == len(_waiting) and any(x["id"] == P["id"] and x.get("on_road") for x in _lst),
          f"{_sm['count']} vs {len(_waiting)}")
    check("C.6 the record names the letter",
          (matter_post.records(conn).get(P["id"]) or {}).get("letter_id") == lid)
    check("C.7 exactly one letter minted",
          len([l for l in pe.all_letters(conn) if l.get("sender_cid") == pid]) == n_before + 1)

    # ================================================================ D
    print("\n--- D: no second answer while it rides ---")
    try:
        post_api.send_letter(SendRequest(recipient_cid=X, body="Again.",
                                         matters=[{"matter_id": P["id"], "verb": "refuse"}]))
        second = "sealed"
    except HTTPException as exc:
        second = f"refused: {exc.detail}"
    check("D.1 a second letter answering it is refused", second.startswith("refused"), second)
    r2 = matters.act(conn, None, P["id"], "refuse", {})
    check("D.2 the book's own verb is refused", r2.get("ok") is False, str(r2))
    rc = matters.resolve_chip(conn, pid, X, P["id"], "refuse")
    check("D.3 the parley chip is refused", rc.get("ok") is False, str(rc))
    check("D.4 still the petition stands", petitions.petition_by_id(conn, P["id"]) is not None)

    # ================================================================ E
    print("\n--- E: no lapse under the rider ---")
    ms = matters.load_matters_state(conn)
    for p in ms.get("petitions") or []:
        if p.get("id") == P["id"]:
            p["asked_day"] = today - petitions.PETITION_LAPSE_DAYS - 5
    matters.save_matters_state(conn, ms)
    try:
        from db import needs
        needs.SPAN_SUSPEND = False
    except Exception:
        pass
    petitions.daily(conn, today)
    check("E.1 a petition past its lapse day still stands while its answer rides",
          petitions.petition_by_id(conn, P["id"]) is not None)
    check("E.2 nor did he think less of the lord for it", opinion(conn, X, pid) == op0)

    # ================================================================ F
    print("\n--- F: the letter lands ---")
    letter = pe.load_letter(conn, lid)
    pe._deliver_hand(conn, letter, now + 60, [], to_player=False)
    check("F.1 the grant landed: the petition is gone", petitions.petition_by_id(conn, P["id"]) is None)
    check("F.2 his regard rose as a grant's does", opinion(conn, X, pid) > op0,
          f"{op0} -> {opinion(conn, X, pid)}")
    check("F.3 the record is dropped", P["id"] not in matter_post.records(conn))
    lt = pe.load_letter(conn, lid) or {}
    check("F.4 the letter marks the answer landed",
          any(a.get("landed") is True for a in lt.get("matter_answers") or []), str(lt.get("matter_answers")))

    # ================================================================ G
    print("\n--- G: a letter turned back ---")
    Q = petitions.open_petition(conn, "advancement", Y, today, check=False)
    check("G.0 a second petition opened", bool(Q))
    if Q:
        bearer.release_letter(conn, Q.get("letter") or "")
        resq = post_api.send_letter(SendRequest(recipient_cid=Y, body="I refuse you.",
                                                matters=[{"matter_id": Q["id"], "verb": "refuse"}]))
        lq = pe.load_letter(conn, resq.get("letter_id") or "")
        check("G.1 sealed and on the road", bool(lq) and bool((card(Q["id"]) or {}).get("on_road")))
        pe._return_to_sender(conn, lq)
        cq = card(Q["id"])
        check("G.2 returned: the answer is back on the docket, verbs live",
              bool(cq) and not cq.get("on_road") and any(v["enabled"] for v in cq["verbs"]),
              str(cq and cq.get("on_road")))
        check("G.3 the petition still stands", petitions.petition_by_id(conn, Q["id"]) is not None)
        check("G.4 the record is gone", Q["id"] not in matter_post.records(conn))
        # a returned letter reaching anyone lands nothing
        pe._made_known_to(conn, pe.load_letter(conn, lq["id"]), Y, now + 90)
        check("G.5 a returned letter lands nothing", petitions.petition_by_id(conn, Q["id"]) is not None)

    # ================================================================ H
    print("\n--- H: a self-dispatching kind (blackmail, refused) ---")
    did = deeds.record(conn, "intimacy", pid, partner_ids=[W], facts=["married_other"], minute=now - 5000)
    deeds.learn(conn, K, did, "told", now - 4000, queue=False)
    bm = blackmail.open_demand(conn, K, pid, did, "coin", via="letter", now_min=now, amount=10,
                               status="open")
    if not bm.get("ok"):
        print(f"[probe] the lord's age is {deeds.age_now(conn, pid)}; held: "
              f"{blackmail.blackmailable_deeds(conn, K, pid)}; secret: "
              f"{deeds.is_secret(conn, deeds.get(conn, did))}")
        check("H.0 a blackmail demand by letter stands", False, str(bm))
    else:
        bmid = bm["demand"]["id"]
        mid = bm["demand"].get("matter_id") or next(
            (x["id"] for x in matters.build(conn, pid, write=False, light=True)[0]
             if x.get("source") == "blackmail" and (x.get("ref") or {}).get("bm_id") == bmid), "")
        check("H.0 the demand is on the docket", bool(mid))
        g = matters.act(conn, None, mid, "refuse", {}, by_letter=True)
        check("H.1 the book hands it to the composer (by_letter, route self)",
              g.get("reason") == "by_letter" and g.get("route") == "self"
              and (g.get("letter_to") or {}).get("cid") == K, str(g))
        before = {l["id"] for l in pe.all_letters(conn) if l.get("sender_cid") == pid}
        resb = post_api.send_letter(SendRequest(recipient_cid=K, body="You will have nothing of me.",
                                                matters=[{"matter_id": mid, "verb": "refuse"}]))
        after = [l for l in pe.all_letters(conn) if l.get("sender_cid") == pid and l["id"] not in before]
        rec = blackmail.get_demand(conn, bmid) or {}
        check("H.2 it acted at once: the reply is on the road", rec.get("status") == "reply_in_flight", str(rec.get("status")))
        check("H.3 exactly one letter: the demand's own reply, no second ordinary letter",
              len(after) == 1 and after[0].get("blackmail_reply") == bmid and not resb.get("letter_id"),
              str([(l["id"], l.get("blackmail_reply")) for l in after]) + " " + str(resb.get("letter_id")))
        check("H.4 the lord's words ride in it",
              bool(after) and "You will have nothing of me." in (after[0].get("body") or ""),
              str(after and after[0].get("body"))[:300])
        check("H.5 no deferred record was kept", mid not in matter_post.records(conn))

    # ================================================================ I
    print("\n--- I: face to face ---")
    R = petitions.open_petition(conn, "advancement", Z, today, check=False)
    check("I.0 a third petition opened", bool(R))
    if R:
        old = locs.get(Z)
        locs[Z] = here
        opz = opinion(conn, Z, pid)
        ri = matters.act(conn, None, R["id"], "grant", {}, by_letter=True)
        check("I.1 the petitioner in the lord's room: the grant acts at once",
              ri.get("ok") is True and petitions.petition_by_id(conn, R["id"]) is None, str(ri))
        check("I.2 and his regard rose now", opinion(conn, Z, pid) > opz)
        if old is None:
            locs.pop(Z, None)
        else:
            locs[Z] = old

    # ================================================================ J
    print("\n--- J: the composer's matters to answer ---")
    if Q:
        lst = post_api.letters_matters_for(Y).get("matters") or []
        check("J.1 the open matter is offered for its addressee",
              any(x["id"] == Q["id"] for x in lst), str([x["id"] for x in lst]))
        lst_x = post_api.letters_matters_for(X).get("matters") or []
        check("J.2 and not for another soul", not any(x["id"] == Q["id"] for x in lst_x))
    # ================================================================ K
    print("\n--- K: an answer that does not land says so ---")
    T = petitions.open_petition(conn, "advancement", W, today, check=False)
    check("K.0 a petition for the failing answer", bool(T))
    if T:
        bearer.release_letter(conn, T.get("letter") or "")
        rk = post_api.send_letter(SendRequest(recipient_cid=W, body="Granted.",
                                              matters=[{"matter_id": T["id"], "verb": "grant"}]))
        lk = pe.load_letter(conn, rk.get("letter_id") or "")
        check("K.1 sealed and on the road", bool(lk) and bool((card(T["id"]) or {}).get("on_road")))
        real_act = matters.act

        def _refusing(conn_, pid_, mid_, verb_, args_=None, *a, **k):
            if mid_ == T["id"]:
                return {"ok": False, "reason": "The coffers are bare.", "lines": []}
            return real_act(conn_, pid_, mid_, verb_, args_, *a, **k)
        matters.act = _refusing
        try:
            pe._deliver_hand(conn, pe.load_letter(conn, lk["id"]), now + 120, [], to_player=False)
        finally:
            matters.act = real_act
        ck = card(T["id"], light=False)
        af = (ck or {}).get("answer_failed") or {}
        check("K.2 the matter is back on the docket, not on the road",
              bool(ck) and not ck.get("on_road") and any(v["enabled"] for v in ck["verbs"]))
        check("K.3 it says who it was sent to and why it failed",
              bool(af.get("to_name")) and af.get("reason") == "The coffers are bare."
              and af.get("day") == today, str(af))
        fl = matter_post.failures(conn)
        fl[T["id"]]["day"] = today - matter_post.FAILED_DAYS - 3
        matter_post._save_failures(conn, fl)
        check("K.4 a failure older than its days no longer shows",
              (card(T["id"]) or {}).get("answer_failed") is None)
        fl[T["id"]]["day"] = today
        matter_post._save_failures(conn, fl)
        rk2 = post_api.send_letter(SendRequest(recipient_cid=W, body="Refused.",
                                               matters=[{"matter_id": T["id"], "verb": "refuse"}]))
        check("K.5 answering again clears the old failure",
              T["id"] not in matter_post.failures(conn) and bool(rk2.get("letter_id")))
        check("K.6 the card on the road carries no failure",
              (card(T["id"]) or {}).get("answer_failed") is None)

    # ================================================================ L
    print("\n--- L: purloined, or the addressee dead ---")
    U = Q if (Q and petitions.petition_by_id(conn, Q["id"])) else \
        petitions.open_petition(conn, "advancement", Y, today, check=False)
    check("L.0 a petition to answer", bool(U))
    if U:
        bearer.release_letter(conn, U.get("letter") or "")
        rl = post_api.send_letter(SendRequest(recipient_cid=Y, body="No.",
                                              matters=[{"matter_id": U["id"], "verb": "refuse"}]))
        ll = pe.load_letter(conn, rl.get("letter_id") or "")
        check("L.1 sealed and riding", bool(ll) and U["id"] in matter_post.records(conn))
        if ll:
            pe.set_state(conn, ll, "purloined", drop_room="")
            matter_post.on_letter_lost(conn, pe.load_letter(conn, ll["id"]), "purloined")
            check("L.2 taken off the furniture: the record is dropped at once",
                  U["id"] not in matter_post.records(conn))
            check("L.3 the matter is back on the docket",
                  not (card(U["id"]) or {}).get("on_road")
                  and petitions.petition_by_id(conn, U["id"]) is not None)
    V = petitions.open_petition(conn, "advancement", Z, today, check=False)
    check("L.4a a petition for the dead addressee", bool(V))
    if V:
        bearer.release_letter(conn, V.get("letter") or "")
        rv = post_api.send_letter(SendRequest(recipient_cid=Z, body="Never.",
                                              matters=[{"matter_id": V["id"], "verb": "refuse"}]))
        lv = pe.load_letter(conn, rv.get("letter_id") or "")
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": lv["id"]})
        conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) CREATE (i)-[:ITEM_AT]->(l)",
                     {"i": lv["id"], "l": here})
        lv["drop_room"] = here
        pe.set_state(conn, lv, "delivered_room")
        real_dead = pe._is_dead
        pe._is_dead = lambda c_, cid_: True if cid_ == Z else real_dead(c_, cid_)
        try:
            pe._collect(conn, pe.load_letter(conn, lv["id"]), now + 200)
        finally:
            pe._is_dead = real_dead
        lv2 = pe.load_letter(conn, lv["id"]) or {}
        check("L.4 a dead addressee: the letter turned round, nothing settled on the corpse",
              bool(lv2.get("returned")) and petitions.petition_by_id(conn, V["id"]) is not None
              and V["id"] not in matter_post.records(conn), str(lv2.get("state")))

    # ================================================================ M
    print("\n--- M: no reply to a blank page; the reply knows what was decided ---")
    lt_m = pe.load_letter(conn, lid) or {}
    lt_m["state"], lt_m["body"] = "collected", ""
    pe.save_letter(conn, lt_m)
    check("M.1 a blank page carrying answers draws no reply",
          X not in pe.souls_with_unanswered_mail(conn))
    lt_m["body"] = "I have decided."
    pe.save_letter(conn, lt_m)
    check("M.2 the same letter with words on it does", X in pe.souls_with_unanswered_mail(conn))
    mk = pe._reply_snapshot(conn, pe.load_letter(conn, lid))["made_known"]
    check("M.3 the reply is told what was decided", any("grant" in x for x in mk), str(mk))
    lt_m["state"] = "read"
    pe.save_letter(conn, lt_m)

    # ================================================================ Z
    # bf1104d (user 11-04): the chair's minutes carry the advised motions; a letter's
    # view keeps the council's own verbs (seal / refuse), which never travel.
    print("\n--- Z: council advice on a minutes letter ---")
    _real_mt = matter_post._mt

    class _FakeMt:
        @staticmethod
        def build(*a, **k):
            return ([{"id": "z_rec", "line": "the steward's wish", "kind": "works",
                      "source": "statecraft", "council_rec": {"verdict": "carried"},
                      "verbs": [{"id": "seal", "enabled": True}, {"id": "rec_refuse", "enabled": True},
                                {"id": "defer", "enabled": True}]}], None)
    class _FakeMt2:
        @staticmethod
        def build(*a, **k):
            return ([
                # advice overlaying a card of another source: found by its advice key
                {"id": "fiscal:z1", "line": "the works", "kind": "works", "source": "statecraft",
                 "ref": {"rec_key": "rk1"}, "council_rec": {"verdict": "carried"},
                 "verbs": [{"id": "seal", "enabled": True}, {"id": "rec_refuse", "enabled": True},
                           {"id": "defer", "enabled": True}]},
                # advice already refused: the card has its own verbs back - not the minutes'
                {"id": "petition:z2", "line": "a petition", "kind": "petition", "source": "statecraft",
                 "ref": {"rec_key": "rk2"},
                 "verbs": [{"id": "grant", "enabled": True}, {"id": "refuse", "enabled": True}]},
            ], None)
    matter_post._mt = lambda: _FakeMt
    try:
        zl = matter_post.matters_on_letter(conn, pid, {"matter_ids": ["z_rec"]})
        matter_post._mt = lambda: _FakeMt2
        zm = matter_post.matters_on_letter(conn, pid, {"matter_ids": ["council:rk1", "council:rk2"],
                                                       "form": {"kind": "minutes"}})
    finally:
        matter_post._mt = _real_mt
    zv = [v["id"] for v in (zl[0]["verbs"] if zl else [])]
    check("Z.1 the minutes' motion keeps seal and refuse, not the housekeeping",
          zv == ["seal", "rec_refuse"], str(zl)[:300])
    check("Z.2 the minutes find advice by its key, and offer only the council's verbs",
          [(m["id"], [v["id"] for v in m["verbs"]]) for m in zm] == [("fiscal:z1", ["seal", "rec_refuse"])],
          str(zm)[:300])

    # ================================================================ R
    print("\n--- R: council_rec delivery, page carriage & face-to-face ---")
    from db import council_engine as ce, council_recs as cr, errand_engine as ee, finance_engine as fe, officer_missions as om
    ce.ensure_council(conn, pid)
    tid = matters.council_title_id(conn, pid)
    stew, chair = om.seat_holder(conn, pid, "steward") or "", om.seat_holder(conn, pid, "chancellor") or ""
    if not tid or not stew or stew == pid:
        check("R.0 council title and steward for delivery test", False, f"tid={tid} stew={stew}")
        return _end()
    fort_p = pe.place_of_char(conn, pid)
    other_r = [r[0] for r in rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
                                        "WHERE r.id <> $h RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort_p, "h": here})] if fort_p else []
    away_room = other_r[0] if other_r else (pe.place_of_char(conn, X) or "away_room")
    saved_locs = {c: locs.get(c) for c in (stew, chair) if c}
    locs[stew] = away_room
    if chair and chair != pid:
        locs[chair] = away_room
    try:
        def _mk_rec(key, verdict="carried", mo=None):
            cr.add(conn, tid, {"key": key, "matter_id": "", "verdict": verdict,
                               "motion": mo or {"kind": "set_tax", "args": {"rate": "customary"}, "line": f"motion {key}"},
                               "votes": {stew: "for"}, "reasons": {}, "seated": [stew], "mover_id": stew,
                               "chair_id": chair, "officer_cid": stew, "sat_abs": now, "by": "mechanical", "delivered": True})
        def _act_with_page(mid, verb, fn):
            _real = ee.page_for_order
            ee.page_for_order = fn
            try: return matters.act(conn, pid, mid, verb, {}, by_letter=True)
            finally: ee.page_for_order = _real
        cur_tax = (fe._load_state(conn).get("tax_next") or {}).get(tid)
        want_tax = "harsh" if cur_tax != "harsh" else "light"
        _mk_rec("r_tax", "carried", {"kind": "set_tax", "args": {"rate": want_tax}, "line": "set the tax"})
        rr = _act_with_page("council:r_tax", "seal", lambda _c: (None, "your page is abed"))
        check("R.1 direct-source council_rec alone (no page) returns by_letter",
              rr.get("ok") is False and rr.get("reason") == "by_letter"
              and (rr.get("letter_to") or {}).get("cid") == stew and bool(rr.get("prefill"))
              and (cr.get(conn, tid, "r_tax") or {}).get("status") == "pending", str(rr))
        sr = post_api.send_letter(SendRequest(recipient_cid=stew, body="",
                                              matters=[{"matter_id": "council:r_tax", "verb": "seal"}]))
        slid, rc_card = sr.get("letter_id") or "", card("council:r_tax")
        check("R.2 sealed in letter: on_road set, verbs disabled, still pending",
              bool(slid) and bool((rc_card or {}).get("on_road"))
              and all(not v["enabled"] for v in (rc_card or {}).get("verbs") or [])
              and (cr.get(conn, tid, "r_tax") or {}).get("status") == "pending", str(rc_card))
        pe._deliver_hand(conn, pe.load_letter(conn, slid), now + 30, [], to_player=False)
        tax_now = (fe._load_state(conn).get("tax_next") or {}).get(tid)
        check("R.3 letter delivered: council_rec sealed and motion applied",
              (cr.get(conn, tid, "r_tax") or {}).get("status") == "sealed" and tax_now == want_tax, str(tax_now))
        _mk_rec("r_ret", "rejected")
        sr2 = post_api.send_letter(SendRequest(recipient_cid=stew, body="Overruled.",
                                               matters=[{"matter_id": "council:r_ret", "verb": "overrule"}]))
        pe._return_to_sender(conn, pe.load_letter(conn, sr2.get("letter_id") or ""))
        c_ret = card("council:r_ret")
        check("R.4 returned letter restores council_rec card and pending status",
              bool(c_ret) and not c_ret.get("on_road") and any(v["enabled"] for v in c_ret["verbs"])
              and (cr.get(conn, tid, "r_ret") or {}).get("status") == "pending", str(c_ret))
        ee.configure(conn)
        _fake_cc = ({"pid": pid, "page": "pg", "fort": fort_p, "locations": locs, "roster": [],
                     "rmap": {stew: {"cid": stew, "name": "Steward"}, "pg": {"cid": "pg", "name": "Page"}},
                     "now_min": now, "principal_name": "Lord"}, "")
        _pfn = (lambda _c: _fake_cc) if ee.page_for_order(stew)[0] is None else ee.page_for_order
        rp = _act_with_page("council:r_ret", "overrule", _pfn)
        rec_p, c_pg = matter_post.records(conn).get("council:r_ret") or {}, card("council:r_ret")
        check("R.5 same-keep page carriage: by_page, page: record, card wording",
              rp.get("ok") is True and rp.get("route") == "by_page"
              and str(rec_p.get("letter_id") or "").startswith(matter_post.PAGE_LID)
              and "page is carrying" in (((c_pg or {}).get("verbs") or [{}])[0].get("why_not") or "")
              and (cr.get(conn, tid, "r_ret") or {}).get("status") == "pending", str(rp))
        eid = str(rec_p.get("letter_id") or "")[len(matter_post.PAGE_LID):]
        matter_post.page_matter_arrived(conn, ee._errands.get(eid) or {"id": eid, "principal": pid, "target": stew,
                                        "matter": {"matter_id": "council:r_ret", "verb": "overrule", "choice": ""}}, now + 45)
        check("R.6 page_matter_arrived resolves council_rec and drops record",
              (cr.get(conn, tid, "r_ret") or {}).get("status") == "sealed" and "council:r_ret" not in matter_post.records(conn))
        _mk_rec("r_fail", "carried")
        _act_with_page("council:r_fail", "seal", lambda _c: _fake_cc)
        feid = str((matter_post.records(conn).get("council:r_fail") or {}).get("letter_id") or "")[len(matter_post.PAGE_LID):]
        matter_post.page_matter_failed(conn, {"id": feid, "principal": pid, "target": stew,
                                              "matter": {"matter_id": "council:r_fail"}}, "The page could not find them.")
        check("R.7 page_matter_failed drops record and marks answer_failed",
              "council:r_fail" not in matter_post.records(conn) and bool((card("council:r_fail", light=False) or {}).get("answer_failed")))
        _mk_rec("r_face", "carried")
        locs[chair if (chair and chair != pid) else stew] = here
        rf = matters.act(conn, pid, "council:r_face", "seal", {}, by_letter=True)
        check("R.8 face-to-face with rec_soul acts immediately",
              rf.get("ok") is True and rf.get("route") != "by_page"
              and (cr.get(conn, tid, "r_face") or {}).get("status") == "sealed", str(rf))
    finally:
        for c, v in saved_locs.items():
            if v is None: locs.pop(c, None)
            else: locs[c] = v

    return _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
