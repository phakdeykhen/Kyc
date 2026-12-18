"""Khmer and transliterated name handling for face recognition results.

Name similarity is never evidence of identity. Face matching decides who the person is;
this module only compares a *claimed* name with the matched record's recorded names as a
separate, advisory check, and routes uncertain comparisons to a human.
"""

from difflib import SequenceMatcher
import re
import unicodedata

# Invisible characters that keyboards and copy/paste insert into Khmer text.
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
# Deprecated or inherent-vowel code points the Unicode Standard says not to use.
_KHMER_REPLACEMENTS = {"\u17a3": "\u17a2", "\u17a4": "\u17a2\u17b6", "\u17b4": "", "\u17b5": "", "\u17d8": "\u17d4\u179b\u17c7"}
_KHMER = re.compile(r"[\u1780-\u17ff\u19e0-\u19ff]")
_SPACES = re.compile(r"\s+")
_LATIN_NOISE = re.compile(r"[^a-z0-9 ]")
# Common romanization variants of the same Khmer sounds (applied to whole words, after folding).
_ROMAN_VARIANTS = (("ph", "p"), ("th", "t"), ("kh", "k"), ("ch", "c"), ("oeu", "eu"), ("ou", "u"), ("ea", "ia"),
                   ("ey", "ei"), ("y", "i"), ("rr", "r"), ("h$", ""))
MATCH, POSSIBLE = 0.92, 0.75


def is_khmer(value: str) -> bool:
    return bool(_KHMER.search(value or ""))


def normalize_khmer(value: str) -> str:
    """Canonical Khmer text: NFC, no zero-width characters or deprecated code points, single spaces."""
    text = unicodedata.normalize("NFC", (value or "").translate(_INVISIBLE))
    for old, new in _KHMER_REPLACEMENTS.items():
        text = text.replace(old, new)
    return _SPACES.sub(" ", text).strip()


def _fold_latin(value: str) -> str:
    ascii_only = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return _SPACES.sub(" ", _LATIN_NOISE.sub(" ", ascii_only)).strip()


def _phonetic(word: str) -> str:
    for old, new in _ROMAN_VARIANTS:
        word = re.sub(old, new, word)
    return word


def name_key(value: str) -> str:
    """A comparison key that ignores word order, case, punctuation and romanization variants."""
    if is_khmer(value):
        words = normalize_khmer(value).replace("\u17d4", " ").split(" ")
        return " ".join(sorted(word for word in words if word))
    return " ".join(sorted(_phonetic(word) for word in _fold_latin(value).split(" ") if word))


def similarity(a: str, b: str) -> float:
    left, right = name_key(a), name_key(b)
    if not left or not right:
        return 0.0
    return 1.0 if left == right else SequenceMatcher(None, left, right).ratio()


def compare(claimed: str | None, recorded: list[str]) -> dict:
    """Advisory comparison of a claimed name with every recorded spelling of the matched person."""
    if not claimed or not claimed.strip():
        return {"result": "NOT_PROVIDED"}
    names = [name for name in recorded if name]
    comparable = [name for name in names if is_khmer(name) == is_khmer(claimed)]
    if not comparable:
        return {"result": "NOT_COMPARABLE", "review_required": True,
                "note": "The claimed name is in a script with no recorded spelling; a reviewer must compare it."}
    best = max(similarity(claimed, name) for name in comparable)
    if best >= MATCH:
        result = "MATCH"
    elif best >= POSSIBLE:
        result = "POSSIBLE_MATCH"
    else:
        result = "MISMATCH"
    return {"result": result, "similarity": round(best, 3), "review_required": result != "MATCH",
            "note": "Name similarity is not proof of identity; it is checked separately from the face match."}


def variants(full_name_km: str, full_name_en: str | None, extra: list[str]) -> list[str]:
    """Every distinct recorded spelling, normalized, for display and comparison."""
    seen, result = set(), []
    for name in [full_name_km, full_name_en or "", *extra]:
        clean = normalize_khmer(name) if is_khmer(name) else _SPACES.sub(" ", (name or "")).strip()
        key = name_key(clean)
        if clean and key not in seen:
            seen.add(key)
            result.append(clean)
    return result
