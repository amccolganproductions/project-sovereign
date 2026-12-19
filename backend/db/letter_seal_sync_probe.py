"""letter_seal_sync_probe.py — Regression probe for Bug 3a (sealed/visible desync)."""
import json, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu
from db import diplomacy as dp, needs, post_engine as pe, span_engine as se, world_paths

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  ({detail})")

def rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out

def item_name(conn, lid):
    r = rows(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.name ORDER BY i.id LIMIT 1", {"id": lid})
    return r[0][0] if r else ""


def run(conn):
    import post_api, statecraft_api, tick_engine
    pid = dp.player_id(conn)
    seat = pe.place_of_char(conn, pid) if pid else ""
    desk = (pe.desk_room_of(conn, pid) or pe._bed_of(conn, pid)) if pid else ""
    r_far = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                       "RETURN c.id, t.id ORDER BY c.id LIMIT 1", {"p": pid}) if pid else []
    check("fixture: player, seat, desk, and titled correspondent", bool(pid and seat and desk and r_far))
    if not (pid and seat and desk and r_far):
        return
    far, far_tid = r_far[0][0], r_far[0][1]
    trow = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = trow[0][0].toordinal() if trow and trow[0][0] else 730000
    now = pe._now_abs(conn)
    locs = {pid: desk}
    tick_engine.configure(conn, None, lambda: locs)
    post_api.configure(conn, lambda c: locs.get(c))
    statecraft_api.configure(conn)

    # A: Same-place urgent summons delivered STILL SEALED during span; wake leaks nothing
    print("A. span same-place urgent summons stays sealed & un-leaked")
    wid, iid = "war_seal_sync_probe", dp.SUMMONS_PREFIX + "war_seal_sync_probe"
    sl = pe.create_letter(conn, far, pid, "The banners of ProbeDuchy are called to muster; 21 days remain to answer.",
                          intent="summons", signed=True, origin="instrument", from_place=seat)
    lt_s = pe.load_letter(conn, sl)
    lt_s.update({"urgent": True, "to_place": seat, "from_place": seat,
                 "instrument": "summons", "instrument_id": iid, "state": "queued"})
    pe.save_letter(conn, lt_s)
    det = {"summons": {"side": "attacker", "title": "t_probe_vassal", "due": today + 21, "letter": sl},
           "atk_name": "ProbeDuchy", "def_name": "ProbeFoe", "cb_name": "a claim"}
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_claim', attacker_title: $at, defender_title: 'title_def_probe', "
        "goal_title: '', claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'duchy', holy: false, detail: $det, private: false})",
        {"id": wid, "at": far_tid, "d": today, "det": json.dumps(det)})
    ol = ""
    try:
        prev_sp = getattr(needs, "SPAN_SUSPEND", False)
        needs.SPAN_SUSPEND = True
        try:
            flushed = pe.deliver_same_place_urgent(conn, now=now)
        finally:
            needs.SPAN_SUSPEND = prev_sp
        check("A.1 deliver_same_place_urgent flushed summons to desk", sl in flushed, str(flushed))
        lt_s = pe.load_letter(conn, sl)
        check("A.2 summons is delivered_room (still sealed) on desk",
              lt_s.get("state") == "delivered_room" and lt_s.get("drop_room") == desk, str(lt_s))
        check("A.3 physical ItemNode still named 'A sealed letter'", item_name(conn, sl) == "A sealed letter")
        open_span = {"seen_pending": [], "seen_unread": 0, "seen_unread_ids": [], "seen_wars": [wid],
                     "seen_attacks": [], "seen_kin": [], "seen_dead_targets": [], "wakes": dict(se.DEFAULT_WAKES)}
        wake = se._check_wakes_after_day(conn, pid, open_span, today, landing_min=now)
        wtxt = (wake or {}).get("text") or ""
        check("A.4 span wake stops span as sealed letter arrival",
              bool(wake) and wake.get("kind") == "letter" and wake.get("ref") == sl
              and wake.get("may_carry_on") is False, str(wake))
        check("A.5 wake text does NOT leak muster/banners/21 days",
              all(tok not in wtxt.lower() for tok in ("muster", "banners", "21 days")), wtxt)
        check("A.6 span wake did NOT auto-open the summons letter",
              pe.load_letter(conn, sl).get("state") == "delivered_room")

        # B: build_letters_book masks ALL unread mail + pending_for metadata
        print("B. build_letters_book masking & pending_for metadata")
        ol = pe.create_letter(conn, far, pid, "SECRET_ORDINARY_BODY", intent="news", signed=True,
                              origin="npc", from_place=seat)
        lt_o = pe.load_letter(conn, ol)
        lt_o.update({"greeting": "Secret greeting", "closing": "Secret closing", "subject": "Secret subject"})
        pe.save_letter(conn, lt_o)
        pe._deliver_room(conn, pe.load_letter(conn, ol), desk, None)
        bk = statecraft_api.build_letters_book(conn)
        by_lid = {e["id"]: e for t in bk["threads"] for e in t["letters"]}
        es, eo = by_lid.get(sl) or {}, by_lid.get(ol) or {}
        check("B.1 unread summons masked in letters book",
              es.get("unread") is True and es.get("sealed") is True and es.get("narration") == ""
              and es.get("kind") is None and not es.get("subject") and es.get("from_title_id") == far_tid, str(es))
        check("B.2 unread ordinary letter masked",
              eo.get("unread") is True and eo.get("body") == "" and eo.get("greeting") == ""
              and eo.get("closing") == "" and not eo.get("subject"), str(eo))
        ps = next((p for p in dp.pending_for(conn, pid, known_only=False) if p.get("inst_id") == iid), None)
        check("B.3 pending_for exposes letter_id, from_cid, from_title_id, unread=True",
              bool(ps) and ps.get("letter_id") == sl and ps.get("from_cid") == far
              and ps.get("from_title_id") == far_tid and ps.get("unread") is True, str(ps))
        check("B.4 pending_for(known_only=True) hides unread summons",
              not any(p.get("inst_id") == iid for p in dp.pending_for(conn, pid, known_only=True)))

        # C: Breaking the seal syncs state, ItemNode.name, desk, & satchel scope
        print("C. breaking seal syncs state, ItemNode.name, desk & scopes")
        rd = post_api.read_letter(sl)
        check("C.1 post_api.read_letter marks read and keeps letter on desk",
              bool(rd) and pe.load_letter(conn, sl).get("state") == "read"
              and pe.load_letter(conn, sl).get("drop_room") == desk)
        check("C.2 ItemNode renamed to 'A letter'", item_name(conn, sl) == "A letter", item_name(conn, sl))
        es2 = {e["id"]: e for t in statecraft_api.build_letters_book(conn)["threads"] for e in t["letters"]}.get(sl) or {}
        check("C.3 opened summons unmasked with kind='summons' and narration",
              es2.get("unread") is False and es2.get("kind") == "summons" and "ProbeDuchy" in (es2.get("narration") or ""), str(es2))
        check("C.4 satchel scope excludes uncarried desk summons",
              not any(p.get("inst_id") == iid for p in statecraft_api.build_letters_book(conn, scope="satchel").get("pending") or []))
        pe._give_item(conn, sl, pid)
        check("C.5 satchel scope includes carried summons via letter_id",
              any(p.get("inst_id") == iid for p in statecraft_api.build_letters_book(conn, scope="satchel").get("pending") or []))
        check("C.6 diplomacy.mark_letter_read leaves desk letter on desk and renames ItemNode",
              dp.mark_letter_read(conn, ol) and pe.load_letter(conn, ol).get("state") == "read"
              and pe.load_letter(conn, ol).get("drop_room") == desk and item_name(conn, ol) == "A letter")
    finally:
        conn.execute("MATCH (w:WarNode {id: $id}) DETACH DELETE w", {"id": wid})
        for lid in (sl, ol):
            if lid:
                conn.execute("MATCH (i:ItemNode {id: $id}) DETACH DELETE i", {"id": lid})


def main():
    print("=== letter seal sync probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        conn.close(); db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
