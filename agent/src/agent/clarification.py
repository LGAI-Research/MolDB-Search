"""Rendering of a clarification request.

When a question is ambiguous and the model emits {"clarify": {"question": ..., "options": [...]}}
instead of guessing, send() ends that turn and puts the question back to the user in the format
below. The user's next send() is the answer, and the conversation continues.

Keeping clarify structured lets a UI render the options rather than only the prose.
"""

from __future__ import annotations


def format_clarify(clarify: dict) -> str:
    q = str(clarify.get("question", "")).strip()
    opts = clarify.get("options") or []
    lines = [f"❓ {q}" if q else "❓ Please tell me a bit more."]
    for i, o in enumerate(opts, 1):
        lines.append(f"  {i}. {o}")
    if opts:
        lines.append("(Let me know the number or details you want.)")
    return "\n".join(lines)
