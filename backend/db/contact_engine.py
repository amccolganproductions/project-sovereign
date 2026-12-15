"""Paired physical actions — the consent door (handshake epic).

Two bodies, one deed. The act lane is REFLEXIVE by law (only
the speaker's own body), and the contact brackets move a second body only
for a BLOW ("impact is physics, not consent" — wisps.ts). This module is
the third, sanctioned way: a willing second body, asked first.

The shape mirrors the follow-request decision — the target's OWN mind (or
the deterministic understudy) answers off-transcript, and only then does
the deed land: a third-person beat in the shared history, an affect price
for the violent verbs, and a `contact` block on the wire the client stages
(approach → face → emote, with the receiver answering at the 320ms offset).

One door for the player's whole set: the server, not the client, decides
from these tables whether a verb needs consent at all.
"""

# THE HANDSHAKE VERBS (deed channel A2, the user's decisions of 2026-09-27).
# One list for every deed of two bodies that the other must agree to. It
# MIRRORS db/deed_menu.OFFER_WHATS (the grammar's `offer` enum); the
# handshake probe pins that the two stay equal.
#   hug          ONE TURN: plays and releases itself on accept. Friendly.
#   embrace      the lasting bind, until someone lets go. Romantic.
#   kiss, dance, hold_hands   lasting.
#   arm          rides the follow note (arm-in-arm walk), as before.
#   lie_beside   the mover takes the FREE place of the bed the other lies
#                on, lying, plus a lasting bind.
#   be_intimate  INTIMACY IS A LAYER ON A BIND (2026-09-27): accepted, it
#                sets `intimate` on the bind the pair already share (the pose
#                stays), or begins an EMBRACE that is intimate. No bed, no
#                child.
#   lie_together THE CHILD DEED: offered ONLY inside a bind the gate opens
#                (handshake.lie_together_open: an intimate one; under fade
#                to black, any); both
#                lie on one bed (the bed plan) and the conception roll runs.
#                `lie_with` is its legacy alias (LEGACY_WHATS).
#   offer_neck   CONSENSUAL FEEDING (vampires R6): a mortal offers their
#   ask_drink    throat to a vampire / a vampire asks a mortal to let them
#                drink. ONE TURN, no hold: accepted, handshake.settle calls
#                crime_actions.bite(willing=True, kind="drain") BEFORE any
#                pose could begin; declined, nothing. Open only through
#                handshake.feeding_open (a vampire asker; a neck offered only
#                to a soul the offerer KNOWS is a vampire).
HANDSHAKE_WHATS = ("hug", "embrace", "kiss", "dance", "arm", "hold_hands",
                   "lie_beside", "be_intimate", "lie_together",
                   "offer_neck", "ask_drink")
# Old tokens and acts: the what they now mean.
# bf1107b P2 (user 11-07: "rename to intercourse"): the model-facing name of the child
# deed is `intercourse` (so it stops reading lie_together as "go and lie down");
# internally the deed stays `lie_together` (saves, bind rules, client keys).
LEGACY_WHATS = {"lie_with": "lie_together", "intercourse": "lie_together"}
MODEL_WHAT_NAMES = {"lie_together": "intercourse"}   # canonical -> what the model sees
ONE_TURN_VERBS = {"hug", "offer_neck", "ask_drink"}
# The feeding verbs (R6): settled by the bite, never by a pose.
FEEDING_VERBS = {"offer_neck", "ask_drink"}
# lie_together is NOT a bed verb (user 11-05): the pair keep the pose they hold.
BED_VERBS = {"lie_beside"}
INTIMATE_VERBS = {"be_intimate"}
CONCEIVING_VERBS = {"lie_together"}
# Offered only while the pair share a bind handshake.lie_together_open
# opens (an INTIMATE one; under fade to black, any).
NEEDS_INTIMACY = {"lie_together"}


def canonical_what(what):
    """A handshake what, its legacy alias turned into what it now means."""
    w = str(what or "").strip().lower()
    return LEGACY_WHATS.get(w, w)

# Verbs the target must agree to — every handshake verb. In the player's
# parley the agreement is the target's OWN turn (`reply_to_offer`, required
# by the grammar), never a checker; consent_mechanical below answers only
# for souls outside anyone's turn (ambient/idle, an NPC's bystander).
CONSENT_VERBS = set(HANDSHAKE_WHATS)

# Unilateral: no ask, no agreement — and consequences are the asker's own.
UNILATERAL_VERBS = {"push"}

