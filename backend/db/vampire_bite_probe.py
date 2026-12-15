"""
vampire_bite_probe.py — the vampires epic, builder C: the one turning door
(db/vampire.py) and the one bite resolution (crime_actions.bite).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe vampire_bite_probe

Sections:
  A. the pure law — is_vampire, apparent_age, CRIMES["bite"] (R9), the
     temp card's detail, disclosed_items never fails open on Vampire (R11)
  B. make_vampire — the token, Strong over Frail, turned_age into the
     physique JSON with every other key kept, the berserk week (R3) and
     daily_pass ending it (a soul Lunatic before keeps it); no stub sheet
  C. the bite's kinds and forcing — drain / turn / kill-through-murder;
     willing -> drain; vampire target -> drain; NPC vs player never kills;
     Wounded (source bite, 3 days) on EVERY bite (R15); memories
  D. seen, known, tried — a witness learns the secret (known_to + KNOWS_FACT);
     the case opens as 'bite' (not theft); the victim names the biter
  E. the fatality exemption — a bite wound never kills by festering
  F. mortals untouched — a mortal cannot bite; a drain turns nobody
  G. V9 — the bitten know the biter only by the sight rules
     (crime_actions.identifies_biter): a face and a name known -> named; a
     stranger, or a pair a bite's talk masked (name_knowledge.mask_identity)
     -> the eye's descriptor, no ABOUT edge; bite() writes no HAS_MET and
     no KNOWS_NAME; the failure cooldown is read-modify-written and never
     stubs a sheetless soul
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
from db import vampire as vamp  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import secret_store as ss  # noqa: E402
from db import familiarity as fam  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASS = 0
FAIL = 0

T0 = datetime.date(1066, 5, 14).toordinal() * 1440 + 23 * 60  # 11 at night
DOB = datetime.date(1036, 3, 1)  # thirty on T0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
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


def _soul(conn, cid, *, hidden=(), visible=(), physical=(), physique=None,
          health=100):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, dob: $dob, "
        "roles: [], visible_traits: $v, hidden_traits: $h, "
        "physical_traits: $p, physique: $ph, health: $hp, "
        "temp_traits: '[]', secret: ''})",
        {"id": cid, "dob": DOB, "v": list(visible), "h": list(hidden),
         "p": list(physical),
         "ph": json.dumps(physique) if physique is not None else "",
         "hp": int(health)})


def _col(conn, cid, col):
    row = _one(conn, f"MATCH (c:Character {{id: $id}}) RETURN c.{col}",
               {"id": cid})
    return row[0] if row else None


def _temps(conn, cid, now):
    return {t["trait"]: t for t in tte.get_active_temp_traits(conn, cid, now)}


def _bite_wound_ok(conn, cid, now):
    w = _temps(conn, cid, now).get("Wounded")
    cond = w.get("cond") if isinstance(w, dict) else None
    return bool(w and w.get("source") == "bite"
                and w.get("detail") == ca.BITE_WOUND_DETAIL
                and isinstance(cond, dict)
                and cond.get("kind") == "wound"
                and int(cond.get("sev") or 0) == 1), str(w)


def _memories(conn, cid):
    return _rows(conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->"
                       "(m:MemoryNode) WHERE m.id STARTS WITH 'mem_bite_' "
                       "RETURN m.id, m.subjective_summary, m.memory_type "
                       "ORDER BY m.id", {"id": cid})


def ss_desc(conn, cid):
    """How a biter who does not know the name sees them."""
    from db import sneak_state as _sst
    return _sst.apparent_descriptor(conn, cid)


def _room_where(conn, room):
    """The {where} of the biter's line: the room's name, 'The ' dropped."""
    from db import sneak_state as _sst
    w = (_sst._room_facts(conn, room)[0] or "").strip()
    return (w[4:] if w[:4].lower() == "the " else w) or "dark"


def _about(conn, mid):
    row = _one(conn, "MATCH (m:MemoryNode {id: $id})-[:ABOUT_CHARACTER]->"
                     "(a:Character) RETURN a.id", {"id": mid})
    return row[0] if row else None


# ---------------------------------------------------------------------------

def section_a(conn):
    print("\nA. the pure law")
    check("is_vampire reads the token",
          vamp.is_vampire(["Schemer", "Vampire"])
          and not vamp.is_vampire(["Schemer"]) and not vamp.is_vampire(None)
          and vamp.is_vampire('["Vampire"]'))
    check("apparent_age: the body stops at turned_age",
          vamp.apparent_age({"turned_age": 24}, 60) == 24
          and vamp.apparent_age(json.dumps({"turned_age": 24}), 60) == 24
          and vamp.apparent_age({"height": 1}, 60) == 60
          and vamp.apparent_age("", 41) == 41)
    b = jm.CRIMES.get("bite") or {}
    # The court is no longer the wrong's (Crimes & Punishment C5a): it is the
    # ACCUSED's - a commoner's bite is the lord's moot's, a noble's the
    # shire's (justice_engine.court_for), so the CRIMES entry carries none.
    check("CRIMES['bite'] per R9",
          (b.get("class"), b.get("bot"), b.get("wite"), "court" in b,
           b.get("oaths"), b.get("word"))
          == ("blood", 240, 480, False, 5, "drawing of blood"), str(b))
    _soul(conn, "vp_court_commoner")
    _soul(conn, "vp_court_noble")
    conn.execute("MATCH (c:Character {id: 'vp_court_noble'}) "
                 "SET c.is_noble = true")
    check("a bite is answered where the BITER answers (court_for): "
          "commoner -> the moot, noble -> the shire",
          je.court_for(conn, "vp_court_commoner", "bite") == "hall"
          and je.court_for(conn, "vp_court_noble", "bite") == "shire")
    card = tte.temp_trait_desc_you({"trait": "Wounded",
                                    "detail": "a bite at the throat"})
    plain = tte.temp_trait_desc_you({"trait": "Wounded"})
    # The bite's Wounded card is its own (DETAIL_CARDS_YOU): a torn throat,
    # not the generic card's "agony".
    check("the bite's Wounded card names the throat and drops the agony",
          "bite at the throat" in card.lower() and "agony" not in card
          and "bite at the throat" not in plain.lower(), card)

    # R11: the fail-open path never shows Vampire
    _soul(conn, "vp_disc_subj", hidden=["Schemer", "Vampire"])
    _soul(conn, "vp_disc_view")
    items = ["Schemer", "Vampire"]
    got0 = fam.disclosed_items(conn, "vp_disc_view", "vp_disc_subj",
                               "hidden_trait", list(items))
    fam.ensure_fact(conn, "vp_disc_view", "vp_disc_subj", "hidden_trait",
                    via="said", claim="something about his temper")
    got1 = fam.disclosed_items(conn, "vp_disc_view", "vp_disc_subj",
                               "hidden_trait", list(items))
    fam.ensure_fact(conn, "vp_disc_view", "vp_disc_subj", "hidden_trait",
                    via="said", claim="Vampire")
    got2 = fam.disclosed_items(conn, "vp_disc_view", "vp_disc_subj",
                               "hidden_trait", list(items))
    check("no quote at all: fail-open shows all BUT Vampire",
          got0 == ["Schemer"], str(got0))
    check("a paraphrase that matches nothing: still no Vampire",
          got1 == ["Schemer"], str(got1))
    check("a quote naming it: Vampire shows", "Vampire" in got2, str(got2))


def section_b(conn):
    print("\nB. make_vampire — the one turning door")
    _soul(conn, "vp_turn_a", visible=["Brave"], physical=["Frail", "Clubfooted"],
          physique={"height": 3, "twin_anchor": "anchor_x"})
    res = vamp.make_vampire(conn, "vp_turn_a", T0, fresh=True)
    hid = list(_col(conn, "vp_turn_a", "hidden_traits") or [])
    phy = list(_col(conn, "vp_turn_a", "physical_traits") or [])
    vis = list(_col(conn, "vp_turn_a", "visible_traits") or [])
    sheet = json.loads(_col(conn, "vp_turn_a", "physique") or "{}")
    check("the token is written", "Vampire" in hid, str(hid))
    check("Strong, and Frail gone (Clubfooted kept)",
          "Strong" in phy and "Frail" not in phy and "Clubfooted" in phy, str(phy))
    check("turned_age = the true age that day, other keys kept",
          sheet.get("turned_age") == 30 and sheet.get("height") == 3
          and sheet.get("twin_anchor") == "anchor_x", str(sheet))
    check("the berserk week: Lunatic in visible_traits, dated, not was-mad",
          "Lunatic" in vis and "Brave" in vis
          and sheet.get("blood_mad_until") == T0 + 7 * 1440
          and sheet.get("was_lunatic") is False, f"{vis} {sheet}")
    check("apparent_age from the stored sheet",
          vamp.apparent_age(sheet, 90) == 30)

    _soul(conn, "vp_turn_mad", visible=["Lunatic"], physique={"height": 2})
    vamp.make_vampire(conn, "vp_turn_mad", T0, fresh=True)
    vamp.daily_pass(conn, T0 + 3 * 1440)
    vis_mid = list(_col(conn, "vp_turn_a", "visible_traits") or [])
    check("mid-week: still Lunatic", "Lunatic" in vis_mid, str(vis_mid))
    vamp.daily_pass(conn, T0 + 7 * 1440 + 1)
    vis_end = list(_col(conn, "vp_turn_a", "visible_traits") or [])
    sheet_end = json.loads(_col(conn, "vp_turn_a", "physique") or "{}")
    check("week's end: the turning's madness lifts, keys cleared",
          "Lunatic" not in vis_end and "Brave" in vis_end
          and "blood_mad_until" not in sheet_end
          and "was_lunatic" not in sheet_end
          and sheet_end.get("turned_age") == 30, f"{vis_end} {sheet_end}")
    vis_mad = list(_col(conn, "vp_turn_mad", "visible_traits") or [])
    check("a soul mad before it turned stays mad",
          "Lunatic" in vis_mad, str(vis_mad))

    _soul(conn, "vp_turn_forge", physique={"height": 1})
    vamp.make_vampire(conn, "vp_turn_forge", T0, fresh=False, turned_age=22)
    sheet_f = json.loads(_col(conn, "vp_turn_forge", "physique") or "{}")
    vis_f = list(_col(conn, "vp_turn_forge", "visible_traits") or [])
    check("forge turning: given turned_age, no berserk week",
          sheet_f.get("turned_age") == 22 and "Lunatic" not in vis_f
          and "blood_mad_until" not in sheet_f, f"{sheet_f} {vis_f}")

    _soul(conn, "vp_turn_bare")
    vamp.make_vampire(conn, "vp_turn_bare", T0, fresh=False)
    check("no body sheet: no stub written (the roll still owns it)",
          (_col(conn, "vp_turn_bare", "physique") or "") == ""
          and vamp.is_vampire(_col(conn, "vp_turn_bare", "hidden_traits")))


def _room(conn):
    row = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                     "RETURN r.id ORDER BY r.id LIMIT 1")
    return row[0] if row else "probe_room"


def section_c(conn):
    print("\nC. the bite — kinds, forcing, R15")
    room = _room(conn)
    ph = {"height": 2}

    # drain, unwilling, the victim asleep
    _soul(conn, "vp_biter", hidden=["Vampire"], physique=ph)
    _soul(conn, "vp_sleeper", physique=ph)
    loc = {"vp_biter": room, "vp_sleeper": room}
    ev = []
    r = ca.bite(conn, "vp_biter", "vp_sleeper", "drain", room, T0, ev,
                locations=loc, victim_asleep=True)
    temps = _temps(conn, "vp_sleeper", T0 + 1)
    check("drain: ok, alive, not turned",
          r.get("ok") and r.get("kind") == "drain" and not r.get("died")
          and not r.get("turned")
          and not vamp.is_vampire(_col(conn, "vp_sleeper", "hidden_traits")),
          str(r))
    check("drain: health -15", _col(conn, "vp_sleeper", "health") == 85,
          str(_col(conn, "vp_sleeper", "health")))
    d = temps.get("Drained")
    check("drain: Drained for a day",
          bool(d) and int(d["until_min"]) == T0 + 1440, str(d))
    ok, det = _bite_wound_ok(conn, "vp_sleeper", T0)
    check("drain: Wounded, source bite, 3 days, the detail", ok, det)
    # A non-lethal bite is a DEED: the biter knows ('did'); an unseen bite on
    # a sleeper is still on the book, and the sleeper does not learn it.
    _bd = conn.execute(
        "MATCH (d:Deed) WHERE d.kind = 'bite' AND d.victim_id = 'vp_sleeper' "
        "RETURN d.id")
    _bd_ids = []
    while _bd.has_next():
        _bd_ids.append(_bd.get_next()[0])
    _kn = {}
    for _c in ("vp_biter", "vp_sleeper"):
        _q = conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN r.via", {"c": _c, "d": _bd_ids[0] if _bd_ids else ""})
        _kn[_c] = _q.get_next()[0] if _q.has_next() else None
    check("drain: a bite DEED is recorded; the biter 'did', the sleeper "
          "knows nothing", len(_bd_ids) == 1 and _kn["vp_biter"] == "did"
          and _kn["vp_sleeper"] is None, f"{_bd_ids} {_kn}")
    mems = _memories(conn, "vp_sleeper")
    check("asleep: wakes marked, long_term, biter unknown",
          len(mems) == 1 and mems[0][2] == "long_term"
          and mems[0][1] == ca.BITE_MEMORY_ASLEEP["drain"]
          and _about(conn, mems[0][0]) is None, str(mems))

    _soul(conn, "vp_thin", physique=ph, health=20)
    ca.bite(conn, "vp_biter", "vp_thin", "drain", room, T0 + 5, [],
            locations={"vp_biter": room, "vp_thin": room},
            victim_asleep=True)
    check("the health floor holds (10)", _col(conn, "vp_thin", "health") == 10,
          str(_col(conn, "vp_thin", "health")))

    # willing: asked turn -> drain, no debuff, Wounded anyway, partner knows
    _soul(conn, "vp_lover", physique=ph)
    r = ca.bite(conn, "vp_biter", "vp_lover", "turn", room, T0 + 10, [],
                locations={"vp_biter": room, "vp_lover": room}, willing=True)
    temps = _temps(conn, "vp_lover", T0 + 11)
    ok, det = _bite_wound_ok(conn, "vp_lover", T0 + 10)
    check("willing: forced to drain, never turned",
          r.get("ok") and r.get("kind") == "drain" and not r.get("turned")
          and not vamp.is_vampire(_col(conn, "vp_lover", "hidden_traits")),
          str(r))
    check("willing: no Drained, no health loss",
          "Drained" not in temps and _col(conn, "vp_lover", "health") == 100,
          f"{list(temps)} {_col(conn, 'vp_lover', 'health')}")
    check("willing: Wounded all the same (R15)", ok, det)
    ents = ss.read(conn, "vp_biter")
    idx = ss.truth_of(ents, "Vampire")
    check("willing: the partner learns the secret (known_to)",
          idx is not None and "vp_lover" in ents[idx]["known_to"], str(ents))
    check("willing: the partner's KNOWS_FACT names it",
          "Vampire" in fam.disclosed_items(conn, "vp_lover", "vp_biter",
                                           "hidden_trait", ["Vampire"]))
    check("willing: no case", r.get("case_id") is None and not r.get("seen"))
    bm = _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN "
                    "m.subjective_summary, m.memory_type",
              {"id": f"mem_biter_vp_biter_vp_lover_{T0 + 10}"})
    check("willing: the BITER remembers it (the willing line, long_term)",
          bm is not None and bm[1] == "long_term"
          and bm[0] == ca.BITE_MEMORY_BITER["willing"].format(
              victim=ss_desc(conn, "vp_lover"),
              where=_room_where(conn, room)), str(bm))

    # vampire target: asked kill -> drain; no Drained; Wounded
    _soul(conn, "vp_elder", hidden=["Vampire"], physique=ph)
    r = ca.bite(conn, "vp_biter", "vp_elder", "kill", room, T0 + 20, [],
                locations={"vp_biter": room, "vp_elder": room},
                victim_asleep=True)
    temps = _temps(conn, "vp_elder", T0 + 21)
    ok, det = _bite_wound_ok(conn, "vp_elder", T0 + 20)
    check("vampire target: kill forced to drain, alive",
          r.get("ok") and r.get("kind") == "drain"
          and not bool(_col(conn, "vp_elder", "is_dead")), str(r))
    check("vampire target: no Drained", "Drained" not in temps, str(temps))
    check("vampire target: Wounded (R15)", ok, det)

    # turn
    _soul(conn, "vp_fledgling", physique=ph)
    r = ca.bite(conn, "vp_biter", "vp_fledgling", "turn", room, T0 + 30, [],
                locations={"vp_biter": room, "vp_fledgling": room},
                victim_asleep=True)
    ok, det = _bite_wound_ok(conn, "vp_fledgling", T0 + 30)
    check("turn: the victim is a fresh vampire",
          r.get("ok") and r.get("turned")
          and vamp.is_vampire(_col(conn, "vp_fledgling", "hidden_traits"))
          and "Lunatic" in (_col(conn, "vp_fledgling", "visible_traits") or [])
          and "Strong" in (_col(conn, "vp_fledgling", "physical_traits")
                           or []), str(r))
    check("turn: Wounded (R15)", ok, det)

    # kill: through murder, the one death gate
    _soul(conn, "vp_prey", physique=ph)
    r = ca.bite(conn, "vp_biter", "vp_prey", "kill", room, T0 + 40, [],
                locations={"vp_biter": room, "vp_prey": room})
    dev = _one(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                     "'death_slain' AND e.subject_id = 'vp_prey' "
                     "RETURN e.id, e.detail")
    truth = json.loads(dev[1] or "{}").get("true_cause") if dev else None
    kase = je.case_of(conn, f"case_{dev[0]}") if dev else None
    check("kill: dead", r.get("ok") and r.get("died")
          and bool(_col(conn, "vp_prey", "is_dead")), str(r))
    check("kill: went through murder (death_slain, true cause = biter)",
          truth is not None and truth.get("killer") == "vp_biter", str(truth))
    check("kill: the case is murder, not bite",
          kase is not None and kase["crime"] == "murder", str(kase))

    # a kill refused by the parley guard does nothing at all
    _soul(conn, "vp_guarded", physique=ph)
    r = ca.bite(conn, "vp_biter", "vp_guarded", "kill", room, T0 + 45, [],
                locations={"vp_biter": room, "vp_guarded": room},
                blocked={"vp_guarded"})
    check("kill of a scene soul: refused, untouched",
          not r.get("ok") and not bool(_col(conn, "vp_guarded", "is_dead"))
          and "Wounded" not in _temps(conn, "vp_guarded", T0 + 46), str(r))

    # an NPC's blade murder on the player is still refused; a killing bite kills him
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                      "RETURN c.id ORDER BY c.id LIMIT 1")
    if prow:
        pid = prow[0]
        _soul(conn, "vp_heir")
        conn.execute(
            "CREATE (t:TitleNode {id: 't_vp_probe', name: 'County of VpProbe', "
            "tier: 'Count', gold: 0, military_strength: 0, "
            "succession_law: 'Primogeniture', polygon: ''})")
        conn.execute(
            "MATCH (p:Character {id: $p}), (h:Character {id: 'vp_heir'}), "
            "(t:TitleNode {id: 't_vp_probe'}) "
            "CREATE (p)-[:IS_PARENT_OF]->(h), (h)-[:IS_CHILD_OF]->(p), "
            "(p)-[:HOLDS_TITLE]->(t)",
            {"p": pid})
        m_blade = ca.murder(conn, "vp_biter", pid, room,
                            {"vp_biter": room, pid: room}, T0 + 49, [])
        check("NPC blade murder on player refused ('beyond a soul\\'s blade')",
              not m_blade.get("ok")
              and "beyond a soul's blade" in (m_blade.get("reason") or "")
              and not bool(_col(conn, pid, "is_dead")), str(m_blade))
        r = ca.bite(conn, "vp_biter", pid, "kill", room, T0 + 50, [],
                    locations={"vp_biter": room, pid: room})
        check("NPC biter, player target: kill-bite kills the player",
              r.get("ok") and r.get("kind") == "kill" and r.get("died")
              and bool(_col(conn, pid, "is_dead")), str(r))
    else:
        check("the world has a player", False, "no Player in this world")

    # thirst, when builder B's needs has landed
    try:
        from db import needs as _needs
        has = hasattr(_needs, "thirst_level")
    except Exception:
        has = False
    if has:
        lvl = _needs.thirst_level(conn, "vp_biter", T0 + 60)
        check("the biter's thirst reads (a vampire has a bar)",
              lvl is not None, str(lvl))
        check("a mortal has no thirst bar",
              _needs.thirst_level(conn, "vp_sleeper", T0 + 60) is None)
    else:
        print("  note  needs.thirst_level not landed yet — thirst unchecked")


def _find_seen_minute(conn, biter, bystander, room, start):
    """The first minute at which the bystander's keyed glance lands."""
    member = ca._member(conn, bystander)
    for k in range(0, 600):
        m = start + k
        if ca._bite_seers(conn, biter, [member], room, m, "bite"):
            return m
    return None


