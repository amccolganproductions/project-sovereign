"""The lover's child (the wizard book, B2 — plans/wizard-book.md, E7-E13).

A bastard born to the lord and whoever the forge rolled as the lord's lover —
or, for a SECRET child only, his own Incestuous secret partner, on a fair
seeded roll among them (incest_partner; population_engine deals her first,
deal_lord_incest_first). A SERVANT LOVER (population_engine's
assign_servant_lovers, 2026-09-30) is one of the rolled lovers, and a world
that has one draws the other parent fairly among every rolled lover who can
be it (`loverchild:servant:<id>`).

WHEN. Two triggers, and no other family ever makes one:
  (a) Forge Your Own: `family_custom.child_parents` names a "lover" child
      (`generate_family` skips that slot and leaves it to this module);
  (b) the Large Family and Full Hearth presets, at 10%, on the lord's OWN
      seeded stream `random.Random(f"lover_child:{player.id}")` — nothing is
      drawn from the global rng or from `generate_family`'s rolls, so no other
      soul in the world moves and GOLDEN_D9 (kin_ages_probe) holds.

WHERE. Called from `population_engine.run_pipeline` right after
`assign_player_bonds` and the servant lover — never inside `generate_family`. The child is minted
after the naming pass, the skin harmoniser, the kin map, the acquaintance set
and the relationship matrices were built, so the pipeline settles this one
soul through each of those passes itself (see `_settle_lover_child` there).

KNOWN OR SECRET. Public: nothing else — the child hangs on both parents'
trees, marked `bastard` (birth_status). Secret: IN ADDITION, NEVER INSTEAD
(the user, 2026-09-29, twice) — each parent keeps every hidden trait, secret
and `secret_partner` they already had, and gets one more: the "Secret Child"
token on `hidden_traits` and an extra entry on the secret LIST
(db/secret_store.py). Both are added only AFTER the enrichment pass (E9) —
until then the parents carry a `secret_child` dict, which no prompt reads.
"""

import datetime
import json
import os
import random

from db import secret_store as _secrets

# The hidden-trait token and the secret entry's `kind`. Not in any dealt list
# of traits.json and not in the wizard's Secrets drawer: only its dossier
# description is there. secret_store.PRESERVED_KINDS carries the same string.
SECRET_CHILD = "Secret Child"

# The presets that roll it, and how often.
ROLL_PRESETS = ("large_family", "both_parents_alive")
ROLL_CHANCE = 0.10

# A lord younger than this has no lover's child (a child needs a father or
# mother sixteen years its elder, and the forge will not make a babe of a
# boy of sixteen).
LORD_MIN_AGE = max(17, __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN)
BEAR_MIN = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
BEAR_MAX = 45
# The hidden trait that bars a soul from being either parent (is_sterile).
STERILE = "Sterile"
# E8: one womb, one birth at a time. BIRTH_GAP_DAYS is population_engine's
# (passed in); an explicit request may squeeze to this, never to a day.
EXPLICIT_GAP_DAYS = 60

DEFAULT_START = datetime.date(1066, 1, 1)


# ---------------------------------------------------------------------------
# THE ORCHESTRATOR'S TEXT — verbatim, never edited here.
# ---------------------------------------------------------------------------

SECRET_CHILD_SYSTEM = (
    "You write ONE secret for a soul in a medieval court simulation: they have a child by someone they are not married to, and the wider world does not know it.\n"
    "The user message is a JSON profile: `you` (the soul whose secret this is), `other_parent`, `child`, `year_born` and `faith`.\n"
    "Write the secret in the first person, in plain period English, in two or three sentences.\n"
    "It is about THIS child and THESE two people. Name the other parent and the child exactly as the profile gives them. Their sexes, the child's age and the year of the birth are facts; do not change them. The other parent knows.\n"
    "When `other_parent.relation` is present, it is a fact too: the other parent is your own blood kin, as it says, and the child was got between you. That is the heart of what is hidden; say it plainly.\n"
    "`child.home` is where the child lives, and it is a fact: the child is raised there, in that household, in plain sight. What is hidden is whose child it is. Say what the household takes the child to be, what keeps the truth from it, and who could ruin you by knowing.\n"
    "`faith` is the faith you live by, in its own words. Weigh the child as that faith weighs it, and when a holy man, a holy house or a god belongs in the secret, use only the ones it names.\n"
    "Add no second child, no second lover, no other scandal. No dreams, visions, omens or rites. Never leave it empty.\n"
    "Reply with JSON only: {\"secret\": \"<the secret>\"}."
)


