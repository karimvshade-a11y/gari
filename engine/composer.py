"""GARI context composer (design §6) — the token budget gatekeeper.

Hard cap ~3,000 tokens of context (approximated at 4 chars/token).
Priority: (1) graph facts, (2) signatures, (3) code bodies of <=3 symbols.
Every prompt asserts: facts are TRUE, computed by static analysis;
do not speculate beyond them.
"""
from __future__ import annotations
import json

CONTEXT_CHAR_BUDGET = 12_000   # ~3k tokens
SYSTEM = ("You are GARI, an expert software architect embedded in an offline "
          "code-intelligence workspace. The FACTS below were computed by "
          "deterministic static analysis and are TRUE. Never invent files, "
          "symbols, or relationships not present in the facts. NEVER write "
          "illustrative or example code snippets or import statements: you may "
          "only quote code lines that appear verbatim in the FACTS. If the "
          "facts are insufficient, say exactly which file or symbol you would "
          "need. Be concise and concrete; reference real paths and line "
          "numbers. Finish within the token budget: prefer fewer, complete "
          "points over many truncated ones.")

_TASK = {
    "WHO_CALLS":   "Summarize who calls this symbol and in what context. Group by file.",
    "WHAT_IMPORTS": "Summarize what depends on this module and why that matters.",
    "WHERE_IS":    "State where the symbol is defined and briefly what it is.",
    "WHAT_IS":     "Explain what this symbol does, its role in the module, and how its neighbors use it.",
    "IMPACT":      "Explain the blast radius of changing this module: which files break first, "
                   "which are downstream, and what to test.",
    "FLOW_EXPLAIN": "Explain this flow end to end following the import chain in order. "
                    "Start with a one-paragraph plain-language analogy (a building, a relay race, "
                    "a restaurant - pick what fits), then map each analogy element to the real files.",
    "ARCH_REVIEW": "Give an architectural review based strictly on these metrics: what is healthy, "
                   "what is risky, and the single highest-leverage fix. Maximum 5 short sections; "
                   "no code blocks; cite files by path only.",
    "FREEFORM":    "Answer the developer's question using only the facts provided.",
}

_CYCLE_TASK = ("Explain why this circular dependency loop occurs based on the import "
               "statements shown, then suggest a concrete refactoring to break it "
               "(extract a shared interface, invert the dependency, or introduce a "
               "third module). Name the new file you would create.")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n…[truncated by context budget]"


def compose(strategy: str, question: str, facts: dict, receipt: str) -> tuple[str, str]:
    """Returns (system, prompt) within budget."""
    body_budget = CONTEXT_CHAR_BUDGET
    # bodies are the biggest items: clip them first
    facts = dict(facts)
    if "body" in facts:
        facts["body"] = _clip(facts.get("body", ""), 4000)
    fact_json = _clip(json.dumps(facts, indent=1), body_budget)
    task = _TASK.get(strategy, _TASK["FREEFORM"])
    prompt = (f"DEVELOPER QUESTION:\n{question.strip()}\n\n"
              f"RETRIEVAL METHOD: {receipt}\n\n"
              f"FACTS (static analysis, ground truth):\n{fact_json}\n\n"
              f"TASK: {task}")
    return SYSTEM, prompt


def compose_cycle(cycle: list[str], import_lines: dict[str, list[str]]) -> tuple[str, str]:
    loop = " -> ".join(cycle)
    blocks = "\n\n".join(f"// {f}\n" + "\n".join(lines)
                         for f, lines in import_lines.items())
    prompt = (f"NetworkX detected a circular dependency loop:\n{loop}\n\n"
              f"Relevant import statements (extracted by Tree-sitter):\n{blocks}\n\n"
              f"TASK: {_CYCLE_TASK}")
    return SYSTEM, _clip(prompt, CONTEXT_CHAR_BUDGET)
