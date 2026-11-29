"""Deterministic query classification → retrieval strategy.

Rules are explicit so the chosen strategy can be shown to the user and evaluated."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

INTENT_RULES: list[tuple[str, re.Pattern]] = [
    ("callers", re.compile(r"\b(what|who|which)\b.*\b(calls?|invokes?|uses?|depends on|references?)\b|\bcallers? of\b|\bwhere is .* (called|used)\b", re.I)),
    ("impact", re.compile(r"\b(what (would|will|could) break|impact|if i (change|modify|remove|delete|rename)|affected by|blast radius)\b", re.I)),
    ("flow", re.compile(r"\b(what happens when|trace|flow|lifecycle|walk me through|step by step|sequence|end[- ]to[- ]end|journey)\b", re.I)),
    ("callees", re.compile(r"\bwhat does .* (call|invoke)\b|\bcallees?\b|\bdownstream\b", re.I)),
    ("bug", re.compile(r"\b(error|exception|traceback|stack ?trace|bug|crash|fails?|failing|broken|why (does|is|do)n?'?t?|unexpected)\b", re.I)),
    ("dependencies", re.compile(r"\b(dependenc(y|ies)|imports?|depends|coupling|third[- ]party|packages?|libraries)\b", re.I)),
    ("architecture", re.compile(r"\b(architecture|structure|organi[sz]ed|overview|high[- ]level|explain (the|this) (entire )?(project|repo|codebase|application|app)|modules?|layers?)\b", re.I)),
    ("api", re.compile(r"\b(endpoints?|routes?|api|rest|http|handlers?|controllers?)\b", re.I)),
    ("database", re.compile(r"\b(database|db|tables?|models?|schema|queries|query|orm|sql|persist|migrations?)\b", re.I)),
    ("auth", re.compile(r"\b(auth\w*|login|logout|sign[- ]?in|password|token|jwt|session|permission|role|oauth)\b", re.I)),
    ("compare", re.compile(r"\b(compare|difference between|vs\.?|versus)\b", re.I)),
    ("locate", re.compile(r"\b(where|which file|find|locate|implemented|defined|declared)\b", re.I)),
    ("explain", re.compile(r"\b(explain|what does|what is|how does|describe|purpose of)\b", re.I)),
]

IDENT = re.compile(r"`([^`]+)`|\b([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+)\b|\b([a-z]+(?:[A-Z][a-z0-9]*)+)\b|\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)\b|\b([a-z0-9]+(?:_[a-z0-9]+)+)\b|\b([A-Za-z_]\w*)\(\)")


@dataclass
class Strategy:
    intent: str
    secondary: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)  # vector / keyword / graph
    graph_direction: str = "both"
    graph_edges: list[str] = field(default_factory=list)
    graph_depth: int = 1
    node_kinds: list[str] = field(default_factory=list)  # kinds to boost
    rationale: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


PLANS: dict[str, dict] = {
    "callers": dict(weights={"vector": 0.6, "keyword": 1.0, "graph": 1.6}, graph_direction="in",
                    graph_edges=["CALLS", "HANDLES", "TESTS", "REFERENCES", "IMPORTS"], graph_depth=2,
                    rationale="Relationship question → exact symbol lookup + reverse graph traversal"),
    "callees": dict(weights={"vector": 0.6, "keyword": 1.0, "graph": 1.6}, graph_direction="out",
                    graph_edges=["CALLS", "READS_FROM", "WRITES_TO", "USES"], graph_depth=2,
                    rationale="Downstream question → forward call-graph traversal"),
    "impact": dict(weights={"vector": 0.5, "keyword": 1.0, "graph": 1.8}, graph_direction="in",
                   graph_edges=["CALLS", "IMPORTS", "EXTENDS", "IMPLEMENTS", "HANDLES", "TESTS", "REFERENCES"], graph_depth=3,
                   rationale="Change impact → transitive dependents via graph"),
    "flow": dict(weights={"vector": 1.0, "keyword": 0.8, "graph": 1.5}, graph_direction="out",
                 graph_edges=["HANDLES", "CALLS", "READS_FROM", "WRITES_TO", "REFERENCES", "USES"], graph_depth=3,
                 node_kinds=["ApiEndpoint", "Function", "Method"],
                 rationale="Execution flow → multi-hop forward traversal seeded by semantic matches"),
    "bug": dict(weights={"vector": 1.0, "keyword": 1.2, "graph": 1.0}, graph_direction="both",
                graph_edges=["CALLS", "TESTS"], graph_depth=1,
                rationale="Investigation → keyword (error strings) + semantic + immediate call neighbourhood"),
    "dependencies": dict(weights={"vector": 0.6, "keyword": 1.0, "graph": 1.5}, graph_direction="both",
                         graph_edges=["IMPORTS", "DEPENDS_ON", "USES"], graph_depth=1,
                         rationale="Dependency question → import graph"),
    "architecture": dict(weights={"vector": 1.2, "keyword": 0.6, "graph": 1.0}, graph_direction="out",
                         graph_edges=["DEFINES", "EXPOSES", "DEPENDS_ON"], graph_depth=1,
                         node_kinds=["File", "Module", "ApiEndpoint", "Class"],
                         rationale="Architecture overview → semantic module summaries + module graph"),
    "api": dict(weights={"vector": 1.0, "keyword": 1.0, "graph": 1.3}, graph_direction="both",
                graph_edges=["EXPOSES", "HANDLES", "REFERENCES", "CALLS"], graph_depth=1, node_kinds=["ApiEndpoint"],
                rationale="API question → endpoints and their handlers from the graph"),
    "database": dict(weights={"vector": 1.0, "keyword": 1.0, "graph": 1.3}, graph_direction="both",
                     graph_edges=["READS_FROM", "WRITES_TO", "USES", "DEFINES"], graph_depth=1,
                     node_kinds=["DatabaseModel", "DatabaseTable"],
                     rationale="Database question → models/tables and their readers/writers"),
    "auth": dict(weights={"vector": 1.0, "keyword": 1.2, "graph": 1.2}, graph_direction="both",
                 graph_edges=["CALLS", "HANDLES"], graph_depth=1,
                 rationale="Authentication → keyword + semantic + graph neighbourhood of auth symbols"),
    "compare": dict(weights={"vector": 1.0, "keyword": 1.2, "graph": 0.8}, graph_direction="both",
                    graph_edges=["CALLS"], graph_depth=1, rationale="Comparison → retrieve both named implementations"),
    "locate": dict(weights={"vector": 1.0, "keyword": 1.3, "graph": 0.8}, graph_direction="both",
                   graph_edges=["DEFINES", "CALLS"], graph_depth=1, rationale="Location → keyword + semantic"),
    "explain": dict(weights={"vector": 1.0, "keyword": 1.0, "graph": 1.0}, graph_direction="both",
                    graph_edges=["CALLS", "DEFINES"], graph_depth=1, rationale="Explanation → hybrid with 1-hop context"),
    "general": dict(weights={"vector": 1.0, "keyword": 1.0, "graph": 0.8}, graph_direction="both",
                    graph_edges=["CALLS"], graph_depth=1, rationale="General question → hybrid search"),
}


def extract_entities(question: str) -> list[str]:
    found: list[str] = []
    for m in IDENT.finditer(question):
        tok = next(g for g in m.groups() if g)
        tok = tok.strip().rstrip("()")
        if tok and tok not in found:
            found.append(tok)
    return found


def classify(question: str, known_symbol=None) -> Strategy:
    """``known_symbol(name) -> bool`` lets the classifier keep only identifiers that exist."""
    hits = [intent for intent, rx in INTENT_RULES if rx.search(question)]
    primary = hits[0] if hits else "general"
    entities = extract_entities(question)
    if known_symbol is not None:
        words = re.findall(r"[A-Za-z_][\w]*", question)
        extra = [w for w in words if len(w) > 3 and w.lower() not in {"what", "where", "which", "does", "this", "that", "with", "from", "when", "happens", "explain", "function", "class", "method", "file"} and known_symbol(w)]
        entities = [e for e in entities if known_symbol(e) or known_symbol(e.split(".")[-1])] + [w for w in extra if w not in entities]
    plan = PLANS[primary]
    strat = Strategy(intent=primary, secondary=hits[1:4], entities=entities[:8], **{k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)) for k, v in plan.items()})
    if not entities and primary in {"callers", "callees", "impact"}:
        strat.rationale += " (no known symbol named — falling back to semantic seeds)"
        strat.weights["vector"] = 1.0
    return strat