# push, push_away and shove are ONE act (user, 2026-10-21; the canonical word
# is `shove`). All three stay accepted - saved data and model output still say
# push / push_away. None records a deed (crime_actions.record_assault).
SHOVE_ALIASES = {"push", "push_away", "shove"}

# Both bodies play the emote on a consented deed; the rest stage the
# initiator only (a kiss is answered on the receiver's own next turn —
# the standing law for tenderness).
RECIPROCAL = {"hug", "embrace", "dance", "arm"}

VIOLENT = {"push"}

# The second-person ask put to the target's own mind. Described, never
# scripted — no example lines (the model parrots quoted samples).
CONSENT_ASKS = {
    # Hug vs embrace (the user, 2026-10-04): a hug is friendly and over in a
    # moment; an embrace is romantic and held. The asks used to be identical.
    "hug": ("{name} opens their arms to you, asking for a brief, friendly "
            "hug, here and now, before whoever is present."),
    "embrace": ("{name} draws close and opens their arms to you, asking to "
                "hold you in a lasting, tender embrace - a hold in each "
                "other's arms, usually still clothed; nothing more unless "
                "more is asked - here and now, before whoever is present."),
    "kiss": ("{name} leans toward you, unmistakably asking to kiss you — "
             "here, now, before whoever is present."),
    "arm": ("{name} offers you their arm, asking you to walk arm-in-arm "
            "with them — at their side, wherever their feet take them."),
    "dance": ("{name} holds out a hand, asking you to dance with them, "
              "here and now, before whoever is present."),
    "lie_beside": ("{name} asks, plainly, to lie down beside you — to share "
                   "the bed you rest on, here and now."),
}

# Verbs that enter a held joint pose (hug only for the one turn it plays).
POSE_VERBS = set(HANDSHAKE_WHATS)

# Verbs that can only hold a single pair (arm can hold two partners).
PAIR_ONLY = set(HANDSHAKE_WHATS) - {"arm"}

# Violent or hostile actions that break an active pose on impact.
MEAN_VERBS = {"punch", "slap", "shove", "push", "kick"}

# Client PoseKind mapping — server-side truth.
POSE_KIND = {
    "hug": "embrace",
    "embrace": "embrace",
    "kiss": "kiss",
    "dance": "dance",
}

# The third-person beat the shared transcript carries. Stage direction, so
# it is filed under the PLAYER and rendered bare by the history renderers
# (the caption law from the parley mend).
_BEATS = {
    "hug": "*{a} and {b} share a quick hug.*",
    "embrace": "*{a} and {b} embrace.*",
    "kiss": "*{a} kisses {b}.*",
    # {a} offered the arm, {b} took it (was inverted until 2026-10-12).
    "arm": "*{b} takes {a}'s arm; they stand arm-in-arm.*",
    "dance": "*{a} and {b} take a turn together, step for step.*",
    "lie_beside": "*{a} lies down beside {b}.*",
    "push": "*{a} shoves {b} away.*",
}

_REFUSAL_BEATS = {
    "hug": "*{a} opens their arms; {b} steps back.*",
    "embrace": "*{a} opens their arms; {b} steps back.*",
    "kiss": "*{a} leans in; {b} turns their face away.*",
    "arm": "*{a} offers an arm; {b} does not take it.*",
    "dance": "*{a} holds out a hand; {b} leaves it hanging.*",
    "lie_beside": "*{a} moves to lie beside {b}; {b} will not have it.*",
}

_POSE_BREAK_BEATS = {
    "hug": "*{a} and {b} step apart.*",
    "embrace": "*{a} and {b} step apart.*",
    "kiss": "*{a} and {b} part.*",
    "dance": "*the dance ends; {a} and {b} step apart.*",
}

_THIRD_REFUSAL_BEATS = {
    "dance": "*{a} reaches for {b}, but {b} is mid-dance with {c}.*",
    # The TARGET walks on another's arm / hand (the target's hold verb, not
    # the verb offered - see held_elsewhere_line).
    "arm": "*{a} reaches for {b}, but {b} walks on {c}'s arm.*",
    "hold_hands": "*{a} reaches for {b}, but {b} walks hand in hand with "
                  "{c}.*",
    "default": "*{a} reaches for {b}, but {b} is in {c}'s arms.*",
}

_NO_FREE_ARM = "*{a} offers an arm, but {b} has no arm free.*"
# Walk-together P4: a lord holds at most TWO walking partners (arm or hand).
_NO_FREE_HAND = "*{a} reaches for a hand, but {b} has no hand free.*"


