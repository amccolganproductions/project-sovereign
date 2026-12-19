"""A conversation's own state — so the world can hold more than one.

THE PROBLEM THIS SOLVES
-----------------------
parley_turn was written when exactly one conversation could exist: the player's.
So it did not take a conversation — it reached into main's module globals and
mutated them (`session_history`, `active_parley_members`, `is_whispering`,
`witnessed_history`, ...). There is ONE transcript, ONE member set, ONE whisper
flag, and every one of them is a singleton.

That is fine while the player is the only soul who can speak. It is fatal the
moment two NPCs hold a conversation of their own across the keep: their lines
would be appended to the PLAYER's transcript, they would be added to the PLAYER's
parley membership, and their whispering would change who can overhear the
PLAYER's words. Worse, the idle pump runs on request threads too, so an NPC's
turn could interleave with the player's mid-flight and corrupt the state outright.

THE SHAPE OF THE FIX
--------------------
A conversation becomes an object. The engine is handed one instead of groping for
globals.

  * `PlayerParley` is a PROXY, not a copy. Its fields are properties reading and
    writing main's existing globals, so the player's path is byte-for-byte the
    conversation it always was, and main's ~240 references to those globals keep
    working untouched. This is deliberate: the player's dialogue is the core loop
    of the game and must not be refactored out from under itself.
  * `NpcParley` is a plain object with state of its OWN. Two NPCs talking in the
    solar cannot touch the player's transcript because they are not looking at it.

WHAT IS *NOT* HERE, AND WHY
---------------------------
`character_locations` and `character_moods` stay on main. They are not properties
of a conversation — they are facts about people, and two scenes never contest
them (a mood is keyed by who wears it, not by who is listening).

ONE BACKGROUND CONVERSATION AT A TIME
-------------------------------------
The keep may hold one NPC↔NPC parley, and no more. Not for correctness — the
sessions are independent — but for cost and for sanity: every turn is an LLM call
on the single background slot, and a keep where six couples talk at once is a
keep where the idle engine does nothing else. `claim_background()` is the gate,
and it is held for the LIFE of the conversation, not the life of a turn: a scene
mid-sentence has not finished its turn.
"""
import json
import sys
import threading
import time

from db import when as _when

# HOW MANY MAY STAND IN ONE TALK.
#
# There was no cap at all: every add site was unconditional, and the only
# ten in the system was MAX_BID_CARDS — a PROMPT budget, not a membership
# one. Past ten members the bid query carded the first ten by salience and
# dropped the rest, and find_fuzzy_bid returns 0 for anyone uncarded, so the
# overflow "passed" every turn. They were not refused; they went MUTE, with
# no narration, no error, and no way for the player to know.
#
# Ten is the same ten (and council_session.SEAT_CAP is the same ten again,
# whose comment already says it exists BECAUSE of MAX_BID_CARDS). Enforced at
# the door, the bid query's slice can no longer silently drop a member — the
# case it handled worst.
#
# A full circle does not eject anyone: souls may still stand and listen, and
# the room opens when someone leaves.
PARLEY_CAP = 10


def has_room(members, cap=PARLEY_CAP):
    """Is there space for one more in this conversation? `members` is the set
    (or a view of it) — the player counts, exactly as they do in the bid."""
    try:
        return len(members) < cap
    except Exception:
        return True


class NpcParley:
    """A conversation with no player in it. Owns all of its own state."""

    def __init__(self, cids=()):
        # [(speaker_name, text)] — a Transcript stamps each line with the game
        # minute it is said at (db/when.py), so the prompt can show WHEN.
        self.history = _when.Transcript()
        self.members = set(cids)          # who is actively in it
        self.pending = set()              # asked to join, not yet approved
        # BEING NAMED IS NOT BEING ADDRESSED. A bystander spoken OF in the
        # talk is held here until the next bid round, which they may win or
        # let pass; the round spends the set either way.
        self.named = set()                # named aloud, owed a bid round
        self.turn_count = 0               # resolved turns in this talk
        self.turns_since = {}             # cid -> silent turns (decay)
        self.witnessed = _when.WitnessBook()  # cid -> [(name, text)] they heard
        self.whispering = False           # current turn's voice (back-compat mirror)
        self.speaker_voices = {}          # cid -> bool (per-speaker voice; stops cross-speaker leak)
        self.player_whispering = False    # never true: no player here
        self.was_told = {}                # unused off-player; kept for shape parity
        self.participants = set()         # who actually spoke (the Reckoning)
        self.bracket_deltas = {}          # unused since 10-05 (feelings settle per turn); kept for shape
        self.bed_rolled_with = set()      # one conception roll per pair per scene
        self.intimacy_begun = set()       # pairs whose intimacy began this scene
        self.challenge_rolls = {}         # "ctype|actor|target" -> verdict held this scene
        self.last_reckoned = 0            # transcript index the referee has settled to
        self.talk_minutes = 0             # hours spent, owed to the familiarity ledger
        self.talk_exchanges = 0
        self.stances = {}                 # cid -> move_to verb taken this scene
        self.poses = {}                   # cid -> acted pose (The Stage)
        # THE HELD LOOK (the verb fence, 2026-11-10): cid -> where her eyes
        # rest when not on the talk (dialogue_actions.execute_structured).
        # Talk-scoped memory like stances: no column, no save.
        self.looks = {}
        # WHO WAS IN THE ROOM WHEN SHE LAST SPOKE (grounding, 2026-11-10):
        # cid -> the bodies present at that soul's last turn of this talk
        # (run_dialogue_generation's SINCE YOU LAST SPOKE line). Talk-scoped
        # like looks: no column, no save; a fresh talk starts it empty.
        self.seen = {}
        # Rule 8d: the note a soul wrote herself in THIS conversation.
        # Buffered, not written: mem_plan_<cid> is one node rewritten in
        # place, and a talk runs many turns — writing per turn would keep
        # only the last shrug. Settled once at the close, exactly as the
        # familiarity minutes are.
        self.pending_note = None
        self.player_id = None
        # A council's own ledger: who voted which way this sitting, and the
        # per-speaker turn counts the running tally is rendered from.
        self.votes = {}                   # cid -> "for" | "against" | "abstain"
        self.spoke_count = {}             # cid -> how many turns they have taken
        self.requested_room = None        # {"id", "name"} player's outstanding destination
        # Deed channel A3c/A3b: whom the lord's line was for (his claim on the
        # next rounds) and orders waiting for their soul's own turn. No lord
        # talks in a scene of this kind, so both stay empty — kept for shape.
        self.owed_addressee = None        # {"cid", "label"} or None
        self.carried_orders = {}          # cid -> order proposal
        self.carried_notes = {}           # cid -> [one-turn note, ...]
        # Deed channel A2: an offer (a hug, a dance...) one member made at
        # another, waiting for the target's own next turn (db/handshake.py).
        self.pending_offers = {}          # target cid -> offer
        # The `attempt` act: what one member tried on another, rolled when
        # made and heard on each soul's own next turn (target and attempter;
        # parley_turn.carry_challenge).
        self.carried_challenges = {}      # cid -> [outcome record, ...]

    @property
    def has_player(self):
        return False

    def voice_of(self, cid):
        return bool(self.speaker_voices[cid]) if cid in self.speaker_voices else (bool(self.whispering) if not self.speaker_voices else False)

    def set_voice(self, cid, whispering):
        flag = bool(whispering)
        if cid: self.speaker_voices[cid] = flag
        self.whispering = flag

    # Formal-meeting rules are read from the world register, not from the object,
    # so they survive the handoff when the player joins a sitting already in
    # progress. See the register at the foot of this module.
    @property
    def formal(self):
        return formal_live()

    @property
    def chair_id(self):
        return formal_chair()

    @property
    def recognized_id(self):
        return formal_recognized()

    @recognized_id.setter
    def recognized_id(self, cid):
        recognize(cid)

    @property
    def decided(self):
        return formal_decided()

    @property
    def phase(self):
        return formal_phase()

    @property
    def turns_on_matter(self):
        return turns_on_matter()

    @property
    def move_motion_turns(self):
        return move_motion_turns()

    @property
    def counted_pending(self):
        return formal_counted_pending()

    def set_counted_pending(self, question, carried, tally, votes=None,
                            spec=None, effect_line="", matter_id=None):
        return set_counted_pending(question, carried, tally, votes=votes,
                                   spec=spec, effect_line=effect_line,
                                   matter_id=matter_id)

    def mark_ratified(self, accepted=True, *, carry=None, effect_line="",
                      by_decree=False, applied=None):
        return mark_ratified(accepted=accepted, carry=carry,
                             effect_line=effect_line, by_decree=by_decree,
                             applied=applied)

    def withdraw_motion(self):
        return withdraw_motion()

    def begin_matter(self, matter_line, matter_spec=None, matter_id=""):
        return begin_matter(matter_line, matter_spec=matter_spec,
                            matter_id=matter_id)


def lord_at_board(m, player_id):
    """Is the lord at the council's board - standing in the hall, or in talk
    with councillors who are themselves standing in it?

    THE ONE TEST, shared by PlayerParley.formal (which rules his talk are the
    sitting's) and main.council_rise_check (which rises a sitting he is not at).

    THE SECOND LEG IS NARROWED (the leak, 10-07): it used to read "any member of
    his talk is seated at the table", wherever they stood, so the next private
    word with a councillor in the passage or the solar came up under council
    rules - the council's chair, its table, its eviction rules. Only a member
    who is HIMSELF standing in the hall counts now. A councillor who has walked
    out of the room to speak with the lord elsewhere is a person speaking, not a
    sitting.

    MUST FAIL OPEN (see PlayerParley.formal): a lookup failure answers True so a
    live council is never closed under the lord by an error.
    """
    room, seated = formal_room(), formal_seated()
    if not room and not seated:
        return True     # a sitting that recorded neither: old behaviour
    try:
        locs = m.character_locations
        if _excused_in_hall[0] and formal_excused_at() is not None:
            # EXCUSED, STILL STANDING IN THE HALL (bug inbox 10-21: "I clicked
            # excuse myself but the council ..."). The room leg below counted
            # him at the board, council_rise_check cleared the excusal and
            # _council_absorb sat the whole table back into his talk, so the
            # council never went on without him. He is away until he REJOINS
            # (rejoin_board) or walks out and comes back (the flag drops).
            if player_id is not None and locs.get(player_id) not in (None, room):
                _excused_in_hall[0] = False     # he left the hall: ordinary rules
            else:
                return False
        if room and locs.get(player_id) == room:
            # AWAY FROM THE BOARD, HE WALKS BACK IN AND WATCHES (bug inbox
            # 10-21 eve: a sitting he never came to now sits live without
            # him). Standing in the hall used to count him back at the board
            # the moment he crossed the door: the table's driver stood down
            # mid-debate, council_rise_check cleared the excusal and
            # _council_absorb sat the table into a talk he was not in (Argon
            # 10-21 eve). A lord who is away (excused, walked out, or never
            # came) and is NOT in talk with the table is now excused in the
            # hall: he hears the business as it goes on and rejoins by choice
            # ("Rejoin the sitting" - rejoin_board -> council_absent.on_rejoin),
            # exactly as one who excused himself and stayed. (The council's
            # only: the lord's moot keeps its own walk-back-in rule.)
            if (player_id is not None
                    and (formal_is_council() or formal_is_swearing())
                    and formal_excused_at() is not None
                    and not (set(m.active_parley_members) & set(seated or ()))):
                _excused_in_hall[0] = True
                return False
            return True
        members = set(m.active_parley_members) & set(seated)
        if not room:
            return bool(members)    # no hall on the register: cannot place them
        # A member PLACED ELSEWHERE is the leak and does not count. One the
        # world cannot place at all (no entry in the locations dict) is
        # unknowable, and an unknowable lookup fails OPEN, as everything in
        # this property must (council_probe M8 pins it).
        # WHERE THE LORD IS, WHEN THAT IS KNOWN, DECIDES. A lord placed in
        # another room is not at the board, and a member standing in the hall
        # cannot be in talk with him - that was a stale admit, and counting it
        # kept an excused lord "at the board" forever (live test, 10-07).
        # But the view is sometimes built with NO player id
        # (PlayerParley(main, None)) - that is why this leg exists at all (the
        # settle bug above) - and then the hall-standing members still count.
        if player_id is not None and locs.get(player_id) is not None:
            return any(locs.get(c) is None for c in members)
        return any(locs.get(c) in (None, room) for c in members)
    except Exception:
        return True     # never let a lookup failure close a live council


