"""Text-line boxes on any photo: an ID card, a printed page, a sign.

Used by the superadmin OCR resource library, which keeps an original photo with the lines the
system found on it (and what it read) so OCR can be checked and improved. Not part of the
verification pipeline, which reads cards row by row with their known layout (card_rows.py).

Method: ink is found with a local (adaptive) threshold, so uneven light and card backgrounds
matter less; frames, rules and photos are dropped as too large; the remaining glyphs are joined
sideways (Khmer vowels and subscripts also upwards and downwards) into phrases, and each
phrase's bounding box is a line. Boxes are in the original image's pixels, top to bottom.
"""

from copy import copy
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps

ANALYSIS_LONG_SIDE = 1600
MAX_LINES = 200


@dataclass(frozen=True)
class TextLine:
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in original pixels

    def padded(self, size: tuple[int, int], pad: float = 0.18) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = self.box
        margin = round((y1 - y0) * pad)
        return max(0, x0 - margin), max(0, y0 - margin), min(size[0], x1 + margin), min(size[1], y1 + margin)


def _ink(gray: np.ndarray) -> np.ndarray:
    block = max(15, (min(gray.shape) // 40) | 1)
    mask = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, 12)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def find_lines(image: Image.Image, ocr=None, languages=("khm", "eng")) -> list[TextLine]:
    """Line boxes from Tesseract's sparse layout analysis (good on cards with portraits and patterns),
    completed by detect_text_lines() where Tesseract found nothing (good on clean printed pages)."""
    image = ImageOps.exif_transpose(image)
    found: list[tuple[int, int, int, int]] = []
    if ocr is not None:
        sparse = copy(ocr)
        sparse.psm = 11
        try:
            for line in sparse.read_lines(image.convert("RGB"), languages):
                if line.confidence >= 0.3 and len(line.text.replace(" ", "")) >= 2:
                    x0, y0, x1, y1 = line.bbox
                    found.append((round(x0 * image.width), round(y0 * image.height), round(x1 * image.width), round(y1 * image.height)))
        except Exception:  # noqa: BLE001 - layout analysis is a help; the detector below still runs
            found = []
    # Where Tesseract found enough lines, its line height bounds the detector: taller boxes are
    # rows run together with a portrait or a background pattern.
    tallest = float(np.median([y1 - y0 for _, y0, _, y1 in found])) * 1.6 if len(found) >= 3 else float("inf")
    for line in detect_text_lines(image):
        area = (line.box[2] - line.box[0]) * (line.box[3] - line.box[1])
        if line.box[3] - line.box[1] <= tallest and all(_overlap(line.box, other) < 0.3 * area for other in found):
            found.append(line.box)
    if not found:
        return []
    typical = float(np.median([y1 - y0 for _, y0, _, y1 in found]))
    found = [box for box in found if typical * 0.4 <= box[3] - box[1] <= typical * 3.5 and box[2] - box[0] >= typical]
    # Tesseract and the detector may both cut one phrase differently: drop boxes inside a larger one.
    found.sort(key=lambda box: -(box[2] - box[0]) * (box[3] - box[1]))
    kept: list[tuple[int, int, int, int]] = []
    for box in found:
        area = (box[2] - box[0]) * (box[3] - box[1])
        if all(_overlap(box, other) < 0.6 * area for other in kept):
            kept.append(box)
    kept.sort(key=lambda box: (round((box[1] + box[3]) / 2 / max(1.0, typical)), box[0]))
    return [TextLine(box) for box in kept[:MAX_LINES]]


def detect_text_lines(image: Image.Image) -> list[TextLine]:
    image = ImageOps.exif_transpose(image).convert("L")
    scale = min(1.0, ANALYSIS_LONG_SIDE / max(image.size))
    small = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS) \
        if scale < 1 else image
    gray = np.asarray(small, np.uint8)
    height, width = gray.shape
    mask = _ink(gray)

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    heights = np.array([stats[i, cv2.CC_STAT_HEIGHT] for i in range(1, count)
                        if 4 <= stats[i, cv2.CC_STAT_HEIGHT] <= height * 0.15 and stats[i, cv2.CC_STAT_AREA] >= 8])
    if not len(heights):
        return []
    # Text of several sizes (a card's MRZ is larger than its Khmer rows): look for lines at each typical
    # letter height, then keep the boxes that are not part of a larger line.
    sizes: list[int] = []
    for percentile in (50, 75, 90, 97):
        size = max(6, int(np.percentile(heights, percentile)))
        if not sizes or size > sizes[-1] * 1.3:
            sizes.append(size)
    found = [box for size in sizes for box in _lines_at(mask, count, labels, stats, size, width)]
    found.sort(key=lambda box: -(box[2] - box[0]) * (box[3] - box[1]))
    kept: list[tuple[int, int, int, int]] = []
    for box in found:
        area = (box[2] - box[0]) * (box[3] - box[1])
        if all(_overlap(box, other) < 0.5 * area for other in kept):
            kept.append(box)
    row = max(1.0, sizes[0] / scale)
    lines = [TextLine((round(x0 / scale), round(y0 / scale), round(x1 / scale), round(y1 / scale))) for x0, y0, x1, y1 in kept]
    lines.sort(key=lambda line: (round((line.box[1] + line.box[3]) / 2 / row), line.box[0]))
    return lines[:MAX_LINES]