def section_d(conn):
    print("\nD. seen, known, tried")
    room = _room(conn)
    ph = {"height": 2}
    _soul(conn, "vp_d_biter", hidden=["Vampire"], physique=ph)
    _soul(conn, "vp_d_victim", physique=ph)
    _soul(conn, "vp_d_eye", physique=ph)
    t = _find_seen_minute(conn, "vp_d_biter", "vp_d_eye", room, T0 + 2000)
    if t is None:
        check("a keyed glance lands within 600 minutes", False)
        return
    loc = {"vp_d_biter": room, "vp_d_victim": room, "vp_d_eye": room}
    r = ca.bite(conn, "vp_d_biter", "vp_d_victim", "drain", room, t, [],
                locations=loc, victim_asleep=True)
    ents = ss.read(conn, "vp_d_biter")
    idx = ss.truth_of(ents, "Vampire")
    check("the bystander is a witness", "vp_d_eye" in r.get("witnesses", []),
          str(r))
    # The live run of 2026-09-29: seven witnesses learned the secret while
    # the case was minted moot. A witness who does NOT know the face (no
    # KNOWS_NAME + HAS_MET) remembers the deed, not WHO.
    check("an eye who does not know the face does NOT learn the secret",
          idx is None or "vp_d_eye" not in ents[idx]["known_to"], str(ents))
    check("...nor any KNOWS_FACT naming Vampire",
          "Vampire" not in fam.disclosed_items(conn, "vp_d_eye", "vp_d_biter",
                                               "hidden_trait", ["Vampire"]))
    ew = _rows(conn, "MATCH (c:Character {id: 'vp_d_eye'})-[:HAS_MEMORY]->"
                     "(m:MemoryNode) WHERE m.id STARTS WITH 'mem_evw_bite_' "
                     "RETURN m.id ORDER BY m.id")
    check("...but remembers the deed (the eyewitness line)", len(ew) == 1,
          str(ew))
    check("the sleeping victim learns nothing",
          idx is None or "vp_d_victim" not in ents[idx]["known_to"])
    kase = je.case_of(conn, r.get("case_id") or "")
    check("a seen bite opens a 'bite' case (not theft)",
          kase is not None and kase["crime"] == "bite"
          and kase["victim_id"] == "vp_d_victim"
          and kase["accuser_id"] == "vp_d_eye", str(kase))
    check("...against nobody, the face unknown (the secret agrees)",
          kase is not None and not kase.get("accused_id"), str(kase))
    # Crimes & Punishment C3: a case against nobody stands on record
    # ('moot'); there is no one to press it against, so it never reaches
    # the lord's docket.
    check("...which stands on record as 'moot', never a docket case",
          kase is not None and kase["state"] == "moot", str(kase))
    bm = _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN "
                    "m.subjective_summary",
              {"id": f"mem_biter_vp_d_biter_vp_d_victim_{t}"})
    check("the BITER remembers the drain (the victim unnamed: not known)",
          bm is not None and bm[0] == ca.BITE_MEMORY_BITER["drain"].format(
              victim=ss_desc(conn, "vp_d_victim"),
              where=_room_where(conn, room))
          and _about(conn, f"mem_biter_vp_d_biter_vp_d_victim_{t}") is None,
          str(bm))

    # ...the same eye, now knowing the face: the secret, and a case with an
    # accused — the two agree.
    try:
        from db import name_knowledge as nk
        nk.ensure_knows_name(conn, "vp_d_eye", "vp_d_biter", "probe", 0)
        conn.execute("MATCH (a:Character {id: 'vp_d_eye'}), "
                     "(b:Character {id: 'vp_d_biter'}) "
                     "CREATE (a)-[:HAS_MET]->(b)")
    except Exception as exc:
        print(f"  note  acquaintance edges: {exc}")
    tk = _find_seen_minute(conn, "vp_d_biter", "vp_d_eye", room, T0 + 3000)
    if tk is None:
        check("a second keyed glance lands within 600 minutes", False)
        return
    r = ca.bite(conn, "vp_d_biter", "vp_d_victim", "drain", room, tk, [],
                locations=loc, victim_asleep=True)
    ents = ss.read(conn, "vp_d_biter")
    idx = ss.truth_of(ents, "Vampire")
    check("an eye who KNOWS the face learns the secret (known_to, persisted)",
          idx is not None and "vp_d_eye" in ents[idx]["known_to"], str(ents))
    check("the witness's KNOWS_FACT names Vampire",
          "Vampire" in fam.disclosed_items(conn, "vp_d_eye", "vp_d_biter",
                                           "hidden_trait", ["Vampire"]))
    kase = je.case_of(conn, r.get("case_id") or "")
    check("...and the case accuses the biter",
          kase is not None and kase["accused_id"] == "vp_d_biter"
          and kase["accuser_id"] == "vp_d_eye", str(kase))
    check("the bite's bot rides the blood doom, paid to the victim",
          kase is not None and kase["detail_obj"].get("wergild") == 240
          and kase["detail_obj"].get("kin") == "vp_d_victim",
          str(kase and kase["detail_obj"]))
    cev = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
               {"id": (kase or {}).get("event_id") or ""})
    flags = json.loads(cev[0] or "{}").get("flags", {}) if cev else {}
    check("the caught event is typed 'bite'",
          flags.get("crime_kind") == "bite", str(flags))

    # the awake victim who knows the biter names them, and is a witness
    _soul(conn, "vp_d_awake", physique=ph)
    try:
        from db import name_knowledge as nk
        nk.ensure_knows_name(conn, "vp_d_awake", "vp_d_biter", "probe", 0)
        conn.execute("MATCH (a:Character {id: 'vp_d_awake'}), "
                     "(b:Character {id: 'vp_d_biter'}) "
                     "CREATE (a)-[:HAS_MET]->(b)")
    except Exception as exc:
        print(f"  note  acquaintance edges: {exc}")
    try:
        nk.ensure_knows_name(conn, "vp_d_biter", "vp_d_awake", "probe", 0)
    except Exception as exc:
        print(f"  note  biter's name edge: {exc}")
    t2 = T0 + 5000
    r = ca.bite(conn, "vp_d_biter", "vp_d_awake", "drain", room, t2, [],
                locations={"vp_d_biter": room, "vp_d_awake": room},
                victim_asleep=False)
    bmid = f"mem_biter_vp_d_biter_vp_d_awake_{t2}"
    bm = _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN "
                    "m.subjective_summary", {"id": bmid})
    check("the BITER who knows the name remembers it (ABOUT edge)",
          bm is not None and "vp_d_awake" in bm[0]
          and _about(conn, bmid) == "vp_d_awake", str(bm))
    mems = _memories(conn, "vp_d_awake")
    check("awake: the memory names the biter (ABOUT edge)",
          len(mems) == 1 and "vp_d_biter" in mems[0][1]
          and _about(conn, mems[0][0]) == "vp_d_biter", str(mems))
    kase = je.case_of(conn, r.get("case_id") or "")
    check("a victim-named bite opens a case against the biter",
          kase is not None and kase["crime"] == "bite"
          and kase["accused_id"] == "vp_d_biter"
          and kase["accuser_id"] == "vp_d_awake", str(kase))
    ents = ss.read(conn, "vp_d_biter")
    idx = ss.truth_of(ents, "Vampire")
    check("the conscious victim learns the secret",
          idx is not None and "vp_d_awake" in ents[idx]["known_to"])


