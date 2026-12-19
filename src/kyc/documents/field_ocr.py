"""Khmer field crops and multi-pass voting. No identity values are guessed or logged.

On a located, rectified card each field is cropped from its own printed row (see card_rows);
otherwise detected labels anchor each ROI and fixed bands are the last resort.
Agreement is evidence of repeatability, not a calibrated probability of correctness.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import re
import statistics

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageOps

from kyc.documents import card_rows, khmer
from kyc.documents.adapters.khmer_label import is_mrz_line
from kyc.domain.identity import OCRLine

Box = tuple[float, float, float, float]


def field_region(adapter, name: str, lines: list[OCRLine], located: bool) -> tuple[Box, bool] | None:
    """Return a crop and whether it includes the printed field label."""
    visual = sorted((line for line in lines if not is_mrz_line(line)), key=lambda line: (line.bbox[1], line.bbox[0]))
    for index, line in enumerate(visual):
        mark = next((mark for mark in adapter._marks(line) if mark[2] == name), None)
        if mark is None:
            continue
        _, label_end, _, _ = mark
        x0, y0, x1, y1 = line.bbox
        labelled = True
        offset = 0
        for word in line.words:
            # Crop after the label only when an entire word belongs to its value.
            if offset >= label_end and word.text.strip(" :;ៈ៖"):
                x0, labelled = word.bbox[0], False
                break
            offset += len(word.text) + 1
        stop = 1.0
        for following in visual[index + 1:]:
            if following.bbox[1] > y1 and (adapter._marks(following) or not khmer.has_khmer(following.text)):
                stop = following.bbox[1]
                break
        for following in visual[index + 1:index + 1 + adapter.layout.multiline.get(name, 0)]:
            if following.bbox[1] >= stop or adapter._marks(following) or not khmer.has_khmer(following.text):
                break
            x1, y1 = max(x1, following.bbox[2]), max(y1, following.bbox[3])
            x0 = min(x0, following.bbox[0])
        # MRZ-like noise may be interleaved with visual OCR. Its physical band is also a boundary.
        below = [item.bbox[1] for item in lines if is_mrz_line(item) and item.bbox[1] > y0]
        stop = min([stop, *below])
        pad = min(0.012, (y1 - y0) * 0.15)
        return (max(0.0, x0 - 0.008), max(0.0, y0 - pad), min(1.0, x1 + 0.008), min(stop, y1 + pad)), labelled
    region = adapter.layout.khmer_field_regions.get(name)
    return (region, True) if region and located else None


def preprocessing_variants(crop: Image.Image) -> list[tuple[str, Image.Image]]:
    """Same-scale variants. Upscaling is avoided: the Khmer LSTM returns nothing for over-tall text."""
    gray = crop.convert("L")
    clahe = Image.fromarray(cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(np.asarray(gray)))
    # Colored security lines lighten in the maximum channel while dark printed ink stays dark.
    suppressed = Image.fromarray(np.asarray(crop.convert("RGB")).max(axis=2))
    ink = Image.fromarray(np.where(card_rows.ink_mask(crop), 0, 255).astype(np.uint8))
    return [
        ("original", gray),
        ("clahe", clahe),
        ("mild_sharpen", gray.filter(ImageFilter.UnsharpMask(radius=1, percent=45, threshold=3))),
        ("mild_denoise", gray.filter(ImageFilter.MedianFilter(size=3))),
        ("color_pattern_suppression", suppressed),
        ("ink_mask", ink),
    ]


def _value(adapter, name: str, reads: list[OCRLine], labelled: bool) -> str:
    # Security-pattern noise before a detected label is not part of the value.
    first_label = next((index for index, line in enumerate(reads)
                        if any(mark[2] == name for mark in adapter._marks(line))), None)
    if first_label is not None:
        reads = reads[first_label:]
    values = []
    started = False
    for line in reads:
        if is_mrz_line(line):
            break
        marks = adapter._marks(line)
        own = next((mark for mark in marks if mark[2] == name), None)
        if own:
            following = [mark[0] for mark in marks if mark[0] >= own[1]]
            value = line.text[own[1]:min(following, default=len(line.text))]
            started = True
        elif marks:
            break
        elif not started and labelled:
            # A damaged label can still have its printed colon. Never invent a name from Latin/MRZ.
            separators = [line.text.find(char) for char in ":ៈ៖" if char in line.text]
            value = line.text[min(separators) + 1:] if separators else ""
            started = True
        else:
            value = line.text
        if khmer.has_khmer(value):
            values.append(value.strip(" :;ៈ៖"))
    return khmer.clean(" ".join(values))


def _distance(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def _similarity(left: str, right: str) -> float:
    return 1 - _distance(left, right) / max(len(left), len(right), 1)


def vote_field(name: str, candidates: list[tuple[str, str, float]], region: Box) -> OCRLine:
    """Soft vote: each reading scores its similarity to every other reading, so near-agreeing
    noisy passes support the reading they share instead of splitting into singleton groups."""
    readings: dict[str, list[tuple[str, str, float]]] = {}
    for candidate in candidates:
        normalized = khmer.khmer_text(candidate[1])
        if normalized.value:
            # Tesseract varies spaces inside Khmer words. The winning printed reading keeps its own spaces.
            readings.setdefault("".join(normalized.value.split()), []).append(candidate)
    notes = [f"FIELD_ROI:{name}", "KHMER_FIELD_OCR_V2", "KHMER_NORMALIZER_NFC_V1"]
    raw = "\n".join(f"[{variant}] {value}" for variant, value, _ in candidates)
    if not readings:
        return OCRLine(text="", confidence=0, bbox=region, notes=tuple(notes + ["KHMER_FIELD_NOT_DETECTED"]), raw_text=raw)
    support = {key: sum(len(group) * _similarity(key, other) for other, group in readings.items()) for key in readings}
    ranked = sorted(readings, key=lambda key: (support[key], len(readings[key]),
                                               statistics.median(c[2] for c in readings[key])), reverse=True)
    winner = readings[ranked[0]]
    representative = sorted(winner, key=lambda c: c[2])[len(winner) // 2]
    confidence = statistics.median(candidate[2] for candidate in winner)
    if len(winner) >= 2:
        notes.append("KHMER_MULTIPASS_AGREED")
    runner_up = max((len(readings[key]) for key in ranked[1:]), default=0)
    if len(winner) < 2 or runner_up:
        notes.append("FIELD_UNCERTAIN")
        confidence = min(confidence, 0.79)
    if runner_up >= len(winner) or (len(ranked) > 1 and support[ranked[1]] >= support[ranked[0]] * 0.95):
        confidence = min(confidence, 0.49)
    return OCRLine(text=representative[1], confidence=round(confidence, 3), bbox=region,
                   notes=tuple(notes), raw_text=raw)


def _strip_label(text: str) -> str:
    """Drop label debris before a colon near the start, then everything that is not Khmer text."""
    colon = card_rows.COLON.search(text)
    # The longest printed label (ថ្ងៃខែឆ្នាំកំណើត) is 16 characters, but a misread label gains spaces and
    # stray marks (a real card gave "ស្មូ ស យុ កែន្លែងតំណើន:" for ទីកន្លែងកំណើត:). A colon in the last 40%
    # of the text belongs to the value.
    if colon and colon.start() <= min(30, len(text) * 0.6):
        text = text[colon.end():]
    text = re.sub(r"[^\u1780-\u17ff\u19e0-\u19ff0-9/ .,\-]", " ", text)
    return khmer.clean(text).strip(" .,-/")


def _passes(name: str, languages: set[str]) -> list[tuple[tuple[str, ...], int]]:
    passes = [(("khm",), 13), (("khm",), 7)]
    if "script/Khmer" in languages:
        passes.append((("script/Khmer",), 13))
    return passes


def _read_rows(ocr, image: Image.Image, adapter, lines: list[OCRLine]) -> list[OCRLine] | None:
    """Structured-row reading of a rectified card, or None when its rows cannot be identified."""
    zone = adapter.layout.viz_regions.get("FRONT")
    if not zone:
        return None
    zone = (adapter.layout.value_starts.get("zone_left", zone[0]), 0.0, zone[2], zone[3])
    rows = card_rows.segment_rows(image, zone)
    card_rows.attach_words(rows, [line for line in lines if not is_mrz_line(line)])
    assigned = card_rows.assign_rows(rows)
    if not assigned:
        return None
    languages = ocr.available_languages()
    jobs = []
    regions: dict[str, list[Box]] = {}
    crops: dict[tuple[str, int], Image.Image] = {}
    for name in adapter.layout.khmer_field_regions:
        for index, row in enumerate(assigned.get(name, ())):
            start = card_rows.value_start(row, adapter.layout.value_starts.get(name, zone[0])) if index == 0 \
                else zone[0]
            box = card_rows.glyph_box(row, max(0.0, start - 0.004), image.size)
            if box is None:
                continue
            position = len(regions.setdefault(name, []))
            regions[name].append(box)
            isolated = card_rows.isolate(image, row, box)
            crops[(name, position)] = isolated
            for rank, (variant, source) in enumerate(preprocessing_variants(isolated)):
                for model, mode in _passes(name, languages):
                    jobs.append((rank, name, position, f"{variant}/{model[0].replace('/', '_')}/psm{mode}", source, model, mode))

    def run(job):
        _, name, position, label, source, model, mode = job
        reads = ocr.read_region(source, (0.0, 0.0, 1.0, 1.0), model, mode=mode)
        text = " ".join(line.text for line in reads)
        # Only a field's first row starts with its label.
        return name, position, label, _strip_label(text if position == 0 else " " + text), \
            min((line.confidence for line in reads), default=0.0)

    neural = _line_model_reads(ocr, crops)
    # Each Tesseract pass is a separate process (~0.15 s to start on the shared 2-vCPU server, before
    # reading), and a card has ~90 of them. The unprocessed crop is read first; a row whose passes agree
    # with a confident line-model reading needs no more, because combine_line_model then keeps that
    # reading whatever the other variants say. Every other row gets all variants, voted together as before.
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        results = list(pool.map(run, [job for job in jobs if job[0] == 0]))
        settled = {(name, position) for name, position in crops
                   if _readers_agree(name, [result for result in results if result[:2] == (name, position)],
                                     neural.get((name, position)), position)}
        results += pool.map(run, [job for job in jobs if job[0] > 0 and job[1:3] not in settled])
    tagged = []
    for name, boxes in regions.items():
        parts = [combine_line_model(vote_field(name, [(label, text, confidence) for field, index, label, text, confidence
                                                      in results if field == name and index == position], box),
                                    neural.get((name, position)), position)
                 for position, box in enumerate(boxes)]
        found = [part for part in parts if part.text]
        if not found:
            tagged.append(parts[0])
            continue
        bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        notes = tuple(dict.fromkeys(note for part in found for note in part.notes)) + ("CARD_ROW_LAYOUT",)
        if len(found) > 1:
            # A wrapped value agrees only as far as its weakest row.
            notes = tuple(note for note in notes if note != "KHMER_MULTIPASS_AGREED" or
                          all("KHMER_MULTIPASS_AGREED" in part.notes for part in found))
        tagged.append(OCRLine(text=" ".join(part.text for part in found), confidence=min(part.confidence for part in found),
                              bbox=bounds, notes=notes, raw_text="\n".join(part.raw_text or "" for part in found)))
    return tagged + _read_date_rows(ocr, image, assigned, languages, zone[0])


DATE_ROWS = {"date_of_birth": 1, "validity": 2}  # row -> number of dates printed on it

# On real card rows the neural line model (kyc.ocr.khmer_line_model) was right every time it scored
# at least this; its misreads (a wrong vowel in a name) scored below it.
LINE_MODEL_TRUSTED = 0.90


def _readers_agree(name: str, results: list, neural: tuple[str, float] | None, position: int) -> bool:
    """True when at least two Tesseract passes and a trusted line-model reading give the same row text."""
    if neural is None or neural[1] < LINE_MODEL_TRUSTED:
        return False
    value = khmer.khmer_text(_strip_label(neural[0] if position == 0 else " " + neural[0])).value
    if not value:
        return False
    voted = vote_field(name, [(label, text, confidence) for _, _, label, text, confidence in results], (0.0, 0.0, 1.0, 1.0))
    tesseract = khmer.khmer_text(voted.text).value if voted.text else None
    return "KHMER_MULTIPASS_AGREED" in voted.notes and bool(tesseract) \
        and "".join(tesseract.split()) == "".join(value.split())


def _line_model_reads(ocr, crops: dict) -> dict:
    """{key: (text, score)} from the optional neural line model; {} when it is not configured."""
    model = getattr(ocr, "line_model", None)
    if model is None or not crops:
        return {}
    keys = list(crops)
    try:
        return dict(zip(keys, model.recognize([crops[key] for key in keys])))
    except Exception:  # noqa: BLE001 - the second reader is optional; Tesseract's reading stands
        return {}


def combine_line_model(voted: OCRLine, neural: tuple[str, float] | None, position: int = 0) -> OCRLine:
    """Join the Tesseract vote for one row with the neural model's reading of the same crop.

    Agreement raises confidence. A confident neural reading (>= LINE_MODEL_TRUSTED) wins a
    disagreement but stays below auto-accept confidence; a less confident one only votes."""
    if neural is None:
        return voted
    text = _strip_label(neural[0] if position == 0 else " " + neural[0])
    value = khmer.khmer_text(text).value
    if not value:
        return voted
    score = neural[1]
    raw = (voted.raw_text or "") + f"\n[line_model {score:.3f}] {neural[0]}"
    notes = [note for note in voted.notes if note != "KHMER_FIELD_NOT_DETECTED"]
    tesseract = khmer.khmer_text(voted.text).value if voted.text else None
    if tesseract and "".join(tesseract.split()) == "".join(value.split()):
        notes = [note for note in notes if note != "FIELD_UNCERTAIN"] + ["KHMER_READERS_AGREED"]
        return voted.model_copy(update={"confidence": round(max(voted.confidence, min(0.95, score)), 3),
                                        "notes": tuple(notes), "raw_text": raw})
    if score >= LINE_MODEL_TRUSTED:
        notes = [note for note in notes if note not in ("KHMER_MULTIPASS_AGREED", "FIELD_UNCERTAIN")]
        notes += ["KHMER_LINE_MODEL"] + (["KHMER_READERS_DISAGREE"] if tesseract else [])
        return voted.model_copy(update={"text": text, "confidence": round(min(0.85, score - 0.05), 3),
                                        "notes": tuple(notes), "raw_text": raw})
    return voted.model_copy(update={"raw_text": raw})


def _ten_year_validity(issued: str, expires: str) -> bool:
    """Khmer ID cards run ten years from issue, expiring the day before (03.06.2020 → 02.06.2030)."""
    try:
        start, end = date.fromisoformat(issued), date.fromisoformat(expires)
        anniversary = start.replace(year=start.year + 10) if (start.month, start.day) != (2, 29) \
            else date(start.year + 10, 3, 1)
    except ValueError:
        return False
    return end in (anniversary, anniversary - timedelta(days=1))


def _read_date_rows(ocr, image: Image.Image, assigned: dict, languages: set[str], zone_left: float) -> list[OCRLine]:
    """Re-read the birth and validity rows on their own and keep dates that several passes agree on.

    The printed labels on these rows are often misread (security pattern), which hides the dates from
    label matching. A row's dates are reported only when at least two passes read the same full set;
    otherwise nothing is added and label matching decides as before."""
    models = [model for model in (("khm",), ("script/Khmer",)) if model[0] in languages]
    alphabet = khmer.KHMER_DIGITS + "0123456789./ "
    found = []
    for name, expected in DATE_ROWS.items():
        rows = assigned.get(name) or ()
        if not rows:
            continue
        box = card_rows.glyph_box(rows[0], zone_left, image.size)
        if box is None:
            continue
        readings = []
        isolated = card_rows.isolate(image, rows[0], box)
        neural = _line_model_reads(ocr, {(name, 0): isolated}).get((name, 0))
        trusted = bool(neural and neural[1] >= LINE_MODEL_TRUSTED)
        if neural and trusted:
            # A confident neural read counts as three passes: on real cards it read dates Tesseract's passes split on.
            readings += [(f"line_model/{index}", neural[0]) for index in range(3)]
        elif neural:
            readings.append(("line_model", neural[0]))

        def votes_of(texts) -> dict[tuple[str, ...], int]:
            counted: dict[tuple[str, ...], int] = {}
            for _, text in texts:
                dates = tuple(parsed.value for _, parsed in khmer.find_dates(text) if parsed.value)
                if len(dates) == expected:
                    counted[dates] = counted.get(dates, 0) + 1
            return counted

        for variant, source in preprocessing_variants(isolated)[:5]:
            for model in models:
                text = " ".join(line.text for line in ocr.read_region(source, (0.0, 0.0, 1.0, 1.0), model, mode=7))
                readings.append((variant, text))
                if hasattr(ocr, "reread"):
                    digits, _ = ocr.reread(source, (0.0, 0.0, 1.0, 1.0), model, alphabet, mode=7)
                    readings.append((f"{variant}/digits", digits))
            so_far = votes_of(readings)
            # Each pass is a separate Tesseract process. Once two passes confirm a trusted line-model reading
            # and none disagrees, the remaining variants cannot change which dates are reported.
            if trusted and len(so_far) == 1 and next(iter(so_far.values())) >= 5:
                break
        votes = votes_of(readings)
        if not votes:
            continue
        ranked = sorted(votes.items(), key=lambda item: -item[1])
        winner, count = ranked[0]
        tied = [dates for dates, votes_for in ranked if votes_for == count]
        consistent = [dates for dates in tied if name == "validity" and _ten_year_validity(*dates)]
        if len(tied) > 1 and len(consistent) == 1:
            # Passes split between readings (Khmer ៤/៨ look alike); the card is valid for ten years, and
            # exactly one of the tied readings fits that, so the misread digit is in the others.
            winner, tied = consistent[0], consistent
        if count < 2 or len(tied) > 1:
            continue
        agreed = count >= 3 and (len(ranked) == 1 or ranked[1][1] * 2 < count)
        printed = " ".join(".".join(reversed(value.split("-"))) for value in winner)
        found.append(OCRLine(text=printed, confidence=0.9 if agreed else 0.6, bbox=box,
                             notes=(f"FIELD_ROI:{name}", "DATE_ROW_REREAD", "CARD_ROW_LAYOUT",
                                    "DATE_PASSES_AGREED" if agreed else "FIELD_UNCERTAIN"),
                             raw_text="\n".join(f"[{variant}] {text}" for variant, text in readings)))
    return found


def read_khmer_fields(ocr, image: Image.Image, adapter, lines: list[OCRLine], located: bool) -> list[OCRLine]:
    if not hasattr(ocr, "read_region"):
        return []
    languages = ocr.available_languages()
    if "khm" not in languages:
        return []
    if located and adapter.layout.structured_rows:
        structured = _read_rows(ocr, image, adapter, lines)
        if structured is not None:
            return structured
    tagged = []
    for name in adapter.layout.khmer_field_regions:
        found = field_region(adapter, name, lines, located)
        if found is None:
            continue
        region, labelled = found
        if region[3] <= region[1] or region[2] <= region[0]:
            continue
        width, height = image.size
        crop = image.crop(tuple(round(value * (width if index % 2 == 0 else height)) for index, value in enumerate(region)))
        crop = ImageOps.expand(crop, border=8, fill="white")
        candidates = []
        mode = 7 if name == "full_name_local" else 6
        variants = preprocessing_variants(crop)
        for variant, source in variants:
            reads = ocr.read_region(source, (0.0, 0.0, 1.0, 1.0), ("khm",), mode=mode)
            candidates.append((f"{variant}/khm", _value(adapter, name, reads, labelled),
                               min((line.confidence for line in reads), default=0.0)))
        if "script/Khmer" in languages:
            for variant, source in (variants[0], variants[1]):
                reads = ocr.read_region(source, (0.0, 0.0, 1.0, 1.0), ("script/Khmer",), mode=mode)
                candidates.append((f"{variant}/script_Khmer", _value(adapter, name, reads, labelled),
                                   min((line.confidence for line in reads), default=0.0)))
        if name == "full_name_local":
            # Raw-line segmentation handles bold display fonts/security lines that
            # the normal single-line segmenter can reject as an empty row.
            for variant, source in (variants[0], variants[3], variants[4], variants[5]):
                reads = ocr.read_region(source, (0.0, 0.0, 1.0, 1.0), ("khm",), mode=13)
                candidates.append((f"raw_line_{variant}/khm", _value(adapter, name, reads, labelled),
                                   min((line.confidence for line in reads), default=0.0)))
        tagged.append(vote_field(name, candidates, region))
    return tagged
