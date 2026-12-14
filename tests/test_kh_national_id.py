from datetime import date
import unittest

from kyc.documents import khmer
from kyc.documents.adapters import adapter_for
from kyc.documents.adapters.kh_national_id import find_label
from kyc.documents.refine import NumericRefinement, refine_numeric_words
from kyc.domain.enums import CheckResult, DocumentType
from kyc.domain.identity import OCRLine, OCRWord
from tests.mrz_build import td1

TODAY = date(2026, 10, 5)


def line(text, y, confidence=0.95):
    return OCRLine(text=text, confidence=confidence, bbox=(0.3, y, 0.9, y + 0.05))


def front_lines(**overrides):
    values = {"number": "០១០២០៣០៤០", "dob": "១៥.០៣.១៩៩០", "validity": "០១.០១.២០២០ ដល់ថ្ងៃ ៣១.១២.២០២៩",
              "name": "គោត្តនាម និងនាម: សុខ សុភា", "address_conf": 0.95} | overrides
    return [line("ព្រះរាជាណាចក្រកម្ពុជា", 0.02), line("អត្តសញ្ញាណប័ណ្ណ", 0.08), line(values["number"], 0.15),
            line(values["name"], 0.25), line("SOK SOPHEA", 0.31),
            line(f"ថ្ងៃខែឆ្នាំកំណើត: {values['dob']} ភេទ: ស្រី កម្ពស់: ១៦០ ស.ម", 0.40),
            line("ទីកន្លែងកំណើត: ភ្នំពេញ", 0.48), line("អាសយដ្ឋាន: ផ្ទះលេខ ១២ ផ្លូវ ២៧១", 0.56),
            line("សង្កាត់ ទឹកល្អក់", 0.62, values["address_conf"]), line(f"សុពលភាព: {values['validity']}", 0.70),
            line("ភិនភាគ: ប្រជ្រុយ", 0.78)]


BACK = [line(text, 0.7 + index * 0.08) for index, text in enumerate(td1())]  # valid ICAO TD1 (printed on the front)
# What OCR finds on the real card's back: a heading by the fingerprint/seal area, no identity text, no MRZ.
CARD_BACK = [line("ព្រះរាជាណាចក្រកម្ពុជា", 0.1)]


