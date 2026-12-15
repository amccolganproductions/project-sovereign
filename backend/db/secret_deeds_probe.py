"""
secret_deeds_probe.py — a soul's secrets live in the Deed store (Crimes &
Punishment C1), and every pure secret_store function answers the SAME over
secret_store.read(conn, cid) as it did over the old Character.secret JSON.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe secret_deeds_probe

THE FIXTURE. The runner boots the world copy first, and the boot already runs
the revision-6 doctor, so a booted copy has an empty column. So the probe
makes the "before" itself, two ways, and checks both:
  * REAL SOULS — whatever the copy already holds is put BACK in the column
    (ss.dump of read) and its world-gen deeds are deleted, then the doctor is
    run on that: the world's own secrets, in the old shape, migrated afresh.
    (An unbooted copy, --raw-world, has the column filled already: used as is.)
  * FIXTURE SOULS — every shape on purpose: legacy prose, kindless, several
    kinds, a quiet domain secret, a two-way Adulterer pair, an Incestuous
    pair, a Secret Child, known_to, since, a one-sided pair.

Sections:
  A. before/after: load, texts, joined, first, partner_ids, of_kind,
     revealed_by, truth_of — equal per soul (known_to as a SET; deed_id ignored)
  B. the doctor: column empty after, idempotent, a re-filled column converges
     on the same deeds
  C. a two-way pair is ONE deed, both souls INVOLVED_IN, each soul's own text
  D. truth_of indexes agree with add_knower; add_knower_and_write marks the
     right secret; write(read) round-trips
  E. a deed done in play (record_intimacy by a married soul, then a witness)
     appears in read() of the actor, and a write(read) does not erase it
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import secret_store as ss  # noqa: E402
from db import deeds  # noqa: E402
from db import world_doctors as wd  # noqa: E402

PASS = 0
FAIL = 0
FAILED = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


DOB = datetime.date(1030, 3, 1)


def _soul(conn, cid, secret=""):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, dob: $dob, "
        "roles: [], visible_traits: [], hidden_traits: [], "
        "physical_traits: [], physique: '', health: 100, "
        "temp_traits: '[]', secret: $s})",
        {"id": cid, "dob": DOB, "s": secret})


def _column(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.secret",
               {"id": cid})
    return (row[0] if row else "") or ""


def _set_column(conn, cid, raw):
    conn.execute("MATCH (c:Character {id: $id}) SET c.secret = $s",
                 {"id": cid, "s": raw})


def _count(conn, q):
    return _rows(conn, q)[0][0]


# ---------------------------------------------------------------------------
# The snapshot: every pure function, over a raw string OR a list of entries
# ---------------------------------------------------------------------------

def _norm_entry(e):
    return (e["text"], e.get("kind"), e.get("with"), e.get("since"),
            frozenset(e.get("known_to") or ()))


def snapshot(src):
    """src: the raw column string (before) or read()'s list (after)."""
    ents = ss.load(src)
    kinds = sorted({e["kind"] for e in ents if e.get("kind")})
    snap = {
        "load": [_norm_entry(e) for e in ents],
        "texts": ss.texts(src),
        "joined": ss.joined(src),
        "first": ss.first(src),
        "partner_ids": ss.partner_ids(src),
        "of_kind": {k: [_norm_entry(e) for e in ss.of_kind(src, k)]
                    for k in kinds},
        "revealed_by": {k: ss.revealed_by(src, [k]) for k in kinds},
        "revealed_all": ss.revealed_by(src, kinds),
        "revealed_none": ss.revealed_by(src, []),
        "truth": {},
    }
    for e in ents:
        k = e.get("kind")
        if not k:
            continue
        snap["truth"][(k, None)] = ss.truth_of(src, k)
        if e.get("with"):
            snap["truth"][(k, e["with"])] = ss.truth_of(src, k, e["with"])
    return snap


def diff(a, b):
    out = []
    for key in a:
        if a[key] != b.get(key):
            out.append(f"{key}: {a[key]!r} != {b.get(key)!r}")
    return out


