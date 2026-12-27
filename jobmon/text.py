"""Text helpers: HTML stripping, normalization, keyword matching, experience and location parsing."""

from __future__ import annotations

import html
import re
from functools import lru_cache

from selectolax.lexbor import LexborHTMLParser as HTMLParser

_WS = re.compile(r"\s+")


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    raw = html.unescape(raw)          # Greenhouse double-escapes its HTML
    if "<" in raw and ">" in raw:
        tree = HTMLParser(raw)
        raw = tree.text(separator=" ") if tree.body is not None or tree.root is not None else raw
    return _WS.sub(" ", raw).strip()


def norm(s: str | None) -> str:
    """Lowercase, keep letters/digits (and + # for c++/c#), collapse whitespace."""
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9+#]+", " ", s)
    return _WS.sub(" ", s).strip()


@lru_cache(maxsize=2048)
def word_regex(phrase: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive regex that also works for terms like '.NET' or 'C++'."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(phrase.strip()) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def contains_word(text: str, phrase: str) -> bool:
    return bool(word_regex(phrase).search(text or ""))


# ── Experience ───────────────────────────────────────────────────────────────

_RANGE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|to)\s*(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)", re.I)
_PLUS = re.compile(r"(\d{1,2}(?:\.\d)?)\s*\+\s*(?:years?|yrs?)", re.I)
_MIN = re.compile(r"(?:minimum|min\.?|at least|atleast)\s*(?:of\s*)?(\d{1,2})\s*(?:years?|yrs?)", re.I)
_PLAIN = re.compile(r"\b(\d{1,2})\s*(?:years?|yrs?)\s+(?:of\s+)?(?:relevant\s+|professional\s+|industry\s+|hands-on\s+|work\s+)?experience", re.I)
_FRESHER = re.compile(r"\b(fresher|freshers|new grad|new graduate|graduate engineer trainee|entry[- ]level|campus hire|0 years)\b", re.I)


def parse_experience(*texts: str) -> tuple[float | None, float | None]:
    """Return (min_years, max_years) from the first text that mentions experience."""
    for text in texts:
        if not text:
            continue
        for rx in (_YEARS_THEN_EXP, _EXP_THEN_YEARS):   # years tied to "experience" win
            m = rx.search(text)
            if m:
                lo = float(m.group(1))
                hi = float(m.group(2)) if m.group(2) else None
                return lo, hi
        if len(text) > 60:           # descriptions: ignore "N years" not tied to experience (company history etc.)
            if _FRESHER.search(text):
                return 0.0, 1.0
            continue
        m = _RANGE.search(text)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo <= hi <= 40:
                return lo, hi
        m = _PLUS.search(text) or _MIN.search(text)
        if m:
            return float(m.group(1)), None
        m = _PLAIN.search(text)
        if m:
            return float(m.group(1)), None
        if _FRESHER.search(text):
            return 0.0, 1.0
    return None, None


# ── Location ─────────────────────────────────────────────────────────────────

INDIA_MARKERS = [
    "india", "bengaluru", "bangalore", "pune", "hyderabad", "secunderabad", "delhi", "new delhi", "ncr",
    "gurugram", "gurgaon", "noida", "greater noida", "faridabad", "ghaziabad", "ahmedabad", "gandhinagar",
    "jaipur", "mumbai", "navi mumbai", "thane", "chennai", "kolkata", "kochi", "cochin", "trivandrum",
    "thiruvananthapuram", "coimbatore", "indore", "chandigarh", "mohali", "bhubaneswar", "nagpur",
    "vadodara", "surat", "lucknow", "visakhapatnam", "mysore", "mysuru", "mangalore", "mangaluru", "goa",
    "karnataka", "maharashtra", "telangana", "tamil nadu", "haryana", "uttar pradesh", "gujarat", "rajasthan",
]
_IN_CODE = re.compile(r"(?:,\s*|\(|\b)IN\)?\s*$")  # "Bengaluru, KA, IN" / "(IN)"


def is_india(location: str) -> bool:
    if not location:
        return False
    if any(contains_word(location, m) for m in INDIA_MARKERS):
        return True
    return bool(_IN_CODE.search(location.strip()))