class KhmerNormalizationTests(unittest.TestCase):
    def test_dates_in_both_digit_scripts(self):
        self.assertEqual(khmer.parse_date("១៥.០៣.១៩៩០").value, "1990-03-15")
        self.assertEqual(khmer.parse_date("15/03/1990").value, "1990-03-15")
        self.assertEqual(khmer.parse_date("31.02.2000").flags, ("INVALID_DATE",))
        self.assertIsNone(khmer.parse_date("no date").value)

    def test_mixed_digit_scripts_are_flagged_not_hidden(self):
        result = khmer.parse_date("១៥.០៣.9៩៩០")
        self.assertIn("MIXED_DIGIT_SCRIPTS", result.flags)
        self.assertEqual(result.value, "9990-03-15")  # converted literally, never "corrected"

    def test_height_in_khmer_digits_is_read_in_centimetres(self):
        self.assertEqual(khmer.parse_height("១៦៥ ស.ម").value, "165 cm")
        self.assertEqual(khmer.parse_height("158 សាម").value, "158 cm")
        # A misread with an extra digit is left for a reviewer, not guessed.
        self.assertIsNone(khmer.parse_height("១៧១០ សម").value)
        self.assertIsNone(khmer.parse_height("ឆ្នាំង").value)

    def test_sex_names_and_invisible_characters(self):
        self.assertEqual(khmer.parse_sex("ប្រុស").value, "M")
        self.assertEqual(khmer.parse_sex("ស្រី").value, "F")
        self.assertEqual(khmer.parse_sex("?").flags, ("SEX_UNRECOGNIZED",))
        self.assertEqual(khmer.latin_name(" sok​ sophea ").value, "SOK SOPHEA")
        self.assertEqual(khmer.khmer_text("SOK").flags, ("EXPECTED_KHMER_SCRIPT",))
        self.assertEqual(khmer.clean("សុខ​  សុភា"), "សុខ សុភា")

    def test_fuzzy_label_matching_tolerates_ocr_noise(self):
        self.assertEqual(find_label("ថ្ងៃខែឆ្នាំកំណើត: x", "ថ្ងៃខែឆ្នាំកំណើត", 0.78)[2], False)
        self.assertTrue(find_label("ថ្លែខែឆ្នាំកំណើត: x", "ថ្ងៃខែឆ្នាំកំណើត", 0.78)[2])
        self.assertIsNone(find_label("SOK SOPHEA", "ថ្ងៃខែឆ្នាំកំណើត", 0.78))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = adapter_for(DocumentType.KH_NATIONAL_ID)

    def test_registry_only_claims_implemented_adapters(self):
        self.assertIsNotNone(self.adapter)
        self.assertIsNone(adapter_for(DocumentType.DRIVING_LICENSE))  # no adapter yet
        self.assertEqual(self.adapter.required_sides(), ("FRONT", "BACK"))

    def test_classification_of_sides_and_other_documents(self):
        front = self.adapter.classify(front_lines(), "FRONT")
        self.assertEqual((front.document_type, front.document_side), (DocumentType.KH_NATIONAL_ID, "FRONT"))
        self.assertGreaterEqual(front.confidence, 0.9)
        # Real cards print the "IDKHM" MRZ under the portrait; the back is a fingerprint/seal area.
        mrz_side = self.adapter.classify(front_lines() + BACK, "FRONT")
        self.assertEqual(mrz_side.document_side, "FRONT")
        self.assertGreater(mrz_side.confidence, front.confidence - 0.01)
        back = self.adapter.classify([line("ព្រះរាជាណាចក្រកម្ពុជា", 0.1), line("<<<<<<<<<<<<<<<<<<<<<<<<<<", 0.8)], "BACK")
        self.assertEqual(back.document_side, "BACK", "MRZ-like noise without the card's own MRZ is not a front")
        passport = self.adapter.classify([line("KINGDOM OF CAMBODIA PASSPORT", 0.1), line("P<KHMSOK<<SOPHEA<<<<<<<<<<<<<<<<<<<<<<<<<<<", 0.8)], "FRONT")
        self.assertEqual(passport.document_type, DocumentType.KH_PASSPORT)  # the more specific card type
        unknown = self.adapter.classify([line("hello world", 0.1)], "FRONT")
        self.assertEqual((unknown.document_type, unknown.confidence), (DocumentType.UNKNOWN, 0.0))

    def test_extraction_produces_canonical_fields_with_provenance(self):
        document = self.adapter.extract_fields({"FRONT": front_lines(), "BACK": BACK})
        self.assertEqual(document.document_number, "010203040")
        self.assertEqual(document.full_name_local, "សុខ សុភា")
        self.assertEqual(document.full_name, "SOK SOPHEA")
        self.assertEqual(str(document.date_of_birth), "1990-03-15")
        self.assertEqual(document.sex, "F")
        self.assertEqual(document.place_of_birth, "ភ្នំពេញ")
        self.assertEqual(document.address, "ផ្ទះលេខ ១២ ផ្លូវ ២៧១ សង្កាត់ ទឹកល្អក់")
        self.assertEqual((str(document.issue_date), str(document.expiry_date)), ("2020-01-01", "2029-12-31"))
        self.assertTrue(document.mrz.startswith("IDKHM010203040"))
        self.assertIsNone(document.issuing_authority)  # not on the card: null, never invented
        fields = {item.field: item for item in document.fields}
        self.assertEqual(fields["date_of_birth"].raw_value, "១៥.០៣.១៩៩០")
        self.assertEqual(fields["nationality"].source, "DERIVED")
        self.assertIn("CHECK_DIGITS_VALID", fields["mrz"].flags)
        self.assertTrue(all(item.bbox for item in document.fields if item.source == "OCR" and item.normalized_value))

    def test_clean_card_validates_and_engines_not_built_are_unavailable(self):
        document = self.adapter.extract_fields({"FRONT": front_lines(), "BACK": BACK})
        results = {check.check_type: check.result for check in self.adapter.validate_fields(document, TODAY)}
        for name in ("REQUIRED_FIELDS", "DOCUMENT_NUMBER_FORMAT", "DATE_CONSISTENCY", "EXPIRY", "OCR_CONFIDENCE", "SCRIPT_CONSISTENCY"):
            self.assertEqual(results[name], CheckResult.PASS, name)
        self.assertEqual(results["MRZ"], CheckResult.PASS)  # check digits valid: consistent, not "authentic"
        self.assertEqual(results["MRZ_CONSISTENCY"], CheckResult.PASS)
        self.assertEqual(results["BARCODE"], CheckResult.NOT_APPLICABLE)  # Phase 7: engine ran, no code on this card
        self.assertEqual(results["PORTRAIT"], CheckResult.UNAVAILABLE)

    def test_wrapped_value_takes_the_weakest_line_confidence(self):
        document = self.adapter.extract_fields({"FRONT": front_lines(address_conf=0.5), "BACK": BACK})
        self.assertEqual({item.field: item for item in document.fields}["address"].confidence, 0.5)
        checks = {check.check_type: check for check in self.adapter.validate_fields(document, TODAY)}
        self.assertEqual(checks["OCR_CONFIDENCE"].result, CheckResult.REVIEW)
        self.assertIn("address", checks["OCR_CONFIDENCE"].details["fields"])

    def test_problems_are_flagged_for_review_or_fail(self):
        cases = [
            ({"validity": "០១.០១.២០១០ ដល់ថ្ងៃ ៣១.១២.២០១៩"}, "EXPIRY", CheckResult.FAIL, "EXPIRED_DOCUMENT"),
            ({"dob": "១៥.០៣.9៩៩០"}, "SCRIPT_CONSISTENCY", CheckResult.REVIEW, "MIXED_DIGIT_SCRIPTS"),
            ({"dob": "១៥.០៣.9៩៩០"}, "DATE_CONSISTENCY", CheckResult.REVIEW, "DATE_OF_BIRTH_IMPOSSIBLE"),
            ({"validity": "០១.០១.២០២០ ដល់ថ្ងៃ ៣១.១២.២០៤០"}, "DATE_CONSISTENCY", CheckResult.REVIEW, "UNUSUAL_VALIDITY_PERIOD"),
            ({"number": "១២៣៤"}, "REQUIRED_FIELDS", CheckResult.FAIL, "CRITICAL_FIELD_MISSING"),
            ({"name": "គោត្តនាម និងនាម:"}, "REQUIRED_FIELDS", CheckResult.FAIL, "CRITICAL_FIELD_MISSING"),
        ]
        for overrides, check_type, result, code in cases:
            with self.subTest(code=code, overrides=overrides):
                # No MRZ on this back, so the MRZ cannot stand in for unreadable front fields.
                document = self.adapter.extract_fields({"FRONT": front_lines(**overrides), "BACK": []})
                check = {c.check_type: c for c in self.adapter.validate_fields(document, TODAY)}[check_type]
                self.assertEqual(check.result, result)
                self.assertIn(code, check.reason_codes)

    def test_mrz_fills_an_unreadable_visual_field_and_says_so(self):
        document = self.adapter.extract_fields({"FRONT": front_lines(number="១២៣៤"), "BACK": BACK})
        number = {item.field: item for item in document.fields}["document_number"]
        self.assertEqual((number.normalized_value, number.source), ("010203040", "MRZ"))
        self.assertIn("FROM_MRZ", number.flags)
        checks = {c.check_type: c for c in self.adapter.validate_fields(document, TODAY)}
        self.assertEqual(checks["REQUIRED_FIELDS"].result, CheckResult.PASS)

    def test_mrz_visual_disagreement_is_reported_not_resolved(self):
        document = self.adapter.extract_fields({"FRONT": front_lines(dob="១៥.០៣.១៩៩១"), "BACK": BACK})
        self.assertEqual(str(document.date_of_birth), "1991-03-15")  # the visual value is kept
        check = {c.check_type: c for c in self.adapter.validate_fields(document, TODAY)}["MRZ_CONSISTENCY"]
        self.assertEqual(check.result, CheckResult.REVIEW)
        self.assertEqual(check.reason_codes, ("MRZ_VISUAL_DATE_OF_BIRTH_MISMATCH",))
        self.assertEqual(check.details["field_consistency"]["document_number"], "MATCH")

    def test_corrupted_mrz_fails_its_check_digits(self):
        corrupted = [line(text.replace("900315", "900316"), 0.8) for text in td1()]
        document = self.adapter.extract_fields({"FRONT": front_lines(), "BACK": corrupted})
        check = {c.check_type: c for c in self.adapter.validate_fields(document, TODAY)}["MRZ"]
        self.assertEqual(check.result, CheckResult.REVIEW)
        self.assertIn("MRZ_CHECK_DIGIT_FAILED", check.reason_codes)
        self.assertFalse(check.details["check_digit_results"]["date_of_birth"]["valid"])

    def test_label_value_on_the_next_line(self):
        lines = front_lines()
        lines[3] = line("គោត្តនាម និងនាម:", 0.25)
        lines.insert(4, line("សុខ សុភា", 0.28))
        document = self.adapter.extract_fields({"FRONT": lines, "BACK": BACK})
        self.assertEqual(document.full_name_local, "សុខ សុភា")
        self.assertIn("VALUE_ON_NEXT_LINE", {item.field: item for item in document.fields}["full_name_local"].flags)


