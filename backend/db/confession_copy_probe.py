"""confession_copy_probe.py — Epic 3 Wave 1 Builder 5 (`confession-copy`) regression probe.

Verifies:
  1. Calendar fast dates & dual-POV lines (`format_fast_date`, `format_fast_lines`, `monastery_life.hermitage_act`).
  2. Humanized internal keys (`not_holy_place`, `penance_fast`, `public_penance`, `guard_sergeant`) + `in_holy_place`/`holy_place_status`.
  3. Church deed settlement/church qualification (`in the Nave of Wychhope Parish Church`) & true clergy ranks (`Priest`/`Bishop`/`Abbot`, never `Church Head`).
  4. `name_mentions.py`: capitalized proper-name scan (excluding `*beat*`, stop-words, `(Potter)`), true noble status, last-seen/schedule whereabouts, multi-word taste matcher, true `WHO IS WATCHING` headcount, and clean place grammar / `#7` dev-number stripping.
  5. Client TS source invariants (`DialoguePanel.ts`, `InteriorTier.ts`) for early `Confess` gating & UI Scaling Laws.

Run via: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe confession_copy_probe
"""
import datetime, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py"); sys.exit(2)

import kuzu  # noqa: E402
from db import confession as cf, deeds, idle_engine as ie, monastery_life as ml  # noqa: E402
from db import name_mentions as nm, pilgrimage_vows as pv, probe_fixtures as pf  # noqa: E402
from db import religion, religion_mechanics as rm, town_services as ts, world_paths  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _rows(conn, q, p=None):
    r, out = conn.execute(q, p or {}), []
    while r.has_next(): out.append(r.get_next())
    return out
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None

def _mk_loc(conn, lid, name, ltype, parent=None, blob=None):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": 120.0, "y": 120.0,
        "blob": json.dumps(blob or {}),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})

def _mk_char(conn, cid, name, *, roles, dob, is_noble=False, gender="Male", placeholder=False, dead=False, loc=None, home=None, faith="rel_catholic"):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": dob, "is_noble": is_noble,
        "is_placeholder": placeholder, "is_dead": dead, "roles": list(roles),
        "visible_traits": ["Honest"], "hidden_traits": [], "physical_traits": [],
        "values": [], "gold": 500, "stress": 10, "health": 100, "home_id": str(home or loc or ""),
        "sexuality": "Heterosexual", "soul": "", "outfit": "",
    })
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": faith})
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})