def section_e(conn):
    print("\nE. the fatality exemption (OI-4353: real conditions.daily)")
    from db import conditions as _cond_e
    _cond_e.configure(conn)
    _soul(conn, "vp_e_bitten", health=80)
    _soul(conn, "vp_e_stabbed", health=80)
    _cond_e.add(conn, "vp_e_bitten", "wound", 1, T0,
                source="bite", detail=ca.BITE_WOUND_DETAIL, hp_cost=0)
    _cond_e.add(conn, "vp_e_stabbed", "wound", 3, T0,
                source="violence", detail="a knife", hp_cost=0)
    bt = _temps(conn, "vp_e_bitten", T0 + 1).get("Wounded")
    st = _temps(conn, "vp_e_stabbed", T0 + 1).get("Wounded")
    check("the roll's gate: a bite wound is exempt, a knife wound is not",
          bt is not None and st is not None and not tte.may_fester(bt)
          and tte.may_fester(st)
          and tte.may_fester({"trait": "Ill", "source": "event"}),
          f"{bt} {st}")
    # Run conditions.daily across 5 days with worsening RNG forced low (0.0):
    # a bite wound (source in NO_FATALITY_SOURCES) must NEVER worsen or kill.
    base_day = T0 // 1440
    rows_e = [
        {"cid": "vp_e_bitten", "name": "vp_e_bitten", "health": 80,
         "is_player": False, "is_dead": False, "roles": [],
         "visible_traits": [], "physical_traits": [], "age": 30},
        {"cid": "vp_e_stabbed", "name": "vp_e_stabbed", "health": 80,
         "is_player": False, "is_dead": False, "roles": [],
         "visible_traits": [], "physical_traits": [], "age": 30},
    ]
    real_h01 = getattr(_cond_e, "_h01", None)
    if real_h01 is not None:
        _cond_e._h01 = lambda *a, **k: 0.0
    try:
        for d in range(1, 6):
            _cond_e.daily(conn, base_day + d, rows_e, [], {})
    finally:
        if real_h01 is not None:
            _cond_e._h01 = real_h01
    bitten_dead = bool(_col(conn, "vp_e_bitten", "is_dead"))
    bitten_conds = _cond_e.conditions_of(conn, "vp_e_bitten")
    bitten_sevs = [int(c.get("sev") or 0) for c in bitten_conds if c.get("kind") == "wound"]
    check("a bite wound never worsens or kills under conditions.daily",
          not bitten_dead and all(s <= 1 for s in bitten_sevs),
          f"dead={bitten_dead} sevs={bitten_sevs}")


