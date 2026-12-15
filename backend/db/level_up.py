"""The second birthday — a babe in arms becomes a child.

A newborn is minted THIN on purpose (db/ages.py): no visible traits, no
values, no soul sheet, no goals or secret, a cradle instead of a figure and
swaddling bands instead of clothes. Nothing rolls a personality for a soul
who cannot yet speak.

On the morning they turn INFANT_AGE the lifecycle pass calls
`level_up_child` and the thin sheet is filled in — traits and values rolled,
the soul sheet cleared so the next parley writes a fresh one, the placeholder
flag re-raised so the lazy enrichment door writes goals/secret/personality,
the swaddling replaced, and the cradle likeness set aside for a repaint.

Doctrine:
  * IDEMPOTENT. The birthday can be crossed twice (a catch-up replay, a probe,
    a day run again after a crash). Non-empty visible_traits IS the done-mark;
    a second call returns {"already": True} and touches nothing.
  * DETERMINISTIC. The dice are `random.Random("levelup:<cid>")`, so a replay
    on another machine deals the same child the same nature.
  * EVERY STEP GUARDED. A failing repaint must not cost the child her traits;
    each step catches its own exception and prints a `[level_up]` line.
  * NEVER PAINTS. The repaint is ENQUEUED only. Painting takes the GPU from
    the dialogue model (the GPU contract) — the queue is drained at the next
    sleep, never inline, never here.
  * THE DYNASTY SEED STANDS. This is not a reroll: `portrait_rerolls` is NOT
    bumped, so the face the painters give her is still her family's face.
"""
import os
import random

from db.ages import INFANT_AGE

# Out of the swaddling is a re-roll of the soul's clothing VALUES for the
# child band (outfit_store.redress_for_age), worn through the one writer —
# Character.clothing is derived from them, never cleared or hand-written.

_NUMBER_WORD = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _possessive(gender):
    g = str(gender or "").lower()
    if g.startswith("f"):
        return "her"
    if g.startswith("m"):
        return "his"
    return "their"


