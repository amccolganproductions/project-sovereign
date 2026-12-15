"""The words a door puts in a soul's prompt (doors epic, 2026-09-28).

One home for every sentence the dialogue model reads about a knock or a door
between speakers, so the plumbing (door_answer, the parley builder) never
composes prompt text of its own. House law for this file: each line says
what the soul can and cannot perceive and leaves the speech entirely to
them — never a sample of what anyone might say (the model parrots samples).

The knocker is unknown by design (user 2026-09-28): whoever answers does not
know who is at the door, so nothing here may hint at rank, name or regard
until a voice has been heard.
"""

# ---------------------------------------------------------------------------
# The knock: the answerer's one decision.
# ---------------------------------------------------------------------------

KNOCK_DECISION_SYSTEM = (
    "You decide what one person does when a knock sounds at the door of the "
    "room they are in. You are given who they are, where they are, the hour, "
    "and what they are doing. They do not know who is knocking: nothing about "
    "the knock tells them the knocker's name, rank or purpose, so their "
    "feelings about any particular person play no part.\n"
    "Choose exactly one:\n"
    "- open: they go to the door and open it to whoever is there.\n"
    "- through_door: they answer from their side without opening it.\n"
    "- silent: they make no answer and let whoever it is go away.\n"
    "Weigh their place and their moment. A servant whose work is the door, "
    "or who waits on the household, ordinarily answers it. Someone woken from "
    "sleep, someone at private or secret business, someone hiding, or someone "
    "who has no wish to be found may answer without opening, or keep silent. "
    "At night a household that has barred its doors is slower to open them "
    "than by day.\n"
    "Reply with the JSON object only."
)


def knock_decision_user(*, who, room_name, hour_words, doing, woken,
                        barred, can_open, barred_far=False):
    """The answerer's situation, as facts. `who` is their own short
    description (name, calling, age) as the rest of the prompt names them;
    `doing` is what they are about, already worded by the caller's usual
    activity/pose helpers, or None."""
    lines = [
        f"You are {who}.",
        f"You are in {room_name}. It is {hour_words}.",
    ]
    if woken:
        lines.append("You were asleep; the knock has woken you.")
    elif doing:
        lines.append(f"You are {doing}.")
    if barred:
        lines.append("The door is barred on your side.")
    if barred_far:
        lines.append("The door is barred from the other side; you cannot "
                     "open it, only answer through it or keep silent.")
    elif not can_open:
        lines.append("The door is locked and you have no key to it; you "
                     "cannot open it, only answer through it or keep silent.")
    lines.append("There is a knock at the door. You do not know who is "
                 "knocking.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# A parley across a door: THE DOOR clause, beside THE LIGHT in THE MOMENT.
# ---------------------------------------------------------------------------

def door_clause(*, room_name, door_open, heard_them, know_voice, answered_knock):
    """For the soul on the far side of a door from the one they talk with.

    door_open    — the door stands open between them (sight passes).
    heard_them   — the other has spoken at least once in this exchange.
    know_voice   — the soul recognises that voice (has met them). Only read
                   when the door is shut and heard_them is True.
    answered_knock — this exchange began with a knock at this soul's door.
    """
    if door_open:
        if answered_knock:
            return (f"THE DOOR — you opened the door of {room_name} to a "
                    "knock and stand at the threshold; whoever knocked is "
                    "before you in the doorway, in plain sight. Neither of "
                    "you has crossed it.\n")
        return (f"THE DOOR — you speak across the open door of {room_name}, "
                "each of you on your own side of the threshold.\n")
    parts = [f"THE DOOR — you are speaking through the closed door of "
             f"{room_name}. You cannot see the one on the other side and they "
             "cannot see you; only voices pass through the wood. Nothing can "
             "be handed, shown or touched through it — for that the door "
             "would have to be opened."]
    if not heard_them:
        parts.append("Someone knocked, and you do not yet know who it is; "
                     "you have not heard their voice." if answered_knock
                     else "You have not yet heard their voice, and do not "
                          "know who it is.")
    elif not know_voice:
        parts.append("You do not know the voice. Until they give a name, "
                     "they are a stranger to you.")
    return " ".join(parts) + "\n"


# The narration the player reads when nobody answers. The same words whether
# the room is empty or someone inside chose silence (user 2026-09-28): the
# player must not be able to tell the two apart.
NO_ANSWER_NARRATION = "You knock. No one answers."