# ---------------------------------------------------------------------------

L1, L2 = "sd_lady", "sd_reynold"
I1, I2 = "sd_brother", "sd_sister"
BARE, KINDLESS, MULTI, DEBT = "sd_bare", "sd_kindless", "sd_multi", "sd_debt"
ONESIDE, ONESIDE_P = "sd_oneside", "sd_oneside_p"
KNOWER, KNOWER2 = "sd_knower", "sd_knower2"
FIXTURE_IDS = [L1, L2, I1, I2, BARE, KINDLESS, MULTI, DEBT, ONESIDE,
               ONESIDE_P, KNOWER, KNOWER2]


def build_fixtures(conn):
    for cid in FIXTURE_IDS:
        _soul(conn, cid)
    raw = {
        L1: [{"text": "I have lain with Reynold since the spring.",
              "kind": "Adulterer", "with": L2, "since": "1064",
              "known_to": []}],
        L2: [{"text": "The lady comes to my loft by night.",
              "kind": "Adulterer", "with": L1, "since": "1064",
              "known_to": []}],
        I1: [{"text": "My sister and I share a bed.", "kind": "Incestuous",
              "with": I2, "since": "1060", "known_to": []}],
        I2: [{"text": "I lie with my own brother.", "kind": "Incestuous",
              "with": I1, "since": "1060", "known_to": []}],
        BARE: "I keep a secret nobody wrote a kind for.",
        KINDLESS: [{"text": "A hidden thing, no token.", "kind": None,
                    "with": None, "since": None, "known_to": []},
                   {"text": "Another hidden thing.", "kind": None,
                    "with": None, "since": "1050", "known_to": []}],
        MULTI: [{"text": "I owe the smith four shillings.", "kind": "coin",
                 "with": None, "since": None, "known_to": []},
                {"text": "I took the tithe-grain.", "kind": "Thief",
                 "with": None, "since": "1065", "known_to": [KNOWER, KNOWER2]},
                {"text": "I have a child by Reynold's wife.",
                 "kind": "Secret Child", "with": None, "since": None,
                 "known_to": []},
                {"text": "I am a vampire.", "kind": "Vampire", "with": None,
                 "since": None, "known_to": [KNOWER]}],
        DEBT: [{"text": "I hide a debt.", "kind": "coin", "with": None,
                "since": None, "known_to": []}],
        # a pair named by one side only
        ONESIDE: [{"text": "I lie with a married woman.", "kind": "Adulterer",
                   "with": ONESIDE_P, "since": None, "known_to": []}],
    }
    for cid, v in raw.items():
        _set_column(conn, cid, v if isinstance(v, str)
                    else json.dumps(v, ensure_ascii=False))


def read_bulk_timed(conn, cids):
    import time
    t = time.time()
    got = ss.read_bulk(conn, cids)
    return got, time.time() - t


def stage_real_souls(conn):
    """Put the world's own secrets back in the column in the OLD shape, and
    clear their deeds, so the doctor migrates them afresh. Returns the cids
    staged (an unbooted copy already has them in the column)."""
    have = _rows(conn, "MATCH (c:Character) WHERE c.secret IS NOT NULL AND "
                       "c.secret <> '' RETURN c.id ORDER BY c.id")
    fixtures = set(FIXTURE_IDS)
    if [r for r in have if r[0] not in fixtures]:
        return sorted(r[0] for r in have if r[0] not in fixtures), "raw"
    staged = {}
    holders = _rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                          "WHERE r.text <> '' RETURN DISTINCT c.id "
                          "ORDER BY c.id")
    for (cid,) in holders:
        if cid in fixtures:
            continue
        staged[cid] = ss.dump(ss.read(conn, cid))
    for cid, raw in staged.items():
        _set_column(conn, cid, raw)
    for (did,) in _rows(conn, "MATCH (d:Deed) WHERE d.origin = 'worldgen' "
                              "RETURN d.id ORDER BY d.id"):
        conn.execute("MATCH (d:Deed {id: $d}) DETACH DELETE d", {"d": did})
    return sorted(c for c, r in staged.items() if r), "restaged"


