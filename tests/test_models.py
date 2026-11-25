import unittest

from src.models import FAMILY_COLUMNS, FAMILY_CSV_HEADER, Person

_COLUMN_FIELDS = list(FAMILY_COLUMNS)
_AD_INDEX = _COLUMN_FIELDS.index("AD") + 1
_GSM_INDEX = _COLUMN_FIELDS.index("GSM") + 1


class TestPersonFromDict(unittest.TestCase):
    def test_unknown_keys_are_dropped(self):
        person = Person.from_dict({"AD": "ALİ", "BILINMEYEN": "x", "TC": "12345678901"})
        self.assertEqual(person.AD, "ALİ")
        self.assertEqual(person.TC, "12345678901")
        self.assertFalse(hasattr(person, "BILINMEYEN"))

    def test_missing_fields_get_defaults(self):
        person = Person.from_dict({"AD": "AYŞE"})
        self.assertEqual(person.SOYAD, "")
        self.assertEqual(person.GSM_LIST, [])
        self.assertEqual(person.GUNCELADRES, "")


class TestPersonToCsvRow(unittest.TestCase):
    def test_row_has_sixteen_cells_with_category(self):
        row = Person(TC="12345678901", AD="ALİ").to_csv_row("Ana Kayıt")
        self.assertEqual(len(row), 16)
        self.assertEqual(len(row), len(FAMILY_CSV_HEADER))
        self.assertEqual(row[0], "Ana Kayıt")

    def test_formula_cell_is_escaped(self):
        row = Person(AD="=1+1").to_csv_row()
        self.assertEqual(row[_AD_INDEX], "'=1+1")

    def test_gsm_values_are_merged(self):
        person = Person(GSM="5551112233", GSM_LIST=["5551112233", "5554445566"])
        row = person.to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "5551112233 | 5554445566")


if __name__ == "__main__":
    unittest.main()
