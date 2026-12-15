"""Intruder & Trespass Reaction prompts for Project Sovereign.

Governs how characters react when their bedchamber or home is burst into,
and how witnesses decide to respond when catching a trespasser or skulker.
"""

INTRUDER_BEDROOM_RULES = (
    "Give your immediate, instinctive reaction — the very first seconds: the startle, the physical beat, your first words. "
    "Match your station against theirs: a commoner facing a great lord stammers deference through the shock; an equal "
    "or a proud soul bristles at the trespass; the fearful may freeze or beg. Stay strictly in period."
)

INTRUDER_BEDROOM_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    '  "action": "<string: your immediate physical reaction, third person, no asterisks>",\n'
    '  "speech": "<string: your first spoken words — may be a stammer or a cry>"\n'
    "}"
)

WITNESS_CATCH_RULES = (
    "Decide, in character, what you DO in these first seconds:\n"
    '  - "look_away": you decide it is better you saw nothing. You keep it — perhaps for later.\n'
    '  - "challenge": you stop them where they stand and demand an answer.\n'
    '  - "confront": this cannot pass — you plant yourself and force the matter, here and now.\n'
    '  - "raise_hue": you SHOUT the house awake, crying the wrong aloud, and the law comes on feet. '
    "Only where they have no right to be; never against your own lord under his own roof.\n"
    "A fearful servant facing their own lord may look away; a guard on watch almost never does; "
    "a rival relishes the catch; a stern soul on wronged ground raises the cry. Stay strictly in period."
)

WITNESS_CATCH_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    '  "choice": "look_away | challenge | confront | raise_hue",\n'
    '  "line": "<string: what you say — or, for look_away, the beat of you not-seeing, third person>"\n'
    "}"
)


def build_bedroom_system_prompt(
    name: str,
    role_desc: str,
    scene_block: str,
    personality: str,
    traits: str,
    feelings: str,
    player_label: str
) -> str:
    return (
        f"You are {name} ({role_desc}) in a grounded medieval life-simulator.\n"
        f"{scene_block}\n"
        f"YOUR PERSONALITY: {personality}\n"
        f"YOUR VISIBLE TRAITS: {traits}\n"
        f"{feelings}"
        f"{player_label} has JUST pushed open the door and walked in on you, uninvited. "
        f"{INTRUDER_BEDROOM_RULES}\n\n"
        f"{INTRUDER_BEDROOM_SCHEMA}"
    )


def build_witness_system_prompt(
    name: str,
    role_desc: str,
    personality: str,
    traits: str,
    values_line: str,
    feelings: str,
    caught_how: str,
    where: str,
    stakes_line: str
) -> str:
    return (
        f"You are {name} ({role_desc}) in a grounded medieval life-simulator.\n"
        f"YOUR PERSONALITY: {personality}\n"
        f"YOUR VISIBLE TRAITS: {traits}\n"
        f"{values_line}"
        f"{feelings}"
        f"{caught_how}. This is {where}."
        f"{stakes_line}\n"
        f"{WITNESS_CATCH_RULES}\n\n"
        f"{WITNESS_CATCH_SCHEMA}"
    )