def fallback_text(child_name, year_born, other_name):
    """The entry's text when no model wrote one: a plain factual sentence built
    from the names and the year. Data, not a soul's voice — no invented detail."""
    return f"Has a child, {child_name}, born {year_born}, by {other_name}."


# ---------------------------------------------------------------------------
# pure helpers
# ---------------------------------------------------------------------------

def _rng(player_id):
    return random.Random(f"lover_child:{player_id}")


def preset_roll(player_id):
    """(happens, secret) for a rolling preset, from the lord's own stream: the
    10% roll first, then the 50/50 known/secret draw — both always drawn."""
    rng = _rng(player_id)
    happens = rng.random() < ROLL_CHANCE
    secret = rng.random() < 0.5
    return happens, secret


def requested_mode(pp):
    """For Forge Your Own: (True, mode) when a child is named the lover's
    (mode = "public" | "secret" | None), else (False, None). Reads only the
    first `children` entries — validate() trimmed the list to that count."""
    if getattr(pp, "family_preset", None) != "custom":
        return False, None
    fc = getattr(pp, "family_custom", None) or {}
    parents = fc.get("child_parents")
    if not isinstance(parents, (list, tuple)):
        return False, None
    try:
        n = int(fc.get("children", 0) or 0)
    except (TypeError, ValueError):
        n = 0
    if "lover" not in list(parents)[:max(0, n)]:
        return False, None
    mode = fc.get("lover_child_known")
    mode = mode if mode in ("public", "secret") else None
    return True, mode


def decide(pp, player_id):
    """Whether this forge makes a lover's child: None, or
    {"explicit": bool, "secret": bool}. Every preset but the two rolling ones,
    and every family but the player's (liege, courtier), never gets one."""
    explicit, mode = requested_mode(pp)
    if explicit:
        rng = _rng(player_id)
        rng.random()                       # the preset roll's slot, unused
        fate_secret = rng.random() < 0.5
        secret = (mode == "secret") if mode else fate_secret
        return {"explicit": True, "secret": secret}
    if getattr(pp, "family_preset", None) in ROLL_PRESETS:
        happens, secret = preset_roll(player_id)
        if happens:
            return {"explicit": False, "secret": secret}
    return None


def pair_roles(a, b):
    """(mother, father) of a man and a woman, else None (a same-sex pair has
    no child)."""
    ga = str(getattr(a, "gender", "") or "")
    gb = str(getattr(b, "gender", "") or "")
    if ga == gb or {ga, gb} != {"Male", "Female"}:
        return None
    return (a, b) if ga == "Female" else (b, a)


def child_window(lord, lover):
    """(lo, hi) of the child's age: inside the mother's window
    (age-45..age-16), no older than the father minus 16, and no older than
    the lord minus 16. None when the pair can have no child."""
    roles = pair_roles(lord, lover)
    if roles is None:
        return None
    mother, father = roles
    lo = max(0, int(mother.age) - BEAR_MAX)
    hi = min(int(mother.age) - BEAR_MIN, int(father.age) - BEAR_MIN,
             int(lord.age) - BEAR_MIN)
    if hi < lo:
        return None
    return lo, hi


def is_sterile(c):
    """The hidden trait "Sterile" (traits.json: "there will be no heir of your
    body"). generator._scandal_fits deals it to either sex, so a Sterile soul
    can be NEITHER parent — mother or father (the wizard book's integration
    test, 2026-09-29: a Sterile lover bore the lover's child)."""
    return STERILE in (getattr(c, "hidden_traits", None) or [])