class PlayerParley:
    """The player's conversation — a VIEW over main's globals, not a copy.

    Every field reads through to the live module attribute, so main keeps its
    globals, keeps rebinding them (`session_history = []` on end-scene still
    works, because the property fetches the current object each time), and the
    engine can nonetheless be handed "a conversation" like any other.
    """

    def __init__(self, m, player_id):
        self._m = m
        self.player_id = player_id

    @property
    def has_player(self):
        return True

    # Same register as NpcParley reads: a sitting the lord walked in on is still
    # the same sitting, under the same rules, with the same chair.
    #
    # BUT THE LORD MUST BE AT THE BOARD. The register is world state, and it
    # stays live while a council sits with or without him — that is the whole
    # reason it is not a field on a session object. So a bare `formal_live()`
    # made EVERY conversation the player opened, anywhere in the keep, a
    # sitting of the council: same chair, same seated set, same rules, while
    # he stood two rooms away talking to his page. Standing in the hall is
    # what joins a council; standing elsewhere is what leaves it.
    #
    # NpcParley keeps the bare test on purpose: the table's own talk IS the
    # sitting whether the lord came or not.
    #
    # THIS PROPERTY IS LOAD-BEARING AND MUST FAIL OPEN. Six places read it
    # through `getattr(sess, "formal", False)`, and the one that matters most
    # is select_speaker's SILENCE LADDER: under formal rules a councillor who
    # has sat quiet gets his bid bumped until he can reach the floor. Without
    # it, the four eager officers speak, everybody else bids under the settle
    # floor of 4, `settled` comes back true and the endpoint CLOSES THE
    # PARLEY. Reported from play, and it was this: "the parley went for about
    # 4 turns, and then it just... ended? The parley window disappeared before
    # the marshal could give their report."
    #
    # So the question "is the lord at this council" is asked twice and either
    # yes is enough: he is standing in the hall, or he is in conversation with
    # the people seated at it. A private talk with his page two rooms away has
    # neither and is correctly not a sitting.
    #
    # (10-07: "seated at it" now means STANDING at it - see lord_at_board. The
    # settle bug above is a councillor at the board, who is in the hall.)
    @property
    def formal(self):
        if not formal_live():
            return False
        return lord_at_board(self._m, self.player_id)

    @property
    def chair_id(self):
        return formal_chair()

    @property
    def recognized_id(self):
        return formal_recognized()

    @recognized_id.setter
    def recognized_id(self, cid):
        recognize(cid)

    @property
    def decided(self):
        return formal_decided()

    @property
    def phase(self):
        return formal_phase()

    @property
    def turns_on_matter(self):
        return turns_on_matter()

    @property
    def move_motion_turns(self):
        return move_motion_turns()

    @property
    def counted_pending(self):
        return formal_counted_pending()

    def set_counted_pending(self, question, carried, tally, votes=None,
                            spec=None, effect_line="", matter_id=None):
        return set_counted_pending(question, carried, tally, votes=votes,
                                   spec=spec, effect_line=effect_line,
                                   matter_id=matter_id)

    def mark_ratified(self, accepted=True, *, carry=None, effect_line="",
                      by_decree=False, applied=None):
        return mark_ratified(accepted=accepted, carry=carry,
                             effect_line=effect_line, by_decree=by_decree,
                             applied=applied)

    def withdraw_motion(self):
        return withdraw_motion()

    def begin_matter(self, matter_line, matter_spec=None, matter_id=""):
        return begin_matter(matter_line, matter_spec=matter_spec,
                            matter_id=matter_id)

    # A council's ledger follows the meeting across the handoff too, so it lives
    # on main beside the other parley singletons.
    @property
    def votes(self):
        return self._m.parley_votes

    @property
    def spoke_count(self):
        return self._m.parley_spoke_count

    # --- containers: returned BY REFERENCE, so mutation reaches main ---------
    @property
    def history(self):
        return self._m.session_history

    @property
    def members(self):
        return self._m.active_parley_members

    @property
    def pending(self):
        return self._m.pending_join_requests

    @property
    def turns_since(self):
        return self._m.turns_since_last_speech

    # Named aloud but not admitted: the set that arms one bid round. By
    # reference, like `pending` — select_speaker clears it when the round is
    # spent.
    @property
    def named(self):
        return self._m.parley_named

    @property
    def witnessed(self):
        return self._m.witnessed_history

    @property
    def was_told(self):
        return self._m.player_was_told

    @property
    def participants(self):
        return self._m.scene_participants

    @property
    def bracket_deltas(self):
        return self._m.scene_bracket_deltas

    @property
    def bed_rolled_with(self):
        return self._m.bed_rolled_with

    @property
    def intimacy_begun(self):
        d = getattr(self._m, "intimacy_begun_with", None)
        if d is None:
            d = set()
            setattr(self._m, "intimacy_begun_with", d)
        return d

    # Deed channel A2: an NPC's offer at another member, waiting for that
    # member's own turn (db/handshake.py). Lives on main beside the other
    # parley singletons, so it survives this view being rebuilt per turn.
    @property
    def pending_offers(self):
        d = getattr(self._m, "parley_pending_offers", None)
        if d is None:
            d = {}
            setattr(self._m, "parley_pending_offers", d)
        return d

    @property
    def challenge_rolls(self):
        return self._m.challenge_rolls

    @property
    def stances(self):
        return self._m.parley_stances

    @property
    def poses(self):
        return self._m.parley_poses

    # THE HELD LOOK (the verb fence): beside stances and poses on main,
    # cleared with them.
    @property
    def looks(self):
        d = getattr(self._m, "parley_looks", None)
        if d is None:
            d = {}
            setattr(self._m, "parley_looks", d)
        return d

    # WHO WAS IN THE ROOM WHEN SHE LAST SPOKE (grounding): beside looks on
    # main, cleared with it.
    @property
    def seen(self):
        d = getattr(self._m, "parley_seen", None)
        if d is None:
            d = {}
            setattr(self._m, "parley_seen", d)
        return d

    # --- scalars: rebinding a bool needs a real setter -----------------------
    @property
    def speaker_voices(self):
        d = getattr(self._m, "parley_speaker_voices", None)
        if d is None:
            d = {}; setattr(self._m, "parley_speaker_voices", d)
        hl, prev = len(self.history), getattr(self._m, "_parley_voice_hlen", 0)
        if hl < prev: d.clear()
        setattr(self._m, "_parley_voice_hlen", hl)
        return d

    def voice_of(self, cid):
        sv = self.speaker_voices
        return bool(sv[cid]) if cid in sv else (bool(self.whispering) if not sv else False)

    def set_voice(self, cid, whispering):
        flag = bool(whispering)
        if cid: self.speaker_voices[cid] = flag
        self.whispering = flag

    @property
    def whispering(self):
        return self._m.is_whispering

    @whispering.setter
    def whispering(self, v):
        setattr(self._m, "is_whispering", bool(v))

    @property
    def player_whispering(self):
        return self._m.player_whispering

    @player_whispering.setter
    def player_whispering(self, v):
        setattr(self._m, "player_whispering", bool(v))

    # How many turns this talk has resolved — the fifth of them holds a bid
    # round even in a two-hander, so a bystander in the room is never mute by
    # construction. An int, so it needs a real setter.
    @property
    def turn_count(self):
        return self._m.parley_turn_count

    @turn_count.setter
    def turn_count(self, v):
        setattr(self._m, "parley_turn_count", int(v))

    @property
    def last_reckoned(self):
        return self._m.last_reckoned_idx

    @last_reckoned.setter
    def last_reckoned(self, v):
        setattr(self._m, "last_reckoned_idx", int(v))

    # The hours this conversation has cost, owed to the familiarity ledger at
    # its close. Counted from dialogue_time_cost — the SAME arithmetic that
    # advances the world clock — so the ledger and the clock can never disagree
    # about how long the lord stood there talking.
    @property
    def talk_minutes(self):
        return self._m.scene_talk_minutes

    @talk_minutes.setter
    def talk_minutes(self, v):
        setattr(self._m, "scene_talk_minutes", int(v))

    @property
    def talk_exchanges(self):
        return self._m.scene_talk_exchanges

    @talk_exchanges.setter
    def talk_exchanges(self, v):
        setattr(self._m, "scene_talk_exchanges", int(v))

    # Rule 8d's buffered note (see NpcParley for why it is buffered).
    @property
    def pending_note(self):
        return getattr(self._m, "scene_pending_note", None)

    @pending_note.setter
    def pending_note(self, v):
        setattr(self._m, "scene_pending_note", v)

    # The lord's outstanding room request for this parley ({"id", "name"} or None).
    @property
    def requested_room(self):
        return getattr(self._m, "parley_requested_room", None)

    @requested_room.setter
    def requested_room(self, v):
        setattr(self._m, "parley_requested_room", v)

    # Deed channel A3c: whom the lord's last line was FOR, {"cid", "label"},
    # holding priority until they speak or he speaks again. Lives on main
    # (`parley_owed_addressee`) so every close's _reset_parley_round_state
    # empties it with the rest of the round bookkeeping.
    @property
    def owed_addressee(self):
        return getattr(self._m, "parley_owed_addressee", None)

    @owed_addressee.setter
    def owed_addressee(self, v):
        setattr(self._m, "parley_owed_addressee", v)

    # Deed channel A3b: a command put to a soul who did not hold the floor,
    # waiting for their own next turn. cid -> order proposal. A mutable dict
    # on main, emptied by _reset_parley_round_state.
    @property
    def carried_orders(self):
        book = getattr(self._m, "parley_carried_orders", None)
        if book is None:
            book = {}
            try:
                setattr(self._m, "parley_carried_orders", book)
            except Exception:
                pass
        return book

    # One-turn notes waiting for a soul's own next turn (the lord's
    # accusation): cid -> [text, ...]. A mutable dict on main, emptied by
    # _reset_parley_round_state.
    @property
    def carried_notes(self):
        book = getattr(self._m, "parley_carried_notes", None)
        if book is None:
            book = {}
            try:
                setattr(self._m, "parley_carried_notes", book)
            except Exception:
                pass
        return book

    # The `attempt` act (NpcParley's twin): outcomes waiting for a soul's own
    # next turn, cid -> [record, ...]. A mutable dict on main, emptied by
    # _reset_parley_round_state.
    @property
    def carried_challenges(self):
        book = getattr(self._m, "parley_carried_challenges", None)
        if book is None:
            book = {}
            try:
                setattr(self._m, "parley_carried_challenges", book)
            except Exception:
                pass
        return book


# ---------------------------------------------------------------------------
# The one-at-a-time gate for background (NPC↔NPC) conversations.
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_background = None      # the live NpcParley, or None


def claim_background(session):
    """Take the keep's single background-conversation slot. False if it is held.

    Held for the LIFE of the conversation — not one turn. A scene that is
    mid-sentence has not finished, and the pair inside it are not free to be
    chosen for anything else.
    """
    global _background
    with _lock:
        if _background is not None:
            return False
        _background = session
        return True


