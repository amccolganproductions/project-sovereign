"""Town character probe (Towns M2+M6, P8 — db/town_character.py).

Verifies on a pristine copy of any world:
  A  Lazy dealing, blob persistence without clobbering sibling keys (liberties),
     caller-mutation isolation, and deterministic re-dealing from settlement id.
  B  Settlement schema (trade, famous_good, patron, rival, grievance — structured
     plain data, no sentences; dry towns never get flood grievances) and Village
     smaller schema (trade, patron, rival only).
  C  AFTER ARGON revA2 trade priority: settlement_id == sid & level >= 1 first,
     then settlement_id == sid potentials (level == 0), then county rows; plus
     famous_good mapping to real trade_catalog.GOODS keys.
  D  AFTER ARGON revA2 rival priority: another Settlement of the same county
     first, else one in a BORDERS county.
  E  Patron derivation from the town's majority faith across religion_catalog
     (Christian saints/dedications, pagan gods, Lunar aspects, festival/holy-day
     faiths, and Atheism -> None).
  F  facts(conn, sid), facts_for_char(conn, cid), and non-settlement guards.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_character_probe
"""
import json
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def _read_blob(conn, loc_id):
    r = ph.rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": loc_id})
    if not r or not r[0][0]:
        return {}
    return json.loads(r[0][0])


def _set_blob(conn, loc_id, blob):
    conn.execute(
        "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
        {"id": loc_id, "b": json.dumps(blob)},
    )


def _wipe_character(conn, loc_id):
    b = _read_blob(conn, loc_id)
    b.pop("character", None)
    _set_blob(conn, loc_id, b)


def _clean_fact_lines(lines, forbidden_ids=(), allowed_names=()):
    if not lines:
        return False
    for line in lines:
        if not isinstance(line, str) or not line.strip():
            return False
        if "{" in line or "}" in line:
            return False
        scrubbed = line
        for nm in allowed_names:
            if nm:
                scrubbed = scrubbed.replace(str(nm), "")
        if re.search(r"\d", scrubbed):
            return False
        if not line.strip().endswith("."):
            return False
        for fid in forbidden_ids:
            if fid and re.search(r"\b" + re.escape(str(fid)) + r"\b", line):
                return False
    return True