def third_refusal(verb, a_name, b_name, c_name):
    """Refusal beat when target is already occupied with another soul."""
    if verb == "arm":
        return _NO_FREE_ARM.format(a=a_name, b=b_name)
    if verb == "hold_hands" and not c_name:
        return _NO_FREE_HAND.format(a=a_name, b=b_name)
    if verb == "dance":
        return _THIRD_REFUSAL_BEATS["dance"].format(a=a_name, b=b_name, c=c_name)
    # `verb` here is the verb OFFERED, so the arm / hold_hands rows (keyed by
    # the TARGET's hold, for held_elsewhere_line) must not answer it.
    return _THIRD_REFUSAL_BEATS["default"].format(a=a_name, b=b_name, c=c_name)


def held_elsewhere_line(target_hold_verb, a_name, b_name, c_name):
    """Refusal when `b` is already held by a THIRD soul `c`, keyed by the
    hold `b` is IN (arm, hold_hands, dance, embrace...), whatever `a` was
    offering. Unlike third_refusal, never reads as `a` offering an arm."""
    tpl = (_THIRD_REFUSAL_BEATS.get(target_hold_verb)
           or _THIRD_REFUSAL_BEATS["default"])
    return tpl.format(a=a_name or "Someone", b=b_name or "someone",
                      c=c_name or "another")


def self_full_line(verb, a_name, b_name):
    """Refusal when the OFFERER `a` has no arm / hand free for `b`."""
    return deed_line(verb, a_name, b_name, "self_full")


def pose_break_beat(verb, a_name, b_name):
    """Third-person beat when a held pose is broken."""
    template = _POSE_BREAK_BEATS.get(verb) or "*{a} and {b} step apart.*"
    return template.format(a=a_name, b=b_name)


# PROMPT TEXT — orchestrator owns wording. The third-person lines a deed of
# two bodies leaves: the player reads them in the box (the turn's `deeds`
# list, gold for done and rose for declined) AND they enter the shared
# transcript every soul's next prompt reads. {a} is the one who offered,
# {b} the one who answered. The verbs the older tables above already speak
# for keep those lines; these fill the rest.
_DEED_LINES_MORE = {
    "accepted": {
        "hug": "*{a} and {b} share a quick hug.*",
        "hold_hands": "*{a} and {b} join hands.*",
        "lie_with": "*{a} and {b} couple, there as they are.*",
        "lie_together": "*{a} and {b} couple, there as they are.*",
        "be_intimate": "*{a} and {b} draw close, intimate.*",
        # WALK TOGETHER (plans/walk-together.md P2): narration only, third
        # person - {place} is the room named. `walk` is NOT a handshake what.
        "walk": "*{a} and {b} set out together for {place}.*",
    },
    "declined": {
        "hug": "*{a} opens their arms; {b} steps back.*",
        "hold_hands": "*{a} holds out a hand; {b} does not take it.*",
        "lie_with": "*{a} asks {b} for intercourse; {b} will not.*",
        "lie_together": "*{a} asks {b} for intercourse; {b} will not.*",
        "be_intimate": "*{a} draws {b} close; {b} pulls away.*",
        "walk": "*{a} would walk to {place}; {b} would rather stay, and they "
                "stand where they were, still together.*",
    },
    "released": {
        "hold_hands": "*{a} lets go of {b}'s hand.*",
        "lie_beside": "*{a} rises from beside {b}.*",
        "lie_with": "*{a} draws apart from {b}.*",
        "lie_together": "*{a} draws apart from {b}.*",
        "be_intimate": "*{a} draws apart from {b}.*",
        "arm": "*{a} and {b} walk no longer arm in arm.*",
    },
    "offered": {
        "hug": "*{a} opens their arms to {b}.*",
        "embrace": "*{a} opens their arms to {b}.*",
        "kiss": "*{a} leans in toward {b}.*",
        "dance": "*{a} holds out a hand to {b} for a dance.*",
        "arm": "*{a} offers {b} an arm.*",
        "hold_hands": "*{a} holds out a hand to {b}.*",
        "lie_beside": "*{a} asks to lie down beside {b}.*",
        "lie_with": "*{a} asks {b} for intercourse.*",
        "lie_together": "*{a} asks {b} for intercourse.*",
        "be_intimate": "*{a} draws {b} toward intimacy.*",
        "walk": "*{a} proposes that they walk together to {place}.*",
    },
    # A walk said yes to that cannot be walked: the hold it needs is gone
    # (or the place is). Never "would rather stay" - the answer was yes.
    "lapsed": {
        "walk": "*{b} would go with {a} to {place}, but they no longer walk "
                "together, and nobody moves.*",
    },
    # Said yes, the hold stands, but the way there would not open.
    "no_way": {
        "walk": "*{b} would go with {a} to {place}, but there is no way "
                "through, and they stay where they are.*",
    },
    # The world refuses before anyone is asked. `full`: one of them lies on
    # a bed with no place free beside them. `no_bed`: neither of them lies
    # down anywhere, so there is nothing to lie beside (bare floor counts as
    # lying - handshake.bed_plan). `no_place`: the lying-down itself failed.
    "full": {
        "default": "*There is no room on the bed beside {b}.*",
    },
    "no_bed": {
        "default": "*{a} would lie beside {b}, but neither of them is lying "
                   "down.*",
    },
    "no_place": {
        "default": "*{a} cannot lie down there beside {b}.*",
    },
    # An offer nobody answered: the moment passes. Nobody stepped back -
    # the lord simply did not take it up (user, 2026-10-12: neutral).
    "unanswered": {
        "default": "*{a}'s offer goes unanswered, and the moment passes.*",
        "walk": "*{a} would have walked to {place} with {b}; the moment "
                "passes, and they stay where they are.*",
    },
    # Said yes, and the settle broke underneath it (an exception, or a hold
    # that would not begin). The answer was yes; nothing came of it.
    "failed": {
        "default": "*{b} is willing, but nothing comes of it.*",
    },
    # The OFFERER has no arm / hand free (the lord already walks with two):
    # the refusal is his, never the one he reached for.
    "self_full": {
        "arm": "*{a} has no arm free to offer {b}.*",
        "hold_hands": "*{a} has no hand free to give {b}.*",
        "default": "*{a} has no hand free to reach for {b}.*",
    },
    # A let-go with nothing held.
    "nothing_held": {
        "default": "*{a} holds no one.*",
    },
    # The child deed asked outside an intimate bind (db/bind_rules).
    "not_intimate": {
        "default": "*{a} reaches for {b}, but they are not so close as "
                   "that.*",
    },
    # bf1107c M1: intercourse asked of one of the same sex (narration).
    "same_sex": {
        "default": "*{a} reaches for {b}, but that is not a thing two of one "
                   "sex can do together.*",
    },
    # A feeding offer the gate refuses (handshake.feeding_open): the asker
    # is no vampire, or the neck is offered to one not known to be one.
    "not_known": {
        "default": "*{a} reaches toward {b}, and nothing comes of it.*",
    },
}