# ---------------------------------------------------------------------------

def main():
    print("=== secret deeds probe (Crimes & Punishment C1) ===")
    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        deeds.configure(conn)
        build_fixtures(conn)
        real, how = stage_real_souls(conn)
        print(f"\nreal souls with secrets: {len(real)} ({how})")

        # (a) BEFORE: every soul with a non-empty column
        holders = [r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.secret IS NOT NULL AND "
                  "c.secret <> '' RETURN c.id ORDER BY c.id")]
        raws = {cid: _column(conn, cid) for cid in holders}
        before = {cid: snapshot(raws[cid]) for cid in holders}
        # souls that hold NOTHING now must still hold nothing after (sample)
        sample_empty = [r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.secret = '' OR "
                  "c.secret IS NULL RETURN c.id ORDER BY c.id LIMIT 400")]
        sample_empty = [c for c in sample_empty if c not in holders
                        and c not in FIXTURE_IDS]

        print("\nA. the doctor, before and after")
        check("the fixture souls are all in the column before",
              all(c in holders for c in (L1, L2, I1, I2, BARE, KINDLESS,
                                         MULTI, DEBT, ONESIDE)))
        wd._mig_secrets_to_deeds(conn)

        # (b) the column is empty
        left = _count(conn, "MATCH (c:Character) WHERE c.secret IS NOT NULL "
                            "AND c.secret <> '' RETURN count(c)")
        check("the column is empty after the doctor", left == 0, str(left))

        # (c)/(d) AFTER, per soul
        bad = []
        for cid in holders:
            after = snapshot(ss.read(conn, cid))
            d = diff(before[cid], after)
            if d:
                bad.append((cid, d))
        check(f"every pure function agrees, per soul ({len(holders)} souls)",
              not bad, str(bad[:3]))
        for cid in (L1, L2, I1, I2, BARE, KINDLESS, MULTI, DEBT, ONESIDE):
            d = diff(before[cid], snapshot(ss.read(conn, cid)))
            check(f"fixture {cid}: equal", not d, str(d))
        # a soul with no secret before has none after (a partner named by
        # one side only would be handed a rendered line otherwise)
        extra = [c for c in sample_empty if ss.read(conn, c)]
        check("souls that held nothing still hold nothing", not extra,
              str(extra[:5]))
        # (Pairs: `since` and `known_to` are the DEED's -- see section B.)
        # A world-gen deed is held only by the souls dealt a sentence of it:
        # a partner named by one side only held NOTHING before, and the
        # opening hook's "holds no secret text" skip relies on it (found by
        # opening_hook_probe E2: entries_of used to render the partner a line).
        part = ss.read(conn, ONESIDE_P)
        check("a partner named by one side only is NOT handed a secret "
              "(world-gen deeds are held by their sentences alone)",
              not part, str(part))

        # B. idempotent
        print("\nB. idempotent")
        _soul(conn, "sd_asym_a")
        _soul(conn, "sd_asym_b")
        ss.write(conn, "sd_asym_a", [{"text": "a", "kind": "Adulterer",
                                      "with": "sd_asym_b", "since": "1060",
                                      "known_to": [KNOWER]}])
        ss.write(conn, "sd_asym_b", [{"text": "b", "kind": "Adulterer",
                                      "with": "sd_asym_a", "since": None,
                                      "known_to": []}])
        ra, rb = ss.read(conn, "sd_asym_a"), ss.read(conn, "sd_asym_b")
        check("a pair's `since` and `known_to` are the DEED's: both lovers "
              "read the same",
              ra[0]["since"] == rb[0]["since"] == "1060"
              and ra[0]["known_to"] == rb[0]["known_to"] == [KNOWER]
              and ra[0]["text"] == "a" and rb[0]["text"] == "b",
              f"{ra} {rb}")

        def counts():
            return (
                _count(conn, "MATCH (d:Deed) RETURN count(d)"),
                _count(conn, "MATCH ()-[r:INVOLVED_IN]->() RETURN count(r)"),
                _count(conn, "MATCH ()-[r:KNOWS_DEED]->() RETURN count(r)"))

        c1 = counts()
        wd._mig_secrets_to_deeds(conn)
        check("running the doctor twice changes nothing", counts() == c1,
              f"{c1} -> {counts()}")
        for cid in holders:
            _set_column(conn, cid, raws[cid])
        wd._mig_secrets_to_deeds(conn)
        check("a re-filled column converges on the same deeds",
              counts() == c1, f"{c1} -> {counts()}")
        bad = [cid for cid in holders
               if diff(before[cid], snapshot(ss.read(conn, cid)))]
        check("...and the same answers", not bad, str(bad[:3]))
        left = _count(conn, "MATCH (c:Character) WHERE c.secret IS NOT NULL "
                            "AND c.secret <> '' RETURN count(c)")
        check("...and the column is empty again", left == 0, str(left))

        # C. a pair is ONE deed
        print("\nC. a two-way pair is one deed")
        for a, b, tok, ta, tb in (
                (L1, L2, "Adulterer", "I have lain with Reynold since the "
                 "spring.", "The lady comes to my loft by night."),
                (I1, I2, "Incestuous", "My sister and I share a bed.",
                 "I lie with my own brother.")):
            rows = _rows(conn,
                         "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                         "WHERE c.id IN [$a, $b] AND d.ref_id = $t "
                         "RETURN d.id, c.id, r.role, r.text ORDER BY c.id",
                         {"a": a, "b": b, "t": tok})
            ids = {r[0] for r in rows}
            by = {r[1]: r for r in rows}
            check(f"{tok}: ONE deed, both souls INVOLVED_IN",
                  len(ids) == 1 and set(by) == {a, b}, str(rows))
            check(f"{tok}: each soul's own text on its own edge",
                  by.get(a, [0, 0, 0, ""])[3] == ta
                  and by.get(b, [0, 0, 0, ""])[3] == tb, str(rows))
            check(f"{tok}: actor and partner",
                  len(by) == 2 and {by[a][2], by[b][2]} == {"actor", "partner"},
                  str(rows))
            kd = _rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind, "
                             "d.ongoing, d.origin",
                       {"d": next(iter(ids))}) if ids else []
            check(f"{tok}: an ongoing world-gen intimacy",
                  bool(kd) and kd[0][0] == "intimacy" and bool(kd[0][1])
                  and kd[0][2] == "worldgen", str(kd))
        inc_ids = [r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $a})-[:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.ref_id = 'Incestuous' RETURN d.id", {"a": I1})]
        incest = deeds.get(conn, inc_ids[0]) if inc_ids else None
        check("the incest deed carries the kin fact",
              bool(incest) and "kin" in incest["facts"], str(incest))
        multi = ss.read(conn, MULTI)
        check("MULTI keeps its order across four kinds",
              [e["kind"] for e in multi]
              == ["coin", "Thief", "Secret Child", "Vampire"],
              str([e["kind"] for e in multi]))
        check("MULTI: each fixture entry is its own concealment deed",
              len({e["deed_id"] for e in multi}) == 4)

        # D. truth_of / add_knower / round trip
        print("\nD. truth_of, add_knower, round trip")
        ent = ss.read(conn, MULTI)
        check("truth_of finds Thief at index 1 on the read list",
              ss.truth_of(ent, "Thief") == 1
              and ss.truth_of(ent, "Murderer") is None)
        check("secret_truth_of (the graph door) agrees",
              ss.secret_truth_of(conn, MULTI, "Thief") == 1
              and ss.secret_truth_of(conn, MULTI, "Vampire") == 3
              and ss.secret_truth_of(conn, L1, "Adulterer", L2) == 0
              and ss.secret_truth_of(conn, L1, "Adulterer", "nobody") is None)
        idx = ss.truth_of(ent, "Secret Child")
        marked = ss.add_knower(ent, idx, "sd_new")
        check("add_knower marks exactly the entry truth_of found",
              [("sd_new" in e["known_to"]) for e in marked]
              == [i == idx for i in range(len(marked))],
              str([e["known_to"] for e in marked]))
        got = ss.add_knower_and_write(conn, MULTI, "Secret Child", KNOWER2)
        after = ss.read(conn, MULTI)
        check("add_knower_and_write returns truth_of's index",
              got == idx, str((got, idx)))
        check("...and the knower sits on that entry (and Thief's own)",
              [(KNOWER2 in e["known_to"]) for e in after]
              == [i in (idx, 1) for i in range(len(after))],
              str([e["known_to"] for e in after]))
        check("add_knower_and_write refuses a missing kind",
              ss.add_knower_and_write(conn, DEBT, "Vampire", KNOWER) is None)
        n_before = counts()
        ss.add_and_write(conn, DEBT, "I stole the bishop's ring.",
                         kind="Thief")
        check("add_and_write gives a soul one more secret, kept in order",
              [e["kind"] for e in ss.read(conn, DEBT)] == ["coin", "Thief"])
        check("...which is a new deed", counts()[0] == n_before[0] + 1,
              f"{n_before} -> {counts()}")

        bad = []
        for cid in holders + [DEBT]:
            r1 = ss.read(conn, cid)
            ss.write(conn, cid, r1)
            r2 = ss.read(conn, cid)
            if [_norm_entry(e) for e in r1] != [_norm_entry(e) for e in r2]:
                bad.append(cid)
        check("write(read) round-trips unchanged", not bad, str(bad[:3]))
        c2 = counts()
        for cid in holders:
            ss.write(conn, cid, ss.read(conn, cid))
        check("...and mints no deed", counts() == c2, f"{c2} -> {counts()}")
        ss.write(conn, DEBT, [e for e in ss.read(conn, DEBT)
                              if e["kind"] != "Thief"])
        check("write drops an entry the soul no longer holds",
              [e["kind"] for e in ss.read(conn, DEBT)] == ["coin"])
        ss.write(conn, DEBT, [])
        check("write([]) empties a soul", ss.read(conn, DEBT) == [])

        # E. a deed done in play
        print("\nE. a deed done in play survives")
        M, S, X, W = "sd_married", "sd_spouse", "sd_other", "sd_witness"
        for cid in (M, S, X, W):
            _soul(conn, cid)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
                     {"a": M, "b": S})
        ss.write(conn, M, [{"text": "I hide a debt.", "kind": "coin"}])
        base = ss.read(conn, M)
        did = deeds.record_intimacy(conn, M, X, place_id="", minute=900000,
                                    witnesses=[W])
        check("record_intimacy made a deed for a married soul",
              bool(did), str(did))
        # Past as Deeds D5: the act is an OCCURRENCE; the secret the soul
        # holds is the AFFAIR (its parent), seen by W
        par = (deeds.get(conn, did) or {}).get("part_of") or ""
        got = ss.read(conn, M)
        check("the act is an occurrence of a parent affair, which is the secret",
              bool(par) and not any(e.get("deed_id") == did for e in got), par)
        play = [e for e in got if e.get("deed_id") == par]
        check("the actor's read() gains the play deed as an extra entry",
              len(got) == len(base) + 1 and len(play) == 1, str(got))
        check("...with the other party and the witness's knowledge",
              bool(play) and play[0]["with"] == X
              and W in play[0]["known_to"], str(play))
        check("...and its own entry kept first (the old list order)",
              got[0]["kind"] == "coin" and got[-1]["deed_id"] == par)
        check("the partner holds it too", any(
            e.get("deed_id") == par for e in ss.read(conn, X)))
        check("the witness does NOT hold it (saw it, did not do it)",
              not any(e.get("deed_id") in (did, par) for e in ss.read(conn, W)))
        ss.write(conn, M, got)
        after = ss.read(conn, M)
        check("write(read) does not erase the play deed",
              deeds.get(conn, did) is not None
              and [_norm_entry(e) for e in after]
              == [_norm_entry(e) for e in got], str(after))
        ss.write(conn, M, [e for e in got if e["kind"] == "coin"])
        check("a rewrite that drops it still leaves the deed done",
              deeds.get(conn, did) is not None
              and any(e.get("deed_id") == par for e in ss.read(conn, M)))
        ss.write(conn, M, [])
        check("write([]) removes only the soul's own sentences",
              deeds.get(conn, did) is not None
              and [e["kind"] for e in ss.read(conn, M)] == ["intimacy"],
              str(ss.read(conn, M)))

        # F. the bulk reader answers EXACTLY what the per-soul one does
        print("\nF. read_bulk == read, soul for soul")
        from db import char_query as _cq
        for cid in ("sd_thief", "sd_victim"):
            _soul(conn, cid)
        theft = deeds.record(conn, "theft", "sd_thief", victim_id="sd_victim",
                             minute=900100, witnesses=[W])
        check("a theft recorded in play is a secret of the thief's "
              "(a rendered line)",
              any(e.get("deed_id") == theft for e in ss.read(conn, "sd_thief")))
        everyone = sorted(_cq.involved_souls(conn) | set(holders)
                          | {M, S, X, W, ONESIDE_P, DEBT, "sd_thief",
                             "sd_victim"})
        t_bulk = read_bulk_timed(conn, everyone)
        bulk, secs = t_bulk
        single = {c: ss.read(conn, c) for c in everyone}
        bad = [c for c in everyone if bulk.get(c) != single[c]]
        check(f"read_bulk == read for {len(everyone)} souls "
              f"(fixtures, real holders, play deeds, empties)",
              not bad, str([(c, bulk.get(c), single[c]) for c in bad[:2]]))
        check("...the play deed is among them (the rendered path is covered)",
              any(e.get("deed_id") == par for e in bulk.get(M, [])))
        check("secrets_map names exactly the souls that hold something",
              set(_cq.secrets_map(conn)) == {c for c in everyone
                                             if single[c]},
              str(sorted(set(_cq.secrets_map(conn))
                         ^ {c for c in everyone if single[c]})[:5]))
        print(f"  (read_bulk of {len(everyone)} souls: {secs:.2f}s)")

        # A2. the exposed-secrets doctor (rev 20): an opening-hook KNOWS_FACT
        # secret with no KNOWS_DEED gets one; twice is harmless.
        print("\nA2. exposed-secrets doctor")
        _soul(conn, "sd_lord")
        conn.execute("MATCH (c:Character {id: 'sd_lord'}) SET c.roles = ['Player']")
        conn.execute(
            "MATCH (a:Character {id: 'sd_lord'}), (b:Character {id: $b}) "
            "CREATE (a)-[:KNOWS_FACT {key: 'secret', via: 'opening', "
            "source_id: '', claim: '', learned_minute: 0}]->(b)", {"b": L1})
        kd = ("MATCH (c:Character {id: 'sd_lord'})-[r:KNOWS_DEED]->(d:Deed) "
              "RETURN count(r)")
        check("A2 revision 20 is registered and WORLD_REVISION covers it",
              wd.WORLD_REVISION >= 20 and any(
                  d.name == "exposed-secrets" and d.revision == 20
                  for d in wd.REGISTRY))
        check("A2 the lord holds no KNOWS_DEED before", _count(conn, kd) == 0)
        wd._mig_exposed_secrets(conn)
        n1 = _count(conn, kd)
        check("A2 the doctor gives the lord the exposed secret's deed", n1 >= 1,
              str(n1))
        wd._mig_exposed_secrets(conn)
        check("A2 a second run writes nothing more", _count(conn, kd) == n1)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