def lord_problem(lord):
    """Why this lord can have a lover's child by nobody at all, or None."""
    if int(getattr(lord, "age", 0) or 0) < LORD_MIN_AGE:
        return f"the lord is {lord.age}, under {LORD_MIN_AGE}"
    if is_sterile(lord):
        return "the lord is Sterile"
    return None


def pair_problem(lord, lover, related=None):
    """Why this lord and this lover can have no child together, or None."""
    if lover is None:
        return "no lover"
    why = lord_problem(lord)
    if why:
        return why
    if pair_roles(lord, lover) is None:
        return "a same-sex pair"
    if getattr(lover, "gen_dead", False):
        return "the lover is dead"
    if related is not None and related(lord.id, lover.id):
        return "the lover is kin, a spouse or a concubine"
    if is_sterile(lover):
        return f"{lover.name} is Sterile"
    if child_window(lord, lover) is None:
        return (f"no age fits both ({lord.gender} {lord.age}, "
                f"{lover.gender} {lover.age})")
    return None


def _ann(start, age):
    try:
        return start.replace(year=start.year - age)
    except ValueError:  # 29 Feb in a non-leap year
        return start.replace(year=start.year - age, day=28)


def age_on(start, dob):
    return start.year - dob.year - ((start.month, start.day) < (dob.month, dob.day))


def spaced_dob(rng, lo, hi, births, gaps, start=DEFAULT_START):
    """A dob whose age on `start` is in lo..hi and which sits at least the
    gap from every one of `births` — the loosest gap tried last. Random tries
    first, then a deterministic sweep of the whole window at that gap. None
    when no day fits at any gap."""
    for gap in gaps:
        for _ in range(12):
            age = rng.randint(lo, hi)
            cand = _ann(start, age) - datetime.timedelta(days=rng.randint(0, 300))
            if cand <= start and all(abs((cand - b).days) >= gap for b in births):
                return cand
        for age in range(lo, hi + 1):
            ann = _ann(start, age)
            for d in range(0, (ann - _ann(start, age + 1)).days):
                cand = ann - datetime.timedelta(days=d)
                if cand <= start and all(abs((cand - b).days) >= gap for b in births):
                    return cand
    return None


def _rolled_lovers(realm, lord=None, related=None, skip_sterile=False):
    """Every rolled lover `first_rolled_lover` would take, in the record's
    order, lazily — each pass-over is printed only when it is reached, so
    `first_rolled_lover` prints exactly what it always printed."""
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    for cid, kind, _name in (getattr(realm, "player_bonds", None) or []):
        if kind != "lover" or cid not in by_id:
            continue
        if related is not None and lord is not None and related(lord.id, cid):
            print(f"[lover_child] {by_id[cid].name} is the lord's lover but also "
                  f"kin, spouse or concubine — not the lover's child's parent")
            continue
        if skip_sterile and is_sterile(by_id[cid]):
            print(f"[lover_child] {by_id[cid].name} is the lord's lover but "
                  f"Sterile — not the lover's child's parent")
            continue
        yield by_id[cid]


def first_rolled_lover(realm, lord=None, related=None, skip_sterile=False):
    """The lord's first rolled lover (realm.player_bonds, kind 'lover').

    A rolled 'lover' who is his own kin, his spouse or his concubine is passed
    over: `assign_player_bonds` does not gate a lover on blood or marriage
    (a forge on 2026-09-29 rolled a lady's own brother), and a child by any of
    them is not a lover's child — a spouse's is trueborn, a concubine's is
    concubine-born, a brother's is another scandal. The first one who is none
    of those is THE lover.

    `skip_sterile` (an EXPLICIT request only): a Sterile rolled lover is passed
    over too, so the next candidate — another rolled lover, else the forced
    one — can father or bear the child that was asked for. A preset roll keeps
    its Sterile lover, and pair_problem then gives it no child."""
    return next(_rolled_lovers(realm, lord, related, skip_sterile), None)


