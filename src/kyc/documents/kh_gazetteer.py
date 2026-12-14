"""Cambodian administrative gazetteer (official 2025 lists) for Khmer place-name OCR.

Khmer ID cards print places from the smallest unit to the largest, each with its level word:
``[house/street] ភូមិ<village> ឃុំ|សង្កាត់<commune> ស្រុក|ខណ្ឌ|ក្រុង<district> <province>``.

The matcher reads that sequence from the right (province first), and searches each level only
among the children of the unit already matched, so a garbled word is compared against a handful
of real names, not thousands. A word is replaced by an official spelling only when one candidate
is clearly the closest; otherwise matching stops and the remaining text is left exactly as read.
House and street text is never changed. Nothing is invented: a level the card did not print
stays absent.

Cards issued before a boundary change print the old parent (for example a district of
ត្បូងឃ្មុំ, created in 2013, under កំពង់ចាម). When a word matches nothing under the printed parent,
the whole level is searched with a stricter rule; the printed province itself is kept.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import unicodedata

DATA_DIR = Path(__file__).with_name("data") / "kh_admin"
LEVELS = ("province", "district", "commune", "village")
PREFIXES = {
    "province": ("រាជធានី", "ខេត្ត"),
    "district": ("ស្រុក", "ខណ្ឌ", "ក្រុង"),
    "commune": ("ឃុំ", "សង្កាត់"),
    "village": ("ភូមិ",),
}
FILES = {
    "province": ("CambodiaProvinceList2025.csv", "province_code", None, "province_kh"),
    "district": ("CambodiaDistrictList2025.csv", "district_code", "province_code", "district_kh"),
    "commune": ("CambodiaCommuneList2025.csv", "commune_code", "district_code", "commune_kh"),
    "village": ("CambodiaVillagesList2025.csv", "village_code", "commune_code", "village_kh"),
}
# Accept a correction when it is near-exact, or clearly better than every other candidate.
SURE, MINIMUM, MARGIN = 0.90, 0.55, 0.15
# Searching a whole level (outside the printed parent) needs a much closer reading.
GLOBAL_MINIMUM = 0.85
MAX_SPAN = 3  # OCR sometimes splits one Khmer name into several "words".
MAX_DEBRIS = 3  # A split-off level word is at most this many characters; a real name is longer.
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)


@dataclass(frozen=True)
class Unit:
    level: str
    code: str
    name: str
    parent: str | None


@dataclass(frozen=True)
class Gazetteer:
    units: dict[str, tuple[Unit, ...]]
    children: dict[tuple[str, str | None], tuple[Unit, ...]]


@dataclass
class PlaceMatch:
    value: str
    codes: dict[str, str] = field(default_factory=dict)
    corrected: bool = False
    legacy_parent: bool = False

    def covers(self, levels) -> bool:
        return all(level in self.codes for level in levels)


def key(text: str) -> str:
    """Comparable form: NFC, no spaces, subscript DA and TA unified (they print identically)."""
    text = unicodedata.normalize("NFC", text).translate(_INVISIBLE)
    return "".join(text.split()).replace("្ដ", "្ត")


def _strip_prefix(name: str, level: str) -> str:
    for prefix in PREFIXES[level]:
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix):]
    return name


@lru_cache(maxsize=1)
def load(directory: Path = DATA_DIR) -> Gazetteer:
    units: dict[str, tuple[Unit, ...]] = {}
    children: dict[tuple[str, str | None], list[Unit]] = {}
    for level, (filename, code_column, parent_column, name_column) in FILES.items():
        rows = []
        with (directory / filename).open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                name = unicodedata.normalize("NFC", (row.get(name_column) or "").strip())
                if not name:
                    continue
                # The list names the capital "រាជធានីភ្នំពេញ"; cards print "ភ្នំពេញ".
                unit = Unit(level, row[code_column].strip(), _strip_prefix(name, level),
                            row[parent_column].strip() if parent_column else None)
                rows.append(unit)
                children.setdefault((level, unit.parent), []).append(unit)
        units[level] = tuple(rows)
    return Gazetteer(units, {k: tuple(v) for k, v in children.items()})


def _cost(character: str) -> float:
    # Vowel signs, diacritics and the subscript mark are the usual OCR slips; base letters weigh more.
    return 0.5 if "ា" <= character <= "៓" else 1.0


def similarity(left: str, right: str) -> float:
    previous = [0.0]
    for character in right:
        previous.append(previous[-1] + _cost(character))
    for a in left:
        current = [previous[0] + _cost(a)]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + _cost(a), current[j - 1] + _cost(b),
                               previous[j - 1] + (0 if a == b else max(_cost(a), _cost(b)))))
        previous = current
    scale = max(sum(map(_cost, left)), sum(map(_cost, right)), 1.0)
    return 1 - previous[-1] / scale


def _best(tokens: list[str], candidates, level: str, minimum: float):
    """Best (score, span, unit, printed form) for the last tokens, or None when not clearly best."""
    scored = []
    for span in range(1, min(MAX_SPAN, len(tokens)) + 1):
        reading = key("".join(tokens[-span:]))
        for unit in candidates:
            forms = [unit.name] + [prefix + unit.name for prefix in PREFIXES[level]]
            score, form = max((similarity(reading, key(form)), form) for form in forms)
            scored.append((score, -span, unit, form))
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    score, negative_span, unit, form = scored[0]
    runner_up = max((item[0] for item in scored if key(item[2].name) != key(unit.name)), default=0.0)
    if score >= SURE or (score >= minimum and score - runner_up >= MARGIN):
        return score, -negative_span, unit, form
    return None


def match_place(text: str, gazetteer: Gazetteer | None = None) -> PlaceMatch:
    """Snap the administrative part of a Khmer place to official names; keep everything else."""
    gazetteer = gazetteer or load()
    tokens = text.split()
    output: list[str] = []
    result = PlaceMatch(value=text)
    parent: str | None = None
    for level in LEVELS:
        if not tokens:
            break
        found = _best(tokens, gazetteer.children.get((level, parent), ()), level, MINIMUM)
        if found is None and level in ("district", "commune") and parent is not None:
            found = _best(tokens, gazetteer.units[level], level, GLOBAL_MINIMUM)
            result.legacy_parent = result.legacy_parent or found is not None
        if found is None:
            break
        _, span, unit, form = found
        if form == unit.name and len(tokens) > span and len(key(tokens[-span - 1])) <= MAX_DEBRIS:
            # A garbled level word OCR split off ("បំ បងមានជ័យ" for "ឃុំចែងមានជ័យ") belongs to this name.
            reading = key("".join(tokens[-span - 1:]))
            score, prefixed = max((similarity(reading, key(prefix + unit.name)), prefix + unit.name)
                                  for prefix in PREFIXES[level])
            if score >= MINIMUM:
                span, form = span + 1, prefixed
        printed = " ".join(tokens[-span:])
        if key(printed) != key(form):
            result.corrected = True
        output.insert(0, form)
        result.codes[level] = unit.code
        tokens = tokens[:-span]
        parent = unit.code
    result.value = " ".join(tokens + output)
    return result


PLACE_LEVELS = ("province", "district", "commune")
ADDRESS_LEVELS = ("province", "district", "commune", "village")


def place_text(text: str, required: tuple[str, ...] = PLACE_LEVELS):
    """Khmer place normalizer: the plain Khmer reading, snapped to official names where clear.

    Flags: KH_PLACE_VERIFIED when every required level matched a real, consistent chain;
    KH_PLACE_PARTIAL when only some did; KH_PLACE_NOT_IN_GAZETTEER when none did.
    KH_PLACE_CORRECTED marks a value whose spelling the gazetteer changed (raw OCR is kept separately).
    """
    from kyc.documents import khmer

    base = khmer.khmer_text(text)
    if base.value is None:
        return base
    found = match_place(base.value)
    if not found.codes:
        return khmer.Normalized(base.value, base.flags + ("KH_PLACE_NOT_IN_GAZETTEER",))
    final = khmer.khmer_text(found.value)
    flags = list(final.flags)
    flags.append("KH_PLACE_VERIFIED" if found.covers(required) else "KH_PLACE_PARTIAL")
    if found.corrected:
        flags.append("KH_PLACE_CORRECTED")
    if found.legacy_parent:
        flags.append("KH_PLACE_LEGACY_PARENT")
    return khmer.Normalized(final.value, tuple(flags))


def address_text(text: str):
    return place_text(text, ADDRESS_LEVELS)
