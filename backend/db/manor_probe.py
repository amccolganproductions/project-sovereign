"""
manor_probe.py - scarcity v2.19 item 9: a rich soul buys a manor and a courtesy style.

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe manor_probe

  A  manor_terms: a rich soul, the lord's top title and seat county, the price, the style
     ("of <Surname> Manor"); a soul who cannot pay the price and keep a pound, a lord with no seal,
     a soul with a manor already: refused with a reason
  B  ask_manor of the PLAYER lord opens a manor_grant PETITION (the existing store, the existing
     answer door); granting it moves the price from the soul's purse to the lord's top title (the
     two together unchanged), makes a manor Structure in the county with a guest-chamber Room (no
     string column NULL), records the property and the style on finance_state["manors"], and leaves
     home_id where it was; refusing it moves no coin and makes nothing
  C  a replayed grant pays once and makes one manor (the keyed transfer, the idempotent Structure);
     a second sale to the same soul is refused
  D  an NPC lord answers on the spot by temperament (a greedy lord sells; the price goes to HIS
     top title); a lord with no seal does not sell
  E  a petition for a soul who has since spent his coin is dropped at the answer with a reason
  F  guests.manor_guest_room finds the manor's guest chamber (the fort walks never could)
"""
import datetime
import os
import sys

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
from db import feasts  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import guests  # noqa: E402
from db import matters  # noqa: E402
from db import petitions as pt  # noqa: E402
from db import purse  # noqa: E402
from db import temperament  # noqa: E402
from db.schedule_model import CLERGY_ROLES  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def gold(conn, cid):
    return int(one(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})[0])


def tgold(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold, 0)", {"i": tid})[0])


def set_gold(conn, cid, n):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(n)})