def release_background(session=None):
    global _background
    with _lock:
        if session is None or _background is session:
            _background = None


def background_parley():
    """The live NPC↔NPC conversation, or None."""
    return _background


def busy_cids():
    """Who is locked inside the background conversation right now.

    The idle league must not hand these souls another errand mid-sentence, and
    must not start a second scene on top of them.
    """
    sess = _background
    out = set(sess.members) if sess else set()
    # A SEATED COUNCILLOR IS BUSY for the whole sitting (bug inbox 10-21, the
    # council sits without you): the idle league now thinks on while the lord
    # is away from the board, and it must not hand the table's members an
    # errand, a meal or an ambient talk mid-sitting. A councillor never leaves
    # mid-sitting; the council's own driver (db/council_absent) speaks for them.
    #
    # ONLY THOSE STANDING AT THE BOARD. A seated councillor still WALKING to
    # the hall (summoned late at convene) is not busy: the goto lane pauses
    # every walk of a soul in this set, and counting the walkers would have
    # held them on the stair for the whole sitting.
    if formal_live():
        seated = set(formal_seated() or ())
        room = formal_room()
        locs = None
        if seated and room:
            try:
                import mainref
                _m = mainref.live_main()
                locs = getattr(_m, "character_locations", None) if _m else None
            except Exception:
                locs = None
        if locs is not None:
            out |= {c for c in seated if locs.get(c) == room}
        else:
            out |= seated
    return out


# ---------------------------------------------------------------------------
# The PLAYER'S parley holds the background LLM (2026-09-27 hotfix).
# ---------------------------------------------------------------------------
# WHY THIS EXISTS
#
# The 2026-09-26 playtest: a parley's turn latency grew from 3 s to 35 s at a
# visited castle. The dialogue model itself stayed flat; what grew was the
# work fired AROUND the talk — background NPC<->NPC scene turns from the
# pulse, memory reflections, placeholder enrichments, the hall warm-up — all
# queueing on the same server and the same Kuzu connection while the lord was
# mid-sentence. Only `_spend_talk_minutes` knew to hold back (it passes
# dispatch_idle=False); every other door fired regardless.
#
# THE ONE PREDICATE is `player_parley_busy()`, and every background LLM door
# consults it: npc_scene.advance in the idle pump, the memory reflection
# threads (close_scene_memories, check_and_summarize_leavers, a background
# scene's close), idle_engine.enqueue_enrichment and
# enrichment_warm.warm_fort_async.
#
# DEFERRED, NEVER DROPPED. A door that finds the parley live parks its work
# here with `defer_while_parley(...)`, and `drain_deferred()` starts it once
# the parley is over. The drain runs at the top of every idle pump (the pulse
# and every clock tick) and at the top of /api/idle/pulse, so parked work
# starts within one pulse of the close. Work already RUNNING is not
# interrupted — an LLM call cannot be taken back — this only stops new work
# being started into the talk.
#
# The MECHANICAL world is not gated here at all: sightings, the feet lanes,
# errands, doors and the execution of decisions already made keep running.

_deferred_lock = threading.Lock()
_deferred = []          # [(key, label, fn, tries, parked_at)]
_deferred_keys = set()  # keys parked right now, so a job is parked once
DEFER_MAX_TRIES = 30    # a job that asks to be retried gives up after this
# THE SAFETY VALVE. `active_parley_members` has one close, but a leaked member
# (a close path that forgot it) would otherwise hold every memory and every
# enrichment in the world back for good — work "deferred" for ever IS lost
# work. So a parked job runs even while the parley reads live once it is
# DEFER_MAX_AGE_S old AND the talk has gone QUIET (no player turn for
# DEFER_QUIET_S). The age alone is not enough: this player's parleys run for
# an hour or more (the 2026-09-26 session), and an age-only valve would let
# the background back into every long talk after ten minutes. A leaked member
# set is a talk nobody is speaking in; a live one has turns.
DEFER_MAX_AGE_S = 600.0
DEFER_QUIET_S = 300.0
_last_player_turn = [time.monotonic()]


def note_player_turn():
    """Called at the head of every player chat turn: the talk is alive."""
    _last_player_turn[0] = time.monotonic()

# A deferred job may return this to say "not yet — park me again" (the one
# background slot was busy when it came round). Anything else is finished.
RETRY_LATER = object()


def player_parley_busy():
    """True while the PLAYER's own parley is live — the lord is mid-talk.

    The truth is main's `active_parley_members`: `_admit_to_parley` is the one
    door in and `_clear_parley_state` the one close, and the idle league
    already reads the same set (idle_engine._parley_members). A background
    NPC<->NPC scene is NOT this — it holds `claim_background`, and it is one of
    the things that must yield. A process with no live main (world-gen, a bare
    probe) has no player parley: False.
    """
    try:
        import mainref
        m = mainref.live_main()
    except Exception:
        return False
    if m is None:
        return False
    try:
        return bool(getattr(m, "active_parley_members", None))
    except Exception:
        return False


# THE MULTI-PERSON PARLEY GATE (user, 2026-10-06).
#
# In the lord's parley of TWO OR MORE NPCs, every player turn runs a bid call
# (main.run_unified_bid_query) on the background slot, ON his critical path:
# /api/chat waits for it inside parley_turn.select_speaker. The conductor keeps
# that same slot busy almost constantly, so the bid queued behind whatever
# background job was in flight (3-4 s per turn). The user: "the idle engine
# should be paused during a multiperson parley, because that bidder needs the
# slot most urgently to keep the lag down for the player."
#
# `multi_live()` is the ONE predicate. It is the circle that bids every turn -
# select_speaker's `len(active_npcs) > 1`: the NPCs of the player's live parley,
# the lord himself not counted. While it is True the idle engine starts no new
# background MODEL job of any kind (idle_engine._pump, and tick_engine.
# queue_background as the backstop for every other starter); a job already in
# flight finishes and is applied as usual, and everything with no model call -
# feet, doors, errands, needs - goes on. A ONE-ON-ONE is NOT this: the user's
# 2026-09-27 rule keeps background life going while he types (a bystander's bid
# round now and then is the price of it).
def player_npc_members(player_id=None):
    """The NPCs standing in the lord's live parley: `active_parley_members` less
    the lord himself. Empty with no live main, no parley, or - failing OPEN, so
    that a lookup that cannot say who the lord is never holds the world back -
    no way to tell the lord from his company."""
    try:
        import mainref
        m = mainref.live_main()
    except Exception:
        return set()
    if m is None:
        return set()
    try:
        members = set(getattr(m, "active_parley_members", None) or ())
    except Exception:
        return set()
    if len(members) < 2:
        return set()        # a lone lord, or one soul with him: never a circle
    pid = player_id
    if not pid:
        try:
            import move_engine
            pid = move_engine.player_id()
        except Exception:
            pid = None
    if not pid:
        return set()
    return members - {pid}


def multi_live(player_id=None):
    """True while the player's live parley holds two or more NPCs - the circle
    that bids every turn (see above). `player_id` saves a lookup where the
    caller already has it."""
    return len(player_npc_members(player_id)) >= 2


# THE PLAYER'S OWN TURN IS BEING GENERATED (user, 2026-10-05).
#
# `player_parley_busy()` says the lord is IN a parley; it does not say his
# words are being answered RIGHT NOW. Both lanes share one GPU, so a background
# scene line (npc_scene.advance) whose LLM call starts while his reply is being
# written slows the reply. The scene is not paused for his talk (the pump's
# 2026-09-27 ruling) - it is only kept from STARTING a call into the gap: a
# pulse that finds a player turn in flight skips the line, and the next pulse
# tries again. Work already running is not interrupted.
#
# The lane is main's three player-facing generation doors (/api/chat and its
# stream twin, the bid round /api/parley/who_next, the NPC turn
# /api/parley/interject), each wrapped in `player_lane()`. A token map with a
# ceiling rather than a bare flag: a thread that dies without its `finally`
# must not hold the background shut for the rest of the session, so a claim
# older than PLAYER_TURN_MAX_S is a corpse and is ignored.
PLAYER_TURN_MAX_S = 180.0
_lane_lock = threading.Lock()
_lane_claims = {}       # token -> monotonic start
_lane_seq = [0]


class player_lane:
    """Context manager: a player-facing generation is in flight inside it."""

    def __enter__(self):
        with _lane_lock:
            _lane_seq[0] += 1
            self._token = _lane_seq[0]
            _lane_claims[self._token] = time.monotonic()
        return self

    def __exit__(self, *exc):
        with _lane_lock:
            _lane_claims.pop(self._token, None)
        _ie = sys.modules.get("db.idle_engine")
        if _ie is not None and hasattr(_ie, "wake_enrich_gate"):
            _ie.wake_enrich_gate()
        return False


def player_turn_inflight():
    """True while a player-facing turn is being generated (see above)."""
    now = time.monotonic()
    with _lane_lock:
        for tok, t0 in list(_lane_claims.items()):
            if now - t0 > PLAYER_TURN_MAX_S:
                _lane_claims.pop(tok, None)
                print(f"[yield] a player turn held the lane {now - t0:.0f}s "
                      f"and never freed it - breaking the claim")
        return bool(_lane_claims)


def defer_while_parley(fn, label="", key=None):
    """Park `fn` (no arguments) if the player's parley is live.

    Returns True when parked — the caller must NOT run it itself; it will be
    run by `drain_deferred` after the parley. Returns False when there is no
    parley, and the caller runs its work now as it always did.

    `key` dedupes: a job whose key is already parked is not parked twice (it
    still returns True, since the work IS already waiting).
    """
    if not player_parley_busy():
        return False
    with _deferred_lock:
        if key is not None and key in _deferred_keys:
            return True
        _deferred.append((key, label, fn, 0, time.monotonic()))
        if key is not None:
            _deferred_keys.add(key)
    print(f"[yield] {label or 'background job'} waits for the lord's talk "
          f"to end")
    return True


def deferred_count():
    with _deferred_lock:
        return len(_deferred)


def drain_deferred():
    """Start every parked job, if the player's parley is over. Returns how
    many ran. Cheap when nothing is parked (one lock, one empty list).

    Each job runs on the caller's thread, so a parked job must itself be a
    STARTER (spawn its thread, queue its slot) and never the long work.
    """
    with _deferred_lock:
        if not _deferred:
            return 0
        oldest = min(rec[4] for rec in _deferred)
    _now_v = time.monotonic()
    stale = ((_now_v - oldest) > DEFER_MAX_AGE_S
             and (_now_v - _last_player_turn[0]) > DEFER_QUIET_S)
    if player_parley_busy() and not stale:
        return 0
    with _deferred_lock:
        if stale and player_parley_busy():
            # Only the overdue ones go; fresh parkings keep waiting.
            now = time.monotonic()
            jobs = [r for r in _deferred if now - r[4] > DEFER_MAX_AGE_S]
            _deferred[:] = [r for r in _deferred
                            if now - r[4] <= DEFER_MAX_AGE_S]
            for r in jobs:
                _deferred_keys.discard(r[0])
            print(f"[yield] {len(jobs)} background job(s) parked over "
                  f"{int(DEFER_MAX_AGE_S)}s — released though the talk "
                  f"still reads live")
        else:
            jobs = list(_deferred)
            _deferred.clear()
            _deferred_keys.clear()
    ran = 0
    again = []
    for key, label, fn, tries, parked_at in jobs:
        try:
            res = fn()
        except Exception as exc:
            print(f"[yield] {label or 'background job'} failed to start: "
                  f"{exc}")
            continue
        if res is RETRY_LATER and tries + 1 < DEFER_MAX_TRIES:
            again.append((key, label, fn, tries + 1, parked_at))
            continue
        if res is RETRY_LATER:
            print(f"[yield] {label or 'background job'} never found a free "
                  f"slot — given up")
            continue
        ran += 1
    if again:
        with _deferred_lock:
            for rec in again:
                if rec[0] is not None and rec[0] in _deferred_keys:
                    continue
                _deferred.append(rec)
                if rec[0] is not None:
                    _deferred_keys.add(rec[0])
    if ran:
        print(f"[yield] the lord's talk is over — {ran} background "
              f"job(s) released")
    _ie = sys.modules.get("db.idle_engine")
    if _ie is not None and hasattr(_ie, "wake_enrich_gate"):
        _ie.wake_enrich_gate()
    return ran