# THE ONE KIN WHO MAY BE ITS PARENT (user, 2026-09-30: "It's only the
# incestuous possibility that needs fixing" — and, asked whether she should
# always win, "No, a fair roll is ok"). A lord who holds the hidden trait
# Incestuous has a secret partner who is his KIN (assign_secret_partners); that
# soul is an eligible other parent of the lover's child beside his rolled
# lovers — for a SECRET child only. Only that trait's partner: an Adulterer's
# is somebody else's spouse, an Against Nature partner is of his own sex.
# Every other path still passes kin over.
INCESTUOUS = "Incestuous"


def incest_partner(realm, lord):
    """The lord's own Incestuous secret partner as assign_secret_partners
    dealt it (`lord.secret_partner`, trait Incestuous), when that soul stands
    in the realm; else None."""
    sp = getattr(lord, "secret_partner", None) or {}
    if not isinstance(sp, dict) or sp.get("trait") != INCESTUOUS:
        return None
    return next((e["char"] for e in realm.characters
                 if e["char"].id == sp.get("id")), None)


def _mother_rng(player_id):
    return random.Random(f"loverchild:mother:{player_id}")


# population_engine.SERVANT_LOVER_FLAG — the servant lover minted when the lord
# found fewer lovers than his nature asks for (kept as a string here: this
# module is imported by population_engine, never the other way round).
SERVANT_LOVER_FLAG = "gen_servant_lover"


def _has_servant_lover(realm):
    """Does the lord's record hold a servant lover (population_engine's
    assign_servant_lovers)?"""
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    return any(k == "lover" and getattr(by_id.get(cid), SERVANT_LOVER_FLAG, False)
               for cid, k, _n in (getattr(realm, "player_bonds", None) or []))


# ---------------------------------------------------------------------------
# the forge
# ---------------------------------------------------------------------------

