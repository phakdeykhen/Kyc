"""Khmer name ↔ MRZ Latin name consistency, by consonant skeleton.

Cambodian cards and passports romanize names without one fixed system (ខុន → KHON or KON,
ភក្តី → PHEAKDEY or PHAKDEY), and vowels vary most. Consonants are stable, so both names are
reduced to consonant classes and compared word by word, in order.

The result is evidence only. It never changes the Khmer reading: a Khmer name that is one
vowel off still has the right consonants, so "consistent" does not mean "spelled right".
It is useful the other way round: when the consonants clearly disagree, the Khmer name on the
card and the check-digit-valid MRZ name do not describe the same person, or the Khmer name was
misread badly, and a reviewer should look.
"""

from __future__ import annotations

import re
import unicodedata

# Khmer consonant → coarse class. Aspirated/unaspirated and voiced/voiceless pairs share a
# class because romanization mixes them (ព → P or B, ត → T or D, គ → K or G).
KHMER_CLASS = {
    "ក": "K", "ខ": "K", "គ": "K", "ឃ": "K", "ង": "N",
    "ច": "C", "ឆ": "C", "ជ": "C", "ឈ": "C", "ញ": "N",
    "ដ": "T", "ឋ": "T", "ឌ": "T", "ឍ": "T", "ណ": "N",
    "ត": "T", "ថ": "T", "ទ": "T", "ធ": "T", "ន": "N",
    "ប": "P", "ផ": "P", "ព": "P", "ភ": "P", "ម": "M",
    "យ": "Y", "រ": "R", "ល": "L", "វ": "V", "ស": "S", "ហ": "H", "ឡ": "L",
    # អ only carries a vowel.
}
# Independent vowels carry no consonant either.
LATIN_DIGRAPHS = (("KH", "K"), ("GH", "K"), ("CH", "C"), ("TH", "T"), ("DH", "T"), ("PH", "P"),
                  ("NG", "N"), ("NH", "N"), ("NY", "N"), ("SH", "S"))
LATIN_CLASS = {"K": "K", "G": "K", "C": "K", "Q": "K", "J": "C", "T": "T", "D": "T", "P": "P", "B": "P",
               "F": "P", "N": "N", "M": "M", "Y": "Y", "R": "R", "L": "L", "V": "V", "W": "V", "S": "S",
               "X": "S", "Z": "S", "H": "H"}
VOWELS = set("AEIOU")
CONSISTENT, INCONSISTENT = 0.6, 0.34


def khmer_skeleton(word: str) -> str:
    return "".join(KHMER_CLASS.get(char, "") for char in unicodedata.normalize("NFC", word))


def latin_skeleton(word: str) -> str:
    word = re.sub(r"[^A-Z]", "", word.upper())
    # The vowel ឿ is romanized OEUR/EUR/UEUR: that R is part of the vowel, not រ.
    word = re.sub(r"(?<=EU)R(?![AEIOU])", "", word)
    out, index = [], 0
    while index < len(word):
        pair = word[index:index + 2]
        mapped = next((cls for digraph, cls in LATIN_DIGRAPHS if pair == digraph), None)
        if mapped:
            out.append(mapped)
            index += 2
            continue
        char = word[index]
        following = word[index + 1:index + 2]
        # Y and W spell vowels (PHEAKDEY, SOWAN) unless a vowel follows; a lone H after a vowel is silent.
        if char in "YW" and following not in VOWELS:
            index += 1
            continue
        if char == "H" and (index == 0 or word[index - 1] in VOWELS) and following not in VOWELS:
            index += 1
            continue
        if char in LATIN_CLASS:
            out.append(LATIN_CLASS[char])
        index += 1
    # Romanization doubles letters (SOKKHA); one class per run.
    return re.sub(r"(.)\1+", r"\1", "".join(out))


def _similarity(left: str, right: str) -> float:
    if not left and not right:
        return 1.0
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return 1 - previous[-1] / max(len(left), len(right))


def name_consistency(khmer_name: str, surname: str | None, given_names: str | None) -> float | None:
    """0–1 agreement between a Khmer name and its MRZ name (surname first), or None if not comparable."""
    khmer_words = [re.sub(r"\s+", "", word) for word in unicodedata.normalize("NFC", khmer_name or "").split()]
    khmer_words = [skeleton for skeleton in map(lambda w: re.sub(r"(.)\1+", r"\1", khmer_skeleton(w)), khmer_words)
                   if skeleton]
    latin_words = [latin_skeleton(word) for word in f"{surname or ''} {given_names or ''}".split()]
    latin_words = [word for word in latin_words if word]
    if not khmer_words or not latin_words:
        return None
    if len(khmer_words) != len(latin_words):
        # OCR splits or joins Khmer words; compare the whole name instead.
        return round(_similarity("".join(khmer_words), "".join(latin_words)), 3)
    return round(min(_similarity(k, l) for k, l in zip(khmer_words, latin_words)), 3)
