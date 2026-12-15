"""
deed_names_probe.py - a deed line names only the souls the READER knows by
name (user rule, 2026-10-11): "if they witness something but don't know
their name, it's only fair the name doesn't get attached to the deed from
that person's perspective."

The Deed stays one stored fact with the true ids; only the rendering for a
reader changes, at read time. Pins, through the real renderers on a world
copy:
  A. render_known / known_lines for an NPC reader with no KNOWS_NAME to the
     doer: a descriptor ('a ...'), never the name; after ensure_knows_name
     the same call names the soul.
  B. the player's Journal (player_deeds) and dossier (deeds_for_dossier)
     likewise.
  C. 'saw_unknown' still reads 'someone'; the stored deed is untouched.

Run through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deed_names_probe
"""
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


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


def _forget(conn, a, b):
    for x, y in ((a, b), (b, a)):
        try:
            conn.execute("MATCH (p:Character {id: $a})-[r:KNOWS_NAME]->"
                         "(q:Character {id: $b}) DELETE r", {"a": x, "b": y})
        except Exception:
            pass


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths, deeds, name_knowledge as nk
    from db import drama_engine as de
    from db import justice_engine as je
    from db import moot_probe as mp

    print("=== deed names probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    je.configure(conn)
    deeds.configure(conn)
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        check("the player holds a county seat", False)
        return finish()
    import justice_api
    justice_api.configure(conn)
    now = int(de.now_abs(conn))
    res = [r[0] for r in _rows(conn, """
        MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
              <-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
          AND coalesce(c.is_placeholder, false) = false
          AND NOT 'Player' IN c.roles
        RETURN DISTINCT c.id ORDER BY c.id""", {"fid": fort})]
    if len(res) < 4:
        check("enough residents", False, str(len(res)))
        return finish()
    doer, victim, reader, other = res[:4]
    names = {c: _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                      {"c": c})[0][0] for c in (doer, victim, reader, other)}

    d = deeds.record(conn, "assault", doer, victim_id=victim,
                     fort_id=fort, county_id=county, minute=now - 600,
                     crime_key="assault", deed_id="deed_names_probe")
    deeds.learn(conn, reader, d, "saw", now - 600, feel=False, queue=False)
    deeds.learn(conn, pid, d, "told", now - 600, feel=False, queue=False)
    deed = deeds.get(conn, d)

    # A. NPC reader
    for x in (doer, victim):
        _forget(conn, reader, x)
    line = deeds.render_known(conn, reader, deed, "saw", now)
    check("A1 a reader who does not know the doer is given no name",
          names[doer] not in line and names[victim] not in line
          and line.startswith("You saw "), line)
    check("A2 ...but a lowercase descriptor mid-sentence",
          line.startswith("You saw a ") or line.startswith("You saw an "),
          line)
    block = deeds.known_lines(conn, reader, (), names[doer], now)
    check("A3 known_lines never leaks the unlearned name",
          not any(names[doer] in b for b in block), str(block))
    nk.ensure_knows_name(conn, reader, doer, "probe", now)
    line2 = deeds.render_known(conn, reader, deed, "saw", now)
    check("A4 after KNOWS_NAME the same call names the doer",
          names[doer] in line2 and names[victim] not in line2, line2)
    nk.ensure_knows_name(conn, reader, victim, "probe", now)
    line3 = deeds.render_known(conn, reader, deed, "saw", now)
    check("A5 ...and the victim once learned", names[victim] in line3, line3)
    check("A6 raw render (no reader, the court's record) keeps names",
          names[doer] in deeds.render_known(conn, "", deed, "told", now))
    un = deeds.render_known(conn, reader, deed, "saw_unknown", now)
    check("A7 saw_unknown still says 'someone'", "someone" in un, un)

    # B. the player
    _forget(conn, pid, doer)
    _forget(conn, pid, victim)
    v = justice_api.player_deeds(conn, pid)
    rows = [r for g in v["witnessed"] for r in g["deeds"]] + v["done_to_you"]
    mine = [r for r in rows if r["id"] == d]
    check("B1 journal row exists", len(mine) == 1)
    if mine:
        check("B2 journal text names neither unknown soul",
              names[doer] not in mine[0]["text"]
              and names[victim] not in mine[0]["text"], mine[0]["text"])
    grp = [g for g in v["witnessed"] if g["doer_id"] == doer]
    check("B3 the group header is a capitalised descriptor",
          bool(grp) and names[doer] not in grp[0]["doer"]
          and grp[0]["doer"][:1].isupper(), str(grp[:1]))
    dos = justice_api.deeds_for_dossier(conn, pid, doer)
    theirs = dos.get("theirs", [])
    txt = " ".join(r["text"] for r in theirs)
    check("B4 dossier 'what you know of them' leaves the name out",
          d in [r["id"] for r in theirs] and names[doer] not in txt, txt)
    nk.ensure_knows_name(conn, pid, doer, "probe", now)
    v2 = justice_api.player_deeds(conn, pid)
    mine2 = [r for g in v2["witnessed"] for r in g["deeds"] if r["id"] == d]
    check("B5 once the lord learns the name the journal names the doer",
          bool(mine2) and names[doer] in mine2[0]["text"], str(mine2[:1]))
    grp2 = [g for g in v2["witnessed"] if g["doer_id"] == doer]
    check("B6 ...and the group header too",
          bool(grp2) and grp2[0]["doer"] == names[doer], str(grp2[:1]))

    # his own deed: who saw it
    own = deeds.record(conn, "assault", pid, victim_id=victim,
                       fort_id=fort, county_id=county, minute=now - 300,
                       crime_key="assault", deed_id="deed_names_probe_own")
    deeds.learn(conn, other, own, "saw", now - 300, feel=False, queue=False)
    _forget(conn, pid, other)
    v3 = justice_api.player_deeds(conn, pid)
    orow = [r for r in v3["yours"] if r["id"] == own]
    check("B7 'Seen by' does not name a witness the lord cannot name",
          bool(orow) and names[other] not in orow[0]["seen_line"],
          str(orow[:1]))

    # C. stored deed untouched
    again = deeds.get(conn, d)
    check("C1 the stored deed still holds the true ids",
          again.get("victim_id") == victim
          and doer in [c for c, r in deeds.involved(conn, d) if r == "actor"])

    # D. keyword recall (the plan's fallback): talk of a WRONG recalls the
    # reader's best known deed of that family even when no name is said.
    for i in range(5):
        di = deeds.record(conn, "assault", doer, victim_id=victim,
                          fort_id=fort, county_id=county,
                          minute=now - 200 + i, crime_key="assault",
                          deed_id=f"deed_names_probe_v{i}")
        deeds.learn(conn, reader, di, "saw", now - 200 + i, feel=False,
                    queue=False)
    th = deeds.record(conn, "theft", doer, victim_id=victim, fort_id=fort,
                      county_id=county, minute=now - 9000, crime_key="theft",
                      deed_id="deed_names_probe_theft")
    deeds.learn(conn, reader, th, "saw", now - 9000, feel=False, queue=False)
    plain = deeds.known_lines(conn, reader, (), "a fine morning for it", now)
    stole = deeds.known_lines(conn, reader, (), "who stole the silver?", now)
    check("D1 plain talk recalls only the pressing deeds",
          len(plain) == deeds.KNOWN_PRESSING, str(len(plain)))
    check("D2 talk of a theft recalls the known theft beyond them",
          len(stole) == deeds.KNOWN_PRESSING + 1, str(stole[-1:]))
    check("D3 the word families read off the talk",
          deeds._talk_families("he was murdered on the road") == {"violence"}
          and deeds._talk_families("the thief!") == {"theft"}
          and not deeds._talk_families("a fine morning"))
    finish()


if __name__ == "__main__":
    main()