def section_f(conn):
    print("\nF. mortals untouched")
    room = _room(conn)
    _soul(conn, "vp_f_mortal", physique={"height": 2})
    _soul(conn, "vp_f_mark", physique={"height": 2})
    r = ca.bite(conn, "vp_f_mortal", "vp_f_mark", "turn", room, T0, [],
                locations={"vp_f_mortal": room, "vp_f_mark": room},
                victim_asleep=True)
    check("a mortal cannot bite", not r.get("ok"), str(r))
    check("…and nothing happened to the mark",
          not vamp.is_vampire(_col(conn, "vp_f_mark", "hidden_traits"))
          and "Wounded" not in _temps(conn, "vp_f_mark", T0 + 1)
          and _col(conn, "vp_f_mark", "health") == 100)
    check("a drained soul is no vampire",
          not vamp.is_vampire(_col(conn, "vp_sleeper", "hidden_traits")))
    check("the mortal biter is still mortal",
          not vamp.is_vampire(_col(conn, "vp_f_mortal", "hidden_traits")))


def section_g(conn):
    print("\nG. V9 — who the bitten can name; the cooldown stamp")
    from db import name_knowledge as nk
    room = _room(conn)
    ph = {"height": 2}
    _soul(conn, "vp_g_biter", hidden=["Vampire"], physique=ph)
    _soul(conn, "vp_g_friend", physique=ph)
    _soul(conn, "vp_g_stranger", physique=ph)
    for a, b in (("vp_g_friend", "vp_g_biter"), ("vp_g_biter", "vp_g_friend")):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:HAS_MET]->(b)", {"a": a, "b": b})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]"
                 "->(b)", {"a": "vp_g_friend", "b": "vp_g_biter"})
    loc = {"vp_g_biter": room, "vp_g_friend": room, "vp_g_stranger": room}
    check("identifies_biter: a face and a name known",
          ca.identifies_biter(conn, "vp_g_friend", "vp_g_biter",
                              unseen=False))
    check("...a stranger does not",
          not ca.identifies_biter(conn, "vp_g_stranger", "vp_g_biter",
                                  unseen=False))
    check("...nor one who knows him, unseen (a sneak)",
          not ca.identifies_biter(conn, "vp_g_friend", "vp_g_biter",
                                  unseen=True))
    t = T0 + 5000
    ca.bite(conn, "vp_g_biter", "vp_g_friend", "drain", room, t, [],
            locations=loc, victim_asleep=False)
    mid = f"mem_bite_vp_g_friend_{t}"
    m = _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN "
                   "m.subjective_summary", {"id": mid})
    check("the friend, awake: names the biter, ABOUT him",
          m and "vp_g_biter" in m[0] and _about(conn, mid) == "vp_g_biter",
          str(m))
    t += 10
    nk.mask_identity("vp_g_friend", "vp_g_biter", tag="probe")
    try:
        ca.bite(conn, "vp_g_biter", "vp_g_friend", "drain", room, t, [],
                locations=loc, victim_asleep=False)
    finally:
        nk.unmask("probe")
    mid = f"mem_bite_vp_g_friend_{t}"
    m = _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN "
                   "m.subjective_summary", {"id": mid})
    check("...masked by a bite's talk: the descriptor, no name, no ABOUT",
          m and "vp_g_biter" not in m[0] and _about(conn, mid) is None,
          str(m))
    t += 10
    ca.bite(conn, "vp_g_biter", "vp_g_stranger", "drain", room, t, [],
            locations=loc, victim_asleep=False)
    met = _rows(conn, "MATCH (a:Character {id: 'vp_g_stranger'})-"
                      "[r:HAS_MET]-(b:Character {id: 'vp_g_biter'}) "
                      "RETURN count(r)")[0][0]
    named = _rows(conn, "MATCH (a:Character {id: 'vp_g_stranger'})-"
                        "[r:KNOWS_NAME]->(b:Character {id: 'vp_g_biter'}) "
                        "RETURN count(r)")[0][0]
    check("a bite is no introduction: no HAS_MET, no KNOWS_NAME",
          met == 0 and named == 0, f"{met} {named}")
    # retired 24h cooldown: safe no-op, every other key kept, never stubs
    until = vamp.stamp_bite_failure(conn, "vp_g_biter", t)
    sheet = json.loads(_col(conn, "vp_g_biter", "physique") or "{}")
    check("stamp_bite_failure: retired no-op keeps every other key",
          until is None and sheet.get("height") == 2, str(sheet))
    check("bite_barred_hours: retired cooldown always returns 0",
          vamp.bite_barred_hours(conn, "vp_g_biter", t) == 0
          and vamp.bite_barred_hours(conn, "vp_g_biter", t + 1440) == 0)
    _soul(conn, "vp_g_bare", hidden=["Vampire"])
    vamp.stamp_bite_failure(conn, "vp_g_bare", t)
    check("...a soul with no body sheet gets no stub",
          not (_col(conn, "vp_g_bare", "physique") or ""))


def main():
    print("=== vampire bite probe (vampires epic, builder C) ===")
    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        tte.ensure_temp_traits_schema(conn)
        section_a(conn)
        section_b(conn)
        section_c(conn)
        section_d(conn)
        section_e(conn)
        section_f(conn)
        section_g(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