def main():
    work = tempfile.mkdtemp(
        prefix="town_character_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    skipped = False
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "town_character_probe"))
            ph.assert_single_identity()
            skipped = bool(run(conn))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    if skipped and not PASSED and not FAILED:
        return 0
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import death_engine
    from db import econ
    from db import econ_catalog as ec
    from db import religion_catalog as rc
    from db import sleep_assign
    from db import town_character as tc_mod
    from db import trade_catalog as tcat

    death_engine.ensure_schema(conn)
    sleep_assign.ensure_schema(conn)

    settlements = ph.rows(
        conn,
        "MATCH (s:LocationNode {type: 'Settlement'}) "
        "RETURN s.id, s.name, s.blob ORDER BY s.id",
    )
    if not settlements:
        print("SKIP: world has no Settlement nodes")
        return True

    # ------------------------------------------------------------------
    # A. Lazy persistence, sibling-key preservation, deep-copy & determinism
    # ------------------------------------------------------------------
    sid0, sname0, _ = settlements[0]
    orig_blob0 = _read_blob(conn, sid0)
    orig_blob0.pop("character", None)
    orig_blob0["liberties"] = {
        "market": {"day": 1, "by": "custom", "sum_d": 0, "farm_d": 0}
    }
    orig_blob0["probe_marker"] = "preserved"
    _set_blob(conn, sid0, orig_blob0)

    ch0 = tc_mod.of(conn, sid0)
    check(
        "A1 Settlement character has exact 5 keys",
        isinstance(ch0, dict)
        and set(ch0.keys()) == {"trade", "famous_good", "patron", "rival", "grievance"},
        f"got {ch0}",
    )

    stored_blob0 = _read_blob(conn, sid0)
    check(
        "A2 character persisted in blob['character'] without clobbering liberties or sibling keys",
        stored_blob0.get("character") == ch0
        and stored_blob0.get("probe_marker") == "preserved"
        and isinstance(stored_blob0.get("liberties"), dict)
        and "market" in stored_blob0["liberties"],
        f"blob keys={list(stored_blob0.keys())}",
    )

    # Caller mutation must not corrupt stored or subsequent reads
    saved_kind = ch0["trade"]["kind"]
    ch0["trade"]["kind"] = "mutated_by_caller"
    ch0_again = tc_mod.of(conn, sid0)
    check(
        "A3 repeated read returns intact character unaffected by caller mutation",
        ch0_again["trade"]["kind"] == saved_kind,
        f"got {ch0_again['trade']}",
    )

    # Wiping blob['character'] and re-reading deals the exact same dict
    _wipe_character(conn, sid0)
    ch0_redealt = tc_mod.of(conn, sid0)
    check(
        "A4 wiping and re-dealing from settlement id is deterministic",
        ch0_redealt == ch0_again,
        f"{ch0_redealt} != {ch0_again}",
    )

    # ------------------------------------------------------------------
    # B. Sweep real Settlements and Villages: catalog validity & dry-town guard
    # ------------------------------------------------------------------
    all_catalog_patrons = set()
    for _rid, ent in rc.CATALOG.items():
        all_catalog_patrons.update(ent.get("dedications") or ())
        for fest in (ent.get("holy_days") or {}).get("festivals") or ():
            all_catalog_patrons.add(fest["name"])

    sample = settlements[:10]
    shape_ok = True
    dry_flood_violation = None
    for sid, _sname, raw_sb in sample:
        ch = tc_mod.of(conn, sid)
        if not isinstance(ch, dict):
            shape_ok = False
            break
        tr = ch.get("trade") or {}
        fg = ch.get("famous_good") or {}
        pat = ch.get("patron")
        riv = ch.get("rival")
        gr = ch.get("grievance") or {}

        if tr.get("kind") not in ec.INDUSTRIES or not tr.get("name"):
            shape_ok = False
            break
        if fg.get("key") not in tcat.GOODS or not fg.get("name"):
            shape_ok = False
            break
        if pat is not None:
            if (pat.get("kind") not in {"saint", "dedication", "god", "aspect", "holy_day"}
                    or pat.get("name") not in all_catalog_patrons):
                shape_ok = False
                break
        if len(settlements) >= 2:
            if not (isinstance(riv, dict) and riv.get("sid") and riv["sid"] != sid and riv.get("name")):
                shape_ok = False
                break
        allowed_with = {None, "lord"} | ({riv["sid"]} if isinstance(riv, dict) and riv.get("sid") else set())
        if (gr.get("kind") not in tc_mod.GRIEVANCE_KINDS
                or gr.get("with") not in allowed_with
                or not isinstance(gr.get("years_ago"), int)
                or gr["years_ago"] <= 0):
            shape_ok = False
            break

        sb = json.loads(raw_sb or "{}") if raw_sb else {}
        crow = ph.rows(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {id: $id}) "
            "RETURN c.blob ORDER BY c.id LIMIT 1",
            {"id": sid},
        )
        cb = json.loads(crow[0][0] or "{}") if crow and crow[0][0] else {}
        wet = bool(sb.get("has_river") or sb.get("has_sea") or cb.get("has_river") or cb.get("has_sea"))
        if not wet and gr.get("kind") == "flood":
            dry_flood_violation = sid

    check("B1 sampled real Settlements have valid trade, famous_good, patron, rival, grievance", shape_ok)
    check(
        "B2 dry inland towns never receive a flood grievance",
        dry_flood_violation is None,
        f"dry town {dry_flood_violation} got flood",
    )

    villages = ph.rows(
        conn,
        "MATCH (v:LocationNode {type: 'Village'}) RETURN v.id, v.name ORDER BY v.id LIMIT 6",
    )
    if villages:
        v_ok = True
        for vid, _vname in villages:
            vch = tc_mod.of(conn, vid)
            if not (isinstance(vch, dict)
                    and set(vch.keys()) == {"trade", "patron", "rival"}
                    and "famous_good" not in vch
                    and "grievance" not in vch
                    and vch["trade"].get("kind") in ec.INDUSTRIES):
                v_ok = False
                break
            if vch["rival"] is not None and vch["rival"].get("sid") == vid:
                v_ok = False
                break
        check("B3 Villages receive smaller character (trade, patron, rival only)", v_ok)
        vf = tc_mod.facts(conn, villages[0][0])
        vr_name = ((tc_mod.of(conn, villages[0][0]).get("rival") or {}).get("name")) or ""
        check(
            "B4 Village facts are neutral lines without grievance sentences",
            _clean_fact_lines(
                vf,
                forbidden_ids=[villages[0][0]],
                allowed_names=[villages[0][1], vr_name],
            )
            and all("Old grievance" not in l and "Old calamity" not in l for l in vf),
            f"got {vf}",
        )

    # ------------------------------------------------------------------
    # C. AFTER ARGON revA2 trade priority + famous_good mapping
    # ------------------------------------------------------------------
    c_row = ph.rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN c.id, s.id ORDER BY c.id, s.id LIMIT 1",
    )
    check("C0 found a county-contained Settlement", bool(c_row))
    if c_row:
        cid_c, sid_c = c_row[0]
        # Tier 1: settlement_id == sid & level >= 1 beats sid potential & county rows
        _wipe_character(conn, sid_c)
        st_c1 = {
            "counties": {
                cid_c: {
                    "industries": [
                        {"id": "i0", "kind": "quarry", "level": 2, "settlement_id": ""},
                        {"id": "i1", "kind": "saltern", "level": 2, "settlement_id": "other_sid"},
                        {"id": "i2", "kind": "vineyard", "level": 0, "settlement_id": sid_c},
                        {"id": "i3", "kind": "weaver", "level": 1, "settlement_id": sid_c},
                    ],
                    "stock": {},
                }
            }
        }
        with econ.live_scope(conn, {}, st_c1):
            ch_c1 = tc_mod.of(conn, sid_c)
        check(
            "C1 settlement_id == sid with level >= 1 wins over potentials and county rows",
            ch_c1["trade"] == {"kind": "weaver", "name": "Weaver"}
            and ch_c1["famous_good"] == {"key": "cloth_bolt", "name": "cloth"},
            f"got {ch_c1}",
        )

        # Tier 2: settlement_id == sid potential (level == 0) beats county rows & other towns' rows
        _wipe_character(conn, sid_c)
        st_c2 = {
            "counties": {
                cid_c: {
                    "industries": [
                        {"id": "i0", "kind": "quarry", "level": 2, "settlement_id": ""},
                        {"id": "i1", "kind": "saltern", "level": 2, "settlement_id": "other_sid"},
                        {"id": "i2", "kind": "vineyard", "level": 0, "settlement_id": sid_c},
                    ],
                    "stock": {},
                }
            }
        }
        with econ.live_scope(conn, {}, st_c2):
            ch_c2 = tc_mod.of(conn, sid_c)
        check(
            "C2 settlement_id == sid potential (level 0) wins over county and sibling rows",
            ch_c2["trade"] == {"kind": "vineyard", "name": "Vineyard"}
            and ch_c2["famous_good"] == {"key": "wine_cask", "name": "wine"},
            f"got {ch_c2}",
        )

        # Tier 3: fallback to county row when settlement has no own rows
        _wipe_character(conn, sid_c)
        st_c3 = {
            "counties": {
                cid_c: {
                    "industries": [
                        {"id": "i0", "kind": "mine", "level": 1, "settlement_id": "", "ore": "silver"},
                    ],
                    "stock": {},
                }
            }
        }
        with econ.live_scope(conn, {}, st_c3):
            ch_c3 = tc_mod.of(conn, sid_c)
        check(
            "C3 county industry row is used when settlement has no rows of its own",
            ch_c3["trade"] == {"kind": "mine", "name": "Silver Mine"}
            and ch_c3["famous_good"] == {"key": "ore_load", "name": "silver ore"},
            f"got {ch_c3}",
        )

        # Restore natural character on sid_c
        _wipe_character(conn, sid_c)
        tc_mod.of(conn, sid_c)

    # ------------------------------------------------------------------
    # D. AFTER ARGON revA2 rival priority (same county first, else BORDERS)
    # ------------------------------------------------------------------
    by_county = {}
    for cid, sid in ph.rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN c.id, s.id ORDER BY c.id, s.id",
    ):
        by_county.setdefault(cid, []).append(sid)

    multi_cty = next(((cid, sids) for cid, sids in sorted(by_county.items()) if len(sids) >= 2), None)
    if multi_cty:
        mcid, msids = multi_cty
        _wipe_character(conn, msids[0])
        mch = tc_mod.of(conn, msids[0])
        check(
            "D1 town in multi-Settlement county picks an in-county Settlement as rival",
            mch["rival"] is not None
            and mch["rival"]["sid"] in set(msids) - {msids[0]},
            f"got {mch['rival']} vs {msids}",
        )
        f_a = tc_mod.facts(conn, msids[0])
        f_b = tc_mod.facts(conn, msids[1])
        check(
            "D2 two Settlements in the same county receive distinct fact lists",
            bool(f_a) and bool(f_b) and f_a != f_b,
            f"{f_a} vs {f_b}",
        )

    solo_hit = None
    for cid, sids in sorted(by_county.items()):
        if len(sids) != 1:
            continue
        b_sids = {
            r[0] for r in ph.rows(
                conn,
                "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(n:LocationNode {type: 'County'})"
                "-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
                "WHERE n.id <> $cid RETURN s.id ORDER BY s.id",
                {"cid": cid},
            )
        }
        if b_sids:
            solo_hit = (cid, sids[0], b_sids)
            break
    if solo_hit:
        _scid, solo_sid, border_sids = solo_hit
        _wipe_character(conn, solo_sid)
        sch = tc_mod.of(conn, solo_sid)
        check(
            "D3 lone Settlement in county picks a BORDERS-county Settlement as rival",
            sch["rival"] is not None and sch["rival"]["sid"] in border_sids,
            f"got {sch['rival']} not in {sorted(border_sids)}",
        )

    # ------------------------------------------------------------------
    # E. Majority faith -> patron across religion_catalog faiths
    # ------------------------------------------------------------------
    existing_rels = {r[0] for r in ph.rows(conn, "MATCH (r:ReligionNode) RETURN r.id")}
    for rrow in rc.world_religions():
        if rrow["id"] not in existing_rels:
            conn.execute(
                "CREATE (:ReligionNode {id: $id, name: $name, "
                "clergy_gender_restriction: $cgr, chaplain_title: $ct, fervor: $fv})",
                {
                    "id": str(rrow["id"]),
                    "name": str(rrow["name"]),
                    "cgr": str(rrow["clergy_gender_restriction"]),
                    "ct": str(rrow["chaplain_title"]),
                    "fv": int(rrow["fervor"]),
                },
            )

    souls = [
        r[0] for r in ph.rows(
            conn,
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 3",
        )
    ]
    check("E0 world has >= 3 non-player characters for faith fixture", len(souls) >= 3)
    if len(souls) >= 3:
        sid_e, sname_e, _ = settlements[-1]
        for cid in souls:
            conn.execute("MATCH (c:Character {id: $c})-[e:SLEEPS_AT]->(:LocationNode) DELETE e", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"c": cid})
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": cid, "l": sid_e},
            )
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l",
                         {"c": cid, "l": sid_e})
        ids_e = tc_mod._place_locs(conn, sid_e)
        resident_cids = [
            r[0] for r in ph.rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE l.id IN $ids AND NOT 'Player' IN c.roles "
                "RETURN DISTINCT c.id ORDER BY c.id",
                {"ids": ids_e},
            )
        ]

        def _set_town_faith(fid):
            for cid in resident_cids:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[e:FOLLOWS_RELIGION]->(:ReligionNode) DELETE e",
                    {"c": cid},
                )
                conn.execute(
                    "MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                    "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                    {"c": cid, "r": fid},
                )
            _wipe_character(conn, sid_e)
            return tc_mod.of(conn, sid_e)

        ch_cath = _set_town_faith("rel_catholic")
        check(
            "E1 Catholic majority -> saint from catalog dedications",
            isinstance(ch_cath["patron"], dict)
            and ch_cath["patron"]["kind"] == "saint"
            and ch_cath["patron"]["name"] in rc.CATALOG["rel_catholic"]["dedications"],
            f"got {ch_cath['patron']}",
        )

        ch_norse = _set_town_faith("rel_norse")
        check(
            "E2 Norse majority -> god from catalog dedications",
            isinstance(ch_norse["patron"], dict)
            and ch_norse["patron"]["kind"] == "god"
            and ch_norse["patron"]["name"] in rc.CATALOG["rel_norse"]["dedications"],
            f"got {ch_norse['patron']}",
        )

        ch_moon = _set_town_faith("rel_matriarchal")
        check(
            "E3 Sisters of the Moon majority -> aspect from catalog dedications",
            isinstance(ch_moon["patron"], dict)
            and ch_moon["patron"]["kind"] == "aspect"
            and ch_moon["patron"]["name"] in rc.CATALOG["rel_matriarchal"]["dedications"],
            f"got {ch_moon['patron']}",
        )

        ch_sunni = _set_town_faith("rel_sunni")
        sunni_fests = {f["name"] for f in rc.CATALOG["rel_sunni"]["holy_days"]["festivals"]}
        check(
            "E4 Sunni majority (no saints) -> holy_day from catalog festivals",
            isinstance(ch_sunni["patron"], dict)
            and ch_sunni["patron"]["kind"] == "holy_day"
            and ch_sunni["patron"]["name"] in sunni_fests,
            f"got {ch_sunni['patron']}",
        )

        ch_ath = _set_town_faith("rel_atheism")
        check(
            "E5 Atheist majority -> patron is None",
            ch_ath["patron"] is None,
            f"got {ch_ath['patron']}",
        )
        ath_facts = tc_mod.facts(conn, sid_e)
        re_name = ((ch_ath.get("rival") or {}).get("name")) or ""
        check(
            "E6 Atheist town facts omit patron line cleanly and pass fact-line hygiene",
            _clean_fact_lines(ath_facts, forbidden_ids=[sid_e], allowed_names=[sname_e, re_name])
            and all("Patron" not in l and "Chief god" not in l and "Chief holy day" not in l for l in ath_facts),
            f"got {ath_facts}",
        )

        # facts_for_char on a resident of sid_e
        char_facts = tc_mod.facts_for_char(conn, souls[0])
        check(
            "F1 facts_for_char returns town facts for a Settlement resident",
            char_facts == ath_facts and len(char_facts) >= 2,
            f"got {char_facts}",
        )

        # towns-m2m6 F3: only a soul whose HOME is the town gets its character. A soul who
        # merely STANDS in sid_e (home elsewhere, or a castle servant) does not.
        fort_home = ph.rows(
            conn, "MATCH (f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 1")
        guest = souls[1]
        if fort_home:
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l",
                         {"c": guest, "l": fort_home[0][0]})
            check(
                "F1b a soul standing in the town whose HOME is a castle gets no town character",
                tc_mod.facts_for_char(conn, guest) == [],
                f"got {tc_mod.facts_for_char(conn, guest)}",
            )
        other_sid = next((s[0] for s in settlements if s[0] != sid_e), None)
        if other_sid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l",
                         {"c": guest, "l": other_sid})
            check(
                "F1c a soul standing in the town but homed in ANOTHER town gets that town's facts, not this one's",
                tc_mod.facts_for_char(conn, guest) == tc_mod.facts(conn, other_sid)
                and (tc_mod.facts_for_char(conn, guest) != ath_facts
                     or tc_mod.facts(conn, other_sid) == ath_facts),
                f"got {tc_mod.facts_for_char(conn, guest)}",
            )
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = ''", {"c": guest})
        check(
            "F1d a soul with no home and no bed of his own, only standing in the town, gets nothing",
            tc_mod.facts_for_char(conn, guest) == [],
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l",
                     {"c": guest, "l": sid_e})

        if sid_e == sid0:
            b0 = _read_blob(conn, sid0)
            b0["character"] = ch0_again
            _set_blob(conn, sid0, b0)

    # ------------------------------------------------------------------
    # F. facts(conn, sid) hygiene and non-settlement guards
    # ------------------------------------------------------------------
    ch0_final = tc_mod.of(conn, sid0)
    f0 = tc_mod.facts(conn, sid0)
    r0_sid = (ch0_final.get("rival") or {}).get("sid") or ""
    r0_name = (ch0_final.get("rival") or {}).get("name") or ""
    min_lines = 2 + int(ch0_final.get("patron") is not None) + int(ch0_final.get("rival") is not None)
    print("  [sample town character]", sname0, ch0_final)
    print("  [sample town facts]", f0)
    check(
        "F2 Settlement facts are plain neutral sentences without braces, digits, or raw ids",
        _clean_fact_lines(f0, forbidden_ids=[sid0, r0_sid], allowed_names=[sname0, r0_name])
        and len(f0) >= min(3, min_lines),
        f"got {f0}",
    )

    any_county = ph.rows(conn, "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1")
    cty_id = any_county[0][0] if any_county else ""
    check(
        "F3 non-settlement ids (None, empty, unknown, County) return None / []",
        tc_mod.of(conn, None) is None
        and tc_mod.of(conn, "") is None
        and tc_mod.of(conn, "loc_does_not_exist_999") is None
        and (not cty_id or tc_mod.of(conn, cty_id) is None)
        and tc_mod.facts(conn, None) == []
        and tc_mod.facts(conn, "loc_does_not_exist_999") == []
        and (not cty_id or tc_mod.facts(conn, cty_id) == []),
    )

    fort_soul = ph.rows(
        conn,
        "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) WHERE NOT c.id IN $moved "
        "RETURN c.id, f.id ORDER BY c.id, f.id LIMIT 1",
        {"moved": souls or [""]},
    )
    if fort_soul:
        fcid, fid = fort_soul[0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $f", {"c": fcid, "f": fid})
        conn.execute("MATCH (c:Character {id: $c})-[e:SLEEPS_AT]->(:LocationNode) DELETE e", {"c": fcid})
        check(
            "F4 facts_for_char returns [] for a Fortification resident",
            tc_mod.facts_for_char(conn, fcid) == [],
        )

    # F28: the first deal+write is taken under the connection's guard (it is reached from the
    # chat-stream worker thread), and a stored character is read without it.
    import tick_engine
    taken = [0]
    real_guard = tick_engine.kuzu_guard

    class _Counting:
        def __enter__(self):
            taken[0] += 1
            return real_guard().__enter__()

        def __exit__(self, *a):
            return real_guard().__exit__(*a)
    tick_engine.kuzu_guard = lambda: _Counting()
    try:
        _wipe_character(conn, sid0)
        first = tc_mod.of(conn, sid0)
        took_first = taken[0]
        tc_mod.of(conn, sid0)
        check(
            "F5 F28 the first read deals under tick_engine.kuzu_guard; a stored read takes no guard",
            isinstance(first, dict) and took_first >= 1 and taken[0] == took_first,
            f"first={took_first} total={taken[0]}",
        )
    finally:
        tick_engine.kuzu_guard = real_guard

    return False


if __name__ == "__main__":
    sys.exit(main())