# ORCHESTRATOR TEXT — placeholders (vampires R6). The feeding verbs' lines:
# they enter the shared transcript every soul's next prompt reads. {a}
# offered, {b} answered. Minimal and factual; the orchestrator rewrites.
FEEDING_DEED_LINES = {
    "accepted": {
        "offer_neck": "*{a} bares their throat; {b} drinks from it.*",
        "ask_drink": "*{b} bares their throat; {a} drinks from it.*",
    },
    "declined": {
        "offer_neck": "*{a} bares their throat; {b} will not drink.*",
        "ask_drink": "*{a} asks to drink from {b}; {b} will not allow it.*",
    },
    "offered": {
        "offer_neck": "*{a} bares their throat to {b}.*",
        "ask_drink": "*{a} asks to drink from {b}.*",
    },
}
for _fo, _fl in FEEDING_DEED_LINES.items():
    _DEED_LINES_MORE.setdefault(_fo, {}).update(_fl)
del _fo, _fl


_STAY_DOWN_LINES = {
    "lying": "*{a} lets go of {b}, and they lie apart.*",
    "seated": "*{a} lets go of {b}, and they sit apart.*",
}


def stay_down_line(stays, a_name, b_name):
    """The let-go line when neither body gets up (bind_gate._still_down)."""
    tpl = _STAY_DOWN_LINES.get(stays) or _STAY_DOWN_LINES["seated"]
    return tpl.format(a=a_name or "Someone", b=b_name or "someone")


def deed_line(verb, a_name, b_name, outcome, place=None):
    """The third-person line for a handshake deed. `outcome` is one of
    accepted | declined | released | offered | no_bed | nothing_held.
    Never raises; never returns an empty line."""
    a = a_name or "Someone"
    b = b_name or "someone"
    more = _DEED_LINES_MORE.get(outcome) or {}
    if verb in more:
        tpl = more[verb]
    elif outcome == "accepted" and verb in _BEATS:
        tpl = _BEATS[verb]
    elif outcome == "declined" and verb in _REFUSAL_BEATS:
        tpl = _REFUSAL_BEATS[verb]
    elif outcome == "released":
        tpl = _POSE_BREAK_BEATS.get(verb) or "*{a} and {b} step apart.*"
    else:
        tpl = more.get("default") or "*{a} reaches toward {b}.*"
    return tpl.format(a=a, b=b, place=place or "somewhere else")


