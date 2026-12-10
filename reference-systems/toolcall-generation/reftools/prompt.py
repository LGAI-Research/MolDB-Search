"""Build the tool-calling configuration's system prompt by removing the agentic parts.

This configuration must differ from the agent in one way only: it can call tools, but it has
no correction loop. The tool specifications, the tool usage rules and the database knowledge
stay identical, because equal information is a fixed condition of the comparison.

So the prompt is not written separately. The agent's own builder is called and named pieces
are removed from its output. If a piece to be removed is no longer present, this fails
immediately rather than passing silently -- a silent pass would mean the premise "the
agentic parts were removed" no longer matched what was sent to the model.

Removed: instructions that teach the correction the harness used to perform; instructions
that refer to machinery this configuration does not have; strategy that teaches the order in
which to do things, since that judgement is what the experiment measures.

Kept: tool specifications, tool usage, database knowledge; answer-format rules, which grading
depends on; honesty rules (do not fabricate, state any condition that was not applied).

Each entry below carries a short label saying what that removal takes out; the label is used
in the error raised when the target can no longer be found.
"""

from __future__ import annotations

import sys
from pathlib import Path

# The agent's prompt builder lives in the agent package at <root>/agent, the same place the
# sibling modules of this configuration read their catalogues from.
AGENT_ROOT = Path(__file__).resolve().parents[3] / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from src.agent.prompt import build_system_prompt as _agent_build_system_prompt  # noqa: E402

_HEADING_OLD = '## Self-correction rules (important)'
_HEADING_NEW = '## Reporting rules (important)'

# (heading to cut from, heading to cut to or None for end of document, label)
_DROP_SECTIONS = [
    ('## Clarify rules',
     '## Final-answer rules',
     'clarify is never parsed in this configuration, so the rule described machinery that does not exist'),
]

# (heading, heading to cut to or None, replacement text, label)
# The reasoning-channel section is replaced rather than dropped, because the original
# demonstrates the tool-call format twice: once here and once under the tool-use rules. The
# replacement is the original demonstration with the `thought` requirement taken out.
_REPLACE_SECTIONS = [
    ('## Reasoning channel (required)',
     None,
     '## Action format\n- Everything else stays the same: still output that ONE JSON object and no text outside it:\n  {"tool_use": {"name": "<tool_name>", "input": { ... }}}\n- Every argument goes INSIDE "input". Filled in, a call looks like this - note that the filter list sits under "input", not beside "name":\n  {"tool_use": {"name": "search_molecules", "input": {"property_filters": [{"property": "dk", "op": "ge", "value": 12}]}}}\n  Elsewhere in these rules a condition is written on its own as property_filters=[...] so the condition itself stays readable; that shorthand is the VALUE of a key inside "input", never a key of "tool_use". A call whose arguments sit beside "name" arrives with no conditions at all.\n',
     'keeps the action-format demonstration, drops the `thought` requirement'),
]

# A key that appears only inside one bullet; the whole '- ' bullet holding it is removed.
# Matching on a key rather than the full bullet text keeps this robust to edits elsewhere.
_DROP_BULLETS = [
    ("An 'alternative' field is neither a status nor an instruction",
     'explains the `alternative` key, which the tool registry strips from every result here'),
    ("If a tool_result has a '_directive' field",
     'tells the model to follow `_directive` first; nothing here sends that field'),
    ('What to do next is carried by a different field',
     "the `_directive` bullet under 'Reading a tool result'; the other three bullets stay because they are still true here"),
    ('first fix the condition yourself',
     'fix the condition yourself and retry: the correction doctrine itself'),
    ('do not repeat the same call with the same condition',
     'retry strategy: do not repeat the same call'),
    ('Do NOT take the threshold from the data',
     'do not take the threshold from the data: reasoning doctrine unrelated to the tools'),
    ('do not finalize your answer right after resolve_molecule_name',
     'confirm against the database after resolving a name: teaches the order of a sequence'),
]

