"""Deterministic extractor for per-session constraints (diet, allergens, budget, ETA)."""

import re

from app.safety import SessionLimits
from app.services.catalog import DIET_RANK

KNOWN_ALLERGENS = ("peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish")
ALLERGEN_SYNONYMS = {
    "peanuts": "peanut",
    "peanut": "peanut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree_nut": "tree_nut",
    "cashew": "tree_nut",
    "almond": "tree_nut",
    "nuts": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
}


def extract_session_limits(text: str, existing: dict | None = None) -> SessionLimits:
    """Merge constraints stated in the user's message; rules can only tighten."""
    low = text.lower()
    prev = existing or {}

    diet = prev.get("diet")
    detected_diet: str | None = None
    if re.search(r"\bjain\b", low):
        detected_diet = "jain"
    elif re.search(r"\b(vegetarian|pure veg|veg only|i am veg|i'm veg|veg)\b", low) and "nonveg" not in low and "non-veg" not in low:
        detected_diet = "veg"
    elif re.search(r"\beggetarian\b", low):
        detected_diet = "eggetarian"
    if detected_diet:
        if diet is None or DIET_RANK[detected_diet] > DIET_RANK.get(diet, -1):
            diet = detected_diet

    allergens = set(prev.get("allergens") or [])
    for phrase, canonical in ALLERGEN_SYNONYMS.items():
        pat = rf"\b(no|without|allergic to|allergy to|avoid|free of|exclude)\s+(?:any\s+)?{re.escape(phrase)}\b"
        pat_suffix = rf"\b{re.escape(phrase)}[\s-]+free\b"
        if re.search(pat, low) or re.search(pat_suffix, low):
            allergens.add(canonical)

    max_total = prev.get("max_total")
    m_price = re.search(r"(?:under|below|less than|max(?:imum)?|budget(?: of)?|<=?)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b", low)
    if m_price:
        val = int(m_price.group(1))
        max_total = val if max_total is None else min(max_total, val)

    max_eta = prev.get("max_eta")
    m_eta = re.search(r"(?:in|within|under|less than)\s*(\d{1,3})\s*(?:min|mins|minutes)\b", low)
    if m_eta:
        val = int(m_eta.group(1))
        max_eta = val if max_eta is None else min(max_eta, val)

    return SessionLimits(
        diet=diet,
        allergens=tuple(sorted(allergens)),
        max_total=max_total,
        max_eta=max_eta,
    )


def limits_to_dict(limits: SessionLimits) -> dict:
    return {
        "diet": limits.diet,
        "allergens": list(limits.allergens),
        "max_total": limits.max_total,
        "max_eta": limits.max_eta,
    }
