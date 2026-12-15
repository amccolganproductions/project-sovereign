"""The lord's persistent vitals, gathered once and handed to the client.

Replaces the retired six Sims needs bars (hunger, social, ease, love, purpose)
with the four persistent mortal vitals — Health, Energy, Stress, Piety — plus
the conditional fifth Blood Thirst vital for vampire lords ONLY.

TWO THINGS TO KNOW BEFORE CHANGING ANYTHING HERE:

  * `payload()` (aliased as `snapshot`) is read-only and never advances the
    clock or fires forced collapse/faint popups (`forced` is always `None`).
  * NOTHING HERE MAY BREAK A RESPONSE. `attach()` swallows errors and falls
    back to `None` rather than 500-ing a chat turn or council motion.
"""
from __future__ import annotations

_FALLBACK_STRONG_CARDS = ("Drunk", "Exhausted")
_FALLBACK_STRESS_LINE = 70
_FALLBACK_THIRST_CARD = "Parched"
_FALLBACK_THIRST_CARDS = {"parched": "Parched", "ravenous": "Ravenous"}
_FALLBACK_THIRST_BANDS = ("parched", "ravenous")

# Qualitative phrases per vital band (mirrors main.approx_stress/approx_piety
# and player_api._health_word for the player's own vitals HUD).
_VITAL_WORDS = {
    "health": {
        "hale": "Hale and whole",
        "sound": "Sound enough",
        "worn": "Worn and weakened",
        "frail": "Frail and failing",
    },
    "energy": {
        "rested": "Rested",
        "tired": "Growing weary",
        "exhausted": "Spent to the bone",
    },
    "stress": {
        "at ease": "At ease",
        "settled": "Settled",
        "strained": "Strained",
        "fraying": "Fraying",
        "breaking": "Close to breaking",
    },
    "piety": {
        "zealous": "Zealous",
        "devout": "Devout",
        "pious": "Pious",
        "lax": "Lax in faith",
        "impious": "Impious",
    },
    "thirst": {
        "sated": "Sated",
        "thirsting": "Thirsting",
        "parched": "Parched",
        "ravenous": "Ravenous",
    },
}


def vital_word(vital, band):
    """Qualitative label for a vital's band."""
    return _VITAL_WORDS.get(vital, {}).get(band, band or "")


def player_cid(conn):
    """The player's character id, or None (ORDER BY for Kuzu determinism)."""
    try:
        res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles "
                           "RETURN c.id ORDER BY c.id LIMIT 1")
        return res.get_next()[0] if res.has_next() else None
    except Exception as e:
        print(f"[needs] player id unreadable: {e}")
        return None


def now_min(conn):
    """Absolute game minutes — main's memoised answer where main is live."""
    try:
        import mainref
        M = mainref.live_main()
        if M is not None:
            return int(M._mood_now(conn))
    except Exception:
        pass
    try:
        from db import drama_engine as _de
        return int(_de.now_abs(conn))
    except Exception:
        return 0


