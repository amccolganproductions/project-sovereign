"""What another soul's mood looks like from across the room (calm-tide, user 11-26).

A mood is a SIGHT: the wisp already shows it to the player, so the souls in the
room see it too. Calm and neutral show nothing; the plain word for every other
canonical mood. Synonyms resolve to their canonical family first.

PROMPT TEXT (Opus). Builders read `sight(mood)`; never reword here.
"""

SIGHTS = {
    "happy": "looking pleased",
    "jovial": "in high good humour",
    "angry": "looking angry",
    "afraid": "looking frightened",
    "sad": "looking downcast",
    "shy": "looking bashful",
    "proud": "bearing themselves proudly",
    "disgust": "looking disgusted",
    "flirty": "lingering warmly",
    "uneasy": "looking uneasy",
    "ashamed": "looking ashamed",
}

_FAMILY = {
    "content": "happy", "glad": "happy", "joyful": "happy",
    "merry": "jovial", "jolly": "jovial", "mirthful": "jovial",
    "fear": "afraid", "fearful": "afraid", "anxious": "afraid", "nervous": "uneasy",
    "sorrowful": "sad", "bashful": "shy", "disgusted": "disgust", "amorous": "flirty",
}


def sight(mood):
    """The visible look of `mood`, or "" for calm/neutral/unknown/None."""
    m = str(mood or "").strip().lower()
    return SIGHTS.get(_FAMILY.get(m, m), "")
