"""Clean site text before an AI agent reads it.

This removes characters that a person cannot see but a model can read. It cannot
remove hostile instructions in plain words, so the output is also marked as untrusted.
"""

import unicodedata

MAX_TEXT = 20_000
_KEEP = {"\n", "\t", "\u200c", "\u200d"}  # the last two are necessary for some scripts and emoji


def text(value: object) -> str:
    out = []
    for ch in str(value if value is not None else ""):
        if ch in _KEEP:
            out.append(ch)
        elif unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs") or 0xE0100 <= ord(ch) <= 0xE01EF:
            continue
        else:
            out.append(ch)
        if len(out) >= MAX_TEXT:
            return "".join(out) + " [cut]"
    return "".join(out)


def tree(value):
    """Clean every string in a JSON-like value."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {k: tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [tree(v) for v in value]
    return value