# ---------------------------------------------------------------------------
# The formal-meeting register (a council sitting).
# ---------------------------------------------------------------------------
# WHY THIS IS MODULE STATE AND NOT A FIELD ON A SESSION OBJECT
#
# A council begins WITHOUT the player — he must arrive on time or join late —
# so it starts life as an NpcParley holding the background slot. When he walks
# in, the transcript is carried into his own PlayerParley (the /api/scene/join
# shape) and the session object driving the meeting CHANGES underneath it. A
# `formal` flag living on whichever object happened to start the meeting would
# be lost at exactly that handoff, and the table would silently revert to
# ordinary-parley rules — the seven-turn eviction would wake up and start
# clearing chairs mid-sitting.
#
# Only one council sits at a time (one chamber, one chair, one matter), so the
# honest shape is a register of the world, consulted by whoever is driving.
#
# `recognized` lives here for the same reason, and for one more: PlayerParley is
# a VIEW rebuilt on demand (see _session_for), so an ordinary attribute set on
# `sess` is thrown away the instant the turn ends. The chair's word has to
# outlive the object that carried it.
#
# `seated` is here so castle_time_activity can ask "is this soul at the board
# right now?" without importing the council or touching the graph. That oracle
# answers from the ROTA and never from the room, so without this a councillor
# keeps whatever the hour says she is doing — and the fallback outside her own
# duty hours is "Resting", which the body block states as physical fact.
#
# `room_id` is here because the table is no longer teleported into place: a
# councillor summoned at half past eight walks in over the first minutes of the
# sitting, and the ONE test for "has he arrived" is whether he is standing in
# the hall. Without the room on the register there is nothing to compare his
# location against, and a soul who walked the whole way stands mute in the
# corner because nobody ever seated him.
# HOW A SITTING MOVES, AND WHY IT IS A STATE MACHINE.
#
# The first cut of the division had the chair put a question the moment the
# council convened, and rule 7e's `vote` key is live whenever a motion stands —
# so councillors declared themselves on their very first turn, one at a time,
# before anyone had argued anything. Reported from play: "the council had a
# motion chaired as soon as it started... two people were voting as soon as
# they won a bid, before the debate could complete."
#
# Two things were conflated and are now separate:
#
#   * A MOTION STANDING is not the same as VOTING BEING OPEN. A table debates a
#     motion for as long as it likes; hands go up only when the chair calls the
#     division.
#   * A MATTER is not a MOTION. A council discusses the county's trouble first,
#     and someone MOVES a specific proposal once the discussion has a shape.
#
#   matter  — the trouble is stated; the table talks around it
#   debate  — a motion has been moved; the table argues THAT
#   dividing — the hands are going up right now (no other business)
#   counted — a result stands; the chair may put the next matter or rise
#
# Only `dividing` admits a vote, and it is entered by exactly one door
# (call_division), so a vote can never leak into ordinary talk again.
PHASE_MATTER = "matter"
PHASE_DEBATE = "debate"
PHASE_DIVIDING = "dividing"
PHASE_COUNTED = "counted"
PHASE_COUNTED_PENDING = "counted_pending"
PHASE_BETWEEN_MATTERS = "between_matters"

_VALID_PHASES = (
    PHASE_MATTER, PHASE_DEBATE, PHASE_DIVIDING, PHASE_COUNTED,
    PHASE_COUNTED_PENDING, PHASE_BETWEEN_MATTERS,
)

_formal = {"live": False, "chair_id": None, "ev_id": "", "ends_abs": 0,
           "recognized": None, "seated": frozenset(), "decided": [],
           "motion": "", "room_id": "", "phase": PHASE_MATTER,
           # Turn counters the chair reads to know when the argument has run
           # its course. Counted mechanically — no LLM asks "are we done yet".
           "turns_in_phase": 0, "motions_moved": 0,
           "turns_on_matter": 0, "move_motion_turns": 0,
           "pullback_fired_turn": -1,
           "mover_id": None,
           # The agenda's own words, so /api/council/state and the rising can
           # name the matter of an AD-HOC sitting (no EventNode to read it from).
           "matter_line": "", "matter_id": "",
           # THE MONEY IN THE MOTION. `motion` is the chair's (model-written)
           # question; `motion_spec` is the structured {kind, args} it stands
           # for, set from the fiscal matter or the lord's queued proposal and
           # NEVER read back out of prose. `matter_spec` is the sitting's own
           # fiscal matter (None: the county's trouble); `applied` guards the
           # one-shot application of a carried or decreed spec.
           "motion_spec": None, "matter_spec": None, "applied": False,
           # Step 4 pending division waiting on the lord's ratification
           # ('Accept the vote' or 'Overrule'): {question, motion, carried,
           # standing, tally, votes, spec, effect_line, matter_id}, or None.
           "counted_pending": None,
           # Every structured {kind, args} this sitting has SETTLED (counted or
           # decreed), so a matter answered here is not advised on or put again.
           "settled_specs": [], "settled_matter_ids": [],
           # THE MINUTE THE LORD STOPPED BEING AT THE BOARD (excused himself,
           # walked out, or never came) - the clock a sitting without him
           # rises on (main.council_rise_check). None while he is at the board.
           "excused_at": None,
           # A SITTING THE LORD NEVER CAME TO, OPENED LIVE (bug inbox 10-21 eve:
           # council_session.sit_without_lord). True from that opening until he
           # first comes to the board (set_excused(None)): the rising tells it
           # as sat without him, not as left early, and does not settle up the
           # lord's own talk as if it were the council's.
           "absentia": False,
           # The last division the table COUNTED: {motion, verdict, tally}.
           # A counted motion leaves the floor (settle_motion), so without this
           # the lord's word over a division (/api/council/decree, overrule)
           # had nothing to rule on. Kept until the next motion is put, the
           # lord overrules it, or the sitting rises.
           "last_counted": None,
           # THE REGISTER'S KIND. 'council' (the default - every existing
           # path) or 'court' (the lord's weekly moot, Crimes & Punishment
           # C5a). A council path gates on mode == 'council'; the moot's
           # on 'court'. The singleton is shared because the two never sit
           # on the same day, but neither may close the other's session.
           "mode": "council", "judge_id": None,
           # The court's own sub-state: {case_ids, idx, queue, called}.
           "court": None,
           # The swearing's own sub-state (Epic A, A9): {ev_id, queue}.
           "swearing": None,
           # THE ABSENT SITTING'S CURSOR (bug inbox 10-21, the council sits
           # without you): db/council_absent's own state - the items it has
           # taken, the stage of the item in hand, the votes polled so far and
           # its own transcript. Plain JSON, saved and restored with the
           # register, so a reload mid-sitting resumes where it stood. None
           # until the driver first steps.
           "absent": None,
           # THE MINUTES' OWN RECORD (batch-1129b WP-MINUTES): each division
           # the lord ratified, overruled or decreed, as {matter, motion,
           # verdict, votes: {cid: for/against/abstain}, by_lord} - the
           # `decided` strings lose who stood where, and a counted division
           # clears parley_votes, so the rising reads this instead.
           "minutes_items": []}


MODE_COUNCIL = "council"
MODE_COURT = "court"
MODE_SWEARING = "swearing"


def set_formal(live, chair_id=None, ev_id="", ends_abs=0, seated=(),
               room_id="", mode=MODE_COUNCIL, judge_id=None):
    """Open or close the formal-meeting register. Idempotent."""
    with _lock:
        if live and not _formal.get("live"):
            # C5f: ONE SITTING, ONE ID - a new sitting (a rejoin after a step-out
            # never comes through here) bumps the id and starts a fresh spoken
            # tally; the transcript mark is set by the convener.
            _sitting["id"] += 1
            _sitting["spoken"].clear()
        _soundings.clear()              # bug 222804: the sitting's soundings end with it
        _expressed_leans.clear()        # bug 093248: expressed leans end with the sitting
        _floor_bids.clear()             # C5f: the floor's bids end with the sitting too
        _excused_in_hall[0] = False     # a new (or closed) sitting starts clean
        if live:
            # the minute the sitting opened (batch-1129b WP-MINUTES: its
            # minutes take no words spoken before it; saved with the register)
            _started = (_formal.get("started_abs") if _formal.get("live")
                        else _when.current_abs())
            _formal.update({"live": True, "chair_id": chair_id,
                            "started_abs": _started,
                            "mode": mode if mode in (MODE_COUNCIL,
                                                     MODE_COURT,
                                                     MODE_SWEARING)
                            else MODE_COUNCIL,
                            "judge_id": judge_id or None, "court": None,
                            "swearing": None,
                            "ev_id": ev_id or "", "ends_abs": int(ends_abs or 0),
                            "recognized": None,
                            "seated": frozenset(seated or ()), "decided": [],
                            "motion": "", "room_id": room_id or "",
                            "phase": PHASE_MATTER, "turns_in_phase": 0,
                            "motions_moved": 0, "turns_on_matter": 0,
                            "move_motion_turns": 0, "pullback_fired_turn": -1,
                            "mover_id": None,
                            "matter_line": "", "matter_id": "",
                            "excused_at": None,
                            "absentia": False,
                            "motion_spec": None, "matter_spec": None,
                            "settled_specs": [], "settled_matter_ids": [],
                            "deferred_specs": [],
                            "applied": False, "last_counted": None,
                            "counted_pending": None,
                            "absent": None, "minutes_items": []})
        else:
            _formal.update({"live": False, "chair_id": None,
                            "started_abs": None,
                            "ev_id": "", "ends_abs": 0, "recognized": None,
                            "seated": frozenset(), "decided": [], "motion": "",
                            "room_id": "", "phase": PHASE_MATTER,
                            "turns_in_phase": 0, "motions_moved": 0,
                            "turns_on_matter": 0, "move_motion_turns": 0,
                            "pullback_fired_turn": -1,
                            "mover_id": None, "matter_line": "", "matter_id": "",
                            "excused_at": None, "absentia": False,
                            "last_counted": None, "counted_pending": None,
                            "motion_spec": None, "matter_spec": None,
                            "settled_specs": [], "settled_matter_ids": [],
                            "deferred_specs": [],
                            "applied": False,
                            "mode": MODE_COUNCIL, "judge_id": None,
                            "court": None, "swearing": None,
                            "absent": None, "minutes_items": []})


# C5f: the sitting's identity. `id` is monotonic (never reset); `mark` is where the
# sitting's talk begins in session_history; `spoken` is {cid: turns spoken at THIS
# sitting's table} (formal council turns only).
_sitting = {"id": 0, "mark": 0, "spoken": {}}


def sitting_id():
    return int(_sitting["id"])


def set_sitting_mark(n):
    with _lock:
        _sitting["mark"] = max(0, int(n or 0))


def sitting_mark():
    return int(_sitting["mark"])


def note_sitting_spoke(cid):
    """Count one turn spoken at this sitting's table (formal council turns)."""
    if not cid:
        return
    with _lock:
        _sitting["spoken"][cid] = int(_sitting["spoken"].get(cid, 0)) + 1


def sitting_spoken():
    with _lock:
        return dict(_sitting["spoken"])