# (text to find, replacement, label) -- removes a clause without dropping the whole bullet.
_REWORD = [
    (' If the name is not recognized, the result tells you the closest known names so you can retry.',
     '',
     'removes the retry prompt on an unrecognised group name; this fork does not send candidates'),
    (' If you are reasonably confident you know the substance from your own knowledge, use it as a working candidate and still confirm it exists in the database via lookup_molecule/search_molecules before answering.',
     '',
     'removes the recovery strategy of guessing from own knowledge and confirming with another tool'),
    ('\\nFor hand-made SMARTS, verifying intent with verify_smarts is recommended.',
     '',
     'removes the recommendation to self-verify a hand-written SMARTS'),
    (' and gives your final answer an unambiguous number to be checked against',
     '',
     'removes the claim that the harness checks the final answer'),
    (' When looking up by CAS number, if lookup_molecule(cas=) returns not_found (not in DB), pass that CAS into resolve_molecule_name to obtain the structure (SMILES) (CACTUS also resolves CAS). Then continue editing/searching with that structure.',
     '',
     'removes the recovery path when a CAS lookup fails'),
    (' (grounding is verified)',
     '',
     'removes the claim that grounding is verified'),
    (" If a property's support/unit/distribution is uncertain, check with get_property_info.",
     '',
     'removes the prompt to self-check an uncertain property'),
    ('- If auto-correction still does not solve it, honestly explain the results and limits (do not fabricate results).',
     '- Explain the results and their limits honestly (do not fabricate results).',
     'drops the mention of auto-correction, keeps the honesty rule'),
    ('- If results is 0, or timeout/unsupported, tell the reason and an alternative (relax conditions, etc.).',
     '- If results is 0, or timeout/unsupported, tell the user the reason.',
     'drops the instruction to relax conditions, keeps reporting the reason'),
    (' (even after retrying with an alternative name/spelling)',
     '',
     'drops the retry-with-another-spelling clause, keeps the ban on fabricating'),
    (" If you send a qualitative op with no value, no threshold is invented for you -- the result reports that property's actual range among your other candidates and asks you to decide; supply a number then.",
     '',
     'removes the promise of an ask-back on a qualitative condition; this fork raises an error instead'),
    (' (A size-bias warning in the tool result is different -- act on that.)',
     '',
     'removes acting on a size-bias warning; this configuration has no warnings channel'),
    (' The exact SMILES is filled into the table for you, matched on id (you need not write it), so there is no chance of it being truncated or wrong from transcription.',
     '',
     'removes the promise that SMILES are filled into the answer table'),
    ('The SMILES column is appended for you using that id. Without an id column, no SMILES is appended. ',
     '',
     'removes the same promise from the table rules, keeps the requirement of an id column'),
    (" When the name matched nothing, the result also carries a 'hint' naming the closest known properties - use it to fix the name and ask again before concluding the property is absent.",
     '',
     "removes the 'hint' on an unmatched property name; this configuration never receives it"),
    (" - a name that matched nothing counts as this too, and the result then carries a 'hint' naming the closest known properties.",
     ' - a name that matched nothing counts as this too.',
     'same as above, for aggregate_molecules'),
    (' Values are predictions (with caveat).',
     ' Values are predictions.',
     'removes the caveat reference, keeps the fact that values are predictions'),
    (' \'qualitative_pending\': a \\"low\\"/\\"high\\" condition arrived without a number, so NOTHING was filtered on that condition.',
     ' A \\"low\\"/\\"high\\" condition sent without a number is rejected outright: the result is an \'error\' field and no \'status\'. Always pass a number in \'value\'.',
     'replaces a status this configuration cannot produce with what actually happens'),
]


def _drop_bullet(p: str, key: str, label: str) -> str:
    i = p.find(key)
    if i < 0:
        raise RuntimeError(f"[prompt fork] bullet not found: {label}")
    start = p.rfind("\n- ", 0, i)
    if start < 0:
        raise RuntimeError(f"[prompt fork] start of bullet not found: {label}")
    nxt_b, nxt_h = p.find("\n- ", i), p.find("\n## ", i)
    cands = [x for x in (nxt_b, nxt_h) if x >= 0]
    end = min(cands) if cands else len(p)
    return p[:start] + p[end:]


def build_system_prompt(specs, cot: bool = False) -> str:
    """Return the agent's system prompt with the agentic parts removed.

    Raises RuntimeError if anything that should be removed is no longer in the source prompt,
    so the two configurations cannot drift apart unnoticed.
    """
    p = _agent_build_system_prompt(specs, cot=cot)
    for old, new, label in _REWORD:
        if old not in p:
            raise RuntimeError(f"[prompt fork] text to replace not found: {label}")
        p = p.replace(old, new, 1)
    for start, end, label in _DROP_SECTIONS:
        i = p.find(start)
        if i < 0:
            raise RuntimeError(f"[prompt fork] section not found: {label}")
        j = p.find(end, i + 1) if end else len(p)
        if j < 0:
            raise RuntimeError(f"[prompt fork] end of section not found: {label}")
        p = p[:i] + p[j:]
    for start, end, repl, label in _REPLACE_SECTIONS:
        i = p.find(start)
        if i < 0:
            raise RuntimeError(f"[prompt fork] section to replace not found: {label}")
        j = p.find(end, i + 1) if end else len(p)
        if j < 0:
            raise RuntimeError(f"[prompt fork] end of section not found: {label}")
        p = p[:i] + repl + p[j:]
    for key, label in _DROP_BULLETS:
        p = _drop_bullet(p, key, label)
    if _HEADING_OLD not in p:
        raise RuntimeError("[prompt fork] section heading not found")
    return p.replace(_HEADING_OLD, _HEADING_NEW, 1)


__all__ = ["build_system_prompt"]