def needs_consent(verb):
    return verb in CONSENT_VERBS


def known_verb(verb):
    return verb in CONSENT_VERBS or verb in UNILATERAL_VERBS


# ---------------------------------------------------------------------------
# THE MINOR FENCE (the user's design, 2026-10-04)
# ---------------------------------------------------------------------------
# Romantic contact never reaches a child. Before this the only fences were
# the seduction ones (db/deed_menu.attempt_ctypes_for, parley_turn's SECOND
# FENCE); a kiss, an embrace or a bed passed every door with no age test.
#
# ROMANTIC verbs: embrace, kiss, lie_beside, be_intimate, lie_together (and
# its legacy alias lie_with), stroke, caress — and hold_hands, EXCEPT that
# hold_hands with a minor party is a FRIENDLY act (a parent holding a
# child's hand).
# FRIENDLY verbs: hug, arm (arm-in-arm), dance, peck, touch, and hold_hands
# with a minor party.
#
# The ONE classifier is is_romantic; the ONE age test is romance_barred (a
# minor OR an unknown age — a fence that must never reach a child treats a
# missing date of birth as not grown, like deed_menu._grown); the ONE refusal
# is romance_refused. Every door a romantic verb passes asks one of them: the
# player's offer token (main._execute_player_tokens), the NPC's offer act
# (parley_turn's second fence), the settle every direction shares
# (handshake.settle), the NPC grammar (deed_menu.act_variants), the
# understudy's consent (consent_mechanical below) and the roster's `minor`
# flag the client's Offer drawer reads (main.parley_roster_payload).
#
# THE UNILATERAL TOUCHES (the user, 2026-10-04): stroke and caress are
# ROMANTIC (a lover's hand — barred with a minor party); touch and peck are
# FRIENDLY (a hand on an arm, a kiss on the cheek — a parent's, a courtier's).
# They ride no handshake: the player's token (main._execute_player_tokens'
# TENDER_TOUCH_VERBS branch) and an NPC's bracket (parley_turn's contact
# block) land them, and both ask romance_refused first.
ROMANTIC_TOUCHES = frozenset({"stroke", "caress"})
FRIENDLY_TOUCHES = frozenset({"touch", "peck"})
ROMANTIC_WHATS = frozenset({"embrace", "kiss", "lie_beside", "be_intimate",
                            "lie_together", "lie_with", "hold_hands"}
                           ) | ROMANTIC_TOUCHES
FRIENDLY_WHATS = frozenset({"hug", "arm", "dance", "peck", "hold_hands"}
                           ) | FRIENDLY_TOUCHES

# The line a barred romantic deed answers with: a UI verdict (outcome
# `impossible`), never a spoken line and never filed into a transcript.
BARRED_LINE = "*That is not for a child.*"


def is_romantic(verb, minor_party=False):
    """Is this deed romantic? `minor_party`: a minor (or a soul of unknown
    age) is party to it — then hold_hands is the FRIENDLY act of a parent
    holding a child's hand, and not romantic."""
    w = canonical_what(verb)
    if w == "hold_hands":
        return not minor_party
    return w in ROMANTIC_WHATS


def ages_of(conn, cids):
    """{cid: true age in years, or None when unknown} for every cid asked.

    ONE query for the lot. An age is unknown when the soul has no date of
    birth, is not in the graph, the world has no clock, or anything throws —
    the caller fences on unknown, never opens on it."""
    ids = sorted({c for c in (cids or ()) if c})
    out = {c: None for c in ids}
    if conn is None or not ids:
        return out
    try:
        from db import drama_engine as _de_ag
        today, _m = _de_ag.game_clock(conn)
        if not today:
            return out
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.dob ORDER BY c.id", {"ids": ids})
        while res.has_next():
            cid, dob = res.get_next()
            if dob is not None:
                out[cid] = (today.year - dob.year
                            - ((today.month, today.day) < (dob.month, dob.day)))
    except Exception as exc:
        print(f"[contact] ages skipped: {exc}")
        return {c: None for c in ids}
    return out


def romance_barred(conn, a_cid, b_cid):
    """True when romantic contact between these two is barred: EITHER is a
    minor (db/ages.is_minor) OR either age is unknown. The one age test of
    the minor fence."""
    from db import ages as _ages
    got = ages_of(conn, (a_cid, b_cid))
    for cid in (a_cid, b_cid):
        age = got.get(cid)
        if age is None or _ages.is_romance_minor(age):
            return True
    return False


