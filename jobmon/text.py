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
