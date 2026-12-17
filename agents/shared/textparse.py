"""Deterministic parsers used by agents when the model is unavailable, and to validate model output."""
from __future__ import annotations

import re
from datetime import date, timedelta

DEPARTMENT_KEYWORDS = {
    "Dermatology": ["skin", "derma", "rash", "acne", "itch", "eczema", "hair", "nail", "mole"],
    "Cardiology": ["heart", "cardio", "palpitation", "blood pressure", "bp ", "hypertension", "chest discomfort"],
    "Orthopaedics": ["bone", "ortho", "joint", "knee", "back pain", "fracture", "sprain", "shoulder", "hip", "sports injury"],
    "ENT": ["ear", "nose", "throat", "ent", "sinus", "hearing", "tonsil"],
    "Neurology": ["neuro", "headache", "migraine", "dizz", "numb", "brain", "nerve"],
    "Paediatrics": ["child", "kid", "baby", "paediatric", "pediatric", "son ", "daughter", "infant"],
    "General Medicine": ["general", "gp", "family doctor", "fever", "cold", "cough", "stomach", "fatigue", "tired", "diabetes", "physician", "check-up",
                         "checkup", "vomit", "diarrh", "weakness"],
}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def detect_department(text: str) -> str | None:
    """Keyword match at word starts, so 'frequent' does not match ENT and 'heart' wins over 'ear'."""
    t = f" {text.lower()} "
    for dept, words in DEPARTMENT_KEYWORDS.items():
        if any(re.search(r"\b" + re.escape(w.strip()), t) for w in words):
            return dept
    return None


def parse_date(text: str, today: date | None = None) -> date | None:
    today = today or date.today()
    t = text.lower()
    if "day after tomorrow" in t:
        return today + timedelta(days=2)
    if "tomorrow" in t or "tmrw" in t:
        return today + timedelta(days=1)
    if "today" in t:
        return today
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m:
        y = int(m[3]) if m[3] else today.year
        y = y + 2000 if y < 100 else y
        try:
            d = date(y, int(m[2]), int(m[1]))
            return d if d >= today else date(y + 1, d.month, d.day)
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")[a-z]*\b", t)
    if m:
        try:
            d = date(today.year, _MONTHS.index(m[2]) + 1, int(m[1]))
            return d if d >= today else date(today.year + 1, d.month, d.day)
        except ValueError:
            pass
    for i, wd in enumerate(_WEEKDAYS):
        if wd in t:
            delta = (i - today.weekday()) % 7 or 7
            if "this" in t and (i - today.weekday()) % 7 == 0:
                delta = 0
            return today + timedelta(days=delta)
    if "next week" in t:
        return today + timedelta(days=7 - today.weekday())
    return None


def parse_part(text: str) -> str:
    t = text.lower()
    if "morning" in t or re.search(r"\b(9|10|11)\s*(am)?\b", t):
        return "morning"
    if "afternoon" in t or "evening" in t or re.search(r"\b(2|3|4)\s*pm\b", t):
        return "afternoon"
    return "any"


def parse_choice(text: str, n: int) -> int | None:
    """Return a 0-based choice from replies like '1', 'the second one', 'option 2', '10:30'."""
    t = text.lower().strip()
    # ordinals first, so "the second one" is option 2, not option 1
    words = {"second": 1, "2nd": 1, "third": 2, "3rd": 2, "first": 0, "1st": 0, "two": 1, "three": 2, "one": 0}
    m = re.search(r"\b(?:option|slot|number|no\.?)?\s*([1-9])\b(?![:.]\d)", t)
    if m and int(m[1]) <= n:
        return int(m[1]) - 1
    for w, i in words.items():
        if re.search(rf"\b{w}\b", t) and i < n:
            return i
    return None


def is_yes(text: str) -> bool:
    return bool(re.search(r"\b(yes|yeah|yep|sure|ok|okay|confirm|book it|go ahead|please do|correct|that works|fine)\b", text.lower()))


def is_no(text: str) -> bool:
    return bool(re.search(r"\b(no|nope|cancel that|don'?t|stop|neither|none)\b", text.lower()))


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def numbers_grounded(text: str, allowed: set[str]) -> bool:
    """Every number in a generated text must appear in the source data (grounding check)."""
    norm = set()
    for a in allowed:
        a = a.replace(",", "")
        norm.add(a)
        try:
            f = float(a)
            norm.update({f"{f:.2f}", f"{f:.1f}", str(int(f)) if f == int(f) else a, f"{f:,.2f}".replace(",", "")})
        except ValueError:
            pass
    return all(n in norm for n in numbers_in(text))
