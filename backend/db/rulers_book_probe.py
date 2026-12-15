"""
rulers_book_probe.py - the Rulers window's data (rulers_api) and the lord's
meetings by station (db/station_meetings), Realm Statecraft wave 2 phase D.

Runs offline on a COPY of the world (imports main, no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe rulers_book_probe

  A  the index          every title once, the right tier words, no figures
  B  resolving an id    a TitleNode id, a County / Duchy LocationNode id, a
                        junk id (404, never a crash)
  C  UNKNOWN            exactly the public sheet - nothing above its tier
  D  KNOWN              + bands, exports, alliances (empty), skills; the
                        temperament only once the PERSON is known
  E  REAL by report     the report's dated snapshot and its date, never live
  F  his own realm      REAL live: the numbers, the host still a band
  G  faith              the state religion at every level; the folk's faith as
                        a sentence at KNOWN and as shares at REAL
  H  met by station     HAS_MET for an enriched liege, none for a raw
                        placeholder, idempotent
  I  the player's eye   a vacant seat, a dead holder, a child, a realm that
                        changed hands this week
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
import rulers_api  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import realm_knowledge as rk  # noqa: E402
from db import station_meetings  # noqa: E402
from db import death_engine as de  # noqa: E402

PASS = 0
FAIL = 0
conn = main.conn

LIVE_GOLD = 4321987          # a sentinel only a LIVE read could print
LIVE_MIL = 7770
REPORT_GOLD = 4000
REPORT_MIL = 700

UNKNOWN_KEYS = {"id", "name", "label", "rank", "tier", "knowledge", "held",
                "serves", "resolved", "holder", "vacant", "county",
                "hierarchy", "wars", "family", "religion",
                # wave 3 (3.4): between the lord's house and theirs - the pact,
                # the bonds, the truce are heraldry; no figure rides it (the
                # ruler AI's focus waits for KNOWN inside the block)
                "diplomacy",
                # Epic C6: what word brought of his war preparation, and the
                # lord's own people placed there - null / empty unless the lord
                # has been TOLD (db/carriers.py); no figure rides them
                "war_intent", "your_spies"}
ABOVE_UNKNOWN = ("army", "wealth", "exports", "alliances", "temperament",
                 "skills", "figures")


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def has_digit(x):
    return isinstance(x, str) and bool(re.search(r"\d", x))


def dump(x):
    return json.dumps(x, default=str, sort_keys=True)


def sheet(ident, rank=""):
    rk.invalidate()
    return rulers_api.ruler_sheet(ident, rank)


def reset_knowledge():
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()


def run():
    rulers_api.configure(conn)
    player_api.configure(conn)
    pid = rk.player_id(conn)
    today = rk.today_ord(conn)
    reset_knowledge()
    sv = rk.survey(conn, pid, today)
    all_tids = [r[0] for r in rows("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id")]

    unknown = [t for t in sorted(sv.tier_name) if sv.tier(t) == rk.UNKNOWN
               and sv.holder.get(t) and sv.holder[t] != pid
               and sv.top_title(sv.holder[t]) == t and t in sv.liege]
    if not unknown:   # a crown with no liege still serves
        unknown = [t for t in sorted(sv.tier_name) if sv.tier(t) == rk.UNKNOWN
                   and sv.holder.get(t) and sv.holder[t] != pid
                   and sv.top_title(sv.holder[t]) == t]
    check("fixture: an unmet ruler of an UNKNOWN realm", bool(unknown))
    if not unknown:
        return
    tA = unknown[0]
    R = sv.holder[tA]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g, t.military_strength = $m",
                 {"t": tA, "g": LIVE_GOLD, "m": LIVE_MIL})
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, "
                 "c.gold = 8765432", {"c": R})

    # ---------------------------------------------------------------- A
    print("A. /api/rulers/index")
    rk.invalidate()
    idx = rulers_api.rulers_index()
    ids = [t["id"] for t in idx["titles"]]
    check("every title is listed once", sorted(ids) == sorted(all_tids)
          and len(ids) == len(set(ids)), f"{len(ids)} vs {len(all_tids)}")
    sv = rk.survey(conn, pid, today)
    bad = [t["id"] for t in idx["titles"]
           if t["knowledge"] != rk.TIER_WORDS[sv.tier(t["id"])]]
    check("each carries the lord's tier WORD for it", not bad, str(bad[:3]))
    check("the unmet ruler's realm reads 'unknown'",
          next(t for t in idx["titles"] if t["id"] == tA)["knowledge"] == "unknown")
    check("his own titles read 'real' and are marked held",
          all(t["knowledge"] == "real" and t["held"] for t in idx["titles"]
              if t["id"] in (sv.held.get(pid) or [])))
    need = {"id", "name", "rank", "holder", "knowledge", "at_war", "religion",
            "held", "serves", "liege", "de_jure", "vassals"}
    check("the row carries the plan's list",
          all(need <= set(t) for t in idx["titles"]))
    check("roots are exactly the titles with no de facto liege",
          set(idx["roots"]) == {t["id"] for t in idx["titles"] if not t["liege"]})
    check("the de facto tree is closed: each liege lists the vassal",
          all(t["id"] in next(x for x in idx["titles"] if x["id"] == t["liege"])["vassals"]
              for t in idx["titles"] if t["liege"]))
    check("no figure leaves the index", LIVE_GOLD and str(LIVE_GOLD) not in dump(idx)
          and str(LIVE_MIL) not in dump(idx)
          and not any(k in t for t in idx["titles"]
                      for k in ("army", "wealth", "gold", "figures", "military")))
    check("wars are heraldry: at_war is a bool on every row",
          all(isinstance(t["at_war"], bool) for t in idx["titles"]))
    check("the state religion rides every row it has one",
          sum(1 for t in idx["titles"] if t["religion"]) >= len(ids) // 2)
    # the fog (10-26): a holder the lord does not know is veiled (known False,
    # no portrait); a holder he knows carries a url the client can build
    check("a holder carries a portrait url the client can build",
          all((t["holder"] or {}).get("portrait_url", "x").startswith("/api/character/")
              for t in idx["titles"] if t["holder"] and t["holder"].get("known"))
          and any(t["holder"] and t["holder"].get("known") for t in idx["titles"])
          and all(t["holder"].get("portrait_url") == "" and not t["holder"].get("id")
                  for t in idx["titles"] if t["holder"] and not t["holder"].get("known")))

    # ---------------------------------------------------------------- B
    print("B. resolving an id")
    count_t = next((t for t in sorted(sv.cap) if sv.cap[t]), None)
    if count_t:
        s = sheet(sv.cap[count_t])
        check("a County LocationNode id resolves to its Count title", s["id"] == count_t,
              f"{s['id']} vs {count_t}")
        check("...and says it came from a location", (s["resolved"] or {}).get("kind") == "location")
        check("...and 'Show the county' has the county to show",
              (s["county"] or {}).get("id") == sv.cap[count_t])
    caps = {}
    for lid, tid, tier in rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                               "WHERE t.tier IN ['Duke', 'King'] RETURN l.id, t.id, t.tier "
                               "ORDER BY l.id, t.id"):
        caps.setdefault(lid, []).append((tid, tier))
    if caps:
        lid, lst = next(iter(sorted(caps.items())))
        s = sheet(lid)
        check("a Duchy / Kingdom LocationNode id resolves to a title on that capital",
              s["id"] in [x[0] for x in lst], f"{s['id']} not in {lst}")
    else:
        check("(no realm capital node in this world - covered by the County case)", True)
    s = sheet(tA)
    check("a TitleNode id is itself", s["id"] == tA and s["resolved"] is None)
    try:
        rulers_api.ruler_sheet("no_such_realm_anywhere")
        check("a junk id is a 404", False, "returned a sheet")
    except HTTPException as exc:
        check("a junk id is a 404, not a crash", exc.status_code == 404, str(exc.status_code))

    # ---------------------------------------------------------------- C
    print("C. UNKNOWN - the public sheet and nothing above it")
    reset_knowledge()
    s = sheet(tA)
    check("the tier word is 'unknown'", s["knowledge"]["tier"] == "unknown")
    check("exactly the public keys", set(s) == UNKNOWN_KEYS, str(set(s) ^ UNKNOWN_KEYS))
    check("none of the above-tier keys appear", not any(k in s for k in ABOVE_UNKNOWN))
    check("no sentinel figure anywhere in the payload",
          str(LIVE_GOLD) not in dump(s) and str(LIVE_MIL) not in dump(s)
          and "8765432" not in dump(s))
    check("an unmet ruler is veiled: no id, no name, no portrait, no house",
          s["holder"] and s["holder"].get("known") is False
          and not s["holder"]["id"] and not s["holder"]["name"]
          and not s["holder"]["portrait_url"] and s["family"] is None)
    # someone names him to the lord; the naming machinery is then under test
    from db import name_knowledge as _nk
    _nk.ensure_knows_name(conn, pid, R, "spoken", 10 * 60)
    rk.invalidate()
    s = sheet(tA)
    check("the holder is named, with a portrait url",
          s["holder"] and s["holder"]["id"] == R and s["holder"]["name"]
          and s["holder"]["portrait_url"])
    h = s["hierarchy"]
    check("the public hierarchy: liege, chain, de jure parent, vassals",
          set(h) == {"liege", "chain", "de_jure", "vassals"}
          and (h["liege"] is None) == (tA not in sv.liege)
          and len(h["chain"]) == len(sv.chain_up(tA)))
    check("the liege chain names a holder and no more than the heraldry",
          all(set(x) == {"id", "name", "label", "rank", "holder_name", "knowledge"}
              for x in h["chain"] + h["vassals"]))
    check("the house's SHAPE is drawn, not veiled",
          s["family"] is not None and s["family"].get("veiled") is False,
          str((s["family"] or {}).get("veiled")))
    check("the state religion is public at this tier",
          s["religion"]["state"] and s["religion"]["state"]["name"])
    check("...and no folk faith, no shares", "folk" not in s["religion"]
          and "shares" not in s["religion"])
    check("wars carry no score", all("score" not in w for w in s["wars"]))

    # --- a war the title is in shows as heraldry
    from db import war_engine as we
    wars = we.active_wars(conn)
    if wars:
        # a war is news only once he is told: mint the declaration (a war
        # needs two rulers) and let him learn it
        from db import deeds as _deeds, war_deeds as _wd
        w = wars[0]
        for cand in wars:
            if _wd.ensure_declaration(conn, cand["id"]):
                w = cand
                break
        _did = _wd.deed_id_of(w["id"])
        if _deeds.get(conn, _did):
            _deeds.learn(conn, pid, _did, "told", 10 * 60, queue=False)
        rk.invalidate()
        s_w = sheet(w["attacker_title"])
        check("a war shows on the attacker's sheet, and on the index as at_war",
              any(x["id"] == w["id"] for x in s_w["wars"])
              and next(t for t in rulers_api.rulers_index()["titles"]
                       if t["id"] == w["attacker_title"])["at_war"])
    else:
        check("(no active war in this world - at_war covered by type)", True)

    # ---------------------------------------------------------------- D
    print("D. KNOWN - words, never numbers")
    rk.record_known(conn, pid, tA, today + 30)
    s = sheet(tA)
    check("the tier word is 'known'", s["knowledge"]["tier"] == "known")
    check("the plan's KNOWN list appears",
          all(k in s for k in ("army", "wealth", "exports", "alliances",
                               "temperament", "skills")))
    check("army and wealth are band WORDS without digits",
          isinstance(s["army"], str) and isinstance(s["wealth"], str)
          and not has_digit(s["army"]) and not has_digit(s["wealth"]),
          f"{s['army']} / {s['wealth']}")
    check("...the live bands (a mighty host from 7770 banners)",
          s["army"] == rk.band_of(LIVE_MIL, "army")
          and s["wealth"] == rk.band_of(LIVE_GOLD, "treasury"))
    check("alliances is an empty list until wave 3", s["alliances"] == [])
    check("exports are words", isinstance(s["exports"], list)
          and all(isinstance(x, str) and not has_digit(x) for x in s["exports"]))
    check("skills are the five foggy bands: no number, a word only when known",
          len(s["skills"]) == 5
          and all("value" not in x and x["band"] is not None
                  and (x["word"] is not None) == (x["tier"] == "known")
                  for x in s["skills"]))
    check("NO REAL keys at KNOWN", "figures" not in s)
    check("the sentinel figures do not appear", str(LIVE_GOLD) not in dump(s)
          and str(LIVE_MIL) not in dump(s))
    check("the folk's faith is a sentence (no digits) or absent",
          "folk" in s["religion"] and "shares" not in s["religion"]
          and (s["religion"]["folk"] is None
               or (isinstance(s["religion"]["folk"]["sentence"], str)
                   and not has_digit(s["religion"]["folk"]["sentence"])
                   and s["religion"]["folk"]["fervour"] in
                   ("zealous", "fervent", "steady", "lukewarm"))),
          str(s["religion"].get("folk")))
    check("a stranger's temperament is not read off the sheet (person unknown)",
          s["temperament"] is None)
    from db import familiarity
    familiarity.ensure_fact(conn, pid, R, "trait", via="told", minute=0)
    s = sheet(tA)
    check("once the PERSON is known the temperament is words",
          isinstance(s["temperament"], str) and s["temperament"]
          and not has_digit(s["temperament"]), str(s["temperament"]))

    # ---------------------------------------------------------------- E
    print("E. REAL by report - the dated snapshot")
    rk.record_report(conn, pid, tA, today - 10, {"mil": REPORT_MIL, "gold": REPORT_GOLD})
    s = sheet(tA)
    f = s.get("figures") or {}
    check("the tier word is 'real'", s["knowledge"]["tier"] == "real")
    check("the figures block is the REPORT", f.get("mode") == "report", str(f.get("mode")))
    check("...with its date: 'a report of <date>'",
          f.get("report", {}).get("line", "").startswith("a report of ")
          and has_digit(f.get("report", {}).get("date")))
    check("...the snapshot's treasury, not the live one", f.get("treasury") == REPORT_GOLD)
    check("...and the army is the snapshot's BAND, not the live host",
          s["army"] == rk.band_of(REPORT_MIL, "army") != rk.band_of(LIVE_MIL, "army"),
          str(s["army"]))
    check("...the live-only figures are None, never computed",
          all(f.get(k) is None for k in ("levy_pool", "companies", "knights",
                                         "renders", "unrest_band", "works",
                                         "stores_months", "prices", "debt")))
    check("no live sentinel anywhere", str(LIVE_GOLD) not in dump(s)
          and str(LIVE_MIL) not in dump(s))
    check("no faith shares from a report", "shares" not in s["religion"])

    # ---------------------------------------------------------------- E2
    print("E2. a spy's report carries the WHOLE snapshot; a vassal does not inherit it")
    reset_knowledge()
    snap = rk.snapshot_figures(conn, tA)
    check("the snapshot builder holds every REAL field",
          all(k in snap for k in ("mil", "rmil", "gold", "co", "kn", "un", "wb", "wa")),
          str(sorted(snap)))
    check("...and the store stays compact (numbers and ids, no prose)",
          len(json.dumps(snap)) < 2500, str(len(json.dumps(snap))))
    rk.record_report(conn, pid, tA, today - 10, snap)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                 {"t": tA, "g": LIVE_GOLD + 999})
    s = sheet(tA)
    f = s.get("figures") or {}
    check("the report sheet reads the snapshot's treasury, not the live one",
          f.get("mode") == "report" and f.get("treasury") == snap["gold"]
          and f.get("treasury") != LIVE_GOLD + 999, str(f.get("treasury")))
    # scarcity v2.11: unrest leaves as a BAND KEY, never the number
    from db import council_intel as _ci
    check("...and every field of it: knights, unrest (a band key), companies, works, renders",
          f.get("knights") == snap["kn"] and "unrest" not in f
          and f.get("unrest_band") == _ci.unrest_band(snap["un"])
          and isinstance(f.get("companies"), list)
          and len(f["companies"]) == len(snap["co"])
          and isinstance(f.get("works"), dict) and set(f["works"]) == {"built", "active"}
          and (("rn" in snap) == (f.get("renders") is not None)), str(f)[:300])
    check("...the levy pool", f.get("levy_pool") == snap.get("lv"), str(f.get("levy_pool")))
    check("...the faith shares, as the report's own",
          ("fs" in snap) == bool(s["religion"].get("shares")),
          str(s["religion"].get("shares")))
    check("the host is still a band", isinstance(s["army"], str) and not has_digit(s["army"]))
    svr = rk.survey(conn, pid, today)
    kids = sorted(svr._kids.get(tA, ()))
    check("Survey.report(tid) is the title's own: the vassals have none",
          svr.report(tA) is not None and all(svr.report(k) is None for k in kids))
    if kids:
        sk = sheet(kids[0])
        check("a vassal of the spied-on crown falls to its own tier: KNOWN, no figures",
              sk["knowledge"]["tier"] == "known" and "figures" not in sk,
              str(sk["knowledge"]))
    else:
        check("(the spied-on realm has no vassal title)", True)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tA, "g": LIVE_GOLD})
    reset_knowledge()
    rk.record_report(conn, pid, tA, today - 10, {"mil": REPORT_MIL, "gold": REPORT_GOLD})
    # an OLD report is only KNOWN again, and speaks the live bands
    reset_knowledge()
    rk.record_report(conn, pid, tA, today - 400, {"mil": REPORT_MIL, "gold": REPORT_GOLD})
    s = sheet(tA)
    check("an old report is KNOWN: bands, no figures block",
          s["knowledge"]["tier"] == "known" and "figures" not in s)
    reset_knowledge()

    # ---------------------------------------------------------------- F
    print("F. his own realm - REAL, live")
    mine = sorted(sv.held.get(pid) or [])
    check("fixture: the lord holds a title", bool(mine))
    if mine:
        top = sv.top_title(pid)
        s = sheet(top)
        f = s.get("figures") or {}
        trow = rows("MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": top})
        check("his own realm is 'real' and held",
              s["knowledge"]["tier"] == "real" and s["held"] is True)
        check("figures are LIVE", f.get("mode") == "live", str(f.get("mode")))
        check("the plan's REAL list: levy pool, companies, knights, treasury, "
              "renders, unrest (a band key), works - and the spy's hidden picture "
              "(stores in months, prices, debt)",
              all(k in f for k in ("levy_pool", "companies", "knights", "treasury",
                                   "renders", "unrest_band", "works", "stores_months",
                                   "prices", "debt")) and "unrest" not in f)
        check("the treasury is the title's own coffers", f.get("treasury") == int(trow[0][0]),
              f"{f.get('treasury')} vs {trow[0][0]}")
        check("levy pool and knights are numbers; unrest is a band word, never a number",
              isinstance(f.get("levy_pool"), int) and isinstance(f.get("knights"), int)
              and f.get("unrest_band") in ("quiet", "grumbling", "thieving", "riot"), str(f)[:200])
        check("companies is a list; works carries built + active",
              isinstance(f.get("companies"), list) and set(f["works"]) == {"built", "active"})
        check("the HOST is still a band at REAL (no head-count)",
              isinstance(s["army"], str) and not has_digit(s["army"]), str(s["army"]))
        check("he reads his own skills and temperament (the person is his station)",
              len(s["skills"]) == 5 and all(x["tier"] == "known" for x in s["skills"]))
        vas = [t for t in sorted(sv.subtree(top)) if t != top and sv.holder.get(t)]
        if vas:
            sv2 = sheet(vas[0])
            check("a de facto vassal's realm is REAL live too",
                  sv2["knowledge"]["tier"] == "real"
                  and (sv2.get("figures") or {}).get("mode") == "live")
        else:
            check("(the lord has no vassal title in this world)", True)
        lt = sv.chain_up(top)
        if lt:
            sl = sheet(lt[0])
            check("his liege is KNOWN (words), not REAL",
                  sl["knowledge"]["tier"] == "known" and "figures" not in sl
                  and not has_digit(sl["army"]))

    # ---------------------------------------------------------------- G
    print("G. faith")
    from db import religion_catalog
    s = sheet(tA)
    lv = s["religion"]["levels"]
    check("the state religion at every level of the tree: this title and every liege",
          [x["title_id"] for x in lv][:1 + len(sv.chain_up(tA))]
          == [tA] + sv.chain_up(tA) and all(x["religion"] for x in lv))
    # a heretic count under a pious king reads at a glance
    top = sv.realm_top(tA)
    if top != tA:
        other = next(r[0] for r in rows("MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id")
                     if r[0] != (rows("MATCH (t:TitleNode {id: $t})-[:STATE_RELIGION]->(r:ReligionNode) "
                                      "RETURN r.id", {"t": top}) or [[None]])[0][0])
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->(:ReligionNode) DELETE r",
                     {"t": tA})
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) "
                     "CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tA, "r": other})
        s = sheet(tA)
        check("a heretic realm under a pious liege is flagged", s["religion"]["heretic"] is True)
        row = next(t for t in rulers_api.rulers_index()["titles"] if t["id"] == tA)
        check("...and the index row carries its own faith", row["religion"]["id"] == other)
    else:
        check("(the unmet realm is a crown - heresy flag covered by type)", True)
    # the sentence builder is fixed narration, digit-free
    s1 = rulers_api._folk_sentence([("Catholicism", 0.95)])
    s2 = rulers_api._folk_sentence([("Catholicism", 0.62), ("Norse Paganism", 0.30)])
    s3 = rulers_api._folk_sentence([("Catholicism", 0.5), ("Norse Paganism", 0.05)])
    check("the folk sentence names the leading faith, and a second when it counts",
          "Catholicism" in s1 and "Norse Paganism" in s2 and "Norse Paganism" not in s3)
    check("...in words, with no digits", not any(has_digit(x) for x in (s1, s2, s3)))
    # a county with a known sample: REAL shows shares as numbers
    if mine:
        top = sv.top_title(pid)
        s = sheet(top)
        sh = s["religion"].get("shares")
        folk = s["religion"].get("folk")
        if folk:
            check("REAL: the shares are numbers that make up the whole",
                  sh and all(isinstance(x["pct"], int) for x in sh)
                  and 97 <= sum(x["pct"] for x in sh) <= 103, str(sh))
        else:
            check("(no sample of named souls in the lord's seat county)", True)
    reset_knowledge()

    # ---------------------------------------------------------------- J
    print("J. a map click opens the DE FACTO realm at the map mode's rank")
    reset_knowledge()
    svj = rk.survey(conn, pid, today)

    def chain_rank(t, tier):
        return next((u for u in [t] + svj.chain_up(t)
                     if svj.tier_name.get(u) == tier), None)

    duked = [t for t in sorted(svj.cap)
             if chain_rank(t, "Duke") and chain_rank(t, "Duke") != t]
    check("fixture: a county with a de facto duke above it", bool(duked))
    if duked:
        t = duked[0]
        loc = svj.cap[t]
        s = sheet(loc, "duchy")
        check("duchy mode: the first DE FACTO duke above the county",
              s["id"] == chain_rank(t, "Duke"), f"{s['id']} vs {chain_rank(t, 'Duke')}")
        check("...`resolved` says the route, and `county` stays the clicked county",
              (s["resolved"] or {}).get("route") == "rank"
              and s["resolved"].get("rank") == "duchy"
              and (s["county"] or {}).get("id") == loc, str(s["resolved"]))
        s = sheet(loc, "county")
        check("county mode: the county's own Count title", s["id"] == t)
        s = sheet(loc)
        check("no rank: today's behaviour (the county's title, no route)",
              s["id"] == t and "route" not in (s["resolved"] or {}), str(s["resolved"]))
        k = chain_rank(t, "King")
        s = sheet(loc, "kingdom")
        want = k or ([t] + svj.chain_up(t))[-1]
        check("kingdom mode: the de facto king, else the highest in the chain",
              s["id"] == want, f"{s['id']} vs {want}")
    try:
        rulers_api.ruler_sheet(next(iter(svj.cap.values())), "nonsense")
        check("a junk rank is refused", False)
    except HTTPException as exc:
        check("a junk rank is refused", exc.status_code == 400)

    class _Stub:
        tier_name = {"c1": "Count", "k1": "King", "c2": "Count"}
        _liege = {"c1": "k1"}

        def chain_up(self, t):
            out = []
            while t in self._liege:
                t = self._liege[t]
                out.append(t)
            return out

    check("a count under a king, in duchy mode: no duke in the chain -> the highest",
          rulers_api._at_rank(_Stub(), "c1", "duchy") == ("k1", "highest"))
    check("an INDEPENDENT count in duchy mode: himself, as the highest",
          rulers_api._at_rank(_Stub(), "c2", "duchy") == ("c2", "highest"))
    check("an INDEPENDENT count in kingdom mode: himself",
          rulers_api._at_rank(_Stub(), "c2", "kingdom")[0] == "c2")

    # ---------------------------------------------------------------- H
    print("H. met by station")
    mine = sorted(sv.held.get(pid) or [])
    tgt = station_meetings.targets(conn, rk.Survey(conn, pid, today), pid)
    if not tgt:
        # the lord is a crown with no vassal ruler: give him a liege-bearing
        # count so the station has someone to meet (a title transfer, as a
        # conquest does)
        from db import titles
        cand = next((t for t in sorted(sv.liege) if sv.tier_name.get(t) == "Count"
                     and sv.holder.get(t) and sv.holder[t] != pid
                     and sv.holder.get(sv.liege[t]) not in (None, pid)), None)
        if cand:
            titles.transfer(conn, cand, pid, "probe", today)
            rk.invalidate()
            tgt = station_meetings.targets(conn, rk.Survey(conn, pid, today), pid)
    check("fixture: the lord has a liege or vassal ruler", bool(tgt))
    if tgt:
        L = tgt[0][0]
        for a, b in ((pid, L), (L, pid)):
            conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                         {"a": a, "b": b})
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": L})
        r = station_meetings.run(conn)
        met = rows("MATCH (a:Character {id: $a})-[:HAS_MET]->(b:Character {id: $b}) RETURN a.id",
                   {"a": pid, "b": L})
        check("a RAW PLACEHOLDER is refused: no edge, sent to enrichment",
              not met and L in r["pending"] and L not in r["met"], str(r))
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": L})
        r = station_meetings.run(conn)
        met = rows("MATCH (a:Character {id: $a})-[:HAS_MET]->(b:Character {id: $b}) RETURN a.id",
                   {"a": pid, "b": L})
        check("an ENRICHED liege/vassal is met by station", bool(met) and L in r["met"], str(r))
        r2 = station_meetings.run(conn)
        n = rows("MATCH (a:Character {id: $a})-[x:HAS_MET]->(b:Character {id: $b}) RETURN count(x)",
                 {"a": pid, "b": L})[0][0]
        check("idempotent: a second run touches nobody", L in r2["already"] and L not in r2["met"]
              and n == 1, f"{r2} edges={n}")
        rk.invalidate()
        sL = sheet(sv.top_title(L) or tgt[0][0])
        check("the met liege's person reads as station-known in the window",
              sL.get("holder") is not None)
    else:
        check("(no station target could be arranged in this world)", False)

    # ---------------------------------------------------------------- I
    print("I. the player's eye")
    reset_knowledge()
    rk.record_known(conn, pid, tA, today + 30)
    familiarity.ensure_fact(conn, pid, R, "trait", via="told", minute=0)
    s_before = sheet(tA)
    # a child on the throne: no temper is described, the realm is unchanged
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = date('1061-01-01')", {"c": R})
    s = sheet(tA)
    check("a CHILD ruler: marked minor, his temperament is not described",
          s["holder"]["minor"] is True and s["temperament"] is None,
          f"{s['holder']['age']} {s['temperament']}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = date('1020-01-01')", {"c": R})
    # the realm changed hands this week: the PERSON resets, the realm's figures stay
    # A STRANGER to the lord: never one of his bonds, whose plain facts (the
    # trait among them) are seeded at every boot since 2026-10-20. Set
    # difference in Python (Kuzu law: correlated EXISTS is unreliable).
    bonded = {r[0] for r in rows(
        "MATCH (p:Character {id: $p})-[:IS_LOVER|IS_FRIEND|IS_RIVAL]-(c:Character) "
        "RETURN DISTINCT c.id", {"p": pid})}
    heir = next((r[0] for r in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND "
        f"{de.alive('c')} AND c.id <> $r AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
        "AND coalesce(c.is_placeholder, false) = false AND c.dob <= date('1040-01-01') "
        "RETURN c.id ORDER BY c.id", {"r": R})
        if r[0] not in bonded
        and "trait" not in familiarity.learned_facts(conn, pid, r[0])), None)
    if heir is None:
        import datetime as _dt
        from db import placeholder_generator as _pg
        heir = "ch_rulers_probe_stranger"
        _pg.insert_placeholder_char(
            conn, heir, "Osric of Farshaw", _dt.date(1030, 5, 10), "Male",
            is_noble=True, roles=["Courtier"],
            visible_traits=["Brave", "Just"])
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": heir})
    if heir:
        from db import titles
        titles.transfer(conn, tA, heir, "probe", today)
        s = sheet(tA)
        check("a realm that changed hands: the new holder, the realm's bands stay",
              s["holder"]["id"] == heir and s["army"] == s_before["army"]
              and s["knowledge"]["tier"] == "known")
        check("...and the person is a stranger again: no temperament",
              s["temperament"] is None, str(s["temperament"]))
    else:
        check("(no free adult to crown in this world)", True)
    # a vacant seat: the window still opens on the title
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": tA})
    s = sheet(tA)
    check("a VACANT seat: the title, its hierarchy and wars; no holder, no person block",
          s["holder"] is None and s["vacant"] is True and s["family"] is None
          and "hierarchy" in s and s["temperament"] is None and s["skills"] == [])
    idx = rulers_api.rulers_index()
    check("...and the index lists it once, vacant",
          sum(1 for t in idx["titles"] if t["id"] == tA) == 1
          and next(t for t in idx["titles"] if t["id"] == tA)["vacant"] is True)
    # a dead holder is not a holder
    dead_t = next((t for t in sorted(sv.tier_name) if t != tA and sv.holder.get(t)
                   and sv.holder[t] != pid and sv.top_title(sv.holder[t]) == t), None)
    if dead_t:
        dh = sv.holder[dead_t]
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dh})
        s = sheet(dead_t)
        check("a DEAD holder reads as a vacant seat, never a corpse in the chair",
              s["holder"] is None and s["vacant"] is True)
    # the page opens on every title without a throw (a huge realm, odd shapes)
    bad = []
    for t in all_tids:
        try:
            rulers_api.ruler_sheet(t)
        except Exception as exc:
            bad.append((t, str(exc)[:60]))
    check("every title's sheet opens (no crash on any shape)", not bad, str(bad[:3]))


def main_():
    print("=== rulers book probe ===")
    try:
        run()
    finally:
        pass
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main_()