def _vital_row(conn, cid):
    """(health, stress, piety, excommunicated) for a character, with safe defaults."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN "
            "coalesce(c.health, 100), coalesce(c.stress, 0), "
            "coalesce(c.piety, 50), coalesce(c.excommunicated, false)",
            {"id": cid},
        )
        if res.has_next():
            h, s, p, ex = res.get_next()
            return (
                max(0, min(100, int(h if h is not None else 100))),
                max(0, min(100, int(s if s is not None else 0))),
                max(0, min(100, int(p if p is not None else 50))),
                bool(ex),
            )
    except Exception:
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN "
                "coalesce(c.health, 100), coalesce(c.stress, 0), "
                "coalesce(c.piety, 50)",
                {"id": cid},
            )
            if res.has_next():
                h, s, p = res.get_next()
                return (
                    max(0, min(100, int(h if h is not None else 100))),
                    max(0, min(100, int(s if s is not None else 0))),
                    max(0, min(100, int(p if p is not None else 50))),
                    False,
                )
        except Exception:
            pass
    return 100, 0, 50, False


def _editor_state(cards, stress, thirst_band=None):
    """(active, [which strong conditions]) matching line_editor.condition_of."""
    strong_cards, stress_line = _FALLBACK_STRONG_CARDS, _FALLBACK_STRESS_LINE
    thirst_card, thirst_cards = _FALLBACK_THIRST_CARD, dict(_FALLBACK_THIRST_CARDS)
    thirst_bands = _FALLBACK_THIRST_BANDS
    enabled = True
    try:
        import line_editor as _le
        strong_cards = tuple(_le.STRONG_CARDS)
        stress_line = int(_le.STRESS_LINE)
        thirst_card = str(_le.THIRST_CARD)
        thirst_cards = dict(getattr(_le, "THIRST_CARDS", _FALLBACK_THIRST_CARDS))
        enabled = bool(_le.ENABLED)
    except Exception:
        pass
    try:
        from db import needs as _needs_es
        thirst_bands = tuple(_needs_es.THIRST_STRONG_BANDS)
    except Exception:
        pass
    strong = [c for c in strong_cards if c in cards]
    if thirst_band is not None and thirst_band in thirst_bands:
        strong.append(thirst_cards.get(thirst_band, thirst_card))
    if int(stress or 0) >= stress_line:
        strong.append("Frayed")
    return bool(strong) and enabled, strong


def payload(conn):
    """HUD vitals snapshot for the player, or None when needs_live is false.

    Shape:
      {
        "levels": {"health", "energy", "stress", "piety", [optional "thirst"]},
        "bands":  {...same keys...},
        "vitals": {k: {"level": int, "band": str, "word": str}, ...},
        "cards":  [...active condition chips...],
        "editor_active": bool,
        "editor_cards":  [...subset of Drunk/Exhausted/Frayed/Parched...],
        "events": [],
        "forced": None,
      }
    """
    cid = player_cid(conn)
    if not cid:
        return None
    from db import needs as _needs
    t = now_min(conn)

    events, forced = _needs.player_body_check(conn, cid, t)
    events = list(events or [])

    energy_map = _needs.read(conn, cid, t)
    if energy_map is None:
        return None

    health, stress, piety, excommunicated = _vital_row(conn, cid)
    raw = {
        "health": health,
        "energy": energy_map.get("energy", 90),
        "stress": stress,
        "piety": piety,
    }

    # Conditional 5th vital for vampire lords ONLY.
    try:
        thirst = _needs.thirst_level(conn, cid, t)
    except Exception as e:
        print(f"[needs] player thirst skipped: {e}")
        thirst = None
    if thirst is not None:
        raw["thirst"] = thirst

    out_levels, out_bands, out_vitals = {}, {}, {}
    for k, val in raw.items():
        lvl_f = round(float(val), 1)
        lvl_i = int(round(lvl_f))
        band = _needs.band_of(k, lvl_i)
        out_levels[k] = lvl_f
        out_bands[k] = band
        out_vitals[k] = {"level": lvl_i, "band": band, "word": vital_word(k, band)}

    cards = []
    card_meta = {}
    try:
        from db import temp_traits_engine as _tte
        for t_ in (_tte.get_active_temp_traits(conn, cid, t) or []):
            tr = t_.get("trait")
            if not tr:
                continue
            if tr not in cards:
                cards.append(tr)
            um = t_.get("until_min")
            if um is not None:
                try:
                    um_i = int(um)
                    if um_i < 10**14:
                        prev = card_meta.get(tr)
                        if prev is None or um_i > prev["until_min"]:
                            card_meta[tr] = {
                                "until_min": um_i,
                                "remaining_min": max(0, um_i - int(t)),
                            }
                except (TypeError, ValueError):
                    pass
    except Exception as e:
        print(f"[needs] player cards skipped: {e}")
    if excommunicated and "Excommunicated" not in cards:
        cards.append("Excommunicated")
    thirst_chip = _FALLBACK_THIRST_CARDS.get(out_bands.get("thirst"))
    if thirst_chip and thirst_chip not in cards:
        cards.append(thirst_chip)

    active, strong = _editor_state(cards, stress,
                                   thirst_band=out_bands.get("thirst"))
    out = {
        "levels": out_levels,
        "bands": out_bands,
        "vitals": out_vitals,
        "cards": cards,
        "card_meta": card_meta,
        "editor_active": active,
        "editor_cards": strong,
        "events": events,
        "forced": forced,
    }
    if thirst is not None:
        try:
            from db import vampire_sun as _vs_pn
            locs = _vs_pn._live_locations()
            room_id = locs.get(cid) or _vs_pn._located_in(conn, cid)
            out["sky_status"] = _vs_pn.sky_status(conn, room_id, t)
        except Exception as e:
            print(f"[needs] player sky_status skipped: {e}")
    return out


snapshot = payload


def fold_events(resp, lines):
    """Append event lines into a response's `events` list (creating it if absent)."""
    if not lines or not isinstance(resp, dict):
        return resp
    have = resp.get("events")
    resp["events"] = (list(have) + list(lines)) if isinstance(have, list) \
        else list(lines)
    return resp


def attach(conn, resp):
    """Attach the vitals payload under `resp["needs"]` and fold events in. Never raises."""
    p = None
    try:
        p = payload(conn)
    except Exception as e:
        print(f"[needs] player payload skipped: {e}")
    if isinstance(resp, dict):
        resp["needs"] = p
        if p:
            fold_events(resp, p.get("events"))
    return resp