def _overlap(a, b) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _lines_at(mask, count, labels, stats, text_height: int, width: int) -> list[tuple[int, int, int, int]]:
    # Keep glyph-sized ink only: frames, table rules, portraits and stains are larger or longer.
    keep = np.zeros(count, bool)
    for i in range(1, count):
        w, h, area = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT], stats[i, cv2.CC_STAT_AREA]
        keep[i] = area >= 4 and h <= text_height * 3 and w <= max(text_height * 20, width * 0.35)
    glyphs = np.where(keep[labels], 255, 0).astype(np.uint8)

    # Join letters into words and words into phrases; a wider gap (a column break) splits them.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, round(text_height * 1.0)), max(1, round(text_height * 0.3))))
    joined = cv2.dilate(glyphs, kernel)
    contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        region = glyphs[y:y + h, x:x + w]
        ys, xs = np.nonzero(region)
        if not len(xs):
            continue
        boxes.append([x + int(xs.min()), y + int(ys.min()), x + int(xs.max()) + 1, y + int(ys.max()) + 1, int(len(xs))])
    boxes = _attach_marks([part for box in boxes for part in _split_rows(glyphs, box, text_height)], text_height)

    lines = []
    for x0, y0, x1, y1, ink in boxes:
        w, h = x1 - x0, y1 - y0
        if h < text_height * 0.7 or w < text_height * 1.5 or h > text_height * 3 or ink < text_height * text_height * 0.8:
            continue  # specks, dust, lone marks, large drawings, and blocks of several lines (another size finds those)
        lines.append((x0, y0, x1, y1))
    return lines


def _split_rows(glyphs: np.ndarray, box: list[int], text_height: int) -> list[list[int]]:
    """Closely spaced rows (as on ID cards) join into one block: cut it where its ink thins out."""
    x0, y0, x1, y1, _ = box
    if y1 - y0 <= text_height * 1.8:
        return [box]
    region = glyphs[y0:y1, x0:x1] > 0
    profile = region.sum(axis=1).astype(float)
    kernel = max(1, text_height // 6)
    profile = np.convolve(profile, np.ones(kernel) / kernel, mode="same")
    threshold = profile.max() * 0.12
    rows, start = [], None
    for y, value in enumerate(profile):
        if value > threshold and start is None:
            start = y
        elif value <= threshold and start is not None:
            rows.append((start, y))
            start = None
    if start is not None:
        rows.append((start, len(profile)))
    # Thin bands (vowel marks between two rows) belong to the nearer row rather than standing alone.
    rows = [row for row in rows if row[1] - row[0] >= text_height * 0.4] or [(0, len(profile))]
    if len(rows) == 1:
        return [box]
    parts = []
    edges = [0, *[(a[1] + b[0]) // 2 for a, b in zip(rows, rows[1:])], len(profile)]
    for top, bottom in zip(edges, edges[1:]):
        ys, xs = np.nonzero(region[top:bottom])
        if len(xs):
            parts.append([x0 + int(xs.min()), y0 + top + int(ys.min()), x0 + int(xs.max()) + 1, y0 + top + int(ys.max()) + 1, int(len(xs))])
    return parts


def _attach_marks(boxes: list[list[int]], text_height: int) -> list[list[int]]:
    """Khmer vowels and subscripts above or below a word can end up as separate small boxes:
    fold each into the word box it sits over or under."""
    boxes = sorted(boxes, key=lambda box: -(box[3] - box[1]))
    merged: list[list[int]] = []
    for box in boxes:
        x0, y0, x1, y1, ink = box
        if y1 - y0 < text_height * 0.8:
            for host in merged:
                overlap = min(x1, host[2]) - max(x0, host[0])
                gap = max(host[1] - y1, y0 - host[3])
                if overlap > 0.5 * (x1 - x0) and gap < text_height * 0.6 and host[3] - host[1] >= text_height * 0.7:
                    host[:] = [min(x0, host[0]), min(y0, host[1]), max(x1, host[2]), max(y1, host[3]), host[4] + ink]
                    break
            else:
                merged.append(list(box))
        else:
            merged.append(list(box))
    return merged
