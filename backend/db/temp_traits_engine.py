"""Engine for dynamic temporary traits, condition decay, physical visibility, and state tripping.

Temporary Traits:
- Drunk / Tipsy (lasts 4-6 hours)
- Withdrawal (tripped when a Drunkard is sober > 24 hours)
- Frustrated (derived from needs system)
- Wounded (0.1% per-tick fatality risk if untreated)
- Ill / Feverish (0.1% per-tick fatality risk if untreated)
- Pregnant / Pregnant (Showing) (from lifecycle_engine.py, showing at 90+ days)
- Exhausted
- Convalescing (post-treatment recovery)
"""
import json
import random
from datetime import datetime, date

_SCHEMA_INITIALIZED = False


def ensure_temp_traits_schema(conn):
    """Ensure Kuzu Character table has temp_traits, last_drink_min, and last_intimacy_min columns."""
    global _SCHEMA_INITIALIZED
    if conn.__dict__.get("_sov_ddl_temp_traits"):
        return
    for query in [
        "ALTER TABLE Character ADD temp_traits STRING DEFAULT '[]'",
        "ALTER TABLE Character ADD last_drink_min INT64 DEFAULT 0",
        "ALTER TABLE Character ADD last_intimacy_min INT64 DEFAULT 0",
    ]:
        try:
            conn.execute(query)
        except Exception:
            pass  # Column already exists
    _SCHEMA_INITIALIZED = True
    conn.__dict__["_sov_ddl_temp_traits"] = True


def _build_sheet(cid, vis, hid, phys, traits, dob, now_min, today=None):
    st_traits = set(vis or []) | set(hid or []) | set(phys or [])
    for item in traits or ():
        if isinstance(item, dict) and item.get("trait"):
            st_traits.add(item["trait"])
    age = None
    if dob:
        try:
            if today is None:
                from db import drama_engine as _de_nt
                today = _de_nt.date_of_abs(int(now_min))
            if today is not None:
                age = today.year - dob.year - (
                    (today.month, today.day) < (dob.month, dob.day))
        except Exception:
            age = None
    return {"cid": cid, "traits": st_traits, "age": age,
            "day_ord": int(now_min) // 1440}


def get_active_temp_traits(conn, cid, now_min):
    """Fetch active non-expired temporary traits for a character."""
    ensure_temp_traits_schema(conn)
    traits = []
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $cid}) RETURN c.temp_traits, c.pregnant_since, "
            "c.pregnant_due, c.last_drink_min, c.last_intimacy_min, "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.physical_traits, []), c.dob",
            {"cid": cid}
        )
        if not res.has_next():
            return []
        row = res.get_next()
        raw_json, preg_since, preg_due = row[0], row[1], row[2]
        last_drink, last_intimacy = row[3] or 0, row[4] or 0
        vis, hid, phys, dob = row[5], row[6], row[7], row[8]

        if raw_json:
            parsed = json.loads(raw_json)
            for item in parsed:
                if item.get("until_min", 0) > now_min:
                    traits.append(item)

        # Dynamic Pregnancy trait check from lifecycle_engine columns
        if preg_since:
            try:
                days_preg = 90 if isinstance(preg_since, (date, datetime)) else 0
                if days_preg >= 90 or preg_due:
                    traits.append({
                        "trait": "Pregnant (Showing)",
                        "until_min": now_min + 100000,
                        "source": "lifecycle",
                        "severity": 1.0
                    })
                else:
                    traits.append({
                        "trait": "Pregnant",
                        "until_min": now_min + 100000,
                        "source": "lifecycle",
                        "severity": 1.0
                    })
            except Exception:
                pass

        # Check Drunkard withdrawal threshold (>24 hours = 1440 min)
        if any(t["trait"] in ("Drunk", "Tipsy") for t in traits):
            traits = [t for t in traits if t.get("trait") != "Withdrawal"]
        if last_drink > 0 and (now_min - last_drink > 1440):
            has_drunk = any(t["trait"] in ("Drunk", "Tipsy") for t in traits)
            if not has_drunk:
                c_traits = list(vis or []) + list(hid or [])
                if "Drunkard" in c_traits and not any(t["trait"] == "Withdrawal" for t in traits):
                    traits.append({"trait": "Withdrawal", "until_min": now_min + 1440, "source": "addiction"})

        # Derived vitals cards (Exhausted from energy; Frustrated ONLY for Lustful >= 7d)
        try:
            from db import needs
            sheet = _build_sheet(cid, vis, hid, phys, traits, dob, now_min)
            levels = needs.read(conn, cid, now_min, sheet=sheet)
            is_lustful = "Lustful" in sheet["traits"]
            if levels is not None or is_lustful:
                anchor_min = 0
                if is_lustful and not last_intimacy:
                    try:
                        ar = conn.execute(
                            "MATCH (c:Character {id: $cid}) RETURN coalesce(c.need_love_at, 0)",
                            {"cid": cid},
                        )
                        if ar.has_next():
                            anchor_min = int(ar.get_next()[0] or 0)
                    except Exception:
                        anchor_min = 0
                prior = {t["trait"] for t in traits}
                for card in needs.derived_traits(
                    levels or {},
                    prior=prior,
                    sheet=sheet,
                    last_intimacy_min=last_intimacy,
                    now_min=now_min,
                    anchor_min=anchor_min,
                ):
                    if not any(t["trait"] == card["trait"] for t in traits):
                        c = dict(card)
                        c["until_min"] = now_min + 60
                        traits.append(c)
        except Exception as e:
            print(f"[temp_traits] needs cards skipped: {e}")

    except Exception as e:
        print(f"[temp_traits] Error fetching traits for {cid}: {e}")

    return traits