def assign_lover_child(realm, player, pp, *, parent_links, related=None,
                       force_lover=None, gap_days=300, start=DEFAULT_START,
                       wedded=None):
    """Mint the lover's child, when this forge makes one. Returns
    (child, lover, secret) or None. Everything is logged; nothing raises.

    `parent_links` is population_engine._gen_parent_links(realm) — the lineage
    the graph will hold — and is how the mother's OTHER births are found (E8).
    `related(a_id, b_id)` is True for kin, a spouse or a concubine.
    `force_lover(eligible)` is the explicit-request fallback: pick and bond
    the best-ranked soul `eligible` accepts, or return None.
    `wedded(a_id, b_id)` is True for a spouse or a concubine only (not kin):
    the one part of `related` the lord's Incestuous partner is still put to
    (see `incest_partner`). She is eligible for a SECRET child only, and the
    other parent is then a fair roll on `loverchild:mother:<player id>` among
    her and every rolled lover pair_problem passes. Without her, the pick is
    exactly the first rolled lover, as it always was.

    The child's own draws — its sex, its age, its birthday, and every die
    generate_character throws for it — come from its own seeded stream; the
    global rng is saved and restored around the mint, so the world after it
    rolls exactly as it would have without the child."""
    plan = decide(pp, player.id)
    if plan is None:
        return None
    how = "asked for" if plan["explicit"] else "rolled by fate"
    # A lord who can have this child by nobody (under age, Sterile) drops it
    # here — before a lover is searched for, let alone force-bonded.
    why = lord_problem(player)
    if why:
        print(f"[lover_child] the lover's child ({how}) is dropped: {why}")
        return None
    # HIS SECRET, WHEN THE CHILD IS SECRET TOO. A child known to the court by
    # his own kin would publish his Incestuous secret to it, so a PUBLIC
    # child never has her for its parent.
    incest = incest_partner(realm, player)
    if incest is not None:
        if not plan["secret"]:
            why_i = "the child is to be known to the court, and she is his secret"
        else:
            # Kin by design: `related` is not asked of her. Everything else
            # pair_problem asks is (alive, not Sterile, a man and a woman, a
            # child's age that fits both) — and a spouse or a concubine, kin
            # or not, bears no lover's child.
            why_i = pair_problem(player, incest)
            if why_i is None and wedded is not None and wedded(player.id, incest.id):
                why_i = "wed to the lord (spouse or concubine)"
        if why_i:
            print(f"[lover_child] {incest.name}, the lord's secret (kin), is not "
                  f"the lover's child's parent: {why_i}")
            incest = None
    if incest is not None:
        # A FAIR ROLL among every eligible soul, on its own seeded stream: the
        # rolled lovers today's rule accepts (each one pair_problem passes),
        # then her. Only here — a world without her takes the path below,
        # exactly as before.
        forge = []
        for c in _rolled_lovers(realm, player, related,
                                skip_sterile=plan["explicit"]):
            if c.id == incest.id:
                continue
            why_f = pair_problem(player, c, related)
            if why_f:
                print(f"[lover_child] {c.name} is the lord's lover but cannot "
                      f"be the lover's child's parent: {why_f}")
                continue
            forge.append(c)
        cands = forge + [incest]
        lover = _mother_rng(player.id).choice(cands)
        named = ", ".join([f"{c.name} (forge lover)" for c in forge]
                          + [f"{incest.name} (his secret, kin)"])
        print(f"[lover_child] the other parent is drawn from {len(cands)} "
              f"lover(s): {named}: {lover.name}")
    elif _has_servant_lover(realm):
        # THE SERVANT LOVER IS IN THE POOL (user, 2026-09-30: "I do like the
        # idea of having this servant (if it gets rolled) in the pool of being
        # a potential parent if the player selects child from lover"): a fair
        # roll on `loverchild:servant:<id>` among every rolled lover
        # pair_problem passes — the forge's and the servant(s). Only in a
        # world that minted one; nobody passing -> the first rolled lover, as
        # below.
        pool = [c for c in _rolled_lovers(realm, player, related,
                                          skip_sterile=plan["explicit"])
                if pair_problem(player, c, related) is None]
        if pool:
            lover = (pool[0] if len(pool) == 1
                     else random.Random(f"loverchild:servant:{player.id}").choice(pool))
            print(f"[lover_child] the other parent is drawn from {len(pool)} "
                  f"lover(s): {', '.join(c.name for c in pool)}: {lover.name}")
        else:
            lover = first_rolled_lover(realm, player, related,
                                       skip_sterile=plan["explicit"])
    else:
        lover = first_rolled_lover(realm, player, related,
                                   skip_sterile=plan["explicit"])
    if lover is None:
        if not plan["explicit"]:
            print("[lover_child] fate rolled a lover's child, but the lord has "
                  "no lover outside the family — none made")
            return None
        if force_lover is not None:
            lover = force_lover(lambda npc: pair_problem(player, npc, related) is None)
        if lover is None:
            print("[lover_child] a lover's child was asked for, but no soul in "
                  "the realm could be its other parent — the child is dropped")
            return None
        print(f"[lover_child] no lover outside the family was rolled; "
              f"{lover.name} is made the lord's lover for the child that was "
              f"asked for")
    why = pair_problem(player, lover, None if lover is incest else related)
    if why:
        print(f"[lover_child] the lover's child ({how}) with {lover.name} is "
              f"dropped: {why}")
        return None
    lo, hi = child_window(player, lover)
    mother, _father = pair_roles(player, lover)

    # E8: the mother's OTHER births, over the lineage the graph will hold.
    dob_of = {e["char"].id: getattr(e["char"], "dob", None) for e in realm.characters}
    births = [dob_of[cid] for cid, ps in (parent_links or {}).items()
              if mother.id in (ps or []) and dob_of.get(cid) is not None]
    gaps = (gap_days, EXPLICIT_GAP_DAYS) if plan["explicit"] else (gap_days,)

    soul_rng = random.Random(f"lover_child:soul:{player.id}")
    gender = soul_rng.choice(["Male", "Female"])
    dob = spaced_dob(soul_rng, lo, hi, births, gaps, start=start)
    if dob is None:
        print(f"[lover_child] no birthday fits {mother.name}'s other births "
              f"(ages {lo}-{hi}) — the lover's child ({how}) is dropped")
        return None
    age = age_on(start, dob)

    from db.generator import generate_character
    _state = random.getstate()
    try:
        random.seed(f"lover_child:mint:{player.id}")
        child = generate_character("Player's Lover's Child", age, gender, None,
                                   is_noble=player.is_noble, current_date=start)
    finally:
        random.setstate(_state)
    child.dob = dob
    child.gen_coparent_id = lover.id
    child.gen_birth_status = "bastard"
    child.religion_id = player.religion_id
    realm.add(child, relation="Child", relative_to=player)
    print(f"[lover_child] the lord's child by {lover.name} ({how}): a "
          f"{'son' if gender == 'Male' else 'daughter'} of {age}, born {dob} "
          f"— {'SECRET' if plan['secret'] else 'known to the court'}")
    return child, lover, plan["secret"]