def romance_barred_with(conn, who_cid, cids):
    """The set of `cids` romance with `who_cid` is barred for (the roster's
    `minor` flag): everyone, when `who_cid` is himself a minor or unknown."""
    from db import ages as _ages
    got = ages_of(conn, [who_cid] + list(cids or ()))
    me = got.get(who_cid)
    me_barred = me is None or _ages.is_romance_minor(me)
    out = set()
    for cid in cids or ():
        age = got.get(cid)
        if me_barred or age is None or _ages.is_romance_minor(age):
            out.add(cid)
    return out


def romance_refused(conn, verb, a_cid, b_cid):
    """The fence itself: True when `verb` between these two is a romantic
    deed with a minor (or unknown age) party — the deed to refuse. A
    hold_hands is never refused (friendly when barred, allowed to adults)."""
    if not is_romantic(verb, True):
        return False
    return romance_barred(conn, a_cid, b_cid)


# Verbs whose consent weighs the heart. `hold_hands` joined 2026-10-04: for
# an adult pair it is a romantic touch (with a minor party it is friendly and
# weighs regard alone).
ATTRACTION_VERBS = frozenset({"kiss", "embrace", "lie_beside", "dance",
                              "lie_together", "be_intimate", "hold_hands"})


def consent_mechanical(conn, target_cid, actor_cid, verb, now_min):
    """The deterministic understudy — one brain, the summons mould. Regard,
    trust and fear weigh every ask; the intimate verbs weigh the heart too —
    but NEVER when a minor is party (or an age unknown): then regard alone,
    fear as it ever was. Deterministic per (target, verb, hour): the same ask
    in the same hour gets the same answer, so a refusal cannot be
    dice-farmed."""
    from db import idle_engine as ie
    rel = {"opinion": ie._rel_score(conn, target_cid, actor_cid, "OPINION_OF"),
           "trust": ie._rel_score(conn, target_cid, actor_cid, "TRUST_OF"),
           "fear": ie._rel_score(conn, target_cid, actor_cid, "FEAR_OF")}
    # `embrace` joined 2026-10-04: it is the romantic hold (a hug is the
    # friendly one), so it weighs attraction, not courtesy alone.
    _canon = canonical_what(verb)
    _weighed = _canon in ATTRACTION_VERBS
    _barred = False
    if _weighed:
        _barred = romance_barred(conn, target_cid, actor_cid)
        if _barred and is_romantic(_canon, True):
            # The understudy never says yes to a romantic deed with a minor
            # (or an unknown age) party. Every offer door refuses it before
            # this is asked; the one caller that reaches it direct is the
            # idle engine's voiceless proposition (_propose_intimacy asks
            # lie_together here, through npc_scene._consent_mechanical_for,
            # and settles on a yes - W4.5).
            return False
        if _canon == "hold_hands" and _barred:
            _weighed = False        # a parent's hand: friendly, regard only
    if _weighed:
        # The heart outranks courtesy for the intimate verbs: attraction
        # carries real weight, and fear must not read as willingness.
        if not _barred:
            try:
                from db import drama_engine as de
                feel = de.feel_between(conn, target_cid, actor_cid) or {}
                rel["opinion"] += int(feel.get("attraction", 0) or 0) // 2
            except Exception:
                pass
        rel["fear"] = min(int(rel.get("fear", 0) or 0), 0)
        if not _barred and _canon in ("lie_beside", "lie_together", "be_intimate"):
            # JEALOUSY J2: a beloved who asks for the bed while the soul burns about someone else weighs
            # in HER OWN answer (a term of the rules, never a refusal of its own).
            try:
                from db import jealousy_heat
                rel["opinion"] -= jealousy_heat.refusal_term(conn, target_cid, actor_cid)
            except Exception as exc:
                print(f"[contact] jealousy term skipped: {exc}")
    from db import idle_engine as ie2
    return ie2.summons_answer(rel, target_cid,
                              f"contact|{verb}|{now_min // 60}")