def get_active_temp_traits_bulk(conn, cids, now_min):
    """Batched equivalent of `get_active_temp_traits(conn, cid, now_min)` for
    many characters (one WHERE c.id IN $ids read plus one batched needs read
    for live souls; avoids N+1 stalls on /life). Returns {cid: [trait_dict, ...]}
    with the same per-cid list as `get_active_temp_traits`."""
    ids = sorted({c for c in (cids or ()) if c})
    out = {c: [] for c in ids}
    if not ids:
        return out
    ensure_temp_traits_schema(conn)
    sheets = {}
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.temp_traits, c.pregnant_since, c.pregnant_due, "
            "c.last_drink_min, c.last_intimacy_min, "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.physical_traits, []), c.dob "
            "ORDER BY c.id",
            {"ids": ids},
        )
        while res.has_next():
            row = res.get_next()
            cid = row[0]
            raw_json, preg_since, preg_due = row[1], row[2], row[3]
            last_drink = row[4] or 0
            last_intimacy = row[5] or 0
            vis, hid, phys, dob = row[6], row[7], row[8], row[9]
            traits = []
            if raw_json:
                try:
                    parsed = json.loads(raw_json)
                    for item in parsed or ():
                        if item.get("until_min", 0) > now_min:
                            traits.append(item)
                except Exception as e:
                    print(f"[temp_traits] Error parsing traits for {cid}: {e}")

            if preg_since:
                try:
                    days_preg = 90 if isinstance(preg_since, (date, datetime)) else 0
                    if days_preg >= 90 or preg_due:
                        traits.append({
                            "trait": "Pregnant (Showing)",
                            "until_min": now_min + 100000,
                            "source": "lifecycle",
                            "severity": 1.0,
                        })
                    else:
                        traits.append({
                            "trait": "Pregnant",
                            "until_min": now_min + 100000,
                            "source": "lifecycle",
                            "severity": 1.0,
                        })
                except Exception:
                    pass

            if any(t["trait"] in ("Drunk", "Tipsy") for t in traits):
                traits = [t for t in traits if t.get("trait") != "Withdrawal"]
            if last_drink > 0 and (now_min - last_drink > 1440):
                has_drunk = any(t["trait"] in ("Drunk", "Tipsy") for t in traits)
                if not has_drunk:
                    try:
                        c_traits = list(vis or []) + list(hid or [])
                        if "Drunkard" in c_traits and not any(
                                t["trait"] == "Withdrawal" for t in traits):
                            traits.append({
                                "trait": "Withdrawal",
                                "until_min": now_min + 1440,
                                "source": "addiction",
                            })
                    except Exception as e:
                        print(f"[temp_traits] withdrawal check skipped: {e}")

            out[cid] = traits
            sheets[cid] = (vis, hid, phys, dob, last_intimacy)
    except Exception as e:
        print(f"[temp_traits] Error fetching bulk traits: {e}")
        return out

    # Derived vitals cards (one batched query for energy + Lustful intimacy anchor).
    if sheets:
        try:
            from db import needs
            from db import drama_engine as _de_nt
            today = None
            try:
                today = _de_nt.date_of_abs(int(now_min))
            except Exception:
                today = None
            live_energy = {}
            love_anchors = {}
            n_res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.needs_live, false) = true "
                "RETURN c.id, " + needs._cols() + " ORDER BY c.id",
                {"ids": sorted(sheets)},
            )
            while n_res.has_next():
                nrow = n_res.get_next()
                live_energy[nrow[0]] = (nrow[1], nrow[2])

            lustful_need_anchor = [
                cid for cid, (vis, hid, phys, _dob, last_int) in sheets.items()
                if not last_int and "Lustful" in (set(vis or []) | set(hid or []) | set(phys or []))
            ]
            if lustful_need_anchor:
                try:
                    a_res = conn.execute(
                        "MATCH (c:Character) WHERE c.id IN $ids "
                        "RETURN c.id, coalesce(c.need_love_at, 0) ORDER BY c.id",
                        {"ids": sorted(lustful_need_anchor)},
                    )
                    while a_res.has_next():
                        arow = a_res.get_next()
                        love_anchors[arow[0]] = int(arow[1] or 0)
                except Exception:
                    pass

            for cid, (vis, hid, phys, dob, last_intimacy) in sheets.items():
                traits = out[cid]
                has_live = cid in live_energy
                is_lustful = "Lustful" in (set(vis or []) | set(hid or []) | set(phys or []))
                if not has_live and not is_lustful:
                    continue
                sheet = _build_sheet(cid, vis, hid, phys, traits, dob, now_min, today=today)
                levels = {}
                if has_live:
                    val, at = live_energy[cid]
                    levels["energy"] = needs.level(
                        val, at, now_min, needs.rate("energy", sheet))
                prior = {t["trait"] for t in traits}
                for card in needs.derived_traits(
                    levels,
                    prior=prior,
                    sheet=sheet,
                    last_intimacy_min=last_intimacy,
                    now_min=now_min,
                    anchor_min=love_anchors.get(cid, 0),
                ):
                    if not any(t["trait"] == card["trait"] for t in traits):
                        c = dict(card)
                        c["until_min"] = now_min + 60
                        traits.append(c)
        except Exception as e:
            print(f"[temp_traits] bulk needs cards skipped: {e}")

    return out