class FakeReader:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def reread(self, image, bbox, languages, alphabet, mode=7):
        self.calls.append(mode)
        return self.answers[mode]


class NumericRefinementTests(unittest.TestCase):
    spec = NumericRefinement(("script/Khmer",), khmer.KHMER_DIGITS + "./")

    def numeric_line(self, text="09០២០៣០៤០"):
        word = OCRWord(text=text, confidence=0.7, bbox=(0.1, 0.1, 0.3, 0.15))
        return OCRLine(text=text, confidence=0.7, bbox=word.bbox, words=(word,))

    def test_disagreeing_reread_replaces_text_and_is_noted(self):
        [result] = refine_numeric_words(FakeReader({7: ("០១០២០៣០៤០", 0.9)}), None, [self.numeric_line()], self.spec)
        self.assertEqual(result.text, "០១០២០៣០៤០")
        self.assertIn("OCR_PASSES_DISAGREED", result.words[0].notes)

    def test_zero_confidence_reread_needs_a_confirming_pass(self):
        agreed = FakeReader({7: ("០១០២០៣០៤០", 0.0), 8: ("០១០២០៣០៤០", 0.0)})
        [result] = refine_numeric_words(agreed, None, [self.numeric_line()], self.spec)
        self.assertIn("CONSTRAINED_PASSES_AGREED", result.words[0].notes)
        self.assertEqual(agreed.calls, [7, 8])
        disagreed = FakeReader({7: ("០១០២០៣០៤០", 0.0), 8: ("០៧០២០៣០៤០", 0.0)})
        [result] = refine_numeric_words(disagreed, None, [self.numeric_line()], self.spec)
        self.assertEqual(result.text, "09០២០៣០៤០")
        self.assertIn("NUMERIC_REREAD_REJECTED", result.words[0].notes)

    def test_structure_changing_reread_is_rejected(self):
        [result] = refine_numeric_words(FakeReader({7: ("១៥០៣១៩៩០", 0.95)}), None, [self.numeric_line("១៥.0៣.9៩៩០")], self.spec)
        self.assertEqual(result.text, "១៥.0៣.9៩៩០")
        self.assertIn("NUMERIC_REREAD_REJECTED", result.words[0].notes)

    def test_non_numeric_words_are_untouched(self):
        reader = FakeReader({})
        word = OCRWord(text="សុខ", confidence=0.9, bbox=(0, 0, 0.1, 0.1))
        original = OCRLine(text="សុខ", confidence=0.9, bbox=word.bbox, words=(word,))
        self.assertEqual(refine_numeric_words(reader, None, [original], self.spec), [original])
        self.assertEqual(reader.calls, [])


