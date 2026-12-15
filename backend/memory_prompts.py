"""Subjective Character Memory prompts for Project Sovereign.

Generates first-person, biased, subjective character memories and evaluations
of witnessed parley conversations.
"""

MEMORY_STATIC_RULES = (
    "You are the subjective mind of a medieval character who just experienced a conversation.\n\n"
    "INSTRUCTIONS:\n"
    "Write a subjective, first-person summary (using 'I', 'me', 'my', 'we', 'us') of what happened, how you felt about it, and what you think it means.\n"
    "Be honest, direct, and plain. Keep the tone grounded, real, and medieval. Write as this ordinary person would actually remember it — no literary flourish, no metaphors or similes, no 'it was not X but Y', no modern phrasing. Just what happened, how it sat with you, and what you make of it.\n"
    "Evaluate the scene's importance to you (1 to 10) and emotional resonance (1 to 10)."
)

MEMORY_STATIC_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    '  "summary": "<string: subjective first-person recollection>",\n'
    '  "importance": <int: 1 to 10>,\n'
    '  "emotional_resonance": <int: 1 to 10>\n'
    "}"
)


def build_system_prompt(
    rel_desc: str,
    name: str,
    role_str: str,
    traits_str: str,
    val_str: str,
    short_str: str,
    never_would_str: str,
    goals_str: str,
    secret_str: str,
    wound_str: str,
    public_face_str: str,
    private_face_str: str,
    loc_name: str,
    mood_str: str,
    stress_val: int,
    part_block: str,
) -> str:
    """Builds the full subjective memory system prompt."""
    return (
        f"{MEMORY_STATIC_RULES}\n\n"
        f"{MEMORY_STATIC_SCHEMA}\n\n"
        f"PUBLIC FAITH & RELIGION: {rel_desc}\n\n"
        "SOUL PROFILE:\n"
        f"- Name: {name}\n"
        f"- Station & Role: {role_str}\n"
        f"- Traits: {traits_str}\n"
        f"- Values & Moral Code: {val_str} | Shortfalls (Shame): {short_str} | Would Never: {never_would_str}\n"
        f"- Goals & Desires: {goals_str}\n"
        f"- Secret & Vulnerabilities: {secret_str} | The Old Hurt: {wound_str}\n"
        f"- Your Public Face (as others see you): {public_face_str} | Your Private Face (alone, or with the deeply trusted): {private_face_str}\n\n"
        "VOLATILE INNER STATE:\n"
        f"- Location: {loc_name}\n"
        f"- Current Mood: {mood_str} | Stress: {stress_val}\n\n"
        "OTHER PARTICIPANTS & YOUR RELATIONSHIPS WITH THEM:\n"
        f"{part_block}"
    )
