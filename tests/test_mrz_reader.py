"""MRZ OCR provenance and mapping across independent OCR passes."""

import unittest

from PIL import Image

from kyc.domain.identity import OCRLine
from kyc.mrz.reader import read_mrz_lines
from kyc.mrz import parser as mrz_parser
from tests.mrz_build import td1, td3


class RegionOCR:
    def __init__(self, passes):
        self.passes = iter(passes)
        self.sizes = []

    def read_region(self, image, region, languages, alphabet, mode=6):
        self.sizes.append(image.size)
        return next(self.passes)


class MRZReaderTests(unittest.TestCase):
    def test_preserves_raw_ocr_and_maps_bbox_to_the_corrected_page(self):
        raw = td3()[1].replace("900315", "9OO315")
        line = OCRLine(text=raw, confidence=0.7, bbox=(0.1, 0.25, 0.9, 0.5))
        ocr = RegionOCR([[line], [], [], []])
        found = read_mrz_lines(ocr, Image.new("L", (1000, 700)), (0.0, 0.7, 1.0, 1.0))
        self.assertEqual(found[0].text, raw)
        self.assertEqual(found[0].bbox, (0.1, 0.775, 0.9, 0.85))
        self.assertIn("MRZ_PASS", found[0].notes)
        self.assertEqual(ocr.sizes, [(1000, 210), (1000, 210), (2000, 420), (1000, 210)])

    def test_deduplicates_equivalent_reads_but_keeps_distinct_candidates(self):
        first, second = td3()
        line = lambda text: OCRLine(text=text, confidence=0.9, bbox=(0.0, 0.0, 1.0, 0.1))
        ocr = RegionOCR([[line(first), line("PASSPORT")], [line(first.lower())], [line(second)], []])
        found = read_mrz_lines(ocr, Image.new("L", (1000, 700)), (0.0, 0.7, 1.0, 1.0))
        self.assertEqual([item.text for item in found], [first, second])


class FallbackOCR(RegionOCR):
    def __init__(self, passes, fallback=None):
        super().__init__(passes)
        self.mrz_fallback = fallback


class MRZFallbackModelTests(unittest.TestCase):
    """tessdata_best's English model reads '<' as K/L; the default model is tried when no MRZ validates."""

    @staticmethod
    def lines(texts):
        return [OCRLine(text=text, confidence=0.9, bbox=(0.0, index / 3, 1.0, (index + 1) / 3)) for index, text in enumerate(texts)]

    def test_default_model_is_read_when_the_first_gives_no_valid_mrz(self):
        good = td1(surname="KHON", given="PISETH")
        garbled = [good[0], good[1].replace("2", "Z"), "KHONKLKLPISETHKLKLKLKLKLKLKLKLKL"]
        fallback = RegionOCR([self.lines(good), [], [], []])
        ocr = FallbackOCR([self.lines(garbled), [], [], []], fallback)
        found = read_mrz_lines(ocr, Image.new("L", (1000, 700)), (0.0, 0.62, 1.0, 1.0))
        rescued = [line for line in found if "MRZ_DEFAULT_MODEL" in line.notes]
        self.assertEqual([line.text for line in rescued], good[1:])  # line 1 was already read; deduplicated
        self.assertTrue(mrz_parser.read([line.text for line in found]).mrz_valid)

    def test_default_model_is_not_run_when_the_first_mrz_validates(self):
        fallback = RegionOCR([])  # any call would raise StopIteration
        ocr = FallbackOCR([self.lines(td1()), [], [], []], fallback)
        found = read_mrz_lines(ocr, Image.new("L", (1000, 700)), (0.0, 0.62, 1.0, 1.0))
        self.assertFalse(any("MRZ_DEFAULT_MODEL" in line.notes for line in found))
        self.assertEqual(fallback.sizes, [])

    def test_engine_offers_a_fallback_only_with_a_custom_model_folder(self):
        from kyc.ocr.tesseract import TesseractOCREngine
        self.assertIsNone(TesseractOCREngine().mrz_fallback)
        fallback = TesseractOCREngine(tessdata_dir="/models/tessdata-best").mrz_fallback
        self.assertIsNotNone(fallback)
        self.assertIsNone(fallback.tessdata_dir)