def perform(conn, m, player, actor, target, verb, *, consented,
            refused=False, in_parley=False):
    """The deed itself, once the answer is known: the transcript beat (or
    the refusal beat — a refusal is SEEN, never swallowed), the affect
    price for a violent verb, and the wire block the client stages.

    `m` is the main module (session_history / witnessed_history / affect
    plumbing); `actor`/`target` are character dicts with id + name."""
    a_name = actor.get("name") or "Someone"
    b_name = target.get("name") or "someone"
    violent = verb in VIOLENT
    table = _REFUSAL_BEATS if refused else _BEATS
    template = table.get(verb) or "*{a} reaches toward {b}.*"
    beat = template.format(a=a_name, b=b_name)
    # The PLAYER's copy of the beat (code review B5): a shape in his dark
    # room is not named by what he reads — "lies beside the figure in the
    # dark". The room and the parley (who know her voice) keep the true beat.
    shown = beat
    try:
        # IDENTITY (doors WP4): a shape whose voice he knows is named.
        _sil = (getattr(m, "identity_masked", None)
                or getattr(m, "is_silhouette", None))
        if _sil and player and target.get("id") \
                and _sil(player.get("id"), target["id"]):
            import re
            _lab = getattr(m, "DARK_FIGURE_LABEL", "A figure in the dark")
            _mid = _lab[0].lower() + _lab[1:]
            if _mid.startswith("a "):
                _mid = "the " + _mid[2:]
            shown = re.sub(r"(^|[.!?]\s+|\*)the ",
                           lambda mm: mm.group(1) + "The ",
                           template.format(a=a_name, b=_mid))
    except Exception:
        shown = beat

    if in_parley:
        # Stage direction is filed under the PLAYER (the caption law): no
        # prompt, memory or handoff may read it back as anyone's utterance.
        m.session_history.append((player["name"], beat))
        for nid in list(m.active_parley_members):
            if nid != player["id"]:
                m.witnessed_history.setdefault(nid, []).append(
                    (player["name"], beat))
    # The room still sees it - the eyeshot law the act lane uses - in a talk
    # or out of one (user, 2026-10-06: words stay private, bodies do not; a
    # whispered talk hides the words, never the hand). tell_the_room skips the
    # talk's members, who have the beat above, so nobody is told twice.
    try:
        from db import eyeshot
        from db import drama_engine as _de_e
        _room = m.character_locations.get(actor["id"])
        if _room:
            eyeshot.tell_the_room(conn, m, _room, actor["id"], a_name,
                                  beat, m.character_locations,
                                  _de_e.now_abs(conn))
    except Exception:
        pass

    if violent and not refused:
        try:
            from db import affect as _aff
            from db import drama_engine as _de
            _aff.feel(conn, target["id"], stress=6,
                      moods=m.character_moods,
                      locations=m.character_locations,
                      now_min=_de.now_abs(conn),
                      why=f"shoved by {a_name}",
                      tag="contact")
        except Exception as _cex:
            print(f"[contact] shove stress skipped: {_cex}")

    return {
        "verb": verb,
        "actor_cid": actor["id"],
        "target_cid": target["id"],
        "violent": violent,
        "reciprocal": verb in RECIPROCAL,
        "consented": bool(consented),
        "refused": bool(refused),
        "narration": shown,
    }


# ---------------------------------------------------------------------------
# WHAT A BLOW DOES TO THE TWO BODIES (Crimes & Punishment C2b)
# ---------------------------------------------------------------------------
# The NPC strike bracket in parley_turn and the idle engine's `strike` intent
# do the same two things to the bodies, so they share these two helpers (the
# bracket's behaviour is unchanged - it was inline there until C2b). The
# ASSAULT DEED is not here: crime_actions.record_assault is its one door.

STRIKE_STRESS = 6   # what a landed blow costs the struck soul (affect.feel)


def strike_holds(conn, striker, victim_cid, *, player_id=None):
    """A STRIKE ENDS ANY HOLD, dealt or taken (db/bind_rules): the striker's
    own (bind_gate.moved), and the struck soul's (bind_gate.struck). A
    coupling broken by a blow rolls nothing. `striker` is a character dict
    with an `id`. -> (own, hit): the striker's outcome (or None) and the
    struck soul's end_pose record (None when nobody is struck or nothing was
    held). Raises as bind_gate does - the caller's try owns the print."""
    from db import bind_gate
    own = bind_gate.moved(conn, striker, "strike", player_id=player_id)
    hit = bind_gate.struck(conn, victim_cid) if victim_cid else None
    return own, hit


def strike_stress(conn, victim_cid, striker_name, *, moods=None,
                  locations=None, now_min=None):
    """A blow costs the struck soul: stress through the ONE door (affect.feel
    - caps, break point and the mood stamp all live there). Feelings toward
    the striker remain the Reckoning's business, as with every bracket.
    Raises as affect.feel does."""
    from db import affect as _aff
    from db import drama_engine as _de
    _aff.feel(conn, victim_cid, stress=STRIKE_STRESS, moods=moods,
              locations=locations,
              now_min=_de.now_abs(conn) if now_min is None else now_min,
              why=f"struck by {striker_name}", tag="contact")