def nssf_front(**overrides):
    values = {"member": "លេខសមាជិក: ០០១២៣៤៥៦៧៨", "name": "គោត្តនាម និងនាម: ចាន់ ដារ៉ា", "expiry": None} | overrides
    lines = [line("ព្រះរាជាណាចក្រកម្ពុជា", 0.02), line("បេឡាជាតិរបបសន្តិសុខសង្គម", 0.08),
             line(f"ប័ណ្ណសមាជិក {values['member']}", 0.18), line(values["name"], 0.26), line("CHAN DARA", 0.32),
             line("ភេទ: ប្រុស ថ្ងៃខែឆ្នាំកំណើត: ០២.០៧.១៩៨៨", 0.40), line("លេខអត្តសញ្ញាណប័ណ្ណ: ០៩០៨០៧០៦០", 0.48),
             line("ឈ្មោះសហគ្រាស: ក្រុមហ៊ុន អង្គរ ផលិតកម្ម", 0.56), line("ថ្ងៃចេញប័ណ្ណ: ១០.០៥.២០២២", 0.64)]
    if values["expiry"]:
        lines.append(line(f"ផុតកំណត់: {values['expiry']}", 0.72))
    return lines


NSSF_BACK = [line("ចំណាំ៖ ប័ណ្ណនេះជាកម្មសិទ្ធិរបស់ ប.ស.ស", 0.2), line("សូមបង្ហាញប័ណ្ណនេះ នៅពេលទទួលសេវា", 0.3)]


class NSSFAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = adapter_for(DocumentType.KH_NSSF)

    def test_registered_with_its_own_sides_and_version(self):
        from kyc.documents.requirements import requirement_for
        self.assertEqual(self.adapter.version, "KH-NSSF-ADAPTER-2026.10.1")
        self.assertEqual(requirement_for(DocumentType.KH_NSSF).sides, self.adapter.required_sides())

    def test_extracts_member_card_fields(self):
        document = self.adapter.extract_fields({"FRONT": nssf_front(), "BACK": NSSF_BACK})
        fields = {item.field: item.normalized_value for item in document.fields}
        self.assertEqual(document.document_number, "0012345678")
        self.assertEqual(fields["national_id_number"], "090807060")
        self.assertEqual(document.full_name_local, "ចាន់ ដារ៉ា")
        self.assertEqual(document.full_name, "CHAN DARA")
        self.assertEqual((document.sex, str(document.date_of_birth), str(document.issue_date)), ("M", "1988-07-02", "2022-05-10"))
        # "ឈ្មោះ" (name) inside "ឈ្មោះសហគ្រាស" (enterprise name) must not steal the employer line.
        self.assertEqual(fields["employer"], "ក្រុមហ៊ុន អង្គរ ផលិតកម្ម")
        self.assertIsNone(document.expiry_date)
        self.assertIsNone(document.mrz)

    def test_validation_handles_cards_without_expiry_or_mrz(self):
        document = self.adapter.extract_fields({"FRONT": nssf_front(), "BACK": NSSF_BACK})
        checks = {check.check_type: check for check in self.adapter.validate_fields(document, TODAY)}
        self.assertEqual(checks["EXPIRY"].result, CheckResult.NOT_APPLICABLE)
        self.assertEqual(checks["MRZ"].result, CheckResult.NOT_APPLICABLE)
        self.assertEqual(checks["NATIONAL_ID_NUMBER_FORMAT"].result, CheckResult.PASS)
        for name in ("REQUIRED_FIELDS", "DOCUMENT_NUMBER_FORMAT", "DATE_CONSISTENCY", "OCR_CONFIDENCE"):
            self.assertEqual(checks[name].result, CheckResult.PASS, name)
        expired = self.adapter.extract_fields({"FRONT": nssf_front(expiry="០១.០១.២០២៤"), "BACK": NSSF_BACK})
        self.assertEqual({c.check_type: c for c in self.adapter.validate_fields(expired, TODAY)}["EXPIRY"].result, CheckResult.FAIL)

    def test_unexpected_number_shapes_are_flagged(self):
        short = self.adapter.extract_fields({"FRONT": nssf_front(member="លេខសមាជិក: ១២៣៤"), "BACK": NSSF_BACK})
        check = {c.check_type: c for c in self.adapter.validate_fields(short, TODAY)}["REQUIRED_FIELDS"]
        self.assertEqual(check.result, CheckResult.FAIL)  # member number unreadable → critical
        self.assertIn("NUMBER_NOT_FOUND", {f.field: f for f in short.fields}["document_number"].flags)

    def test_each_khmer_adapter_recognizes_the_other_card(self):
        nid = adapter_for(DocumentType.KH_NATIONAL_ID)
        self.assertEqual(nid.classify(nssf_front(), "FRONT").document_type, DocumentType.KH_NSSF)
        self.assertEqual(self.adapter.classify(front_lines(), "FRONT").document_type, DocumentType.KH_NATIONAL_ID)
        self.assertEqual(self.adapter.classify(nssf_front(), "FRONT").document_type, DocumentType.KH_NSSF)
        back = self.adapter.classify(NSSF_BACK, "BACK")
        self.assertEqual(back.document_side, "BACK")


