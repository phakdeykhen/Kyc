"""Neural Khmer line model (anaksor-ocr recognizer) as a second reader of card rows and the MRZ."""

from datetime import date
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from kyc.documents.adapters.kh_national_id import CambodiaNationalIDAdapter
from kyc.documents.field_ocr import LINE_MODEL_TRUSTED, combine_line_model, vote_field
from kyc.domain.enums import CheckResult
from kyc.domain.identity import OCRLine
from kyc.mrz.reader import _line_model_lines
from kyc.ocr.khmer_line_model import ctc_greedy, input_shape, load_khmer_line_model

MODEL_DIR = Path(__file__).resolve().parents[1] / "var" / "models" / "khmer-line"
REGION = (0.3, 0.1, 0.9, 0.15)
# Synthetic data. Reproduces a production misread (17 December 2026): Tesseract read a data line whose
# expiry, expiry check digit and composite were all wrong yet consistent, so every check digit validated
# (expiry 2036-08-25 for the printed 2026-08-14).
TESSERACT_MRZ = ("IDKHM1234567897<<<<<<<<<<<<<<<", "9003152F3608256KHM<<<<<<<<<<<2", "SOK<<SOPHEA<<<<<<<<<<<<<<<<<<<")
TRUE_MRZ = ("IDKHM1234567897<<<<<<<<<<<<<<<", "9003152F2608145KHM<<<<<<<<<<<0", "SOK<<SOPHEA<<<<<<<<<<<<<<<<<<<")


def mrz_lines(texts, notes):
    return [OCRLine(text=text, confidence=0.9, bbox=(0.05, 0.7 + 0.08 * index, 0.95, 0.76 + 0.08 * index), notes=notes)
            for index, text in enumerate(texts)]


class DecodingTests(unittest.TestCase):
    def test_ctc_merges_repeats_and_drops_blanks(self):
        classes = ["", "ក", "ខ", " "]
        frames = [1, 1, 0, 1, 2, 2, 0, 0]  # ក ក _ ក ខ ខ _ _  → កកខ
        probabilities = np.full((1, len(frames), len(classes)), 0.01, np.float32)
        for step, index in enumerate(frames):
            probabilities[0, step, index] = 0.9
        text, score = ctc_greedy(probabilities, classes)[0]
        self.assertEqual(text, "កកខ")
        self.assertAlmostEqual(score, 0.9, places=5)

    def test_crops_use_the_trained_aspect_buckets(self):
        self.assertEqual(input_shape(40, 40), (64, 64))
        self.assertEqual(input_shape(400, 40), (480, 48))  # ratio 10
        self.assertEqual(input_shape(4000, 40), (576, 48))  # capped at ratio 12: memory, see MAX_RATIO

    def test_missing_or_altered_model_leaves_tesseract_alone(self):
        self.assertIsNone(load_khmer_line_model(None))
        self.assertIsNone(load_khmer_line_model("/nonexistent"))


class CombineTests(unittest.TestCase):
    def voted(self, text, agreed=True):
        candidates = [("a", text, 0.7), ("b", text, 0.7)] if agreed else [("a", text, 0.5), ("b", "ខុស", 0.5)]
        return vote_field("full_name_local", candidates, REGION)

    def test_agreement_raises_confidence(self):
        line = combine_line_model(self.voted("សុខ សុភា", agreed=False), ("សុខ សុភា", 0.93))
        self.assertEqual(line.text, "សុខ សុភា")
        self.assertIn("KHMER_READERS_AGREED", line.notes)
        self.assertNotIn("FIELD_UNCERTAIN", line.notes)
        self.assertGreaterEqual(line.confidence, 0.9)

    def test_confident_line_model_wins_a_disagreement_but_is_not_auto_accepted(self):
        # As on a real card: Tesseract's passes agreed on a reading missing a vowel; the line model was right.
        line = combine_line_model(self.voted("ចន ដារ៉ា"), ("មៈ ចាន់ ដារ៉ា", 0.97))
        self.assertEqual(line.text, "ចាន់ ដារ៉ា")  # label debris before the colon stripped
        self.assertIn("KHMER_READERS_DISAGREE", line.notes)
        self.assertLessEqual(line.confidence, 0.85)

    def test_unsure_line_model_does_not_override(self):
        # As on a real card: a vowel misread at a score just under the trusted threshold.
        line = combine_line_model(self.voted("សុខ សុភា"), ("សខ សុភា", LINE_MODEL_TRUSTED - 0.03))
        self.assertEqual(line.text, "សុខ សុភា")
        self.assertIn("line_model", line.raw_text)

    def test_no_reading_changes_nothing(self):
        voted = self.voted("ចាន់ ដារ៉ា")
        self.assertIs(combine_line_model(voted, None), voted)
        self.assertEqual(combine_line_model(voted, ("", 0.99)).text, "ចាន់ ដារ៉ា")


