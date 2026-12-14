import unittest
from datetime import date

from kyc.documents.adapters import adapter_for
from kyc.documents.kh_name_match import CONSISTENT, INCONSISTENT, khmer_skeleton, latin_skeleton, name_consistency
from kyc.domain.enums import DocumentType
from kyc.domain.identity import OCRLine
from tests.mrz_build import td1


class Skeletons(unittest.TestCase):
    def test_romanization_variants_share_a_skeleton(self):
        for khmer, latin in (("ខុន", "KHON"), ("ពិសិដ្ឋ", "PISETH"), ("ភក្តី", "PHAKDEY"), ("ភក្តី", "PHEAKDEY"),
                             ("ឃឿន", "KHOEURN"), ("សៀង", "SIENG"), ("សុផាត", "SOPHAT"), ("ណាង", "NANG")):
            reduced = khmer_skeleton(khmer)
            self.assertEqual(__import__("re").sub(r"(.)\1+", r"\1", reduced), latin_skeleton(latin), (khmer, latin))


class Consistency(unittest.TestCase):
    def test_same_name_is_consistent_even_with_a_wrong_vowel(self):
        self.assertGreaterEqual(name_consistency("ខុន ពិសិដ្ឋ", "KHON", "PISETH"), CONSISTENT)
        self.assertGreaterEqual(name_consistency("ខ្ន ពិសិដ្ឋ", "KHON", "PISETH"), CONSISTENT)

    def test_different_name_is_inconsistent(self):
        self.assertLess(name_consistency("សៀង សុផាត", "REN", "RANIT"), INCONSISTENT)
        self.assertLess(name_consistency("ឃឿន ចែម", "NANG", "PHANY"), INCONSISTENT)

    def test_nothing_to_compare(self):
        self.assertIsNone(name_consistency("", "KHON", "PISETH"))
        self.assertIsNone(name_consistency("ខុន", None, None))


class AdapterCheck(unittest.TestCase):
    def check(self, khmer_name, surname, given):
        adapter = adapter_for(DocumentType.KH_NATIONAL_ID)
        lines = [OCRLine(text=khmer_name, confidence=0.9, bbox=(0.3, 0.05, 0.9, 0.15), notes=("FIELD_ROI:full_name_local",))]
        lines += [OCRLine(text=text, confidence=0.9, bbox=(0.0, 0.7 + i / 10, 1.0, 0.78 + i / 10), notes=("MRZ_PASS",))
                  for i, text in enumerate(td1(surname=surname, given=given))]
        document = adapter.extract_fields({"FRONT": lines})
        return next((c for c in adapter.validate_fields(document, date(2026, 12, 14)) if c.check_type == "KHMER_NAME_MRZ"), None)

    def test_mismatch_goes_to_review(self):
        check = self.check("សៀង សុផាត", "REN", "RANIT")
        self.assertEqual((check.result.value, check.reason_codes), ("REVIEW", ("KHMER_NAME_MRZ_MISMATCH",)))

    def test_consistent_is_evidence_and_keeps_the_khmer_reading(self):
        check = self.check("ខ្ន ពិសិដ្ឋ", "KHON", "PISETH")
        self.assertEqual((check.result.value, check.reason_codes), ("PASS", ("KHMER_NAME_MRZ_CONSISTENT",)))


if __name__ == "__main__":
    unittest.main()
