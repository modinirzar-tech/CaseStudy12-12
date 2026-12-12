"""Deterministic, explainable model router. Policy lives in configs/router.yaml; every decision logs rule id + features."""
import re
from dataclasses import dataclass
from .config import load_yaml

STEP_RE = re.compile(r"(?:^|\s)\d\.\s")
RISK_RE = re.compile(r"factory reset|reset to factory|\bre-?flash|\bflash(ing)? (the )?(bios|firmware)|firmware update|update (the )?(firmware|bios)|bios update|\bwipe\b|\berase|\bformat\b|engineering unlock|unlock mode", re.I)
RISK_TEXT_RE = re.compile(r"erases all|cannot be undone|unbootable|corrupt the firmware|requires L2 recovery", re.I)


@dataclass
class Decision:
    rule: str
    route: str          # cheap | strong | none
    reason: str
    features: dict


def features(query: str, hits, flags: dict, confidence: str, spend: float, policy: dict, internal_in_ctx: bool, injection_in_ctx: bool):
    docs = {h.chunk["document_id"] for h in hits}
    top = hits[0].chunk["text"] if hits else ""
    steps = len(STEP_RE.findall(" " + top))
    risk = bool(RISK_RE.search(query)) or bool(hits and RISK_TEXT_RE.search(top))
    return {
        "n_hits": len(hits), "n_docs": len(docs), "n_steps_top": steps, "confidence": confidence,
        "conflict": bool(flags.get("conflict")), "version_assumed": bool(flags.get("version_assumed")),
        "internal_doc": internal_in_ctx, "injection_flag": injection_in_ctx, "risk": risk,
        "session_spend": round(spend, 4), "cost_cap": policy["session_cost_cap_usd"],
        "multi_step_query": bool(re.search(r"\b(steps?|walk me through|procedure|how (do|to|can))\b", query, re.I)),
    }


def decide(f: dict, abstain: bool, policy: dict | None = None, force: str | None = None) -> Decision:
    policy = policy or load_yaml("router.yaml")
    cx = policy["complexity"]
    if force in ("cheap", "strong"):
        return Decision("FORCED", force, "operator forced route (demo control)", f)
    conds = {
        "abstain": abstain,
        "high_risk": f["conflict"] or f["injection_flag"] or f["internal_doc"] or f["risk"],
        "over_budget": f["session_spend"] >= f["cost_cap"],
        "complex": (f["n_steps_top"] >= cx["multi_step_min_steps"] and f["multi_step_query"]) or f["n_docs"] >= cx["multi_source_min_docs"],
        "low_confidence": f["confidence"] == "Low" or f["version_assumed"],
        "default": True,
    }
    for r in policy["rules"]:
        if conds[r["when"]]:
            return Decision(r["id"], r["route"], r["reason"], f)
    return Decision("R4", "cheap", "default", f)


def chain_for(route: str):
    """Fallback order: selected model, then a DIFFERENT provider, then the remaining tier."""
    return {"cheap": ["cheap", "xprov", "strong"], "strong": ["strong", "xprov", "cheap"]}[route]