def sleep_fill(conn, span_minutes, at_min=None, bed=True):
    """Credit twelve energy an hour + Calm-Tide night/rest comfort."""
    hours = max(0, int(span_minutes or 0) // 60)
    if hours <= 0:
        return 0
    cid = player_cid(conn)
    if not cid:
        return 0
    at = int(at_min) if at_min is not None else now_min(conn)
    try:
        from db import affect as _aff
        _aff.comfort(conn, cid, "night" if (bed and hours >= 4) else "rest", now_min=at)
    except Exception as e:
        print(f"[affect] sleep comfort skipped: {e}")
    from db import needs as _needs
    delta = 12 * hours
    try:
        _needs.fill(conn, cid, at, why="a night abed", energy=delta)
    except Exception as e:
        print(f"[needs] sleep fill skipped: {e}")
    return delta


def reanchor_energy(conn):
    """After a sleep JUMP: carry the stored energy into the waking minute
    without charging the night's decay against it."""
    cid = player_cid(conn)
    if not cid:
        return None
    from db import needs as _needs
    try:
        res = conn.execute("MATCH (c:Character {id: $id}) RETURN "
                           "coalesce(c.need_energy, 70)", {"id": cid})
        if not res.has_next():
            return None
        stored = int(res.get_next()[0] or 0)
    except Exception as e:
        print(f"[needs] wake re-anchor skipped: {e}")
        return None
    _needs.set_level(conn, cid, now_min(conn), energy=stored)
    return stored


# ---------------------------------------------------------------------------
# THE ROAD — energy sleep credits, Calm-Tide comforts, and hard-day toll
# ---------------------------------------------------------------------------
ROAD_SUPPER_INN = 90
ROAD_SUPPER_STORES = 85
ROAD_FORAGE_HUNGER = 25
ROAD_MEAL_RIDING = 80
ROAD_LOVER_LOVE = 5
ROAD_WELL_FED_EASE = 8
ROAD_WELL_FED_STRESS = -2
ROAD_HARD_EASE = -10
ROAD_HARD_ENERGY = -10
ROAD_HARD_STRESS = 3


def _road_lover_fill(conn, cid, t, party):
    if not party:
        return False
    try:
        from db import contact_engine as _ce_rl
        from db import affect as _aff_rl
        for other in party:
            if other and other != cid and _ce_rl.is_paired(conn, cid, other):
                _aff_rl.comfort(conn, cid, "company", now_min=t)
                return True
    except Exception as exc:
        print(f"[needs] road lover fill skipped: {exc}")
    return False


def road_supper(conn, kind, party=None, well_fed=False):
    """Supper at the halt ('inn', 'stores', or 'forage'): Calm-Tide meal comfort
    + light energy lift when fed; forage buys no comfort."""
    cid = player_cid(conn)
    if not cid:
        return None
    from db import needs as _needs
    t = now_min(conn)
    if _needs.read(conn, cid, t) is None:
        return None

    _road_lover_fill(conn, cid, t, party)
    if _needs.thirst_level(conn, cid, t) is not None:
        return kind

    if kind == "forage":
        print("[needs] supper at the halt: the sacks are empty, forage only")
        return "forage"

    inn = (kind == "inn")
    try:
        from db import affect as _aff
        _aff.comfort(conn, cid, "meal", now_min=t)
        if inn or well_fed:
            _aff.comfort(conn, cid, "company", now_min=t)
    except Exception as exc:
        print(f"[affect] road supper comfort skipped: {exc}")
    _needs.fill(conn, cid, t,
                why="an innkeeper's supper" if inn else "the party's stores",
                energy=5)
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = $t",
                     {"id": cid, "t": int(t)})
    except Exception:
        pass
    print(f"[needs] supper at the halt ({kind})"
          + (" — generous provisions" if well_fed and kind == "stores" else ""))
    return kind


def road_party_fare(conn, j, well_fed=False, hard=False, at_min=None):
    """The rest of the party's share of the night: stress comfort/toll & hard-day energy."""
    if not (well_fed or hard) or not isinstance(j, dict):
        return 0
    try:
        from db.journey_runtime import party_cids
        from db import affect as _affect
        from db import needs as _needs
    except Exception as exc:
        print(f"[needs] road party fare skipped: {exc}")
        return 0
    t = int(at_min) if at_min is not None else now_min(conn)
    lord = player_cid(conn)
    n = 0
    for cid in party_cids(j):
        if not cid or cid == lord:
            continue
        try:
            if well_fed:
                _affect.feel(conn, cid, stress=ROAD_WELL_FED_STRESS,
                             now_min=t, tag="travel",
                             why="a generous supper from the sacks")
            if hard:
                _needs.fill(conn, cid, t, why="a hard day in the saddle",
                            tag="travel", energy=ROAD_HARD_ENERGY)
                _affect.feel(conn, cid, stress=ROAD_HARD_STRESS,
                             now_min=t, tag="travel",
                             why="a hard day in the saddle")
            n += 1
        except Exception as exc:
            print(f"[needs] road party fare skipped for {cid}: {exc}")
    print(f"[travel] the party's night: {n} rider(s)"
          + (" sup well" if well_fed else "")
          + (" and" if well_fed and hard else "")
          + (" are saddle-sore from a hard day" if hard else ""))
    return n


