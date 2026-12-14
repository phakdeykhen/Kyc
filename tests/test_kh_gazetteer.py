import unittest

from kyc.documents import kh_gazetteer as g
from kyc.documents.adapters.kh_national_id import CambodiaNationalIDAdapter
from kyc.domain.identity import OCRLine


class GazetteerData(unittest.TestCase):
    def test_official_lists_load(self):
        data = g.load()
        counts = {level: len(units) for level, units in data.units.items()}
        self.assertEqual(counts, {"province": 25, "district": 210, "commune": 1661, "village": 14576})
        # The capital is listed with its title; cards print the bare name.
        self.assertIn("ភ្នំពេញ", {unit.name for unit in data.units["province"]})


class MatchPlace(unittest.TestCase):
    def test_exact_reading_is_kept_and_coded(self):
        found = g.match_place("ភូមិព្រែកថ្មី សង្កាត់ព្រែកថ្មី ខណ្ឌច្បារអំពៅ ភ្នំពេញ")
        self.assertEqual(found.value, "ភូមិព្រែកថ្មី សង្កាត់ព្រែកថ្មី ខណ្ឌច្បារអំពៅ ភ្នំពេញ")
        self.assertTrue(found.covers(g.ADDRESS_LEVELS))
        self.assertFalse(found.corrected)

    def test_garbled_levels_snap_to_official_names(self):
        found = g.match_place("ភូមិតំបែរ ឃុំតំបែ ស្រុកតីបែ ត្បូងឃ្មុំ")
        self.assertEqual(found.value, "ភូមិតំបែរ ឃុំតំបែរ ស្រុកតំបែរ ត្បូងឃ្មុំ")
        self.assertTrue(found.corrected)

    def test_misread_commune_is_corrected(self):
        self.assertEqual(g.match_place("ឃុំស្រែស្អក ស្រុកកណ្តៀង ពោធិ៍សាត់").value, "ឃុំស្រែស្ដុក ស្រុកកណ្ដៀង ពោធិ៍សាត់")

    def test_pre_2013_parent_province_is_kept(self):
        # តំបែរ moved to ត្បូងឃ្មុំ in 2013; older cards print កំពង់ចាម.
        found = g.match_place("ឃ៉ីតីប៉ែរ ស្រុកតំបែរ កំពង់ចាម")
        self.assertEqual(found.value, "ឃុំតំបែរ ស្រុកតំបែរ កំពង់ចាម")
        self.assertTrue(found.legacy_parent)

    def test_split_level_word_is_absorbed(self):
        self.assertEqual(g.match_place("បំ បងមានជ័យ ស្រុកបាណន់ បាត់ដំបង").value, "ឃុំចែងមានជ័យ ស្រុកបាណន់ បាត់ដំបង")

    def test_house_and_street_are_never_changed(self):
        found = g.match_place("ផ្ទះ១០៩ ផ្លូវ/ក្រុម១ ភូមិចែង ឃុំចែងមានជ័យ ស្រុកបាណន់ បាត់ដំបង")
        self.assertTrue(found.value.startswith("ផ្ទះ១០៩ ផ្លូវ/ក្រុម១ "))

    def test_non_places_are_left_alone(self):
        for text in ("សួស្តី ពិភពលោក", "ការិយាល័យ មន្ទីរ ពេទ្យ", "ក ខ គ"):
            found = g.match_place(text)
            self.assertEqual((found.value, found.codes), (text, {}))

    def test_stops_at_first_unmatched_level(self):
        found = g.match_place("ភូមិអត់មានទេ ឃុំចែងមានជ័យ ស្រុកបាណន់ បាត់ដំបង")
        self.assertNotIn("village", found.codes)
        self.assertTrue(found.value.startswith("ភូមិអត់មានទេ "))


class Normalizer(unittest.TestCase):
    def test_flags(self):
        self.assertIn("KH_PLACE_VERIFIED", g.place_text("ឃុំតាខ្មៅ ក្រុងតាខ្មៅ កណ្តាល").flags)
        self.assertIn("KH_PLACE_PARTIAL", g.address_text("ឃុំតាខ្មៅ ក្រុងតាខ្មៅ កណ្តាល").flags)
        self.assertIn("KH_PLACE_NOT_IN_GAZETTEER", g.place_text("សួស្តី ពិភពលោក").flags)

    def test_verified_place_lifts_vote_uncertainty(self):
        adapter = CambodiaNationalIDAdapter()
        line = OCRLine(text="ឃុំតាខ្មៅ ក្រុងតាខ្មៅ កណ្តាល", confidence=0.49, bbox=(0, 0, 1, 1),
                       notes=("FIELD_ROI:place_of_birth", "FIELD_UNCERTAIN"))
        document = adapter.extract_fields({"FRONT": [line]})
        field = next(item for item in document.fields if item.field == "place_of_birth")
        self.assertEqual(field.normalized_value, "ឃុំតាខ្មៅ ក្រុងតាខ្មៅ កណ្ដាល")
        self.assertGreaterEqual(field.confidence, 0.8)
        self.assertNotIn("FIELD_UNCERTAIN", field.flags)

    def test_unverified_place_keeps_its_penalty(self):
        adapter = CambodiaNationalIDAdapter()
        line = OCRLine(text="សួស្តី ពិភពលោក", confidence=0.49, bbox=(0, 0, 1, 1),
                       notes=("FIELD_ROI:place_of_birth", "FIELD_UNCERTAIN"))
        document = adapter.extract_fields({"FRONT": [line]})
        field = next(item for item in document.fields if item.field == "place_of_birth")
        self.assertLess(field.confidence, 0.5)
        self.assertIn("FIELD_UNCERTAIN", field.flags)


if __name__ == "__main__":
    unittest.main()