class RealCardLayoutTests(unittest.TestCase):
    """Phase 18 real-card test: the MRZ shares the portrait side and is often read with filler noise."""

    def setUp(self):
        self.adapter = adapter_for(DocumentType.KH_NATIONAL_ID)
        self.mrz = td1()   # IDKHM…, 9003152F2912316KHM<<<<<<<<<<<4, SOK<<SOPHEA…

    def test_issuer_misread_by_one_letter_still_identifies_the_front_and_fills_fields_for_review(self):
        # Real card: OCR read "IDKHN…" for "IDKHM…". The TD1 composite does not cover the issuer, so digits stay valid.
        misread = td1(state="KHN")
        mrz_lines = [line(text, 0.7 + 0.08 * index) for index, text in enumerate(misread)]
        front = self.adapter.classify(mrz_lines, "FRONT")
        self.assertEqual((front.document_type, front.document_side), (DocumentType.KH_NATIONAL_ID, "FRONT"))
        document = self.adapter.extract_fields({"FRONT": mrz_lines, "BACK": []})
        self.assertEqual((document.full_name, str(document.date_of_birth), document.sex, str(document.expiry_date)),
                         ("SOK SOPHEA", "1990-03-15", "F", "2029-12-31"))
        mrz = self.adapter.parse_mrz(document.mrz, date(2026, 10, 22))
        self.assertEqual((mrz.result, mrz.reason_codes), (CheckResult.REVIEW, ("MRZ_ISSUING_STATE_OCR_VARIANT",)))
        for state, nationality in (("XYZ", "KHM"), ("KHN", "THA")):
            with self.subTest(state=state, nationality=nationality):
                other = [line(text, 0.7 + 0.08 * index) for index, text in enumerate(td1(state=state, nationality=nationality))]
                document = self.adapter.extract_fields({"FRONT": other, "BACK": []})
                self.assertIsNone(document.date_of_birth, "Another issuer never supplies fields")
                self.assertIn("MRZ_ISSUING_STATE_UNEXPECTED", self.adapter.parse_mrz(document.mrz).reason_codes)

    def test_mrz_filler_noise_and_lost_tail_are_repaired_only_when_check_digits_agree(self):
        from kyc.mrz import parser
        head = self.mrz[1][:18]
        for noisy in (head + "<<<<CEEECEECEEG", head + "<<<<<<<<", head + "<<<<<<<<<<<4"):
            with self.subTest(noisy=noisy):
                result = parser.read([self.mrz[0], noisy, self.mrz[2]])
                self.assertTrue(parser._fields_verified(result))
                self.assertEqual((result.document_number, str(result.date_of_birth), str(result.expiry_date)),
                                 ("010203040", "1990-03-15", "2029-12-31"))
        repaired = parser.read([self.mrz[0], head + "<<<<CEEECEECEEG", self.mrz[2]])
        self.assertIn("MRZ_CHAR_CORRECTED", repaired.flags)
        self.assertIn("MRZ_COMPOSITE_UNVERIFIED", repaired.flags, "A lost composite digit is never invented")
        self.assertFalse(repaired.mrz_valid)
        wrong_birth = head.replace("900315", "900316") + "<<<<CEEECEECEEG"
        result = parser.read([self.mrz[0], wrong_birth, self.mrz[2]])
        self.assertFalse(result is not None and parser._fields_verified(result), "No repair hides a wrong birth date")

    def test_a_verified_mrz_turns_an_unreadable_khmer_name_into_review_not_recapture(self):
        no_name = [item for item in front_lines() if "គោត្តនាម" not in item.text]
        verified = self.adapter.extract_fields({"FRONT": no_name + [line(text, 0.8 + i * 0.05) for i, text in enumerate(self.mrz)],
                                                "BACK": []})
        check = {c.check_type: c for c in self.adapter.validate_fields(verified, TODAY)}["REQUIRED_FIELDS"]
        self.assertEqual((check.result, check.reason_codes), (CheckResult.REVIEW, ("FIELD_MISSING",)))
        self.assertIn("full_name_local", check.details["missing"])
        unverified = self.adapter.extract_fields({"FRONT": no_name, "BACK": []})
        check = {c.check_type: c for c in self.adapter.validate_fields(unverified, TODAY)}["REQUIRED_FIELDS"]
        self.assertEqual(check.result, CheckResult.FAIL, "Without a verified MRZ the name is still critical")

    def test_real_card_multi_pass_mrz_extracts_clean_name_and_avoids_mrz_line_as_number(self):
        # Multiple OCR passes on a real card: noisy names with filler characters, MRZ lines with leading 'O',
        # and truncated line 2 tails.
        raw_lines = [
            ": គៅគ្គនាមនិងនាម: COB. HE :: ON :",
            "| Fe —7 ម្លៃខែឆ្នាំកំណើត:/២៦.១១.២០០៣ sss: ប្រុស កំពស់ ១៦៥ HB",
            "ទីកន្លែងកំនើគ: ឃុំជៀប ស្រុកទឹកផុស កំពង់ឆ្នាំង - ន",
            "មុ អាសយផ្វានៈ ភូមិកោះខ្ទុម្ភ",
            "10%កស0405477038<<<<<<<<<<<<<<<",
            "_ 0311225M3006025KHM<<<<ceeeceeceeg",
            "| KHENS<PHAKDEY<<<cccccceeceeeee",
            "IDKHM0405477038<<<<<<<<<<<<<",
            "0311225M3006025KHM<<<<<<<<",
            "IDKHMO405477038<<<<<<<<",
            "KHEN<<PHAKDEY<<<<<<<<<<<",
        ]
        ocr_lines = [line(t, 0.1 + i * 0.05) for i, t in enumerate(raw_lines)]
        doc = self.adapter.extract_fields({"FRONT": ocr_lines, "BACK": []})
        self.assertEqual(doc.document_number, "040547703")
        self.assertEqual(doc.full_name, "KHEN PHAKDEY")
        self.assertEqual(doc.sex, "M")
        self.assertEqual(str(doc.date_of_birth), "2003-11-22")
        self.assertEqual(str(doc.expiry_date), "2030-06-02")
        checks = {c.check_type: c for c in self.adapter.validate_fields(doc, TODAY)}
        self.assertEqual(checks["MRZ_CONSISTENCY"].result, CheckResult.PASS)
        self.assertEqual(checks["DOCUMENT_NUMBER_FORMAT"].result, CheckResult.PASS)
        self.assertEqual(checks["REQUIRED_FIELDS"].result, CheckResult.REVIEW)
        self.assertIn("full_name_local", checks["REQUIRED_FIELDS"].details["missing"])

    def test_10_digit_visual_number_matches_9_digit_mrz(self):
        from kyc.mrz import parser
        result = parser.read(self.mrz)
        # Visual zone has 10 digits; MRZ has 9 digits
        compared = parser.compare(result, {"document_number": "0102030405"})
        self.assertEqual(compared["document_number"], "MATCH")
