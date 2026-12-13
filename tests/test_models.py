import unittest
from dataclasses import fields

from src.models import (
    DB_FIELDS_LIST,
    FAMILY_CSV_HEADER,
    FAMILY_FIELDS,
    Person,
)
from tests import _runtime

_COLUMN_FIELDS = list(FAMILY_FIELDS)
_AD_INDEX = _COLUMN_FIELDS.index("AD") + 1
_GSM_INDEX = _COLUMN_FIELDS.index("GSM") + 1
_SOYAD_INDEX = _COLUMN_FIELDS.index("SOYAD") + 1


class TestPersonDefaults(unittest.TestCase):
    def test_gsm_list_defaults_to_empty_list(self):
        self.assertEqual(Person().GSM_LIST, [])
        self.assertEqual(Person(AD="X").GSM_LIST, [])

    def test_gsm_list_default_is_not_shared_between_instances(self):
        first = Person()
        first.GSM_LIST.append("555")
        self.assertEqual(Person().GSM_LIST, [])

    def test_explicit_gsm_list_is_kept(self):
        self.assertEqual(Person(GSM_LIST=["555"]).GSM_LIST, ["555"])

    def test_person_has_no_instance_dict(self):
        self.assertFalse(hasattr(Person(), "__dict__"))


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

    def test_empty_dict_yields_default_person(self):
        person = Person.from_dict({})
        self.assertEqual(person, Person())

    def test_all_known_keys_are_accepted(self):
        data = {field.name: f"v-{field.name}" for field in fields(Person)}
        data["GSM_LIST"] = ["555"]
        person = Person.from_dict(data)
        self.assertEqual(person.AD, "v-AD")
        self.assertEqual(person.GUNCELADRES, "v-GUNCELADRES")
        self.assertEqual(person.GSM_LIST, ["555"])


class TestPersonToCsvRow(unittest.TestCase):
    def test_row_has_sixteen_cells_with_category(self):
        row = Person(TC="12345678901", AD="ALİ").to_csv_row("Ana Kayıt")
        self.assertEqual(len(row), len(FAMILY_CSV_HEADER))
        self.assertEqual(row[0], "Ana Kayıt")

    def test_default_category_is_veri(self):
        self.assertEqual(Person().to_csv_row()[0], "Veri")

    def test_cells_follow_header_order(self):
        row = Person(AD="ALİ", SOYAD="VELİ").to_csv_row()
        self.assertEqual(row[_AD_INDEX], "ALİ")
        self.assertEqual(row[_SOYAD_INDEX], "VELİ")

    def test_formula_cell_is_escaped(self):
        row = Person(AD="=1+1").to_csv_row()
        self.assertEqual(row[_AD_INDEX], "'=1+1")

    def test_category_is_escaped_too(self):
        self.assertEqual(Person().to_csv_row("=Kategori")[0], "'=Kategori")

    def test_all_empty_person_yields_empty_cells(self):
        row = Person().to_csv_row()
        self.assertEqual(row[1:], [""] * len(FAMILY_FIELDS))

    def test_gsm_values_are_merged(self):
        person = Person(GSM="5551112233", GSM_LIST=["5551112233", "5554445566"])
        row = person.to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "5551112233 | 5554445566")

    def test_gsm_list_alone_is_used(self):
        row = Person(GSM_LIST=["5551112233"]).to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "5551112233")

    def test_empty_gsm_list_entries_are_skipped(self):
        row = Person(GSM_LIST=[""]).to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "")

    def test_duplicate_gsm_between_column_and_list_is_removed(self):
        row = Person(GSM="555", GSM_LIST=[_runtime("555")]).to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "555")

    def test_fields_outside_family_columns_are_not_emitted(self):
        row = Person(BABAADI="BABA", AILESIRANO="7").to_csv_row()
        self.assertNotIn("BABA", row)
        self.assertNotIn("7", row)

    def test_formula_gsm_combination_is_escaped(self):
        row = Person(GSM="=555", GSM_LIST=["666"]).to_csv_row()
        self.assertEqual(row[_GSM_INDEX], "'=555 | 666")

    def test_every_field_follows_family_fields_order(self):
        # to_csv_row sırayı sabit kodlar; FAMILY_FIELDS değişirse bu test kırılır
        values = {f.name: f"v-{f.name}" for f in fields(Person) if f.name != "GSM_LIST"}
        row = Person(**values).to_csv_row("K")
        self.assertEqual(row, ["K", *(f"v-{name}" for name in FAMILY_FIELDS)])


class TestColumnConsistency(unittest.TestCase):
    def test_csv_row_starts_with_passed_category(self):
        row = Person(AD="ALİ").to_csv_row("K")
        self.assertEqual(row[0], "K")
        self.assertEqual(row[_AD_INDEX], "ALİ")
        self.assertEqual(FAMILY_CSV_HEADER[1:], list(FAMILY_FIELDS))

    def test_family_keys_are_person_fields(self):
        person_fields = {field.name for field in fields(Person)}
        self.assertTrue(set(FAMILY_FIELDS) <= person_fields)

    def test_family_columns_exist_in_db_or_are_computed(self):
        allowed = set(DB_FIELDS_LIST) | {"GUNCELADRES"}
        self.assertTrue(set(FAMILY_FIELDS) <= allowed)
        self.assertNotIn("GUNCELADRES", DB_FIELDS_LIST)

    def test_db_fields_are_unique(self):
        self.assertEqual(len(DB_FIELDS_LIST), len(set(DB_FIELDS_LIST)))


if __name__ == "__main__":
    unittest.main()