def kin_word(me, other, parent_links, realm=None):
    """How `other` stands to `me` when they are blood kin — "your sister",
    "your half-brother", "your mother" — from the forge lineage
    (child id -> parent ids); None when they are not. Only the lord's
    Incestuous partner can be a lover's-child parent AND kin.

    With `realm`, the kin ENTRIES answer when the lineage cannot: a lord
    forged with no father and no mother has sisters who share no parent in
    the lineage, yet they are his sisters."""
    pl = parent_links or {}
    mine, theirs = set(pl.get(me.id) or []), set(pl.get(other.id) or [])
    fem = str(getattr(other, "gender", "") or "").lower().startswith("f")
    if other.id in mine:
        return "your mother" if fem else "your father"
    if me.id in theirs:
        return "your daughter" if fem else "your son"
    shared = mine & theirs
    if shared:
        half = "half-" if (shared != mine or shared != theirs) else ""
        return f"your {half}{'sister' if fem else 'brother'}"
    for e in (getattr(realm, "characters", None) or []):
        ch, rel, anchor = e["char"], e.get("relation"), e.get("relative_to")
        if anchor is None:
            continue
        pair = (ch.id, anchor.id)
        if rel == "Sibling" and pair in ((other.id, me.id), (me.id, other.id)):
            return f"your {'sister' if fem else 'brother'}"
        if rel in ("Father", "Mother") and pair == (other.id, me.id):
            return "your mother" if fem else "your father"
        if rel in ("Father", "Mother") and pair == (me.id, other.id):
            return "your daughter" if fem else "your son"
        if rel == "Child" and pair == (other.id, me.id):
            return "your daughter" if fem else "your son"
        if rel == "Child" and pair == (me.id, other.id):
            return "your mother" if fem else "your father"
    return None


def mark_secret(lord, lover, child, parent_links=None, realm=None):
    """Carry the secret on both parents THROUGH enrichment (E9): a dict only —
    no trait token and no list entry yet, so Pass 3 neither picks it as the
    soul's secret kind nor asks the model for a generic secret about it.
    With `parent_links`, a parent who is the other's blood kin (the lord's
    Incestuous partner) carries how they stand to each other, so the secret is
    written as what it is and not as a stranger's affair (2026-09-30)."""
    year = child.dob.year
    for me, other in ((lord, lover), (lover, lord)):
        me.secret_child = {
            "other_relation": kin_word(me, other, parent_links, realm),
            "other_id": other.id, "other_name": other.name,
            "child_id": child.id, "child_name": child.name,
            "child_gender": child.gender, "child_age": child.age,
            "year_born": year,
            # The child is the LORD's kin, so it is homed at his seat
            # (generate_rulers: player_kin -> player_seat) — the prompt is
            # told so, or the model invents a hiding place the map denies.
            "lord_id": lord.id, "lord_name": lord.name,
            "lord_gender": getattr(lord, "gender", None),
        }