# Extra regions a source may opt into with `allow_regions` in config.yaml (Bayt / GulfTalent).
REGION_MARKERS: dict[str, list[str]] = {
    "gulf": [
        "uae", "u.a.e", "united arab emirates", "dubai", "abu dhabi", "sharjah", "ajman", "ras al khaimah",
        "fujairah", "al ain", "saudi arabia", "ksa", "riyadh", "jeddah", "dammam", "khobar", "al khobar",
        "neom", "mecca", "makkah", "medina", "qatar", "doha", "kuwait", "bahrain", "manama", "oman", "muscat",
        "gcc", "middle east", "gulf",
    ],
}


def in_region(location: str, region: str) -> bool:
    return bool(location) and any(contains_word(location, m) for m in REGION_MARKERS.get(region, []))


def is_remote(location: str) -> bool:
    return bool(re.search(r"\b(remote|work from home|wfh|anywhere)\b", location or "", re.I))


def classify_location(location: str, preferred: list[str], remote_flag: bool = False) -> str:
    """preferred | remote_india | india | remote_global | foreign | unknown"""
    loc = (location or "").strip()
    remote = remote_flag or is_remote(loc)
    if not loc:
        return "remote_global" if remote else "unknown"
    for group in preferred:
        if any(contains_word(loc, alias) for alias in group.split("|")):
            return "preferred"
    if is_india(loc):
        return "remote_india" if remote else "india"
    if remote:
        # "Remote" with no other place named is ambiguous; any named foreign place means foreign.
        stripped = re.sub(r"\b(remote|work from home|wfh|anywhere|worldwide|global|apac|asia|hybrid|onsite|on-site)\b",
                          "", loc, flags=re.I)
        return "remote_global" if not re.search(r"[A-Za-z]{2,}", stripped) else "foreign"
    return "foreign"


# ── Fresher-only filter ──────────────────────────────────────────────────────
# Years tied to the word "experience" (so "10+ years of history" in company boilerplate doesn't count).
_YEARS_THEN_EXP = re.compile(
    r"(\d{1,2}(?:\.\d)?)\s*(?:(?:-|–|to)\s*(\d{1,2}(?:\.\d)?))?\s*\+?\s*(?:years?|yrs?)\b[^.\n]{0,40}?\bexp(?:erience)?\b",
    re.I)
_EXP_THEN_YEARS = re.compile(
    r"\bexp(?:erience)?\b[^.\n]{0,25}?(\d{1,2}(?:\.\d)?)\s*(?:(?:-|–|to)\s*(\d{1,2}(?:\.\d)?))?\s*\+?\s*(?:years?|yrs?)\b",
    re.I)
_BARE_RANGE = re.compile(r"^\s*(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*(?:years?|yrs?)?\s*$", re.I)  # Naukri "1-4 Yrs"
_EXP_PHRASE = re.compile(
    r"\b(?:prior|previous|proven|professional|industry|industrial|relevant|work|working|commercial|demonstrated|"
    r"production|full[- ]time)\s+(?:work\s+)?experience\b|\bexperienced\b|\bexperience\s+(?:is\s+)?(?:required|mandatory|must)\b",
    re.I)
_NOT_EXPECTED = re.compile(r"\b(?:no|not|without|zero)\b[^.\n]{0,25}$", re.I)            # text just before
_OPTIONAL_AFTER = re.compile(r"^[^.\n]{0,40}\b(?:is a plus|a plus|nice to have|not required|not mandatory|optional|"
                             r"bonus|advantage|preferred but not)", re.I)
_LINKEDIN_SENIOR = re.compile(r"^(?:associate|mid-senior level|director|executive)$", re.I)


def experience_requirement(title: str, experience_text: str, description: str) -> str | None:
    """Return why a posting expects prior experience, or None if it looks open to freshers."""
    exp_field = (experience_text or "").strip()
    if exp_field:
        m = _BARE_RANGE.match(exp_field) or _RANGE.search(exp_field) or _PLUS.search(exp_field)
        if m and float(m.group(1)) >= 1:
            return f"asks for {exp_field}"
        if _LINKEDIN_SENIOR.match(exp_field):
            return f"seniority: {exp_field}"
    text = " ".join([title or "", description or ""])
    for rx in (_YEARS_THEN_EXP, _EXP_THEN_YEARS):
        for m in rx.finditer(text):
            if float(m.group(1)) >= 1:
                return f"asks for '{m.group(0).strip()[:60]}'"
    for m in _EXP_PHRASE.finditer(text):
        before = text[max(0, m.start() - 40):m.start()]
        after = text[m.end():m.end() + 60]
        if _NOT_EXPECTED.search(before) or _OPTIONAL_AFTER.search(after):
            continue
        return f"expects '{m.group(0).strip()}'"
    return None