def _withdrawal_from_row(raw_json, last_drink, vis, hid, now_min):
    active = []
    if raw_json:
        try: active = [t for t in (json.loads(raw_json) or ()) if isinstance(t, dict) and (t.get("until_min", 0) > now_min)]
        except Exception: pass
    if any(t.get("trait") in ("Drunk", "Tipsy") for t in active): return False
    if any(t.get("trait") == "Withdrawal" for t in active): return True
    return bool((last_drink or 0) > 0 and (now_min - (last_drink or 0) > 1440) and "Drunkard" in (list(vis or ()) + list(hid or ())))

def withdrawal_set(conn, cids, now_min=None):
    """Return subset of `cids` suffering sober Withdrawal (batched, zero DDL)."""
    ids = sorted({str(c) for c in (cids or ()) if c})
    if conn is None or not ids: return set()
    if now_min is None:
        try:
            from db import drama_engine as _de_w
            now_min = int(_de_w.now_abs(conn) or 0)
        except Exception: now_min = 0
    out = set()
    try:
        from db import outfit_store as _os_w
        has_ld, has_tt = _os_w.has_column(conn, "Character", "last_drink_min"), _os_w.has_column(conn, "Character", "temp_traits")
        if not has_ld and not has_tt: return out
        res = conn.execute(
            f"MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, {'c.temp_traits' if has_tt else chr(39)*2}, "
            f"{'coalesce(c.last_drink_min, 0)' if has_ld else '0'}, coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []) ORDER BY c.id",
            {"ids": ids})
        while res.has_next():
            cid, raw_json, last_drink, vis, hid = res.get_next()
            if _withdrawal_from_row(raw_json, last_drink, vis, hid, int(now_min)): out.add(cid)
    except Exception as e: print(f"[temp_traits] withdrawal_set skipped: {e}")
    return out