def _station(c):
    try:
        from db import outfit_store
        return outfit_store.station_of(getattr(c, "is_noble", False),
                                       getattr(c, "roles", None),
                                       getattr(c, "title_tier", None))
    except Exception:
        return "a noble" if getattr(c, "is_noble", False) else "a commoner"


def _person(c):
    return {"name": c.name, "age": getattr(c, "age", None),
            "gender": getattr(c, "gender", None), "station": _station(c)}


def _child_home(me, sc):
    """Where the child is raised, from `me`'s side. THE SHEPHERD'S WIDOW
    (ferncrossholt, 2026-09-29): asked for "where the child is kept", with no
    answer given, the model hid the boy in a village cottage — while the
    engine had him at the lord's seat, in the Keep, under his roof."""
    if sc.get("lord_id") == me.id:
        # A commoner mother of the dealt past (past_dealer) has a home, not a
        # seat (OPEN_ITEMS: an NPC mother read "your own seat").
        return ("your own seat, among your own household"
                if getattr(me, "is_noble", False)
                else "your own home, among your own household")
    her = "her" if str(sc.get("lord_gender") or "").lower().startswith("f") else "his"
    return f"the seat of {sc.get('lord_name') or 'the lord'}, among {her} household"


def _faith_words(c):
    """The soul's own faith as the dialogue prompt gives it: what it forbids,
    what it allows, and the names of its own holy men and houses. With no
    faith in the profile the model reached for sin and the Bishop for a
    Slavic pagan whose household keeps a Court Volkhv (2026-09-29)."""
    try:
        from db import religion_catalog
        rid = getattr(c, "religion_id", None)
        return (religion_catalog.faith_moral_block(rid) or "").strip() if rid else ""
    except Exception:
        return ""


def secret_text(client, me, other, sc):
    """The model's words for one parent's secret, or the plain fallback."""
    fb = fallback_text(sc["child_name"], sc["year_born"], sc["other_name"])
    if client is None or os.environ.get("SOVEREIGN_NO_LLM"):
        return fb
    _other = _person(other)
    if sc.get("other_relation"):
        _other["relation"] = sc["other_relation"]
    user = json.dumps({
        "you": _person(me),
        "other_parent": _other,
        "child": {"name": sc["child_name"], "gender": sc["child_gender"],
                  "age": sc["child_age"], "home": _child_home(me, sc)},
        "year_born": sc["year_born"],
        "faith": _faith_words(me),
    })
    try:
        from llm_util import chat_json
        data = chat_json(client, SECRET_CHILD_SYSTEM, user, temperature=0.75,
                         max_tokens=400, timeout=45.0)
    except Exception as exc:
        print(f"[lover_child] secret call failed for {me.name}: {exc}")
        data = None
    text = str((data or {}).get("secret") or "").strip()
    return text or fb


def write_secret_entries(realm, client=None):
    """AFTER Pass 3 (E9): each parent carrying a `secret_child` dict gets the
    "Secret Child" token APPENDED to hidden_traits and one ADDITIONAL entry
    appended to the secret list the enrichment has already written — never
    replacing, reordering or dropping anything. Returns how many parents."""
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    n = 0
    for entry in realm.characters:
        me = entry["char"]
        sc = getattr(me, "secret_child", None)
        if not sc:
            continue
        other = by_id.get(sc.get("other_id"))
        if other is None:
            continue
        text = secret_text(client, me, other, sc)
        hidden = list(getattr(me, "hidden_traits", None) or [])
        if SECRET_CHILD not in hidden:
            hidden.append(SECRET_CHILD)
            me.hidden_traits = hidden
        # `past` is set only by db/past_dealer for an NPC bastard (drama arcs
        # Stage S): the conceiving night as a dated, ended intimacy. The
        # lord's own lover's child carries none and is written as always.
        me.secret = _secrets.dump(_secrets.add(
            getattr(me, "secret", None), text, kind=SECRET_CHILD,
            with_id=other.id, since=sc["year_born"],
            past=sc.get("past")))
        n += 1
        print(f"[lover_child] {me.name} keeps the secret of {sc['child_name']}")
    return n