class MRZReaderTests(unittest.TestCase):
    adapter = CambodiaNationalIDAdapter()

    def extract(self, tesseract, neural):
        lines = mrz_lines(tesseract, ("MRZ_PASS",)) + (mrz_lines(neural, ("MRZ_PASS", "MRZ_LINE_MODEL")) if neural else [])
        return self.adapter.extract_fields({"FRONT": lines, "BACK": []})

    def test_check_digit_valid_misread_is_caught_by_the_second_reader(self):
        document = self.extract(TESSERACT_MRZ, TRUE_MRZ)
        self.assertEqual(document.expiry_date, date(2026, 8, 14))
        mrz = next(item for item in document.fields if item.field == "mrz")
        self.assertIn("MRZ_READERS_DISAGREE", mrz.flags)
        checks = {check.check_type: check for check in self.adapter.validate_fields(document, date(2026, 12, 16))}
        self.assertEqual(checks["MRZ"].result, CheckResult.REVIEW)
        self.assertIn("MRZ_READERS_DISAGREE", checks["MRZ"].reason_codes)
        self.assertEqual(checks["EXPIRY"].result, CheckResult.FAIL)  # the card expired in August

    def test_agreeing_readers_pass(self):
        document = self.extract(TRUE_MRZ, TRUE_MRZ)
        mrz = next(item for item in document.fields if item.field == "mrz")
        self.assertIn("MRZ_READERS_COMPARED", mrz.flags)
        checks = {check.check_type: check for check in self.adapter.validate_fields(document, date(2026, 7, 1))}
        self.assertEqual(checks["MRZ"].result, CheckResult.PASS)

    def test_without_the_line_model_behaviour_is_unchanged(self):
        document = self.extract(TRUE_MRZ, None)
        mrz = next(item for item in document.fields if item.field == "mrz")
        self.assertFalse({"MRZ_READERS_DISAGREE", "MRZ_READERS_COMPARED"} & set(mrz.flags))

    def test_mrz_lines_are_cropped_from_the_tesseract_rows(self):
        class Model:
            def recognize(self, crops):
                self.sizes = [crop.size for crop in crops]
                return [(text, 0.99) for text in TRUE_MRZ]

        class Engine:
            line_model = Model()

        tagged = mrz_lines(TESSERACT_MRZ, ("MRZ_PASS",)) + mrz_lines(TESSERACT_MRZ[:1], ("MRZ_PASS",))
        out = _line_model_lines(Engine(), Image.new("RGB", (1000, 630), "white"), tagged)
        self.assertEqual([line.text for line in out], list(TRUE_MRZ))
        self.assertEqual(len(Engine.line_model.sizes), 3)
        self.assertTrue(all("MRZ_LINE_MODEL" in line.notes for line in out))
        self.assertEqual(_line_model_lines(object(), Image.new("RGB", (10, 10)), tagged), [])


@unittest.skipUnless((MODEL_DIR / "khmer_rec_svtrv2_v4.onnx").is_file(), "anaksor line model not downloaded")
class PinnedModelTests(unittest.TestCase):
    def test_loading_turns_onnx_runtime_telemetry_off(self):
        from unittest import mock
        import onnxruntime
        with mock.patch.object(onnxruntime, "disable_telemetry_events") as disable:
            self.assertIsNotNone(load_khmer_line_model(str(MODEL_DIR)))
        disable.assert_called()

    def test_reads_a_rendered_mrz_line(self):
        from PIL import ImageDraw, ImageFont
        model = load_khmer_line_model(str(MODEL_DIR))
        self.assertIsNotNone(model)
        image = Image.new("RGB", (900, 60), "white")
        try:
            font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Courier New Bold.ttf", 36)
        except OSError:
            self.skipTest("no monospace font")
        ImageDraw.Draw(image).text((10, 10), TRUE_MRZ[1], font=font, fill="black")
        text, score = model.recognize([image])[0]
        self.assertEqual(text.replace(" ", ""), TRUE_MRZ[1])
        self.assertGreater(score, 0.9)


if __name__ == "__main__":
    unittest.main()