# ---------------------------------------------------------------------------
# THE BOUND PAIR, AND WHAT A TENDER HAND IS WORTH (the love-bar pass,
# 2026-09-17)
# ---------------------------------------------------------------------------
# A kiss is not a kiss. Between two souls bound to one another it feeds a bar
# nothing else in the lord's day feeds; from a stranger it is a story, and a
# hand laid on someone who is not yours is a cost rather than a comfort. The
# bond test lives HERE, beside the verbs, so the reach lane, the token lane,
# the reckoning and the road all ask the graph the same question.

# What lands on the love bar, per soul, for a tender contact that was TAKEN.
# `arm` and `dance` are deliberately absent: an arm offered in a hall is
# courtesy, and courtesy is the social bar's business — and so, since
# 2026-10-04, is a hug: friendly, one turn, not a lover's touch.
# DESIRE IS STIRRED, NOT FED (user 11-07: "Making embraces, caresses and
# kisses DRAIN the desire bar, because it heightens sex drive"). How far a
# taken tender contact LOWERS the love (desire) bar - the want rises. Only
# intimacy and intercourse quench it.
TENDER_LOVE = {"kiss": 6, "embrace": 4}
TENDER_WHY = {"kiss": "a kiss", "embrace": "an embrace"}

# The unilateral half — no ask, no handshake; these simply happen.
# `peck` (user, 2026-09-27): a one-shot kiss on the cheek or hand — a
# courtesy as much as a tenderness, so it rides the unilateral lane like a
# touch, never the handshake a lasting kiss asks for.
TENDER_TOUCH_VERBS = {"touch", "stroke", "caress", "peck"}
TOUCH_LOVE = 3   # a caress stirs desire too (lowers the bar; user 11-07)
TOUCH_WHY = "a touch"
TOUCH_UNWANTED_STRESS = 3


def is_paired(conn, a, b):
    """Are these two bound — lovers or married? The ONE door for that
    question.

    UNDIRECTED on purpose. IS_LOVER is merged both ways by the reckoning, but
    MARRIED_TO is written once at the forge, husband to wife; a directed
    match would tell half the realm's wives they had never met their own
    husbands. No LIMIT either: existence is the answer, so count(*) settles
    it without picking an arbitrary row (the query law).
    """
    if conn is None or not a or not b or a == b:
        return False
    try:
        res = conn.execute(
            "MATCH (a:Character {id: $a})-[:IS_LOVER|MARRIED_TO]-"
            "(b:Character {id: $b}) RETURN count(*)", {"a": a, "b": b})
        return bool(res.has_next() and (res.get_next()[0] or 0) > 0)
    except Exception as exc:
        print(f"[contact] is_paired skipped: {exc}")
        return False


def tender_fill(conn, a, b, verb, now_min, amount=None, why=None):
    """A tender contact that LANDED STIRS desire (user 11-07): the love bar -
    the sex drive - FALLS by the verb's amount for each body whose orientation
    runs toward the other. No bond needed (a kiss stirs whoever you are to each
    other); a child has no desire bar (needs.fill skips it); a soul not drawn
    to the other's sex is not stirred. Only an ACCEPTED reach reaches here.
    Goes through needs.fill (the lazy-anchor door). Never raises. True when
    anyone was stirred. (Name kept: every caller asks it as before.)
    """
    try:
        amt = TENDER_LOVE.get(verb) if amount is None else amount
        amt = abs(int(amt or 0))
        if not amt:
            return False
        from db import needs as _needs_tf
        from db import virtues as _virt_tf
        word = why or TENDER_WHY.get(verb) or "a tender hand"
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.sexuality, c.gender", {"ids": [a, b]})
        sheet = {}
        while res.has_next():
            cid, sx, g = res.get_next()
            sheet[cid] = (sx or "", g or "")
        stirred = False
        for who, other in ((a, b), (b, a)):
            sx, g = sheet.get(who, ("", ""))
            og = sheet.get(other, ("", ""))[1]
            if not _virt_tf.orientation_ok(sx, g, og):
                continue
            _needs_tf.fill(conn, who, now_min, why=f"stirred by {word}",
                           love=-amt)
            stirred = True
        return stirred
    except Exception as exc:
        print(f"[needs] tender fill skipped: {exc}")
        return False
