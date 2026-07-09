"""GARI intent router (design §6).

Tier 1 — regex fast-path, zero LLM latency, targets ~70% of queries.
         Patterns match on a lowercased copy, but targets are extracted
         from the ORIGINAL string: TypeScript symbols are case-sensitive
         (useAuth != useauth).
Tier 2 — Qwen 7B single-word classification (max_tokens=5), only when
         Tier 1 misses. Falls back to FREEFORM if the LLM is offline.
"""
from __future__ import annotations
import re
from typing import NamedTuple, Optional


class IntentMatch(NamedTuple):
    strategy: str
    target: str | None
    tier: int


# Patterns are written against the lowercased query; each has one capture
# group whose SPAN is used to slice the original query (case preserved).
_TIER1: list[tuple[str, str]] = [
    ("WHO_CALLS",    r"(?:who\s+calls|find\s+callers?\s+of|what\s+calls|callers?\s+of)\s+([\w$.]+)"),
    ("WHAT_IMPORTS", r"(?:what\s+imports|who\s+imports|who\s+depends\s+on|what\s+depends\s+on)\s+([\w$@/.\-]+)"),
    ("WHERE_IS",     r"(?:where\s+is|find\s+definition\s+of|locate|where'?s|find)\s+([\w$.]+)\s*(?:defined|declared)?\s*\??$"),
    ("WHAT_IS",      r"(?:what\s+is|what\s+does|explain\s+the\s+symbol)\s+([\w$.]+?)\s*(?:do|for)?\s*\??$"),
    ("IMPACT",       r"(?:impact\s+of\s+(?:changing|editing|modifying)?|what\s+breaks\s+if\s+i\s+(?:change|edit|modify|delete))\s+([\w$@/.\-]+)"),
]

_TIER1_NO_TARGET: list[tuple[str, str]] = [
    ("FLOW_EXPLAIN", r"(?:explain|how\s+does|walk\s+me\s+through|trace)\b.*\b(?:flow|pipeline|process|lifecycle|end\s*to\s*end|works?)\b"),
    ("ARCH_REVIEW", r"\b(cycles?|circular|unused|dead\s+code|dead\s+exports?|health|coupling|architecture\s+(?:review|report|score)|god\s+modules?)\b"),
]

_STRIP = re.compile(r"[\s?!.]+$")

VALID_INTENTS = {"WHO_CALLS", "WHAT_IS", "WHERE_IS", "WHAT_IMPORTS",
                 "FLOW_EXPLAIN", "ARCH_REVIEW", "IMPACT", "FREEFORM"}


def match_tier1(query: str) -> Optional[IntentMatch]:
    original = query.strip()
    low = original.lower()
    for strategy, pattern in _TIER1:
        m = re.search(pattern, low)
        if m:
            start, end = m.span(1)
            target = _STRIP.sub("", original[start:end])   # case-preserving slice
            if target:
                return IntentMatch(strategy, target, tier=1)
    for strategy, pattern in _TIER1_NO_TARGET:
        if re.search(pattern, low):
            return IntentMatch(strategy, None, tier=1)
    return None


_CLASSIFY_PROMPT = """Classify the developer question into exactly one word from:
WHO_CALLS WHAT_IS WHERE_IS WHAT_IMPORTS FLOW_EXPLAIN ARCH_REVIEW IMPACT FREEFORM

FLOW_EXPLAIN = asks how a feature/flow works end to end.
ARCH_REVIEW = asks about overall structure, health, smells.
IMPACT = asks what breaks if something changes.

Question: {q}
Answer (one word):"""


def route(query: str, llm=None) -> IntentMatch:
    hit = match_tier1(query)
    if hit:
        return hit
    if llm is not None and llm.available():
        word = llm.complete(_CLASSIFY_PROMPT.format(q=query.strip()),
                            max_tokens=5, temperature=0).strip().upper()
        word = re.sub(r"[^A-Z_]", "", word)
        if word in VALID_INTENTS:
            return IntentMatch(word, None, tier=2)
    return IntentMatch("FREEFORM", None, tier=2)