def formal_mode():
    """'council', 'court' or 'swearing' (a closed register reads 'council')."""
    return _formal.get("mode") or MODE_COUNCIL


def formal_is_court():
    """Is the live formal session the lord's moot?"""
    return bool(_formal["live"]) and formal_mode() == MODE_COURT


def formal_is_swearing():
    """Is the live formal session the swearing of fealty / a coronation?"""
    return bool(_formal["live"]) and formal_mode() == MODE_SWEARING


def formal_is_council():
    """Is the live formal session a council sitting? (Every council-only
    path gates on this, not on formal_live().)"""
    return bool(_formal["live"]) and formal_mode() == MODE_COUNCIL


def formal_judge():
    return _formal.get("judge_id")


def court_state():
    """The court sub-state, copied ({case_ids, idx, queue, called}) or None."""
    with _lock:
        c = _formal.get("court")
        if not c:
            return None
        return {"case_ids": list(c.get("case_ids") or ()),
                "idx": int(c.get("idx") or 0),
                "queue": [list(q) for q in (c.get("queue") or ())],
                "called": c.get("called") or ""}


def set_court(case_ids=None, idx=0, queue=(), called=""):
    """Write the court sub-state wholesale."""
    with _lock:
        _formal["court"] = {"case_ids": list(case_ids or ()),
                            "idx": int(idx or 0),
                            "queue": [(str(a), str(b)) for a, b in queue],
                            "called": called or ""}


def court_pop():
    """Pop the next (cid, role) off the called case's queue, or None."""
    with _lock:
        c = _formal.get("court")
        if not c or not c.get("queue"):
            return None
        return tuple(c["queue"].pop(0))


def court_push_front(item):
    """Put a popped (cid, role) back at the head of the queue — the court
    WAITS for a soul still on their way to the hall."""
    with _lock:
        c = _formal.get("court")
        if not c:
            return
        c.setdefault("queue", []).insert(0, (str(item[0]), str(item[1])))


def _copy_swear_item(item):
    if isinstance(item, dict):
        return dict(item)
    if isinstance(item, (list, tuple)):
        return list(item)
    return str(item)


def swearing_state():
    """The swearing sub-state, copied ({ev_id, queue}) or None."""
    with _lock:
        s = _formal.get("swearing")
        if not s:
            return None
        return {"ev_id": str(s.get("ev_id") or ""),
                "queue": [_copy_swear_item(q) for q in (s.get("queue") or ())]}


def set_swearing(ev_id="", queue=()):
    """Write the swearing sub-state wholesale."""
    with _lock:
        _formal["swearing"] = {
            "ev_id": str(ev_id or ""),
            "queue": [_copy_swear_item(q) for q in (queue or ())],
        }
        if ev_id and not _formal.get("ev_id"):
            _formal["ev_id"] = str(ev_id)


def swearing_pop():
    """Pop the next swearer off the queue, or None."""
    with _lock:
        s = _formal.get("swearing")
        if not s or not s.get("queue"):
            return None
        return _copy_swear_item(s["queue"].pop(0))


def swearing_push_front(item):
    """Put a popped swearer back at the head of the queue — the hall
    WAITS for a soul still on their way in."""
    with _lock:
        s = _formal.get("swearing")
        if not s:
            return
        s.setdefault("queue", []).insert(0, _copy_swear_item(item))


def set_mover(cid):
    """Who moved the motion on the floor. The division tells each voter, because
    'who is asking' is half of how a council answers anything."""
    with _lock:
        _formal["mover_id"] = cid or None


def formal_mover():
    return _formal.get("mover_id")


def formal_phase():
    """Where the sitting stands: matter / debate / dividing / counted /
    counted_pending / between_matters."""
    return _formal.get("phase") or PHASE_MATTER


def set_phase(phase):
    """Move the sitting on. Resets the in-phase turn count — every phase
    measures its own patience."""
    with _lock:
        _formal["phase"] = phase
        _formal["turns_in_phase"] = 0
    _floor_bids.clear()     # C5f review (Carbon): a new phase starts with nobody's hand up
    return phase


def note_turn():
    """One turn was spoken at this sitting. The chair's whole sense of timing
    rests on this counter and on the bids, both of which are free."""
    with _lock:
        _formal["turns_in_phase"] = int(_formal.get("turns_in_phase") or 0) + 1
        if (_formal.get("phase") or PHASE_MATTER) == PHASE_MATTER:
            _formal["turns_on_matter"] = int(_formal.get("turns_on_matter") or 0) + 1
        return _formal["turns_in_phase"]


def turns_in_phase():
    return int(_formal.get("turns_in_phase") or 0)


def turns_on_matter():
    """How many turns have been spoken on the current Matter in PHASE_MATTER."""
    return int(_formal.get("turns_on_matter") or 0)


def move_motion_turns():
    """How many consecutive turns `move_motion` has stood without a motion."""
    return int(_formal.get("move_motion_turns") or 0)


def note_move_motion_turn():
    """Record one turn in which `move_motion` stood unacted on the active Matter."""
    with _lock:
        if (_formal.get("phase") or PHASE_MATTER) == PHASE_MATTER:
            _formal["move_motion_turns"] = int(_formal.get("move_motion_turns") or 0) + 1
        return int(_formal.get("move_motion_turns") or 0)


def reset_move_motion_turns():
    with _lock:
        _formal["move_motion_turns"] = 0


def note_pullback_fired():
    """Mark that the chair delivered a pullback turn so pullback cools down
    cleanly without firing back-to-back."""
    with _lock:
        _formal["pullback_fired_turn"] = int(_formal.get("turns_on_matter") or 0)
        _formal["move_motion_turns"] = 0


def pullback_fired_turn():
    return int(_formal.get("pullback_fired_turn", -1))


def voting_open():
    """The ONE test for whether a vote may be recorded. Nothing else may ask.

    Rule 7e used to ask `is there a motion`, which is true for the whole of a
    debate — that is the bug this replaces.
    """
    return bool(_formal.get("live")) and formal_phase() == PHASE_DIVIDING


def put_motion(text, spec=None):
    """Put a motion on the floor, or clear it with a falsy value.

    A vote with nothing to vote ON is the failure mode this guards: the schema's
    `vote` key is live ONLY while this is set, so an ordinary debate never asks
    the model to declare for or against a question nobody put. Setting a NEW
    motion clears the previous division — you cannot carry votes from one
    question to the next.

    `spec` is the structured {kind, args} the question stands for (a fiscal
    matter's, or the lord's proposal); a motion put without one carries none,
    so a free question can never apply a previous motion's money.
    """
    t = str(text or "").strip()
    with _lock:
        _formal["motion"] = t
        _formal["motion_spec"] = dict(spec) if (t and spec) else None
        _formal["applied"] = False
        # Moving a motion is what turns loose talk about a MATTER into a debate
        # on a QUESTION. Clearing it drops the table back to the matter.
        _formal["phase"] = PHASE_DEBATE if t else PHASE_MATTER
        _formal["turns_in_phase"] = 0
        if t:
            _formal["motions_moved"] = int(_formal.get("motions_moved") or 0) + 1
            _formal["move_motion_turns"] = 0
            _formal["counted_pending"] = None
            # A new question: the last division is no longer the lord's to
            # overrule (see settle_motion / overrule_counted).
            _formal["last_counted"] = None
    return t


def withdraw_motion():
    """Step 3 -> Step 2: withdraw the standing motion back to discussion on
    the SAME active Matter without losing matter_line, matter_spec,
    matter_id, or turns_on_matter. Returns the withdrawn question text."""
    with _lock:
        old = str(_formal.get("motion") or "")
        _formal["motion"] = ""
        _formal["motion_spec"] = None
        _formal["applied"] = False
        _formal["counted_pending"] = None
        _formal["phase"] = PHASE_MATTER
        _formal["turns_in_phase"] = 0
        return old


def formal_motion():
    """The question before the table, or '' when none stands."""
    return _formal["motion"]


def formal_motion_spec():
    """The structured {kind, args} behind the question (kept after the count
    until the next question is put, so the settling route can read it), or None."""
    spec = _formal.get("motion_spec")
    return dict(spec) if spec else None


def formal_standing_spec():
    """The spec of what is BEFORE the table now: the pending division's during
    PHASE_COUNTED_PENDING, else the question's when one stands (None for a FREE
    question - it carries no structured motion, and must not borrow the opening
    matter's stakes, facts or card), else the matter's."""
    if _formal.get("phase") == PHASE_COUNTED_PENDING:
        cp = _formal.get("counted_pending")
        sp = cp.get("spec") if isinstance(cp, dict) else None
        return dict(sp) if isinstance(sp, dict) else None
    spec = (_formal.get("motion_spec") if _formal.get("motion")
            else _formal.get("matter_spec"))
    return dict(spec) if spec else None


def formal_applied():
    return bool(_formal.get("applied"))


def mark_applied():
    """The spec has been carried out: once, whoever carried it (the table, the
    lord's decree, or his overrule of the count)."""
    with _lock:
        _formal["applied"] = True
        lc = _formal.get("last_counted")
        if lc:
            lc["applied"] = True


def set_matter_spec(spec):
    """The sitting's fiscal matter motion, for the chair to put (None: the
    county's trouble). Cleared once a question on it has been counted."""
    with _lock:
        _formal["matter_spec"] = dict(spec) if spec else None


def formal_matter_spec():
    spec = _formal.get("matter_spec")
    return dict(spec) if spec else None


def record_decision(text):
    """Something was SETTLED at this table. Kept on the register so the running
    tally can state it as fact and the resolution can write it to the sitting —
    and so it survives the NpcParley -> PlayerParley handoff when the lord walks
    in on a meeting that has already decided something without him."""
    t = str(text or "").strip()
    if not t:
        return
    with _lock:
        if t not in _formal["decided"]:
            _formal["decided"].append(t)


# A motion's args may carry keys DERIVED from the graph at put time (a
# press_case's witnesses, court and sitting day - bug inbox 10-30): they are
# never part of what the motion IS. The same tuple as db.matters.
# DERIVED_ARG_KEYS (matters._canon strips them from the motion key); kept here
# so this module needs no db import under its lock.
DERIVED_ARG_KEYS = ("witnesses", "court", "sitting_day")


def _identity_args(args):
    return {k: v for k, v in dict(args or {}).items()
            if k not in DERIVED_ARG_KEYS}


def _identity_spec(spec):
    """`spec` with its args stripped of the derived keys (a copy)."""
    out = dict(spec or {})
    out["args"] = _identity_args(out.get("args"))
    return out


def note_motion_effect(spec, line):
    """What a carried motion's order DID (a press_case's court, day and
    summoned), held for settle_motion / mark_ratified to write onto the
    motion's OWN decided entry - never an entry of its own, which an overrule
    would leave behind and a docket seal of some other matter would drop into
    this sitting. Kept only when `spec` is the motion on the floor or pending
    ratification."""
    t = str(line or "").strip()
    if not t:
        return
    with _lock:
        cp = _formal.get("counted_pending")
        cp_spec = cp.get("spec") if isinstance(cp, dict) else None
        if same_spec(_formal.get("motion_spec"), spec) or same_spec(cp_spec, spec):
            _formal["motion_effect_line"] = (dict(spec), t)


def same_spec(a, b):
    """Are two specs the same motion? Kind, fiscal_key and args, the derived
    keys (witnesses, court, sitting day) ignored."""
    if not a or not b:
        return False
    return (a.get("kind") == b.get("kind")
            and (a.get("fiscal_key") or "") == (b.get("fiscal_key") or "")
            and _identity_args(a.get("args")) == _identity_args(b.get("args")))