def main():
    print("=== manor probe (scarcity v2.19 item 9) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    fe.ensure_schema(conn)
    deeds.configure(conn)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date(1066, 3, 1)})
    pid = matters.player_id(conn)
    today = matters._today(conn)
    ptop = feasts.house_of(conn, pid)["top"]
    titled = {r[0] for r in rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT h.id")}
    npc_lord = next((h for h in sorted(titled) if h != pid and feasts.house_of(conn, h)["top"]), None)
    # Clear any pre-existing open petitions / rest locks on the probe's copy so
    # open_petition cannot hit PETITION_OPEN_CAP or a rest window.
    ms0 = matters.load_matters_state(conn)
    if ms0.get("petitions") or ms0.get("petition_rest"):
        ms0["petitions"] = []
        ms0["petition_rest"] = {}
        matters.save_matters_state(conn, ms0)
    pool = []
    for cid, roles in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                 "AND NOT 'Player' IN c.roles AND coalesce(c.home_id, '') <> '' "
                                 "RETURN c.id, c.roles ORDER BY c.id LIMIT 300"):
        if (
            cid not in titled
            and not ({str(r) for r in (roles or [])} & CLERGY_ROLES)
            and pt.manor_of(conn, cid) is None
            and pt.eligible(conn, pid, cid, today)
            and (not npc_lord or pt.eligible(conn, npc_lord, cid, today))
        ):
            pool.append(cid)
    if len(pool) < 6:
        from db.placeholder_generator import insert_placeholder_char
        home_loc = fe._seat_fort(conn, ptop) if ptop else ""
        if not home_loc:
            hrow = one(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Fortification', 'County'] "
                             "RETURN l.id ORDER BY l.id LIMIT 1")
            home_loc = hrow[0] if hrow else ""
        rel_row = one(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1")
        rel_id = rel_row[0] if rel_row else "rel_catholic"
        for idx in range(len(pool), 6):
            mcid = f"ch_manor_probe_{idx:02d}"
            insert_placeholder_char(
                conn, mcid, f"Walter Ashby {idx + 1}",
                datetime.date(1032, 5, 10 + idx), "Male",
                is_noble=False, roles=["Resident"], religion_id=rel_id,
            )
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h",
                         {"c": mcid, "h": home_loc})
            if home_loc:
                conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)",
                             {"c": mcid, "l": home_loc})
            pool.append(mcid)
    check("setup: a player with a seal, an NPC lord with a seal, and souls to cast",
          bool(ptop and npc_lord) and len(pool) >= 6, f"{ptop} {npc_lord} {len(pool)}")
    S1, S2, S3, S4, S5 = pool[:5]
    for c in pool[:5]:
        set_gold(conn, c, 20000)

    # ---------------------------------------------------------------- A
    print("\nA. manor_terms")
    t = pt.manor_terms(conn, S1, pid)
    check("a rich soul, the player's seal: ok, the price, a county, a style",
          t["ok"] and t["price"] == pt.MANOR_PRICE_D and t["top"] == ptop and t["county"]
          and t["style"].startswith("of ") and t["style"].endswith(" Manor"), str(t))
    set_gold(conn, S5, pt.MANOR_PRICE_D + pt.MANOR_KEEP_D - 1)
    t5 = pt.manor_terms(conn, S5, pid)
    check("a purse that cannot pay the price and keep a pound is refused, with a reason", not t5["ok"] and t5["reason"], str(t5))
    set_gold(conn, S5, 20000)
    check("a lord with no seal cannot sell", not pt.manor_terms(conn, S1, "ch_no_such_lord")["ok"])
    check("a soul who is gone cannot buy", not pt.manor_terms(conn, "ch_no_such_soul", pid)["ok"])

    # ---------------------------------------------------------------- B
    print("\nB. the player's petition")
    home0 = one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id", {"c": S1})[0]
    ask = pt.ask_manor(conn, S1, pid, today)
    check("the player is ASKED: a manor_grant petition is open", ask["how"] == "petition" and ask["ok"], str(ask))
    pet = pt.petition_by_id(conn, ask["petition"]["id"])
    check("it names the county and the price, and its ask reads as an ask",
          pet and pet["kind"] == "manor_grant" and pet["county"] == t["county"]
          and pet["price"] == pt.MANOR_PRICE_D and pet["ask"].startswith("to buy a manor"), str(pet))
    pg0, sg0 = tgold(conn, ptop), gold(conn, S1)
    res = pt.answer(conn, pid, pet["id"], "grant")
    check("granting it works", res["ok"] and res["choice"] == "grant", str(res))
    check("the price went from the soul's purse to the lord's top title; the two together unchanged",
          gold(conn, S1) == sg0 - pt.MANOR_PRICE_D and tgold(conn, ptop) == pg0 + pt.MANOR_PRICE_D,
          f"{sg0}->{gold(conn, S1)} title {pg0}->{tgold(conn, ptop)}")
    rec = pt.manor_of(conn, S1)
    check("the property and the courtesy style are recorded", rec and rec["style"] == t["style"]
          and rec["price_d"] == pt.MANOR_PRICE_D and pt.style_of(conn, S1) == t["style"], str(rec))
    sid = rec["structure"]
    s_row = one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode {id: $s}) "
                      "RETURN s.type, s.name, s.blob", {"c": t["county"], "s": sid})
    check("a manor Structure stands in the county", s_row and s_row[0] == "Structure" and s_row[1] == t["manor_name"]
          and '"manor": true' in s_row[2], str(s_row))
    rms = rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                     "RETURN r.name, r.blob ORDER BY r.id", {"s": sid})
    check("with a hall and a guest chamber", len(rms) == 2 and any('"guest_chamber"' in r[1] for r in rms), str(rms))
    nulls = rows(conn, "MATCH (l:LocationNode) WHERE l.id STARTS WITH $p AND (l.name IS NULL OR l.blob IS NULL "
                       "OR l.polygon IS NULL OR l.footprint IS NULL OR l.visual_buildings IS NULL "
                       "OR l.visual_roads IS NULL OR l.type IS NULL) RETURN l.id", {"p": sid})
    check("no string column of the new nodes is NULL (Kuzu law 10)", not nulls, str(nulls))
    check("his home_id is where it was (his employer's seat)",
          one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id", {"c": S1})[0] == home0)
    check("the petition left the store", pt.petition_by_id(conn, pet["id"]) is None)

    # ---------------------------------------------------------------- C
    print("\nC. replay")
    g_again = pt.grant_manor(conn, S1, pid, today)
    check("a second sale to the same soul is refused", not g_again["ok"] and "manor already" in g_again["reason"], str(g_again))
    check("no coin moved twice", gold(conn, S1) == sg0 - pt.MANOR_PRICE_D and tgold(conn, ptop) == pg0 + pt.MANOR_PRICE_D)
    n_struct = one(conn, "MATCH (s:LocationNode) WHERE s.id STARTS WITH 'manor_' RETURN count(s)")[0]
    st = fe._load_state(conn)
    st["manors"].pop(S1)
    fe._save_state(conn, st)                                    # the record lost: the keyed transfer still stands
    g_lost = pt.grant_manor(conn, S1, pid, today)
    check("even with the record lost the coin does not move again, and no second manor is made",
          not g_lost["ok"] and gold(conn, S1) == sg0 - pt.MANOR_PRICE_D
          and one(conn, "MATCH (s:LocationNode) WHERE s.id STARTS WITH 'manor_' RETURN count(s)")[0] == n_struct,
          str(g_lost))

    print("\nB2. refusing")
    ask2 = pt.ask_manor(conn, S2, pid, today)
    s2g, p2g = gold(conn, S2), tgold(conn, ptop)
    res2 = pt.answer(conn, pid, ask2["petition"]["id"], "refuse")
    check("refusing moves no coin and makes no manor", res2["ok"] and gold(conn, S2) == s2g
          and tgold(conn, ptop) == p2g and pt.manor_of(conn, S2) is None, str(res2))

    # ---------------------------------------------------------------- D
    print("\nD. an NPC lord answers by temperament")
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Greedy', 'Callous', 'Gluttonous']", {"c": npc_lord})
    greed = temperament.values_for(conn, [npc_lord])[npc_lord]["greed"]
    ltop = feasts.house_of(conn, npc_lord)["top"]
    l0 = tgold(conn, ltop)
    how, day = None, today
    for k in range(40):                          # the roll is keyed on the pair and the month
        day = today + 30 * k
        r = pt.ask_manor(conn, S3, npc_lord, day)
        how = r["how"]
        if how == "granted":
            break
    check(f"a greedy lord (greed {greed}) sells within a few months", how == "granted" and r["ok"], str(r))
    check("the price went to HIS top title", tgold(conn, ltop) == l0 + pt.MANOR_PRICE_D and gold(conn, S3) == 20000 - pt.MANOR_PRICE_D,
          f"{l0}->{tgold(conn, ltop)}")
    check("and his manor is recorded", pt.style_of(conn, S3) != "")
    r4 = pt.ask_manor(conn, S4, "ch_no_such_lord", today)
    check("a lord who holds no seal does not sell", not r4["ok"] and r4["how"] == "no", str(r4))

    # ---------------------------------------------------------------- E
    print("\nE. a petition outlived by the soul's coin")
    ask4 = pt.ask_manor(conn, S4, pid, today)
    set_gold(conn, S4, 100)
    res4 = pt.answer(conn, pid, ask4["petition"]["id"], "grant")
    check("dropped at the answer, with the reason; no coin moved, no manor",
          not res4["ok"] and res4["reason"] and gold(conn, S4) == 100 and pt.manor_of(conn, S4) is None, str(res4))
    check("and the petition is gone", pt.petition_by_id(conn, ask4["petition"]["id"]) is None)

    # ---------------------------------------------------------------- F
    print("\nF. the guest chamber")
    room = guests.manor_guest_room(conn, sid)
    check("guests.manor_guest_room finds the manor's guest chamber", room == f"{sid}_guest", str(room))
    check("the fort walk's room pick uses it for a manor", guests._guest_keep_room(conn, S2, sid) == f"{sid}_guest")

    # ---------------------------------------------------------------- G
    print("\nG. review fixes: the pass's own state, the hoard earmark, the manor as the seat, the manor at his death")
    st_g = fe._load_state(conn)
    st_g["soul_goals"] = {S5: ["hoard", 0, 5000, "", 0, 0, 0, 0, 0]}
    st_g["soul_spend_last"] = {"outlets": {}, "outlet_d": 0}
    how5, r5 = None, None
    for k in range(60):
        r5 = pt.ask_manor(conn, S5, npc_lord, today + 30 * k, state=st_g)
        how5 = r5["how"]
        if how5 == "granted":
            break
    check("ask_manor with the pass's state: the grant is written into THAT state and nowhere else (the saved "
          "state is not touched: the pass saves its own)",
          how5 == "granted" and (st_g.get("manors") or {}).get(S5) and pt.manor_of(conn, S5) is None, str(r5))
    check("a second ask in the same pass sees the manor in the pass's state: refused",
          pt.manor_terms(conn, S5, npc_lord, state=st_g)["reason"] == "He has a manor already.")
    check("the hoard earmark falls by the price paid (a death this month loses no more than he still held)",
          st_g["soul_goals"][S5][2] == 5000 - pt.MANOR_PRICE_D, str(st_g["soul_goals"][S5]))
    check("and the month's account counts the manor once it is paid",
          st_g["soul_spend_last"]["outlets"].get("manor") == 1
          and st_g["soul_spend_last"]["outlet_d"] == pt.MANOR_PRICE_D, str(st_g["soul_spend_last"]))
    fe._save_state(conn, st_g)
    h5 = feasts.house_of(conn, S5)
    check("a manor-holder's feast is held at his manor: house_of carries it (his guests stay his household's)",
          h5.get("manor") == st_g["manors"][S5]["structure"] and h5.get("landless"), str(h5.get("manor")))
    check("... and a soul with no manor carries none", not feasts.house_of(conn, S4).get("manor"))

    # at his death the manor passes to an adult heir with no manor, else it is cleared
    sid5 = st_g["manors"][S5]["structure"]
    pass_a = pt.manor_passes(conn, S5, S4, today)
    st_a = fe._load_state(conn)
    blob_a = one(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid5})[0]
    check("the manor passes to an ADULT heir: his book, the Structure's owner, the courtesy style kept",
          pass_a["how"] == "heir" and S5 not in st_a["manors"] and st_a["manors"][S4]["structure"] == sid5
          and f'"owner_cid": "{S4}"' in blob_a and st_a["manors"][S4]["style"], str(pass_a))
    pass_none = pt.manor_passes(conn, "ch_no_such_soul", S4, today)
    check("a dead soul with no manor touches nothing", pass_none["how"] == "none")
    kid = one(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.dob > $d "
                    "RETURN c.id ORDER BY c.id", {"d": datetime.date(1056, 6, 1)})
    pass_b = pt.manor_passes(conn, S4, kid[0] if kid else "", today)
    st_b = fe._load_state(conn)
    blob_b = one(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid5})[0]
    check("to a CHILD heir it does not pass: the manor is cleared from the book and the house stands ownerless",
          (not kid) or (pass_b["how"] == "cleared" and S4 not in st_b["manors"]
                        and (not kid or kid[0] not in st_b["manors"]) and '"owner_cid": ""' in blob_b), str(pass_b))
    # through the real door: kill() settles the estate and then the manor (S3 bought one from the NPC lord above)
    from db import death_engine
    check("setup: S3 holds a manor before he dies", pt.manor_of(conn, S3) is not None)
    death_engine.kill(conn, S3, "natural")
    check("kill(): a dead man's manor is never left bound to him",
          pt.manor_of(conn, S3) is None, str(fe._load_state(conn).get("manors", {}).get(S3)))


if __name__ == "__main__":
    main()
