"""value_sense.py - WHAT COIN IS WORTH, for the models (bf1107d, user 11-07).

The user: "do people see how much money they carry? I saw someone ask me for £40
in game. I think NPCs don't currently understand value." A wright with £3 in her
purse asked the duke £40 for three hired men - the model reckoned in modern
money, because no prompt ever said what anything costs in this world.

Two things, both DATA taken from the game's own constants (never invented):
  price_lines()            what common things cost (trade_catalog.GOODS, the wage
                           tables, soul_spend's horse and house) and what the
                           coins are - static per world, so it rides the cached
                           prompt prefix.
  means_line(conn, cid)    the scale of the lord's house as this soul's station
                           would know it: the tier band of a treasury
                           (finance_model.SEED_REALM), never the exact chest -
                           officers already get THE CHEST (finance_facts).

PROMPT TEXT (Opus). The words are the orchestrator's; the numbers are the game's.
"""


def _lsd(p):
    from db import finance_model as fm
    return fm.fmt_lsd(int(p))


def _good(key):
    try:
        from db import trade_catalog as tc
        g = tc.GOODS.get(key)
        return int(g[1]) if g else None
    except Exception:
        return None


def price_lines():
    """The coin and a short list of what things cost here. [] on any failure."""
    try:
        from db import finance_model as fm, soul_spend as ss
        horse = int(getattr(ss, "HORSE_D", 240))
        cottage = int(getattr(ss, "HOUSE_COTTAGE_D", 480))
        townhouse = int((getattr(ss, "HOUSE_D", {}) or {}).get("merchant", 1200))
        soldier = int(fm.WAGE_BY_ROLE.get("guard", 15))
        knight = int(fm.WAGE_BY_ROLE.get("household_knight", 30))
        servant = int(fm.WAGE_BY_RANK.get("low", 10))
        loaf, ale = _good("loaf"), _good("ale_gallon")
        shoes, cloak = _good("shoes"), _good("cloak_wool")
        sword, mail, ox = _good("sword"), _good("mail_shirt"), _good("ox")
        items = []
        if loaf and ale:
            items.append(f"a day's bread or a gallon of ale {_lsd(loaf)}")
        if shoes:
            items.append(f"leather shoes {_lsd(shoes)}")
        if cloak:
            items.append(f"a wool cloak {_lsd(cloak)}")
        items.append(f"a servant's wage {_lsd(servant)} a month")
        items.append(f"a soldier's wage {_lsd(soldier)} a month")
        items.append(f"a household knight's {_lsd(knight)} a month")
        if ox:
            items.append(f"a plough ox {_lsd(ox)}")
        if sword:
            items.append(f"a sword {_lsd(sword)}")
        items.append(f"a horse and harness {_lsd(horse)}")
        if mail:
            items.append(f"a mail shirt {_lsd(mail)}")
        items.append(f"a cottage {_lsd(cottage)}")
        items.append(f"a house in town {_lsd(townhouse)}")
        return [
            "WHAT COIN IS WORTH here: twelve pence (d) make a shilling (s), and "
            "twenty shillings - 240 pence - make a pound (£). Folk reckon in pence "
            "and shillings; a pound is a great sum, more than half a year's wage "
            "for a labourer, who earns a penny or two a day.",
            "What things cost: " + "; ".join(items) + ".",
            "Ask, offer and haggle in these terms: name sums that fit this world "
            "and your station, and never more than the one you ask could pay.",
        ]
    except Exception as exc:
        print(f"[value] price lines skipped: {exc}")
        return []


def means_line(conn, npc_cid, lord_cid=None):
    """The scale of the house a soul of ordinary station belongs to: the band
    of a treasury of its ruler's tier. '' for a ruler (he knows his own), for
    an officer of any house (THE CHEST / THE STATE OF THE HOUSE tell them the
    truth), or when no ruler is found. `lord_cid` is resolved here when not
    given: the ruler of the household the soul belongs to (ruler_of_subject -
    liege_of answers only for the landed; Argon review, bf1107d)."""
    if not conn or not npc_cid:
        return ""
    try:
        from db import finance_facts as ff, finance_model as fm, lieges
        if lieges.is_ruler(conn, npc_cid):
            return ""
        try:
            from db import realm_facts as rf
            officer = set(ff.OFFICER_TOKENS) | set(getattr(rf, "OFFICERS", {}))
        except Exception:
            officer = set(ff.OFFICER_TOKENS)
        res = conn.execute("MATCH (c:Character {id: $c}) RETURN c.roles",
                           {"c": npc_cid})
        roles = res.get_next()[0] if res.has_next() else []
        toks = {str(r).strip().lower().replace(" ", "_") for r in (roles or [])}
        if toks & officer:
            return ""
        if not lord_cid:
            lord_cid = lieges.ruler_of_subject(conn, npc_cid)
        if not lord_cid or lord_cid == npc_cid:
            return ""
        tier = lieges.top_tier_of(conn, lord_cid)
        band = fm.SEED_REALM.get(tier) if tier else None
        if not band:
            return ""
        lo, hi = band
        return (f"Your lord's house, as folk reckon it: a {tier.lower()}'s whole "
                f"treasury holds some {_lsd(lo)} to {_lsd(hi)} - the coin of the "
                "entire house, its men and its works, not a purse to scatter. You do "
                "not know the chest's true sum.")
    except Exception as exc:
        print(f"[value] means line skipped: {exc}")
        return ""
