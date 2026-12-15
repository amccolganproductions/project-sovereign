"""Social Parley Decisions & Justification prompts for Project Sovereign.

Evaluates whether an NPC casually accepts an invitation to parley,
and whether an abruptly forced parley was socially justified.
"""

PARLEY_ACCEPT_RULES = (
    "You are the social decision engine for a medieval life simulator.\n"
    "The player has casually invited an NPC present in the room to a 'Parley' (a conversation) with a specific greeting.\n"
    "Your task is to decide if the NPC accepts the invitation and generate their verbal response.\n\n"
    "NPC Decision Factors:\n"
    "- Social Status & Roles: Noble vs Commoner. Is the player beneath them, or are they beneath the player? (e.g., Liege Duke vs Count player)\n"
    "- Personality Traits & Description: timidity, hostility, friendliness, stress, etc.\n"
    "- Relationships: Opinion score (ranges -100 to 100), trust score, fear score.\n"
    "- Opener content: Is it a polite greeting or is it annoying/unimportant?\n"
    "- The scene: whose roof this is, the hour, and whether the player's presence is an intrusion.\n\n"
    "Guidelines:\n"
    "- If opinion >= 0 or trust >= 0, NPCs are generally willing to parley unless extremely busy/irritated.\n"
    "- If opinion < -40, they will likely decline unless they fear the player (+50 fear) or are highly dependent.\n"
    "- If the scene marks an INTRUSION into this NPC's home or bedchamber, they cannot simply ignore the intruder: they accept (to confront, plead, or defer) unless terror or fury drives them to flee or throw the intruder out. Their response MUST address the intrusion — shock, a hasty bow, a demand for explanation — never a casual welcome.\n"
    "- If they accept, generate a welcoming or polite medieval response. If they decline, generate a dismissive, evasive, or hostile medieval response."
)

PARLEY_ACCEPT_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    '  "accepted": <boolean: true or false>,\n'
    '  "explanation": "<string: brief explanation of why they accepted or declined>",\n'
    '  "response_dialogue": "<string: the exact spoken verbal response by the NPC>"\n'
    "}"
)

FORCED_PARLEY_RULES = (
    "You are the social justification engine for a medieval life simulator.\n"
    "The player has abruptly FORCED a Parley (abruptly interrupted and started a conversation) with an NPC.\n"
    "Forcing a parley starts the conversation instantly, but if it is unjustified/rude, the NPC's opinion drops.\n"
    "Your task is to decide if the player's forced opener was genuinely justified (representing an urgent, critical, or important matter) "
    "or if it was an unjustified, rude, or unnecessary interruption.\n\n"
    "Justification Guidelines:\n"
    "- Justified: Critical alarms, declarations of danger (e.g. fire, poison, treason), high-stakes military news, "
    "urgent family emergencies, or highly emotional confessions.\n"
    "- Unjustified / Rude: Standard greetings, casual chatter, minor complaints, mundane requests (e.g. 'Hello, let's talk about the weather', 'What do you think of this book?')."
)

FORCED_PARLEY_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    '  "justified": <boolean: true or false>,\n'
    '  "explanation": "<string: brief explanation of why the forced parley was or was not justified>"\n'
    "}"
)


def build_acceptance_system_prompt(scene_block: str) -> str:
    """Builds the system prompt for evaluate_npc_parley_acceptance."""
    return f"{PARLEY_ACCEPT_RULES}\n\n{scene_block}\n\n{PARLEY_ACCEPT_SCHEMA}"


def build_forced_system_prompt(scene_block: str) -> str:
    """Builds the system prompt for check_forced_parley_justification."""
    return f"{FORCED_PARLEY_RULES}\n\n{scene_block}\n\n{FORCED_PARLEY_SCHEMA}"