def in_withdrawal(conn, cid, now_min=None):
    """True when `cid` is currently suffering alcohol Withdrawal while sober."""
    return bool(cid and str(cid) in withdrawal_set(conn, [cid], now_min=now_min))


# Temp-trait sources exempt from tick_temp_traits' untreated-fatality roll.
# A bite at the throat does not kill by festering (vampires R15): a love-bite
# must never be a death sentence, and a killing bite already went through
# crime_actions.murder. Nor does a bad mushroom (Open Country phase 6, source
# "forage"): a bellyache of a day must never fester to death. Nor does a
# court's lash (Crimes & Punishment C9, source "flog"): the doom was a
# flogging, not the rope.
NO_FATALITY_SOURCES = frozenset({"bite", "forage", "flog"})
FESTERING_TRAITS = ("Wounded", "Feverish", "Ill")


def may_fester(t):
    """Does this active temp trait take the untreated-fatality roll?"""
    return (t or {}).get("trait") in FESTERING_TRAITS \
        and (t or {}).get("source") not in NO_FATALITY_SOURCES

# ORCHESTRATOR TEXT — how a temp trait's `detail` rides in front of the
# generic soul.TEMP_TRAIT_DESCRIPTIONS_YOU card (vampires R15: the bitten soul
# speaks of a torn throat, not of agony in general). {trait}, {detail}, {desc}.
TEMP_CARD_WITH_DETAIL = "{desc} ({detail})"
# A detail that CHANGES what the trait is gets its own whole card: the generic
# Wounded card is "a painful injury ... complain of agony", which a love-bite
# is not. Keyed (trait, detail); the Sun-sick card needs no detail beside it.
DETAIL_CARDS_YOU = {
    ("Wounded", "a bite at the throat"):
        "Wounded (A bite at the throat: the wound is sore and stiff, you "
        "favour that side, and you are paler than you were.)",
}
DETAIL_SILENT = {"Sun-sick"}

# A CONDITION (db/conditions.py: wounds and sickness with a severity, Epic B)
# gets a card graded by how bad it is: the generic Wounded card ("complain of
# agony") is a lie for a bruise. Manner and facts only, never a line to say.
# {detail} is the plain noun phrase the condition carries ("a sword cut").
COND_CARDS_YOU = {
    ("Wounded", 1): "Bruised ({detail}: it smarts when touched, but it does "
                    "not slow you.)",
    ("Wounded", 2): "Lightly wounded ({detail}: it hurts when you move it and "
                    "you favour it, but you can go about your day.)",
    ("Wounded", 3): "Badly wounded ({detail}: pain is close to the surface; you "
                    "move carefully, tire quickly and lose your breath at any "
                    "effort.)",
    ("Wounded", 4): "Gravely wounded ({detail}: you are weak with pain and lost "
                    "blood, speaking costs you effort, and you know this wound "
                    "could kill you.)",
    ("Ill", 1): "A chill ({detail}: a heaviness and a sore throat, nothing that "
                "keeps you from your work.)",
    ("Ill", 2): "Ailing ({detail}: aching and dull, without appetite; you tire "
                "early.)",
    ("Ill", 3): "Fevered ({detail}: hot and cold by turns, aching, your thoughts "
                "slow; you would rather be abed.)",
    ("Ill", 4): "Gravely ill ({detail}: weak, feverish and short of breath; "
                "every word costs you, and you fear this sickness may be your "
                "last.)",
}
COND_DECLINE_YOU = ("Failing ({detail}: your strength is ebbing with your "
                    "years; you are tired to the bone and slow.)")
