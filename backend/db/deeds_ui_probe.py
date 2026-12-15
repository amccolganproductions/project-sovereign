"""
deeds_ui_probe.py - the player's deeds as the UI reads them (Crimes &
Punishment C5b), through the REAL justice_api functions on a world copy.

`stage_deeds` is also the look bench's staging (game/tools/look_bench_states.py
imports it): a lord with deeds done to him and his, deeds he saw and was told,
and deeds of his own, a grievance and a shire matter against him, a case
before the church court, and a pressed case before the moot.

Pins:
  A. ORDER     - /api/justice/deeds: done-to-you newest first; witnessed
                 grouped by the doer, the group with the gravest deed first,
                 a group's deeds newest first; his own deeds carry who saw.
  B. WORDS     - every row's `text` is the server's sentence (no status tail
                 from the renderer rides it), each row has a status key and
                 label; an empty lord gets empty groups.
  C. STATUS    - unpressed / pressed (before the moot on <day>) / doomed /
                 shire / church / absolved read off the case + the deed.
  D. ROLL      - /api/justice/cases: a GRIEVANCE against the player shows in
                 `against` ('<who saw> saw you ...'), the shire matter stays
                 `mine`, a church case lists under `church`, the moot carries
                 its judge line and the morning notice.
  E. DOSSIER   - deeds_for_dossier: "what you know of them" for a doer the
                 lord knows of, "what they know of you" for a witness of his
                 deeds; {} for a soul with neither.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deeds_ui_probe
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    r = _rows(conn, q, params)
    return r[0] if r else None


def _played(rows):
    """The rows that happened in play: the forge's secrets (origin
    'worldgen') reach the lord too, as their knower (2026-10-22)."""
    return [r for r in (rows or []) if r.get("origin") != "worldgen"]


def _played_groups(groups):
    """`witnessed` groups that hold a deed done in play, in served order."""
    return [g for g in (groups or []) if _played(g.get("deeds"))]


# ---------------------------------------------------------------------------
# Staging (shared with the look bench)
# ---------------------------------------------------------------------------

def stage_deeds(conn, pid, fort, county, now_abs):
    """Stage the lord's deeds on an open world connection. Returns a dict of
    the ids staged. `now_abs` is the game clock in absolute minutes; the deeds
    are dated back from it. Idempotent (deterministic deed ids)."""
    from db import deeds
    from db import justice_engine as je
    from db import justice_model as jm

    residents = [r[0] for r in _rows(conn, """
        MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
              <-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure'
          AND coalesce(c.is_dead, false) = false
          AND coalesce(c.is_placeholder, false) = false
          AND NOT 'Player' IN c.roles
        RETURN DISTINCT c.id ORDER BY c.id""", {"fid": fort})]
    wife = (_one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-"
                       "(s:Character) RETURN s.id ORDER BY s.id",
                 {"p": pid}) or [""])[0]
    named = [c for c in residents if c != wife
             if not (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                          {"c": c}) or [""])[0].lower().startswith(
                 ("a ", "an ", "the "))]
    if len(named) < 9:
        raise RuntimeError(f"too few named residents ({len(named)})")
    (A, B, C, D, E, G, H, W1, W2) = named[:9]
    F = named[9] if len(named) > 9 else None

    # the lord's wife: the first spouse he has, else one is made of a resident
    spouse = (_one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-"
                         "(s:Character) RETURN s.id ORDER BY s.id",
                   {"p": pid}) or [None])[0]
    if not spouse:
        if not F:
            raise RuntimeError("no spouse to stage and no resident to wed")
        spouse = F
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
                     {"a": pid, "b": spouse})
    day = 1440

    def at(days_ago, hour=10):
        return int(now_abs) - days_ago * day + hour * 60 - (now_abs % day)

    out = {"spouse": spouse, "A": A, "B": B, "C": C, "D": D, "E": E, "G": G,
           "H": H, "W1": W1, "W2": W2}

    # ---- done to you or yours ------------------------------------------
    # A took coin from the lord; pressed, so it waits for the moot
    d1 = deeds.record(conn, "theft", A, victim_id=pid, place_id="",
                      fort_id=fort, county_id=county, minute=at(2),
                      crime_key="theft", deed_id="deed_ui_theft_lord",
                      ref_id="purse_" + pid)
    deeds.learn(conn, pid, d1, "told", at(2), feel=False, queue=False)
    k1 = je.mint_case(conn, "ui_theft_lord", "theft", A, accuser_id=pid,
                      victim_id=pid, fort_id=fort, county_id=county,
                      minted_minute=at(2), state="accused", deed_id=d1,
                      court="hall")      # the moot's, whatever this world's resident's station
    # B poisoned the lord's wife; doomed already
    d2 = deeds.record(conn, "poison", B, victim_id=spouse, fort_id=fort,
                      county_id=county, minute=at(9), crime_key="poison",
                      deed_id="deed_ui_poison_wife")
    deeds.learn(conn, pid, d2, "told", at(9), feel=False, queue=False)
    k2 = je.mint_case(conn, "ui_poison_wife", "poison", B, accuser_id=spouse,
                      victim_id=spouse, fort_id=fort, county_id=county,
                      minted_minute=at(9), state="settled", deed_id=d2,
                      detail={"doom": {"kind": "bot", "by": "moot",
                                       "owed": 480}})
    # C lay with the lord's wife: the lord is the betrayed
    d3 = deeds.record(conn, "intimacy", C, partner_ids=(spouse,),
                      fort_id=fort, county_id=county, minute=at(5),
                      facts=("married_other",), deed_id="deed_ui_betrayal")
    deeds.learn(conn, pid, d3, "told", at(5), feel=False, queue=False)

    # ---- witnessed or told: by the doer ---------------------------------
    # G killed H (the gravest) - told; before the church court
    d4 = deeds.record(conn, "murder", G, victim_id=H, fort_id=fort,
                      county_id=county, minute=at(4), crime_key="murder",
                      deed_id="deed_ui_murder_h")
    deeds.learn(conn, pid, d4, "told", at(4), feel=False, queue=False)
    k4 = je.mint_case(conn, "ui_murder_h", "murder", G, accuser_id=W1,
                      victim_id=H, fort_id=fort, county_id=county,
                      minted_minute=at(4), court="church", state="accused",
                      deed_id=d4)
    # D took from E (seen), and later D and E... (told): a lesser group
    d5 = deeds.record(conn, "theft", D, victim_id=E, fort_id=fort,
                      county_id=county, minute=at(1), crime_key="theft",
                      deed_id="deed_ui_theft_e", ref_id="purse_" + E)
    deeds.learn(conn, pid, d5, "saw", at(1), feel=False, queue=False)
    d6 = deeds.record(conn, "cheating", D, fort_id=fort, county_id=county,
                      minute=at(6), crime_key="theft",
                      deed_id="deed_ui_dice_d")
    deeds.learn(conn, pid, d6, "told", at(6), feel=False, queue=False)

    # ---- your own deeds ---------------------------------------------------
    # he took a purse; W1 and W2 saw: an unpressed grievance stands
    d7 = deeds.record(conn, "theft", pid, victim_id=E, fort_id=fort,
                      county_id=county, minute=at(1, 14), crime_key="theft",
                      deed_id="deed_ui_theft_by_lord", ref_id="purse_" + E,
                      witnesses=())
    deeds.learn(conn, W1, d7, "saw", at(1, 14), feel=False, queue=False)
    deeds.learn(conn, W2, d7, "saw", at(1, 14), feel=False, queue=False)
    k7 = je.mint_case(conn, "ui_theft_by_lord", "theft", pid, victim_id=E,
                      fort_id=fort, county_id=county, minted_minute=at(1, 14),
                      state="grievance", deed_id=d7)
    # and a quiet tenderness with his wife that nobody saw
    d8 = deeds.record(conn, "tenderness", pid, partner_ids=(spouse,),
                      fort_id=fort, county_id=county, minute=at(3),
                      deed_id="deed_ui_tender_wife")
    # embezzlement, pressed to the shire: his own matter
    d9 = deeds.record(conn, "embezzlement", pid, fort_id=fort,
                      county_id=county, minute=at(12), crime_key="embezzlement",
                      deed_id="deed_ui_embezzle_lord")
    deeds.learn(conn, H, d9, "saw", at(12), feel=False, queue=False)
    k9 = je.mint_case(conn, "ui_embezzle_lord", "embezzlement", pid,
                      accuser_id=H, fort_id=fort, county_id=county,
                      minted_minute=at(12), court="shire",
                      state="bound_over", deed_id=d9)
    out.update(d_theft_lord=d1, d_poison_wife=d2, d_betrayal=d3,
               d_murder_h=d4, d_theft_e=d5, d_dice_d=d6, d_theft_by_lord=d7,
               d_tender=d8, d_embezzle=d9, case_theft_lord=k1,
               case_poison_wife=k2, case_murder_h=k4, case_grievance=k7,
               case_shire=k9)
    return out


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------

def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths
    from db import deeds
    from db import drama_engine as de
    from db import justice_engine as je
    from db import moot_probe as mp

    print("=== deeds UI probe (Crimes & Punishment C5b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        deeds.configure(conn)
        from db import moot_session as ms
        ms.ensure_schema(conn)
        pid, county, fort = mp._player_seat(conn)
        check("the player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return finish()
        import justice_api
        justice_api.configure(conn)

        # B0. a lord with no deeds reads empty groups
        empty = justice_api.player_deeds(conn, pid)
        # (a soul is born with secrets of his own: world-gen deeds are his;
        # and since 2026-10-22 the lord is an intimate knower of the forge's
        # secrets, so world-gen deeds of others may sit in `witnessed` too)
        check("a lord with no deeds staged: nothing done to him, nothing "
              "witnessed, only what he was born with",
              not _played(empty["done_to_you"])
              and not _played_groups(empty["witnessed"])
              and all(r["origin"] == "worldgen" for r in empty["yours"]),
              str(empty)[:300])

        now_abs = int(de.now_abs(conn))
        S = stage_deeds(conn, pid, fort, county, now_abs)
        v = justice_api.player_deeds(conn, pid)

        # A. order
        dty = v["done_to_you"]
        ids = [r["id"] for r in dty]
        check("done-to-you holds the theft, the poisoning of his wife and the "
              "betrayal, newest first",
              ids == [S["d_theft_lord"], S["d_betrayal"], S["d_poison_wife"]],
              str(ids))
        check("...the betrayal is marked betrayed (he is the wronged spouse)",
              dty[1].get("betrayed") is True, str(dty[1]))
        staged = _played_groups(v["witnessed"])
        gids = [g["doer_id"] for g in staged]
        check("witnessed: grouped by the doer, the gravest group first (the "
              "murderer before the thief)",
              gids == [S["G"], S["D"]], str(gids))
        dgroup = _played(staged[1]["deeds"]) if len(staged) > 1 else []
        check("...a group's deeds newest first",
              [r["id"] for r in dgroup] == [S["d_theft_e"], S["d_dice_d"]],
              str([r["id"] for r in dgroup]))
        yids = [r["id"] for r in v["yours"] if r["origin"] != "worldgen"]
        check("yours: his own three deeds, newest first",
              yids == [S["d_theft_by_lord"], S["d_tender"], S["d_embezzle"]],
              str(yids))
        theft = v["yours"][0]
        check("...who saw it rides the row (seen_by)",
              {s["id"] for s in theft["seen_by"]} == {S["W1"], S["W2"]}
              and theft["seen_line"].startswith("Seen by "), str(theft))
        check("...a deed no one saw says so",
              v["yours"][1]["seen_by"] == []
              and "No soul" in v["yours"][1]["seen_line"], str(v["yours"][1]))

        # B. words
        every = (dty + [r for g in v["witnessed"] for r in g["deeds"]]
                 + v["yours"])
        check("every row has the server's sentence and no renderer status "
              "tail", all(r["text"] and "; it " not in r["text"]
                          and "the doom spoken on it" not in r["text"]
                          for r in every),
              str([r["text"] for r in every if not r["text"]
                   or "; it " in r["text"]]))
        check("every row carries a date (a born secret has none) and a "
              "status key",
              all((r["date"] or r["origin"] == "worldgen") and r["status"]
                  for r in every), str(every)[:300])

        # C. status
        by = {r["id"]: r for r in every}
        check("status: the pressed theft waits on the moot",
              by[S["d_theft_lord"]]["status"] == "pressed"
              and "before the moot" in by[S["d_theft_lord"]]["status_label"],
              str(by[S["d_theft_lord"]]))
        check("status: the poisoning is doomed",
              by[S["d_poison_wife"]]["status"] == "doomed"
              and by[S["d_poison_wife"]]["status_label"].startswith("Doomed"),
              str(by[S["d_poison_wife"]]))
        check("status: the church case reads 'before the church court'",
              by[S["d_murder_h"]]["status"] == "church", str(by[S["d_murder_h"]]))
        check("status: his unpressed theft is unpressed",
              by[S["d_theft_by_lord"]]["status"] == "unpressed",
              str(by[S["d_theft_by_lord"]]))
        check("status: his embezzlement is before the shire",
              by[S["d_embezzle"]]["status"] == "shire",
              str(by[S["d_embezzle"]]))
        check("status: a deed with no case and no crime has no status label",
              by[S["d_tender"]]["status"] == "none"
              and not by[S["d_tender"]]["status_label"])
        conn.execute("MATCH (d:Deed {id: $d}) SET d.absolved = true",
                     {"d": S["d_theft_e"]})
        again = justice_api.player_deeds(conn, pid)
        check("status: an absolved deed reads absolved",
              [r for g in again["witnessed"] for r in g["deeds"]
               if r["id"] == S["d_theft_e"]][0]["status"] == "absolved")

        # D. the roll
        roll = justice_api.get_cases()
        against = {r["id"]: r for r in roll["against"]}
        gr = against.get(S["case_grievance"])
        check("the Moot Roll shows the GRIEVANCE against the player",
              bool(gr) and gr["line"].startswith(
                  "A grievance stands against you: "), str(roll["against"]))
        check("...it names who saw it, and speaks of 'you'",
              bool(gr) and " saw you " in gr["line"]
              and (justice_api._name_of(S["W1"]) in gr["line"]
                   or justice_api._name_of(S["W2"]) in gr["line"]),
              gr["line"] if gr else "")
        check("...the shire matter stays `mine` (not repeated in `against`)",
              (roll["mine"] or {}).get("id") == S["case_shire"]
              and S["case_shire"] not in against, str(roll["mine"]))
        check("the church case lists under `church`, not `bound`",
              [r["id"] for r in roll["church"]] == [S["case_murder_h"]]
              and all(r["id"] != S["case_murder_h"] for r in roll["bound"]),
              str(roll["church"]))
        mv = roll["moot"] or {}
        check("the moot carries its judge line and the morning notice",
              bool(mv.get("judge_line")) and mv.get("morning_line", "")
              .startswith("The moot sits at nine in the great hall."),
              str(mv)[:300])

        # E. dossier
        dg = justice_api.deeds_for_dossier(conn, pid, S["G"])
        check("dossier: 'what you know of them' lists the murder",
              [r["id"] for r in _played(dg.get("theirs"))] == [S["d_murder_h"]],
              str(dg))
        dw = justice_api.deeds_for_dossier(conn, pid, S["W1"])
        check("dossier: 'what they know of you' lists his theft they saw",
              [r["id"] for r in dw.get("yours", [])]
              == [S["d_theft_by_lord"]], str(dw))
        ds = justice_api.deeds_for_dossier(conn, pid, S["spouse"])
        check("dossier: his wife's page lists the lover he was told of",
              [r["id"] for r in _played(ds.get("theirs"))] == [S["d_betrayal"]],
              str(ds))
        de_ = justice_api.deeds_for_dossier(conn, pid, S["E"])
        check("dossier: a soul who did and saw nothing gets {}",
              # (the `record` side is a list of milestone strings, not rows)
              not _played(de_.get("theirs")) and not _played(de_.get("yours")),
              str(de_))
        none = justice_api.deeds_for_dossier(conn, pid, pid)
        check("dossier: the lord's own page carries none", none == {})
    finally:
        del conn
        db.close()
    finish()


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