def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        religion.ensure_religions(conn); rm.ensure_schema(conn); deeds.configure(conn); pv.configure(conn); ml.configure(conn)
        day = cf._today_ord(conn); now_min = day * 1440 + 600
        today_dt = datetime.date.fromordinal(max(1, day))
        adult_dob = datetime.date(max(1000, today_dt.year - 30), 3, 15)
        infant_dob = today_dt

        # --- 1. Calendar fast dates, dual-POV helpers & humanized keys ---
        ord_jan24 = datetime.date(1066, 1, 24).toordinal()
        check("1a format_fast_date formats ordinal 389007 as '24 January 1066'",
              cf.format_fast_date(ord_jan24) == "24 January 1066" and "389007" not in cf.format_fast_date(ord_jan24),
              repr(cf.format_fast_date(ord_jan24)))
        fl = cf.format_fast_lines("Father Rhys", "Oswin de Vere", ord_jan24)
        check("1b format_fast_lines produces dual-POV calendar strings (player + NPC)",
              fl["player_line"] == "You accept Father Rhys's fast until 24 January 1066."
              and fl["npc_line"] == "Oswin de Vere accepts your fast until 24 January 1066."
              and fl["note"] == "fast imposed until 24 January 1066", str(fl))
        check("1c humanize_reason & humanize_enum humanize all raw internal keys",
              cf.humanize_reason("not_holy_place") == "Confession must be heard in a chapel or church."
              and cf.humanize_enum("penance_fast") == "a penance fast"
              and cf.humanize_enum("public_penance") == "public penance"
              and cf.humanize_enum("guard_sergeant") == "Captain of the Guard",
              str((cf.humanize_reason("not_holy_place"), cf.humanize_enum("penance_fast"), cf.humanize_enum("public_penance"), cf.humanize_enum("guard_sergeant"))))

        # --- 2. Synthetic Wychhope Parish Church + Nave + Cathedral + Monastery + Hermitage ---
        _mk_loc(conn, "cc_town_wych", "Wychhope", "Settlement")
        _mk_loc(conn, "cc_church_wych", "Parish Church", "Structure", parent="cc_town_wych", blob={"charter_subcategory": "Church"})
        _mk_loc(conn, "cc_nave_wych", "Nave", "Room", parent="cc_church_wych", blob={"room_role": "sanctuary"})
        _mk_loc(conn, "cc_cathedral", "Cathedral", "Structure", parent="cc_town_wych", blob={"charter_subcategory": "Cathedral"})
        _mk_loc(conn, "cc_monastery", "Wychhope Abbey", "Structure", parent="cc_town_wych", blob={"charter_subcategory": "Isolated Monastery", "religious_plan": "monastery"})
        _mk_loc(conn, "cc_herm", "Hill Hermitage", "Structure", parent="cc_town_wych", blob={"charter_subcategory": "Hermitage"})
        _mk_loc(conn, "cc_tavern", "The Boar Inn", "Structure", parent="cc_town_wych", blob={"charter_subcategory": "Inn"})
        _mk_loc(conn, "cc_hall", "Great Hall", "Room", parent="cc_tavern")
        _mk_loc(conn, "cc_falcon", "The Falcon Room", "Room", parent="cc_tavern")
        _mk_loc(conn, "cc_oswin_rm", "Oswin's Chamber", "Room", parent="cc_tavern")
        _mk_loc(conn, "cc_cell7", "Cell #7", "Room", parent="cc_tavern")

        # in_holy_place / holy_place_status + start_confession humanized message
        check("2a in_holy_place & holy_place_status agree on Nave vs Great Hall",
              cf.in_holy_place(conn, "cc_nave_wych") is True
              and cf.in_holy_place(conn, "cc_hall") is False
              and cf.holy_place_status(conn, "cc_hall") == {"in_holy_place": False, "holy_place_reason": "Confession must be heard in a chapel or church."})

        # Cast for confession, hermitage, deeds & name_mentions
        _mk_char(conn, "cc_speaker", "Rhys Shepherd", roles=["Resident", "Chaplain"], dob=adult_dob, loc="cc_hall", faith="rel_catholic")
        _mk_char(conn, "cc_penitent", "Oswin de Vere", roles=["Resident", "Household"], dob=adult_dob, is_noble=True, gender="Male", loc="cc_nave_wych", faith="rel_orthodox")
        _mk_char(conn, "cc_grace", "Grace de Vere", roles=["Resident", "Household"], dob=adult_dob, is_noble=True, gender="Female", loc="cc_oswin_rm", faith="rel_catholic")
        _mk_char(conn, "cc_count", "Aldric Vance", roles=["Resident", "Count"], dob=adult_dob, is_noble=True, loc="cc_oswin_rm", faith="rel_catholic")
        _mk_char(conn, "cc_potter", "Aldwin Potter", roles=["Resident", "Potter"], dob=adult_dob, is_noble=False, loc="cc_oswin_rm", faith="rel_catholic")
        _mk_char(conn, "cc_priest_ch", "Cuthbert Bell", roles=["Resident", "Church Head"], dob=adult_dob, loc="cc_nave_wych", faith="rel_catholic")
        _mk_char(conn, "cc_bishop_ch", "Dunstan Grey", roles=["Resident", "Church Head"], dob=adult_dob, loc="cc_cathedral", faith="rel_catholic")
        _mk_char(conn, "cc_abbot_ch", "Bede Stone", roles=["Resident", "Church Head"], dob=adult_dob, loc="cc_monastery", faith="rel_catholic")
        _mk_char(conn, "cc_arch_ch", "Anselm Cross", roles=["Resident", "Church Head", "Archdeacon"], dob=adult_dob, loc="cc_nave_wych", faith="rel_catholic")
        _mk_char(conn, "cc_capt", "Godwin Hale", roles=["Resident", "guard_sergeant"], dob=adult_dob, loc="cc_hall", faith="rel_catholic")
        _mk_char(conn, "cc_hermit", "Brother Simeon", roles=["Resident", "Hermit"], dob=adult_dob, loc="cc_herm", faith="rel_orthodox")
        conn.execute("MATCH (a:Character {id: 'cc_speaker'}), (b:Character {id: 'cc_penitent'}) CREATE (a)-[:HAS_MET]->(b)")

        # Start confession outside holy place returns humanized message alongside machine reason
        d_sin = deeds.record(conn, "theft", "cc_penitent", victim_id="cc_potter", place_id="cc_nave_wych", minute=now_min - 10, deed_id="deed_cc_sin1")
        r_bad = cf.start_confession(conn, "cc_penitent", "cc_hermit", d_sin, room_id="cc_hall", day=day, locations={"cc_penitent": "cc_hall", "cc_hermit": "cc_hall"})
        check("2b start_confession outside holy place keeps reason='not_holy_place' & humanized message",
              not r_bad["ok"] and r_bad["reason"] == "not_holy_place"
              and r_bad.get("message") == "Confession must be heard in a chapel or church.", str(r_bad))

        # Orthodox fast returns fast_end_date & renders human punishment in deeds.render_known
        cf.start_confession(conn, "cc_penitent", "cc_hermit", d_sin, room_id="cc_nave_wych", day=day, locations={"cc_penitent": "cc_nave_wych", "cc_hermit": "cc_nave_wych"})
        cf.propose_penance(conn, "cc_penitent", "cc_hermit", d_sin, kind="fast", fast_days=5, day=day)
        r_fast = cf.answer_penance(conn, "cc_penitent", "cc_hermit", d_sin, True, day=day)
        d_obj = deeds.get(conn, d_sin)
        rk_no_ctx = deeds.render_known(conn, "cc_speaker", d_obj, "told", now_min)
        rk_ctx = deeds.render_known(conn, "cc_speaker", d_obj, "told", now_min, ctx=deeds.render_ctx(conn, [d_obj]))
        check("2c answer_penance fast includes calendar fast_end_date & deed renders 'a penance fast' + 'in the Nave of Wychhope Parish Church'",
              r_fast["ok"] and r_fast.get("fast_end_date") == cf.format_fast_date(day + 5)
              and "a penance fast" in rk_no_ctx and "penance_fast" not in rk_no_ctx
              and "in the Nave of Wychhope Parish Church" in rk_no_ctx
              and "in the Nave of Wychhope Parish Church" in rk_ctx, f"r_fast={r_fast}\nno_ctx={rk_no_ctx}\nctx={rk_ctx}")

        # public_penance renders human English in deeds.render_known
        d_pub = deeds.record(conn, "theft", "cc_potter", victim_id="cc_grace", place_id="cc_falcon", minute=now_min - 8, deed_id="deed_cc_pub1")
        deeds.set_outcome(conn, d_pub, "public_penance", absolved=False)
        rk_pub = deeds.render_known(conn, "cc_speaker", deeds.get(conn, d_pub), "told", now_min)
        check("2d deeds.render_known humanizes public_penance & uses clean place grammar ('in The Falcon Room')",
              "public penance" in rk_pub and "public_penance" not in rk_pub
              and "in The Falcon Room" in rk_pub and "in the The Falcon Room" not in rk_pub, rk_pub)

        # monastery_life.hermitage_act:349 formats calendar date, NEVER "day 389007"
        d_hsin = deeds.record(conn, "theft", "cc_penitent", victim_id="cc_grace", place_id="cc_hall", minute=now_min - 5, deed_id="deed_cc_hsin1")
        h_res = ml.hermitage_act(conn, "cc_penitent", "cc_herm", "confession", day_ord=day, deed_id=d_hsin, locations={"cc_penitent": "cc_herm", "cc_hermit": "cc_herm"})
        h_note = str(h_res.get("note") or "")
        check("2e monastery_life.hermitage_act fast note uses calendar date, never raw ordinal",
              h_res.get("ok") and bool(h_note) and "until " in h_note and not re.search(r"day \d{5,}", h_note), str(h_res))

        # --- 3. True clergy ranks & guard_sergeant humanization ---
        check("3a clergy_rank_title resolves Priest / Bishop / Abbot / Archdeacon (never 'Church Head')",
              cf.clergy_rank_title(conn, "cc_priest_ch") == "Priest"
              and cf.clergy_rank_title(conn, "cc_bishop_ch") == "Bishop"
              and cf.clergy_rank_title(conn, "cc_abbot_ch") == "Abbot"
              and cf.clergy_rank_title(conn, "cc_arch_ch") == "Archdeacon",
              str((cf.clergy_rank_title(conn, "cc_priest_ch"), cf.clergy_rank_title(conn, "cc_bishop_ch"),
                   cf.clergy_rank_title(conn, "cc_abbot_ch"), cf.clergy_rank_title(conn, "cc_arch_ch"))))
        namer = deeds.viewer_namer(conn, "cc_speaker")
        unseen_cleric = namer("cc_bishop_ch")
        unseen_capt = namer("cc_capt")
        check("3b deeds.viewer_namer never renders bare 'church head' or 'guard_sergeant'",
              "church head" not in unseen_cleric.lower() and "guard_sergeant" not in unseen_capt.lower()
              and ("bishop" in unseen_cleric.lower() or "dunstan" in unseen_cleric.lower())
              and ("captain of the guard" in unseen_capt.lower() or "godwin" in unseen_capt.lower()),
              f"cleric={unseen_cleric!r} capt={unseen_capt!r}")

        # --- 4. name_mentions.py: place grammar, scanner, noble status, sightings, taste matcher, headcount ---
        check("4a format_in_place & strip_dev_number cover Wychhope / The Falcon Room / Oswin's Chamber / Cell #7",
              nm.format_in_place("Wychhope") == "in Wychhope"
              and nm.format_in_place("Wychhope", loc_type="Settlement") == "in Wychhope"
              and nm.format_in_place("The Falcon Room") == "in The Falcon Room"
              and nm.format_in_place("Oswin's Chamber") == "in Oswin's Chamber"
              and nm.format_in_place("Cell #7") == "in the Cell"
              and nm.strip_dev_number("Market Stall #7") == "Market Stall"
              and "#7" not in nm.format_in_place("Wychhope Cottage #7"),
              str((nm.format_in_place("Wychhope"), nm.format_in_place("The Falcon Room"),
                   nm.format_in_place("Oswin's Chamber"), nm.format_in_place("Cell #7"))))

        noisy = "Aldwin (Potter): *Oswin sighs softly* I can count on you of late, master, by Your Grace and my lord."
        noisy_hits = nm.scan_absent_mentions(conn, "cc_speaker", noisy, exclude_ids=set())
        check("4b proper-name scanner ignores *beat*, stop-words (count/late/master/grace/lord), (Potter) & speaker prefix",
              not noisy_hits, str(noisy_hits))

        ie._note_sighting("cc_speaker", "cc_penitent", "cc_hall", now_min - 15)
        dos = nm.get_mention_dossiers(conn, {"id": "cc_speaker"}, "Have you seen Oswin de Vere or Grace de Vere?", exclude_ids=set(), now_min=now_min)
        check("4c mention dossiers show true noble status (never '(a commoner)') and append last-seen sighting",
              "Oswin de Vere (a nobleman)" in dos and "Grace de Vere (a noblewoman)" in dos
              and "(a commoner)" not in dos and "Last seen in the Great Hall 15m ago." in dos, dos)
        # Schedule-post fallback when no fresh sighting exists (met soul with a fort bed/schedule)
        bed_row = _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.roles ORDER BY c.id LIMIT 1")
        if bed_row:
            sched_hint = nm.whereabouts_hint(conn, "cc_speaker", bed_row[0], now_min=now_min, roles=list(bed_row[1] or ()), has_met=True)
            check("4c2 whereabouts_hint falls back to public schedule post ('Usually in ... at this hour')",
                  sched_hint.startswith("Usually in ") and sched_hint.endswith(" at this hour"), repr(sched_hint))
        check("4d role_label_for never emits Church Head or guard_sergeant",
              nm.role_label_for(conn, "cc_capt", ["Resident", "guard_sergeant"]) == "Captain of the Guard"
              and nm.role_label_for(conn, "cc_bishop_ch", ["Resident", "Church Head"]) == "Bishop"
              and nm.role_label_for(conn, "cc_abbot_ch", ["Resident", "Church Head"]) == "Abbot")

        # Multi-word taste matcher
        sheet = {"likes": ["late autumn", "falconry"], "dislikes": ["the curd of sour milk"], "private_face": "quiet"}
        check("4e multi-word taste matcher rejects 'trouble of late' for 'late autumn' & matches real hits",
              nm.taste_cue(sheet, ["There has been trouble of late."]) == ""
              and "late autumn" in nm.taste_cue(sheet, ["The chill of late autumn is here."])
              and "curd of sour milk" in nm.taste_cue(sheet, ["He offers you sour curd."])
              and "falconry" in nm.taste_cue(sheet, ["We spoke of falconry."]),
              repr((nm.taste_cue(sheet, ["There has been trouble of late."]), nm.taste_cue(sheet, ["The chill of late autumn is here."]))))

        # True WHO IS WATCHING headcount (capped named + overflow named + household folk, minus infants & dead)
        loc_map = {"cc_speaker": "cc_hall", "cc_capt": "cc_hall"}
        all_chars_capped = [{"id": "cc_speaker"}, {"id": "cc_capt"}]
        for i in range(6):
            cid = f"cc_w_cap_{i}"
            _mk_char(conn, cid, f"Named Cap{i}", roles=["Resident"], dob=adult_dob, loc="cc_hall")
            loc_map[cid] = "cc_hall"; all_chars_capped.append({"id": cid})
        for i in range(6):
            cid = f"cc_w_ovf_{i}"
            _mk_char(conn, cid, f"Named Ovf{i}", roles=["Resident"], dob=adult_dob, loc="cc_hall")
            loc_map[cid] = "cc_hall"
        for i in range(10):
            cid = f"cc_w_folk_{i}"
            _mk_char(conn, cid, f"Folk {i}", roles=["Resident", "Servant"], dob=adult_dob, placeholder=True, loc="cc_hall")
            loc_map[cid] = "cc_hall"
        _mk_char(conn, "cc_w_baby", "Baby Tom", roles=["Resident"], dob=infant_dob, loc="cc_hall")
        _mk_char(conn, "cc_w_dead", "Dead Ned", roles=["Resident"], dob=adult_dob, dead=True, loc="cc_hall")
        loc_map["cc_w_baby"] = "cc_hall"; loc_map["cc_w_dead"] = "cc_hall"
        w_cnt = nm.count_watching_others(conn, "cc_hall", "cc_speaker", ["cc_capt"], all_chars=all_chars_capped, character_locations=loc_map)
        w_line = nm.watching_line(conn, sheet, {"id": "cc_speaker"}, "cc_hall", "cc_capt", "Godwin Hale", 10, all_chars=all_chars_capped, character_locations=loc_map)
        check("4f WHO IS WATCHING counts ALL 22 living non-infant souls (capped + overflow + household folk, not 6)",
              w_cnt == 22 and "22 other souls present" in w_line, f"cnt={w_cnt} line={w_line!r}")

        # --- 5. Client Confess Gating & UI Scaling static invariants ---
        dp_src = open(os.path.join(ROOT, "game", "src", "ui", "DialoguePanel.ts"), encoding="utf-8").read()
        it_src = open(os.path.join(ROOT, "game", "src", "tiers", "InteriorTier.ts"), encoding="utf-8").read()
        check("5a DialoguePanel gates Confess chip early on in_holy_place & humanizes not_holy_place",
              "in_holy_place" in dp_src and "holy_place_reason" in dp_src
              and "disabled: !inHoly" in dp_src and "humanizeConfessCopy" in dp_src
              and "Confession must be heard in a chapel or church." in dp_src)
        check("5b InteriorTier gates Seek confession early & handles in_holy_place === false",
              "isHolyConfessionRoom" in it_src and "in_holy_place === false" in it_src
              and "setHolyPlaceHint" in it_src and "humanizeConfessErr" in it_src)

        print(f"\nconfession_copy_probe: {PASS} passed, {FAIL} failed")
    finally:
        ie._last_seen.pop("cc_speaker", None)
        conn.close(); db.close()
    sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()