def _note_matter_settled(mid):
    """Remember (caller holds _lock) that the matter `mid` was settled here."""
    mid = str(mid or "")
    if mid:
        ids = _formal.setdefault("settled_matter_ids", [])
        if mid not in ids:
            ids.append(mid)
            del ids[:-32]


def matter_settled(matter_id):
    """Has this sitting settled (counted, decreed, ratified) the matter with
    this id, by whatever motion? Free matters (id '') are never 'settled'."""
    mid = str(matter_id or "")
    return bool(mid) and mid in (_formal.get("settled_matter_ids") or ())


def defer_active_matter():
    """Council Defer (bug 20261121 'no defer button'): the matter on the floor
    leaves it WITHOUT being decided - the standing motion (if any) is withdrawn,
    nothing enters `decided` / `settled_specs`, and the chair stands at the
    between-matters step. Only the matter / debate phases may defer; any other
    phase answers None. -> {"matter_id", "line"} of what was put off."""
    with _lock:
        if (_formal.get("phase") or PHASE_MATTER) not in (PHASE_MATTER, PHASE_DEBATE):
            return None
        out = {"matter_id": str(_formal.get("matter_id") or ""),
               "line": str(_formal.get("matter_line") or "")}
        # bugs-1121 review (Neon #3 / Carbon #1): remember WHAT was put off for the
        # rest of the sitting, so a matter with no id (a free-standing baked one)
        # is not re-opened by the very next waiting-agenda read
        _dspec = _formal.get("matter_spec") or _formal.get("motion_spec")
        if isinstance(_dspec, dict) and _dspec.get("kind"):
            _formal.setdefault("deferred_specs", []).append(dict(_dspec))
        _formal["motion"] = ""
        _formal["motion_spec"] = None
        _formal["matter_line"] = ""
        _formal["matter_id"] = ""
        _formal["matter_spec"] = None
        _formal["applied"] = False
        _formal["counted_pending"] = None
        _formal["phase"] = PHASE_BETWEEN_MATTERS
        _formal["turns_in_phase"] = 0
        _formal["turns_on_matter"] = 0
        _formal["move_motion_turns"] = 0
        _formal["pullback_fired_turn"] = -1
        return out


def spec_deferred_here(spec):
    """Was a motion with this spec put off (council Defer) during THIS sitting?"""
    if not spec or not spec.get("kind"):
        return False
    with _lock:
        return any(same_spec(spec, x) for x in (_formal.get("deferred_specs") or ()))


def spec_settled(spec):
    """Has this sitting already settled (counted or decreed) a motion with
    this spec's kind and args? Identity ignores fiscal_key."""
    if not spec or not spec.get("kind"):
        return False
    kind, args = spec.get("kind"), _identity_args(spec.get("args"))
    return any(x.get("kind") == kind and _identity_args(x.get("args")) == args
               for x in _formal.get("settled_specs") or ())


def formal_decided():
    """What this sitting has settled so far, oldest first."""
    return list(_formal["decided"])


def copy_minutes_items(items):
    """A plain-JSON copy of a minutes record (see `minutes_items`); anything
    malformed is dropped."""
    out = []
    for it in items or ():
        if not isinstance(it, dict) or not it.get("motion"):
            continue
        votes = it.get("votes") if isinstance(it.get("votes"), dict) else {}
        out.append({"matter": str(it.get("matter") or ""),
                    "motion": str(it["motion"]),
                    "verdict": str(it.get("verdict") or ""),
                    "by_lord": bool(it.get("by_lord")),
                    "casting": str(it.get("casting") or ""),
                    "votes": {str(c): str(v) for c, v in votes.items()}})
    return out


def formal_minutes_items():
    """Every division this sitting ratified, overruled or decreed, oldest
    first, with who stood where (cids): what the rising minutes."""
    with _lock:
        return copy_minutes_items(_formal.get("minutes_items"))


def settle_motion(text, standing, by_decree=False, tally=None):
    """A DIVIDED QUESTION LEAVES THE FLOOR.

    Without this the motion stayed on the register after the hands came down,
    so rule 7e went on inviting every councillor to declare on a question the
    table had already answered — and the debate could re-argue a settled matter
    for the rest of the sitting. Clearing the motion is what makes a division
    final; the outcome goes to `decided`, which the running tally states as
    fact, so nothing is lost by taking it off the floor.

    A TIE IS NOT SETTLED and must not come here: an even table means the
    question stands and may be argued again (or ruled on).
    """
    t = str(text or "").strip()
    word = {"carried": "carried", "rejected": "rejected"}.get(
        str(standing).lower())
    if not t or not word:
        return
    with _lock:
        held = _formal.pop("motion_effect_line", None)
        eff = (held[1] if held and same_spec(held[0], _formal.get("motion_spec"))
               else "")
    record_decision(f"{t} — {word}" + (" by the lord's own word" if by_decree
                                       else "")
                    + (f" ({eff.rstrip('.')})" if eff and word == "carried"
                       else ""))
    with _lock:
        _formal["motion"] = ""
        done_spec = (dict(_formal["motion_spec"])
                     if _formal.get("motion_spec") else None)
        # The fiscal matter has been put and answered: it is not put twice.
        if done_spec and same_spec(done_spec, _formal.get("matter_spec")):
            _formal["matter_spec"] = None
        if done_spec:
            done_spec = _identity_spec(done_spec)
            # what this sitting has SETTLED, by identity: the dawn-baked matter
            # (read from the sitting's node, not the register) is not advised
            # on or put again once it has been answered here
            ss = _formal.setdefault("settled_specs", [])
            if done_spec not in ss:
                ss.append(done_spec)
                del ss[:-32]
        # THE LAST COUNT STAYS AVAILABLE TO THE LORD. A division is counted and
        # the motion leaves the floor, so /api/council/decree found an empty
        # motion and 409'd - its "overruled" branch was dead. The table's own
        # count is kept here; a decree by the lord is not itself a count to
        # overrule.
        if not by_decree:
            tl = tally or {}
            _formal["last_counted"] = {
                "motion": t, "verdict": word,
                "tally": {k: int(tl.get(k) or 0)
                          for k in ("for", "against", "abstain")},
                # What the lord's overrule would carry out, and whether the
                # table's own carrying already did.
                "spec": (dict(_formal["motion_spec"])
                         if _formal.get("motion_spec") else None),
                "applied": bool(_formal.get("applied"))}
        # THE QUESTION HAS LEFT THE FLOOR, AND ITS SPEC WITH IT (copied into
        # last_counted above, which is what the lord's overrule reads). Left
        # standing it was the stale fallback every reader reached for once the
        # next, FREE question was put: that question borrowed the old motion's
        # stakes, facts and matter card.
        _formal["motion_spec"] = None
        _formal["counted_pending"] = None
        # Counted, not back to `matter`: the chair has a result to read out and
        # a choice to make (put the next question, or rise). `matter` would say
        # the table is casting about for business, which it is not yet.
        _formal["phase"] = PHASE_COUNTED
        _formal["turns_in_phase"] = 0
        _formal["turns_on_matter"] = 0
        _formal["move_motion_turns"] = 0
        _formal["pullback_fired_turn"] = -1


def _copy_counted_pending(cp):
    if not isinstance(cp, dict):
        return None
    tl = cp.get("tally") or {}
    return {
        "question": str(cp.get("question") or cp.get("motion") or ""),
        "motion": str(cp.get("motion") or cp.get("question") or ""),
        "carried": bool(cp.get("carried")),
        "standing": "carried" if cp.get("carried") else "rejected",
        "tally": {k: int(tl.get(k) or 0) for k in ("for", "against", "abstain")},
        "votes": dict(cp.get("votes") or {}),
        "spec": dict(cp["spec"]) if isinstance(cp.get("spec"), dict) else None,
        "effect_line": str(cp.get("effect_line") or ""),
        "matter_id": str(cp.get("matter_id") or ""),
    }


def set_counted_pending(question, carried, tally, votes=None, spec=None,
                        effect_line="", matter_id=None):
    """Step 4: store a finished (non-tie) division result awaiting the lord's
    ratification ('Accept the vote' or 'Overrule') WITHOUT executing the
    irrevocable order yet. Transitions phase -> PHASE_COUNTED_PENDING."""
    q = str(question or "").strip()
    with _lock:
        use_spec = (dict(spec) if isinstance(spec, dict)
                    else (dict(_formal["motion_spec"])
                          if isinstance(_formal.get("motion_spec"), dict) else None))
        eff = str(effect_line or "").strip()
        if not eff:
            held = _formal.get("motion_effect_line")
            if held and same_spec(held[0], use_spec):
                eff = str(held[1] or "").strip()
        tl = tally or {}
        rec = {
            "question": q,
            "motion": q,
            "carried": bool(carried),
            "standing": "carried" if carried else "rejected",
            "tally": {k: int(tl.get(k) or 0) for k in ("for", "against", "abstain")},
            "votes": dict(votes or {}),
            "spec": use_spec,
            "effect_line": eff,
            "matter_id": str(matter_id if matter_id is not None
                             else (_formal.get("matter_id") or "")),
        }
        _formal["counted_pending"] = rec
        _formal["motion"] = ""
        _formal["motion_spec"] = None
        _formal["applied"] = False
        _formal["phase"] = PHASE_COUNTED_PENDING
        _formal["turns_in_phase"] = 0
        return _copy_counted_pending(rec)


def formal_counted_pending():
    """Copy of the Step 4 pending division awaiting ratification, or None."""
    with _lock:
        return _copy_counted_pending(_formal.get("counted_pending"))


