"""Single-pass slot filler for lifted prompt templates (prompt editor v2).

`fill(template, **slots)` replaces `{name}` only for the names passed, in ONE
pass, so a slot VALUE that itself contains "{other}" is never re-filled and
literal JSON braces in the prose are untouched. Never use str.format on a
template: a literal brace pair in prompt text would crash it.
"""
import re

_SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def fill(template, **slots):
    def _sub(m):
        k = m.group(1)
        return str(slots[k]) if k in slots else m.group(0)
    return _SLOT.sub(_sub, template)