COND_ABED_YOU = " You are keeping to your bed."
COND_TENDED_YOU = " A physician has tended you."


def temp_trait_desc_you(t):
    """The prompt card for ONE active temp trait (a dict from
    get_active_temp_traits): soul.trait_desc_you(name), with the entry's
    `detail` in front when it carries one. The prompt builders today call
    soul.trait_desc_you(t["trait"]) directly and so drop the detail —
    main.py (dialogue, YOUR CURRENT PHYSICAL & BIOLOGICAL CONDITIONS) and
    idle_engine (traits_with_desc) must call this instead to show it."""
    name = (t or {}).get("trait") or ""
    cond = (t or {}).get("cond")
    if isinstance(cond, dict):
        sev = max(1, min(4, int(cond.get("sev") or 1)))
        detail = str((t or {}).get("detail") or "").strip() or (
            "a wound" if name == "Wounded" else "a sickness")
        if (name, detail) in DETAIL_CARDS_YOU:
            card = DETAIL_CARDS_YOU[(name, detail)]   # a detail that changes the hurt
        elif cond.get("kind") == "decline":
            card = COND_DECLINE_YOU.format(detail=detail)
        else:
            card = COND_CARDS_YOU.get((name, sev), "").format(detail=detail)
        if card:
            if cond.get("abed"):
                card += COND_ABED_YOU
            if int(cond.get("treated_until") or 0) > 0:
                card += COND_TENDED_YOU
            return card
    try:
        from db import soul as _soul
        desc = _soul.trait_desc_you(name)
    except Exception:
        desc = name
    detail = str((t or {}).get("detail") or "").strip()
    if (name, detail) in DETAIL_CARDS_YOU:
        return DETAIL_CARDS_YOU[(name, detail)]
    if not detail or name in DETAIL_SILENT:
        return desc
    return TEMP_CARD_WITH_DETAIL.format(trait=name, detail=detail, desc=desc)


def format_remaining_time(until_min, now_min):
    """Format remaining game minutes into human-readable hours or days.
    Conditions (until_min >= 10**14 or a temp-trait dict carrying 'cond') have
    no fixed clock and return ''."""
    if isinstance(until_min, dict):
        if isinstance(until_min.get("cond"), dict):
            return ""
        until_min = int(until_min.get("until_min") or 0)
    if int(until_min or 0) >= 10**14:
        return ""
    rem_min = max(0, int(until_min) - int(now_min))
    if rem_min >= 1440:
        rem_days = round(rem_min / 1440.0, 1)
        return f"~{rem_days} days remaining"
    rem_hours = round(rem_min / 60.0, 1)
    return f"~{rem_hours} hours remaining"