def mark_ratified(accepted=True, *, carry=None, effect_line="",
                  by_decree=False, applied=None, votes=None, tally=None,
                  casting=""):
    """Step 4 -> Step 5 (or direct decree -> Step 5): ratify or overrule the
    pending division (or settle a standing motion/matter by direct decree),
    record the settled outcome, clear active matter state, and transition to
    PHASE_BETWEEN_MATTERS.

    `votes` / `tally`: the hands of a division counted on the floor (a tie the
    lord decides) - minuted with the outcome, where a decree over a standing
    motion used to minute no hands (OPEN_ITEMS tie-decree leftover). A
    counted_pending division keeps its own. `casting` = 'lord' when the
    outcome is his casting vote on an even table (user 12-02): minuted as
    that, never as his own word over the table."""
    with _lock:
        cp = _formal.get("counted_pending")
        held = _formal.pop("motion_effect_line", None)
        if isinstance(cp, dict):
            q = str(cp.get("question") or cp.get("motion") or "").strip()
            rec_carried = bool(cp.get("carried"))
            final_carry = (bool(carry) if carry is not None
                           else (rec_carried if accepted else (not rec_carried)))
            overruled = (not bool(accepted)) or (final_carry != rec_carried)
            done_spec = dict(cp["spec"]) if isinstance(cp.get("spec"), dict) else None
            tl = dict(cp.get("tally") or {})
            votes = dict(cp.get("votes") or {})
            eff = str(effect_line or cp.get("effect_line") or "").strip()
            mid = str(cp.get("matter_id") or _formal.get("matter_id") or "")
        else:
            q = str(_formal.get("motion") or _formal.get("matter_line") or "").strip()
            if not q:
                return None
            final_carry = bool(carry) if carry is not None else bool(accepted)
            overruled = False
            done_spec = (dict(_formal["motion_spec"])
                         if isinstance(_formal.get("motion_spec"), dict)
                         else (dict(_formal["matter_spec"])
                               if isinstance(_formal.get("matter_spec"), dict) else None))
            tl = dict(tally or {"for": 0, "against": 0, "abstain": 0})
            votes = dict(votes or {})
            eff = str(effect_line or "").strip()
            mid = str(_formal.get("matter_id") or "")
        if not eff and held and same_spec(held[0], done_spec):
            eff = str(held[1] or "").strip()
        word = "carried" if final_carry else "rejected"
        is_applied = bool(final_carry) if applied is None else bool(applied)
        by_lord = bool(overruled or by_decree) and not casting
        entry = (f"{q} — {word}"
                 + (" by the lord's own word" if by_lord else "")
                 + (f" on the lord's casting vote ({int(tl.get('for') or 0)}-"
                    f"{int(tl.get('against') or 0)})" if casting == "lord" else "")
                 + (f" ({eff.rstrip('.')})" if eff and word == "carried" else ""))
        if q and entry not in _formal["decided"]:
            _formal["decided"].append(entry)
        if q:
            _formal.setdefault("minutes_items", []).append({
                "matter": str(_formal.get("matter_line") or ""), "motion": q,
                "verdict": word, "by_lord": by_lord, "casting": str(casting or ""),
                "votes": {str(c): str(v) for c, v in votes.items()}})
        if done_spec and same_spec(done_spec, _formal.get("matter_spec")):
            _formal["matter_spec"] = None
        if done_spec:
            id_spec = _identity_spec(done_spec)
            ss = _formal.setdefault("settled_specs", [])
            if id_spec not in ss:
                ss.append(id_spec)
                del ss[:-32]
        # the MATTER is settled by its identity too (bug 20261120-222930): a
        # dawn-baked opening:feud answered by a different motion (dismiss_officer)
        # must not come back because its baked spec (reconcile_officers) differs
        _note_matter_settled(mid)
        for _lk in (mid, _formal.get("matter_line"), q):
            if _lk:
                _expressed_leans.pop(str(_lk), None)
        _formal["counted_pending"] = None
        _formal["last_counted"] = (
            {"motion": q, "verdict": word,
             "tally": {k: int(tl.get(k) or 0) for k in ("for", "against", "abstain")},
             "spec": dict(done_spec) if done_spec else None,
             "applied": is_applied}
            if isinstance(cp, dict) and not overruled else None
        )
        _formal["motion"] = ""
        _formal["motion_spec"] = None
        _formal["matter_line"] = ""
        _formal["matter_id"] = ""
        _formal["matter_spec"] = None
        _formal["applied"] = is_applied
        _formal["phase"] = PHASE_BETWEEN_MATTERS
        _formal["turns_in_phase"] = 0
        _formal["turns_on_matter"] = 0
        _formal["move_motion_turns"] = 0
        _formal["pullback_fired_turn"] = -1
        return {
            "question": q, "motion": q, "carried": final_carry,
            "standing": word, "overruled": overruled,
            "tally": {k: int(tl.get(k) or 0) for k in ("for", "against", "abstain")},
            "votes": votes, "spec": done_spec, "effect_line": eff,
            "matter_id": mid, "applied": is_applied,
            "phase": PHASE_BETWEEN_MATTERS,
        }


def set_matter_id(mid):
    """Store the docket matter_id of the active Matter before the table."""
    with _lock:
        _formal["matter_id"] = str(mid or "")


def formal_matter_id():
    return str(_formal.get("matter_id") or "")


# SOUNDINGS (bug 222804): what the lord's "sound out the table" drew from each
# councillor, a LIST per matter so sounding out twice appends. Keyed by the
# matter id, else the matter line, else "__free__". Cleared on begin_matter and
# when the sitting opens or closes (set_formal); never saved - it is the
# sitting's own talk, and the answers also live in session_history and MemoryNodes.
_soundings = {}
_expressed_leans = {}


def _sounding_key(free=False):
    # between matters (or in the legacy 'counted' phase) no matter is on the floor
    # even though the last one's id may linger: those soundings are free-standing.
    if free:
        return "__free__"
    return (str(_formal.get("matter_id") or "") or str(_formal.get("matter_line") or "")
            or str(_formal.get("motion") or "") or "__free__")


def sounding_is_free():
    """True when no matter is on the floor: between matters, or counted with no
    matter id / line lingering (a counted phase that still names its matter keys
    its soundings under that matter, so a division reads them back)."""
    with _lock:
        ph = _formal.get("phase")
        if ph == PHASE_BETWEEN_MATTERS:
            return True
        return bool(ph == PHASE_COUNTED and not _formal.get("matter_id")
                    and not _formal.get("matter_line"))


def _lean_key_unlocked(matter_id=None):
    return (str(matter_id).strip() if matter_id else
            ("" if _formal.get("phase") == PHASE_BETWEEN_MATTERS else _sounding_key()))


def set_expressed_lean(matter_id, cid, lean, why=""):
    ln = str(lean or "").strip().lower()
    if not cid or ln not in ("for", "against"):
        return False
    with _lock:
        k = _lean_key_unlocked(matter_id or None)
        if not k or k == "__free__":
            return False
        _expressed_leans.setdefault(k, {})[str(cid)] = {"lean": ln, "why": str(why or "").strip()[:200]}
        return True


def expressed_leans_for(matter_id=None):
    with _lock:
        k = _lean_key_unlocked(matter_id)
        return {c: dict(v) for c, v in (_expressed_leans.get(k) or {}).items()} if k and k != "__free__" else {}


def add_sounding(question, answers, free=False):
    """Append one sounding: `answers` = [{cid, name, line, lean?}]. Returns its key."""
    with _lock:
        k, rows = _sounding_key(free), []
        for a in answers or []:
            d = dict(a)
            ln = str(d.get("lean") or "").strip().lower()
            d["lean"] = ln if (not free and ln in ("for", "against")) else "unknown"
            rows.append(d)
            if not free and k != "__free__" and d.get("cid") and d.get("line") and not d.get("silent") and d["lean"] != "unknown":
                _expressed_leans.setdefault(k, {})[str(d["cid"])] = {"lean": d["lean"], "why": str(d["line"]).strip()[:200]}
        _soundings.setdefault(k, []).append({"question": str(question or ""), "answers": rows})
        return k


def add_vote_said(motion, cid, cast, why=""):
    """A division vote kept in the same per-matter store, so the soul's later
    poll tail carries what they said and how they voted earlier this sitting."""
    with _lock:
        k = _sounding_key()
        line = f"On \"{motion}\" you voted {cast}" + (f": {why}" if why else "")
        _soundings.setdefault(k, []).append(
            {"question": str(motion or ""), "answers": [], "votes": [{"cid": cid, "line": line}]})


def soundings_for_matter(free=False):
    """The soundings on the matter before the table, oldest first (copied)."""
    with _lock:
        return [dict(s) for s in _soundings.get(_sounding_key(free), [])]


def said_by(cid, free=False):
    """Every line this soul has given in soundings on the matter now before the table."""
    out = []
    for s in soundings_for_matter(free):
        for a in s.get("answers", []):
            if a.get("cid") == cid and a.get("line") and not a.get("silent"):
                out.append(f"Asked \"{s.get('question')}\", you said: {a['line']}")
        out.extend(v["line"] for v in s.get("votes", []) if v.get("cid") == cid)
    return out


# C5f: the latest bidding round's strengths {cid: bid}, for the chamber window's
# "wants the floor" mark. Noted by the bid routes, never saved, cleared with the sitting.
_floor_bids = {}


def note_floor_bids(bids, min_bid=0, last_speaker=None):
    """Keep the latest round: `bids` = {cid: {bid, raw_bid, ...}}. Only those who
    WANT the floor stay: a strength at or above `min_bid` (the settle floor), and
    never `last_speaker` (the soul who has just spoken). Empty `bids` clears."""
    with _lock:
        _floor_bids.clear()
        for cid, card in (bids or {}).items():
            c = card if isinstance(card, dict) else {}
            if last_speaker and str(cid) == str(last_speaker):
                continue
            try:
                # the CURRENT urge (bid: recognition, ladder, addressee floors
                # included) - the number the parley's urge list shows and the
                # settle floor reads; raw_bid hid a laddered claimant (inbox 11-26)
                v = int(c.get("bid", c.get("raw_bid", 0)) or 0)
            except (TypeError, ValueError):
                continue
            if v >= int(min_bid or 0):
                _floor_bids[str(cid)] = v


def floor_bids():
    """{cid: strength} of the latest round (copied; empty when none computed)."""
    with _lock:
        return dict(_floor_bids)


def begin_matter(matter_line, matter_spec=None, matter_id=""):
    """Step 5 -> Step 1/2: open a new active Matter on the council table and
    reset matter turn counters cleanly."""
    line = str(matter_line or "").strip()
    # bugs-1121 review (Neon #13 / Carbon #6): soundings are kept per matter for
    # the whole sitting (set_formal ends them) - a matter set aside and taken up
    # again still remembers what each councillor answered on it
    _floor_bids.clear()     # C5f review (Carbon): a new matter starts with nobody's hand up
    with _lock:
        _formal["matter_line"] = line
        _formal["matter_spec"] = dict(matter_spec) if isinstance(matter_spec, dict) else None
        _formal["matter_id"] = str(matter_id or "")
        _formal["motion"] = ""
        _formal["motion_spec"] = None
        _formal["counted_pending"] = None
        _formal["applied"] = False
        _formal["phase"] = PHASE_MATTER
        _formal["turns_in_phase"] = 0
        _formal["turns_on_matter"] = 0
        _formal["move_motion_turns"] = 0
        _formal["pullback_fired_turn"] = -1
    return line


def formal_seated():
    """The cids at the board this sitting — empty when no council sits."""
    return _formal["seated"]


def formal_room():
    """Where the council sits, or ''. The test for "has he walked in yet"."""
    return _formal["room_id"]


def recognize(cid):
    """The chair calls on someone by name. Spent after one bidding round.

    This is the other half of a mechanism that shipped with only one:
    select_speaker has always granted a recognized soul a floor-clearing bid,
    and NOTHING anywhere set the mark — so the chair could never actually
    recognize anyone, and at a ten-seat table the officers with a professional
    stake in the matter simply owned the floor. Same shape of bug as the
    `interrupt` flag the model was asked for every turn and that the engine
    threw away.
    """
    with _lock:
        _formal["recognized"] = cid or None


def formal_recognized():
    """Who the chair has called on, or None."""
    return _formal["recognized"]


def formal_live():
    """Is a council sitting right now?"""
    return bool(_formal["live"])


def formal_chair():
    """The cid holding the floor's authority, or None."""
    return _formal["chair_id"]


def formal_state():
    """The whole register, copied — for prompts, payloads and probes."""
    return dict(_formal)


def set_matter_line(text):
    """The agenda in words, for a sitting that has no EventNode to carry it."""
    with _lock:
        _formal["matter_line"] = str(text or "")


def formal_matter_line():
    return _formal.get("matter_line") or ""


# True while the lord excused himself and is STILL STANDING in the hall.
# Module state, not in the register (its keys are saved/restored; this is a
# moment's fact - a reload finds him wherever he stands and the ordinary
# rules apply).
_excused_in_hall = [False]


def set_excused(minute, in_hall=False):
    """Stamp the minute the lord stopped being at the board (None: he is back).
    `in_hall`: he excused himself but still stands in the board's room, so the
    room does not count him at the board until he rejoins."""
    with _lock:
        was = _formal.get("excused_at") is not None
        _formal["excused_at"] = None if minute is None else int(minute)
        _excused_in_hall[0] = bool(in_hall) and minute is not None
        if minute is None:
            # he has come to the board: a sitting opened without him is now
            # one he attended (bug inbox 10-21 eve)
            _formal["absentia"] = False
    # BACK AT THE BOARD (bug inbox 10-21): the table's own driver hands the
    # sitting back - a beat in flight is dropped, hands half raised come down,
    # and what was said while he was away joins his transcript.
    if was and minute is None:
        try:
            from db import council_absent as _ca_rj
            _ca_rj.on_rejoin()
        except Exception as exc:
            print(f"[council] the table's driver was not stood down: {exc}")