def _graduate_bed(conn, cid, day_ord=None):
    """Move a 2-year-old's SLEEPS_AT into Children's Chamber/nursery (+ bed via Fitter if needed)."""
    import datetime as _dt
    import json as _json
    from db import household_generator as _hg, noble_lodging as _nl, sleep_assign as _sa

    fort_id = _hg._fort_around(conn, cid)
    cur_row = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                         "RETURN r.id, r.name, r.blob ORDER BY r.id LIMIT 1", {"id": cid}) if fort_id else None
    if not cur_row:
        return
    in_nursery = _nl._is_nursery_room(cur_row[1], _nl._parse_blob(cur_row[2]))
    today = _dt.date.fromordinal(int(day_ord)) if day_ord else _dt.date(1066, 1, 1)
    rooms = _hg._fort_rooms(conn, fort_id)
    target = cur_row[0] if in_nursery else (
        _hg._children_chamber(conn, rooms, today, cid) or next(
            (rid for rid, rname, rblob in rooms if _nl._is_nursery_room(rname, rblob)), None))
    if not target:
        return
    krow = _one(conn, "MATCH (k:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                      "WHERE k.type = 'Structure' RETURN k.id ORDER BY k.id LIMIT 1", {"r": target})
    if krow:
        cap, ares = 0, conn.execute("MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                                    "WHERE a.type = 'AssetPoint' RETURN a.name", {"r": target})
        while ares.has_next():
            cap += _sa.BED_CAPACITY.get(ares.get_next()[0], 0)
        sres = conn.execute("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
                            "WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"r": target})
        scids = []
        while sres.has_next():
            scids.append(sres.get_next()[0])
        infs = _sa._infants_among(conn, scids) - {cid}
        non_inf = [x for x in scids if x not in infs]
        need = len(set(non_inf) | {cid})
        if need > cap:
            if not _nl._place_bed_in_room(conn, krow[0], fort_id, target, "Bed"):
                _nl._place_bed_in_room(conn, krow[0], fort_id, target, "Trundle Bed")
    if target == cur_row[0]:
        return
    for rid, _nm, blob in rooms:
        own = [x for x in (blob.get("owner_cids") or []) if x]
        new_own = [x for x in own if x != cid] + ([cid] if rid == target else [])
        if new_own != own:
            blob["owner_cids"] = new_own
            conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b", {"id": rid, "b": _json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $id})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                 {"id": cid, "r": target})


def level_up_child(conn, cid, day_ord=None, events=None, dress=True):
    """Fill in the sheet of a soul who has just turned INFANT_AGE.

    `dress=False` skips the (whole-table) ensure_outfits call so a caller
    levelling several children in one pass can re-dress the world ONCE at the
    end instead of once per child. The clothing heal for THIS soul still runs.

    Returns a dict describing what was done; never raises.
    """
    out = {"ok": False, "cid": cid, "already": False, "traits": [],
           "values": [], "outlook": None, "repainted": False,
           "dressed": False, "event": None}

    # --- a. the row, and the done-mark ------------------------------------
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, "
                   "c.dob, c.visible_traits, c.values, "
                   "coalesce(c.is_noble, false), "
                   "coalesce(c.is_placeholder, false)", {"id": cid})
    except Exception as exc:
        print(f"[level_up] read failed ({cid}): {exc}")
        return out
    if not row:
        print(f"[level_up] no such soul: {cid}")
        out["reason"] = "no such soul"
        return out
    name = row[0] or ""
    gender = row[1] or ""
    was_noble = bool(row[5])
    was_placeholder = bool(row[6])
    out["name"] = name
    if row[3]:
        # Already a child — traits are the done-mark, and this is the replay.
        out["ok"] = True
        out["already"] = True
        out["traits"] = list(row[3])
        return out

    # --- b. the nature ----------------------------------------------------
    try:
        from db import generator as _gen
        rng = random.Random(f"levelup:{cid}")
        vis, vals, outlook = _gen.roll_personality(INFANT_AGE, rng=rng)
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
                     "c.values = $s", {"id": cid, "v": list(vis or []),
                                       "s": list(vals or [])})
        if outlook is not None:
            try:
                conn.execute("MATCH (c:Character {id: $id}) SET c.outlook = $o",
                             {"id": cid, "o": int(outlook)})
                out["outlook"] = int(outlook)
            except Exception as exc:
                print(f"[level_up] outlook skipped ({cid}): {exc}")
            try:
                # the flag that makes enrichment KEEP this outlook and these
                # values (temperament.py), not re-roll them (L3875)
                conn.execute("MATCH (c:Character {id: $id}) "
                             "SET c.outlook_rolled = 1", {"id": cid})
            except Exception as exc:
                print(f"[level_up] outlook_rolled skipped ({cid}): {exc}")
        out["traits"] = list(vis or [])
        out["values"] = list(vals or [])
        out["ok"] = True
        print(f"[level_up] {name or cid} is {INFANT_AGE}: "
              + (", ".join(out["traits"]) or "no traits rolled"))
    except Exception as exc:
        print(f"[level_up] trait roll failed ({cid}): {exc}")

    # --- c. the sheet, and the enrichment door ----------------------------
    # An empty c.soul makes soul.ensure_soul write a fresh one on first
    # contact; is_placeholder = true makes materialize_cast re-enrich the
    # soul, which is what fills goals / secret / personality_description.
    # _ondemand_write keeps pre-rolled visible_traits verbatim (main.py's
    # `if pre_vis:` branch), so the nature dealt above survives enrichment.
    # is_dead, faith edges and kin edges are deliberately left alone.
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.soul = '', "
                     "c.is_placeholder = true", {"id": cid})
    except Exception as exc:
        print(f"[level_up] sheet clear failed ({cid}): {exc}")

    # --- c2. an identical twin keeps its anchor's looks --------------------
    # Nothing here rolls the body, but the child is re-enriched and repainted
    # from now on: an IDENTICAL TWIN (wg-tweaks T4, `twin_anchor` in its
    # sheet) is re-locked to its anchor's sheet by the harmoniser, which
    # copies the anchor rather than settling the follower on its own.
    try:
        from db import physique as _phys
        if _phys.twin_anchor_db(conn, cid):
            _phys.harmonise_skin_lines_db(conn, [cid])
    except Exception as exc:
        print(f"[level_up] twin re-lock skipped ({cid}): {exc}")

    # --- d. out of the swaddling ------------------------------------------
    # The values are re-rolled for the child band and worn through
    # outfit_store.wear() (the one writer); the clothing sentence follows.
    try:
        import datetime as _dt
        from db import outfit_store as _outfit_store
        today = _dt.date.fromordinal(int(day_ord)) if day_ord else None
        if _outfit_store.redress_for_age(conn, cid, today=today):
            out["dressed"] = True
            print(f"[level_up] {name or cid} out of swaddling")
        if dress:
            from db import portrait as _portrait
            _portrait.ensure_outfits(conn)     # anyone else still undressed
    except Exception as exc:
        print(f"[level_up] re-dress failed ({cid}): {exc}")

    # --- d2. graduate out of cradle/carry & mother's chamber, bake toddler --
    try:
        from db import infant_care as _ic_lu
        _ic_lu.clear_infant_state(conn, cid)
    except Exception:
        pass
    try:
        from db import pose_book as _pb_lu
        _rec_lu = _pb_lu._load(conn).get(cid)
        if _rec_lu and _rec_lu.get("src") == _pb_lu.INFANT_SRC:
            _pb_lu.release(conn, cid)
    except Exception as exc:
        print(f"[level_up] cradle pose release skipped ({cid}): {exc}")
    try:
        _graduate_bed(conn, cid, day_ord)
    except Exception as exc:
        print(f"[level_up] nursery bed move skipped ({cid}): {exc}")
    try:
        from db import body_bake as _bb_lu
        _bb_lu.invalidate(cid)
    except Exception:
        pass

    # --- e. the cradle likeness, set aside for a repaint -------------------
    # Exactly reroll()'s archive, MINUS the reroll counter: this is the same
    # child growing, not a new face, so the dynasty seed must not move.
    try:
        import portrait_engine as _pe
        if _pe.is_painted(cid):
            for cur, prev in ((_pe.portrait_path(cid),
                               _pe.prev_portrait_path(cid)),
                              (_pe.avatar_path(cid),
                               _pe.prev_avatar_path(cid))):
                try:
                    os.replace(cur, prev)      # overwrites any stale _prev
                except OSError:
                    pass
            _pe.enqueue(conn, cid)     # painted at the next drain, never now
            out["repainted"] = True
            print(f"[level_up] {name or cid} queued for a fresh likeness")
    except Exception as exc:
        print(f"[level_up] repaint queue failed ({cid}): {exc}")

    # --- f. word of it -----------------------------------------------------
    # Gated exactly as _give_birth gates the birth: the noble houses and the
    # souls the world has actually written down, not every toddler in the
    # fields. And no banner (2026-09-23): the lord hears it by a servant's
    # mouth if the child is under his roof, by letter from a tied house if
    # not, or not at all (db/word.py). events=None stays SILENT — the
    # catch-up heal passes None, and a heal is never news.
    try:
        if events is not None and name and (was_noble or not was_placeholder):
            from db import word as _word
            num = _NUMBER_WORD.get(INFANT_AGE, str(INFANT_AGE))
            fact = (f"{_word.tok(cid)} is {num} years old today and has "
                    f"{_possessive(gender)} first words.")
            out["event"] = fact
            out["word"] = _word.send_word(
                conn, facts=[fact], subjects=[cid], origin_id=None,
                scope="auto", kind="first_words",
                at_minute=(int(day_ord) * 1440 + 9 * 60
                           if day_ord else None))
    except Exception as exc:
        print(f"[level_up] word of the birthday skipped ({cid}): {exc}")

    return out