def add_temp_trait(conn, cid, trait_name, duration_minutes, now_min, source="event", severity=1.0, detail=None):
    """Add or update a temporary trait on a character with optional ailment detail.
    Never strips an entry carrying 'cond' (owned by db/conditions.py)."""
    ensure_temp_traits_schema(conn)
    try:
        active = get_active_temp_traits(conn, cid, now_min)
        has_cond_same = any(
            t.get("trait") == trait_name and isinstance(t.get("cond"), dict)
            for t in active
        )
        # Remove existing non-cond instance of same trait name if present, and
        # filter out dynamic read-only cards (lifecycle, needs, addiction).
        # Entries carrying 'cond' are never stripped.
        active = [
            t for t in active
            if isinstance(t.get("cond"), dict)
            or (
                t.get("trait") != trait_name
                and not (trait_name in ("Drunk", "Tipsy") and t.get("trait") == "Withdrawal")
                and t.get("source") not in ("lifecycle", "needs", "addiction")
            )
        ]

        if not has_cond_same:
            until_min = now_min + duration_minutes
            active.append({
                "trait": trait_name,
                "until_min": until_min,
                "source": source,
                "severity": severity,
                "detail": detail or ""
            })

        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.temp_traits = $json",
            {"cid": cid, "json": json.dumps(active)}
        )

        if trait_name in ("Drunk", "Tipsy"):
            conn.execute("MATCH (c:Character {id: $cid}) SET c.last_drink_min = $now", {"cid": cid, "now": now_min})
        elif trait_name in ("Intimacy", "Sated"):
            conn.execute("MATCH (c:Character {id: $cid}) SET c.last_intimacy_min = $now", {"cid": cid, "now": now_min})

        return True
    except Exception as e:
        print(f"[temp_traits] Error adding temp trait {trait_name} to {cid}: {e}")
        return False


def remove_temp_trait(conn, cid, trait_name):
    """Remove a specific temporary trait from a character."""
    ensure_temp_traits_schema(conn)
    try:
        res = conn.execute("MATCH (c:Character {id: $cid}) RETURN c.temp_traits", {"cid": cid})
        if not res.has_next():
            return False
        raw_json = res.get_next()[0]
        if not raw_json:
            return False
        parsed = json.loads(raw_json)
        filtered = [t for t in parsed if t.get("trait") != trait_name]
        conn.execute("MATCH (c:Character {id: $cid}) SET c.temp_traits = $json", {"cid": cid, "json": json.dumps(filtered)})
        return True
    except Exception as e:
        print(f"[temp_traits] Error removing temp trait {trait_name} from {cid}: {e}")
        return False


def get_character_trait_cards(conn, cid, observer_cid=None, player_room_id=None):
    """Return combined permanent and visible temporary trait cards for character dossiers."""
    try:
        # A dossier shows the VISIBLE sheet; `c.traits` is not a column
        # (2026-09-17, same slip as the withdrawal check above).
        res = conn.execute(
            "MATCH (c:Character {id: $cid}) "
            "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN coalesce(c.visible_traits, []), l.id", {"cid": cid})
        if not res.has_next():
            return []
        row = res.get_next()
        perm_traits = list(row[0] or [])
        c_room = row[1]

        # Get active temp traits
        # We estimate current minute from GameState if needed
        now_min = 0
        try:
            g_res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            if g_res.has_next():
                from db import drama_engine as _de
                now_min = _de.now_abs(conn)
        except Exception:
            pass

        temp_list = get_active_temp_traits(conn, cid, now_min)

        # Line-of-sight visibility rule:
        # If observer is in the SAME room as target, physical temp traits are 100% visible on sight!
        same_room = (player_room_id is not None and player_room_id == c_room)
        
        cards = list(perm_traits)
        for t in temp_list:
            t_name = t.get("trait")
            is_cond = isinstance(t.get("cond"), dict)
            if same_room or is_cond or t_name in ("Pregnant (Showing)", "Drunk", "Wounded", "Ill", "Feverish"):
                detail_str = str(t.get("detail") or "").strip()
                if is_cond:
                    try:
                        from db import conditions as _cond
                        sev_nm = _cond.sev_name(t)
                    except Exception:
                        sev_nm = t_name
                    label = sev_nm
                    if detail_str and detail_str.lower() != sev_nm.lower():
                        label += f" ({detail_str})"
                else:
                    until_m = t.get("until_min", 0)
                    rem_str = format_remaining_time(until_m, now_min) if until_m > now_min else ""
                    label = t_name
                    bits = [b for b in (detail_str, rem_str) if b]
                    if bits:
                        label += f" ({' — '.join(bits)})"
                if label not in cards and t_name not in cards:
                    cards.append(label)

        return cards
    except Exception as e:
        print(f"[temp_traits] Error compiling trait cards for {cid}: {e}")
        return []