def excused_in_hall():
    return bool(_excused_in_hall[0]) and _formal.get("excused_at") is not None


def rejoin_board():
    """The lord takes his seat again (the 'Rejoin the sitting' button, or any
    talk he opens with the table): the excusal ends."""
    if _excused_in_hall[0] or _formal.get("excused_at") is not None:
        set_excused(None)


def formal_excused_at():
    return _formal.get("excused_at")


def set_absentia(flag=True):
    """Mark the live sitting as one the lord never came to (bug inbox 10-21
    eve: council_session.sit_without_lord opens it live without him)."""
    with _lock:
        if _formal.get("live"):
            _formal["absentia"] = bool(flag)


def formal_absentia():
    """Did this live sitting open without the lord, and has he not come since?"""
    return bool(_formal.get("live")) and bool(_formal.get("absentia"))


def formal_last_counted():
    """The last division the table counted ({motion, verdict, tally}), or None."""
    lc = _formal.get("last_counted")
    return dict(lc) if lc else None


def overrule_counted(standing):
    """THE LORD'S WORD OVER A COUNTED DIVISION.

    The count stands in the minutes exactly as it fell (the transcript and the
    votes are untouched); what changes is what the sitting has SETTLED. The
    table's own line for the motion is taken off `decided` and the lord's
    ruling is written in its place, named as his - so the running tally, the
    resolution's counsel and every councillor's SETTLED ALREADY line read his
    word and not a verdict he has set aside. One-shot: the division is spent.
    Returns the spent {motion, verdict, tally} or None when nothing was counted.
    """
    word = {"carried": "carried", "rejected": "rejected"}.get(
        str(standing).lower())
    with _lock:
        lc = _formal.get("last_counted")
        if not lc or not word:
            return None
        t = lc["motion"]
        prefix = f"{t} — "
        _formal["decided"] = [d for d in _formal["decided"]
                              if not str(d).startswith(prefix)]
        _formal["decided"].append(f"{t} — {word} by the lord's own word")
        for it in reversed(_formal.get("minutes_items") or []):
            if it.get("motion") == t:
                it["verdict"], it["by_lord"] = word, True
                break
        _formal["last_counted"] = None
        _formal["phase"] = PHASE_COUNTED
        _formal["turns_in_phase"] = 0
        return dict(lc)


# How a division taken without the lord ends its line on `decided`: the
# rising's account tells these apart from what the table truly SETTLED.
ADVICE_TAIL = "and puts it to the lord"


def advise_motion(text, verdict, tally=None, spec=None):
    """A QUESTION THE TABLE DIVIDED ON WITHOUT THE LORD LEAVES THE FLOOR AS
    ADVICE (bug inbox 10-21: "they make a decision, but present it to me to be
    approved"). The shape of settle_motion - the motion and its spec leave the
    floor, the spec is SETTLED for this sitting so it is not put twice - but
    nothing about it is a decision: `decided` names it the table's advice to
    the lord, a tie is said plainly, and there is NO last_counted (a division
    taken in his absence is sealed or refused from the docket, never overruled
    from the floor, where his word would have carried it out at once).
    `verdict` is 'carried' / 'rejected' / 'tied'."""
    t = str(text or "").strip()
    word = {"carried": "carried", "rejected": "rejected",
            "tied": "even"}.get(str(verdict).lower())
    if not t or not word:
        return
    tl = tally or {}
    record_decision(f"{t} — the table {'was ' if word == 'even' else ''}{word}"
                    f" ({int(tl.get('for') or 0)} for, "
                    f"{int(tl.get('against') or 0)} against), {ADVICE_TAIL}")
    with _lock:
        cp = _formal.get("counted_pending")
        done_spec = (dict(spec) if isinstance(spec, dict)
                     else (dict(_formal["motion_spec"])
                           if _formal.get("motion_spec")
                           else (dict(cp["spec"])
                                 if isinstance(cp, dict) and isinstance(cp.get("spec"), dict)
                                 else None)))
        _formal["motion"] = ""
        if done_spec and same_spec(done_spec, _formal.get("matter_spec")):
            _formal["matter_spec"] = None
        if done_spec:
            done_spec = _identity_spec(done_spec)
            ss = _formal.setdefault("settled_specs", [])
            if done_spec not in ss:
                ss.append(done_spec)
                del ss[:-32]
        _note_matter_settled(_formal.get("matter_id"))   # advised in his absence: settled here
        _formal["motion_spec"] = None
        _formal["last_counted"] = None
        _formal["counted_pending"] = None
        _formal["phase"] = PHASE_COUNTED
        _formal["turns_in_phase"] = 0
        _formal["turns_on_matter"] = 0
        _formal["move_motion_turns"] = 0
        _formal["pullback_fired_turn"] = -1


def absent_cursor(create=False):
    """The absent sitting's cursor on the register (the LIVE dict, mutated in
    place by db/council_absent under the pump lock), or None. `create` makes
    an empty one on a live council register."""
    with _lock:
        cur = _formal.get("absent")
        if cur is None and create and _formal.get("live") \
                and (_formal.get("mode") or MODE_COUNCIL) == MODE_COUNCIL:
            cur = _formal["absent"] = {}
        return cur


# The keys a saved register may carry back (db/scene_company). A key not named
# here is never restored, whatever an old or damaged save holds.
_RESTORE_KEYS = ("chair_id", "ev_id", "ends_abs", "recognized", "motion",
                 "room_id", "phase", "turns_in_phase", "motions_moved",
                 "turns_on_matter", "move_motion_turns", "pullback_fired_turn",
                 "mover_id", "matter_line", "matter_id", "excused_at", "mode",
                 "judge_id", "motion_spec", "matter_spec", "applied",
                 "absentia", "minutes_items", "started_abs")


def formal_snapshot():
    """The live register as plain JSON (the frozenset becomes a sorted list),
    or None when no council sits. What db/scene_company saves."""
    with _lock:
        if not _formal["live"]:
            return None
        out = {k: _formal.get(k) for k in _RESTORE_KEYS}
        out["live"] = True
        out["seated"] = sorted(_formal["seated"] or ())
        out["decided"] = list(_formal["decided"])
        out["minutes_items"] = copy_minutes_items(_formal.get("minutes_items"))
        out["settled_specs"] = [dict(x) for x in _formal.get("settled_specs") or ()]
        out["settled_matter_ids"] = list(_formal.get("settled_matter_ids") or ())
        lc = _formal.get("last_counted")
        out["last_counted"] = dict(lc) if lc else None
        cp = _formal.get("counted_pending")
        try:
            out["counted_pending"] = (json.loads(json.dumps(_copy_counted_pending(cp)))
                                      if cp else None)
        except (TypeError, ValueError):
            out["counted_pending"] = None
        # the absent sitting's cursor rides as plain JSON (a deep copy)
        ab = _formal.get("absent")
        try:
            out["absent"] = json.loads(json.dumps(ab)) if ab else None
        except (TypeError, ValueError):
            out["absent"] = None
        ct = _formal.get("court")
        out["court"] = ({"case_ids": list(ct.get("case_ids") or ()),
                         "idx": int(ct.get("idx") or 0),
                         "queue": [list(q) for q in (ct.get("queue") or ())],
                         "called": ct.get("called") or ""} if ct else None)
        sw = _formal.get("swearing")
        out["swearing"] = ({"ev_id": str(sw.get("ev_id") or ""),
                            "queue": [_copy_swear_item(q)
                                      for q in (sw.get("queue") or ())]}
                           if sw else None)
        return out


def restore_formal(d):
    """Put a saved register back (reload mid-sitting). A missing or malformed
    record restores nothing and answers False; an unknown key is ignored and
    an unknown phase falls back to `matter`. Returns True when it took."""
    if not isinstance(d, dict) or not d.get("live"):
        return False
    try:
        with _lock:
            _excused_in_hall[0] = False     # a moment's fact: never restored
            _formal.update({
                "live": True,
                "chair_id": d.get("chair_id") or None,
                "ev_id": str(d.get("ev_id") or ""),
                "ends_abs": int(d.get("ends_abs") or 0),
                "recognized": d.get("recognized") or None,
                "seated": frozenset(str(c) for c in (d.get("seated") or ())),
                "decided": [str(x) for x in (d.get("decided") or ())],
                "minutes_items": copy_minutes_items(d.get("minutes_items")),
                "settled_specs": [dict(x) for x in (d.get("settled_specs") or ())
                                  if isinstance(x, dict)],
                "settled_matter_ids": [str(x) for x in (d.get("settled_matter_ids") or ())],
                "motion": str(d.get("motion") or ""),
                "room_id": str(d.get("room_id") or ""),
                "phase": (d.get("phase") if d.get("phase") in _VALID_PHASES
                          else PHASE_MATTER),
                "turns_in_phase": int(d.get("turns_in_phase") or 0),
                "motions_moved": int(d.get("motions_moved") or 0),
                "turns_on_matter": int(d.get("turns_on_matter") or 0),
                "move_motion_turns": int(d.get("move_motion_turns") or 0),
                "pullback_fired_turn": int(d.get("pullback_fired_turn", -1)),
                "mover_id": d.get("mover_id") or None,
                "matter_line": str(d.get("matter_line") or ""),
                "matter_id": str(d.get("matter_id") or ""),
                "motion_spec": (dict(d["motion_spec"])
                                if isinstance(d.get("motion_spec"), dict) else None),
                "matter_spec": (dict(d["matter_spec"])
                                if isinstance(d.get("matter_spec"), dict) else None),
                "applied": bool(d.get("applied")),
                "excused_at": (None if d.get("excused_at") is None
                               else int(d["excused_at"])),
                "started_abs": (int(d["started_abs"]) if isinstance(
                    d.get("started_abs"), (int, float)) else None),
                "absentia": bool(d.get("absentia")),
                "last_counted": None,
                "counted_pending": (_copy_counted_pending(d.get("counted_pending"))
                                    if isinstance(d.get("counted_pending"), dict) else None),
                "mode": (d.get("mode") if d.get("mode") in (
                    MODE_COUNCIL, MODE_COURT, MODE_SWEARING) else MODE_COUNCIL),
                "judge_id": d.get("judge_id") or None,
                "court": None,
                "swearing": None,
                # the absent sitting's cursor: restored as saved, validated by
                # its own reader (db/council_absent) when it next steps
                "absent": (json.loads(json.dumps(d["absent"]))
                           if isinstance(d.get("absent"), dict) else None),
            })
            ct = d.get("court")
            if isinstance(ct, dict):
                _formal["court"] = {
                    "case_ids": [str(c) for c in (ct.get("case_ids") or ())],
                    "idx": int(ct.get("idx") or 0),
                    "queue": [(str(q[0]), str(q[1]))
                              for q in (ct.get("queue") or ())
                              if isinstance(q, (list, tuple)) and len(q) == 2],
                    "called": str(ct.get("called") or "")}
            sw = d.get("swearing")
            if isinstance(sw, dict):
                _formal["swearing"] = {
                    "ev_id": str(sw.get("ev_id") or ""),
                    "queue": [_copy_swear_item(q)
                              for q in (sw.get("queue") or ())
                              if q is not None]}
            lc = d.get("last_counted")
            if isinstance(lc, dict) and lc.get("motion"):
                tl = lc.get("tally") or {}
                _formal["last_counted"] = {
                    "motion": str(lc["motion"]),
                    "verdict": str(lc.get("verdict") or ""),
                    "tally": {k: int(tl.get(k) or 0)
                              for k in ("for", "against", "abstain")},
                    "spec": (dict(lc["spec"])
                             if isinstance(lc.get("spec"), dict) else None),
                    "applied": bool(lc.get("applied"))}
        return True
    except Exception:
        return False