def road_hard_day(conn, j, leg_index, energy_now=False, at_min=None):
    """A day ridden hard, paid once per leg (stress + energy toll)."""
    if not isinstance(j, dict) or leg_index is None:
        return False
    key = f"{j.get('trip_id')}_hard_{int(leg_index)}"
    resolved = list(j.get("resolved") or [])
    if key in resolved:
        return False
    resolved.append(key)
    j["resolved"] = resolved
    t = int(at_min) if at_min is not None else now_min(conn)
    cid = player_cid(conn)
    if cid:
        from db import needs as _needs
        if _needs.read(conn, cid, t) is not None:
            try:
                from db import affect as _aff
                _aff.feel(conn, cid, stress=ROAD_HARD_STRESS, now_min=t,
                          tag="travel", why="a hard day in the saddle")
            except Exception:
                pass
            if energy_now:
                _needs.fill(conn, cid, t, why="a hard day in the saddle",
                            energy=ROAD_HARD_ENERGY)
    road_party_fare(conn, j, hard=True, at_min=t)
    print(f"[needs] a hard day in the saddle (leg {int(leg_index)}): paid"
          + ("" if energy_now else "; the lord's energy falls at the wake"))
    return True


def road_night(conn, j, sleep_minutes, bed=False, hard=False):
    """Stamp the night the lord has lain down to on the road; paid at wake."""
    minutes = max(0, int(sleep_minutes or 0))
    if not isinstance(j, dict) or minutes <= 0:
        return None
    t = int(now_min(conn))
    j["road_sleep"] = {"from": t, "until": t + minutes, "bed": bool(bed)}
    if hard:
        j["road_sleep"]["hard"] = True
    print(f"[needs] the lord lies down on the road for {minutes // 60}h"
          + (" in a bed" if bed else " rough")
          + "; the credit falls at the wake"
          + (" (saddle-sore: the hard day's toll with it)" if hard else ""))
    return j["road_sleep"]


def road_pass(conn, j, from_min, to_min, before):
    """Road body pass per tick: (a) wake energy credit, (b) steward's nights."""
    if not isinstance(j, dict):
        return
    cid = player_cid(conn)
    if not cid:
        return
    from db import needs as _needs
    from_min, to_min = int(from_min), int(to_min)
    before = before or {}

    # --- (a) the wake
    sl = j.get("road_sleep")
    if isinstance(sl, dict):
        until = int(sl.get("until", 0) or 0)
        if to_min >= until:
            span = until - int(sl.get("from", until) or until)
            bed = bool(sl.get("bed"))
            j.pop("road_sleep", None)
            pay_at = min(max(until, from_min), to_min)
            got = sleep_fill(conn, span, at_min=pay_at, bed=bed)
            if sl.get("hard"):
                _needs.fill(conn, cid, pay_at, why="a hard day in the saddle",
                            energy=ROAD_HARD_ENERGY)
            print(f"[needs] the lord wakes on the road: {span // 60}h slept, "
                  f"{got} energy credited"
                  + (f", {ROAD_HARD_ENERGY} for the hard day"
                     if sl.get("hard") else ""))

    # --- (b) the steward's nights
    nights = 0
    if j.get("auto"):
        nights = max(0, int(j.get("leg_index", 0) or 0)
                     - int(before.get("leg_index", 0) or 0))
    if nights:
        fare = j.pop("night_fare", None)
        fare = fare if isinstance(fare, dict) else None
        if fare is not None:
            stores = int(fare.get("prov_before", 0) or 0) > 0
        else:
            stores = int(j.get("provisions", 0) or 0) > 0
        well_fed = False
        if stores and fare is not None:
            from db.journey_runtime import is_well_fed
            well_fed = is_well_fed(fare.get("spare"))
        road_supper(conn, "stores" if stores else "forage", well_fed=well_fed)
        sleep_fill(conn, _needs._FULL_NIGHT_HOURS * 60)
        if well_fed:
            road_party_fare(conn, j, well_fed=True)
        for leg_idx in (fare or {}).get("hard_legs") or []:
            road_hard_day(conn, j, leg_idx, energy_now=True)
        print(f"[needs] autopilot settled {nights} night(s) on the road")
