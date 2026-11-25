import os
import unittest

from src.services.family import FamilyService
from tests import TEST_MOTHER_TC, TEST_SECOND_TC, TEST_TC, _live_ready

_DB_UP = _live_ready()
_SKIP = "canlı MariaDB ve DP_TEST_* ortam değişkenleri yok"


@unittest.skipUnless(_DB_UP, _SKIP)
class TestFamilyLive(unittest.TestCase):
    def _cleanup_tree(self, result: str) -> str:
        self.assertTrue(result.startswith("Kaydedildi: "), result)
        path = result.split(": ", 1)[1]
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    @staticmethod
    def _line_count(path: str) -> int:
        with open(path, encoding="utf-8") as f:
            return len(f.readlines())

    def test_get_relatives_for_mother_returns_five(self):
        relatives = FamilyService().get_relatives("ANNETC = %s", (TEST_MOTHER_TC,))
        self.assertEqual(len(relatives), 5)

    def test_generate_tree_for_main_person_has_thirteen_lines(self):
        path = self._cleanup_tree(FamilyService().generate_tree(TEST_TC))
        self.assertEqual(self._line_count(path), 13)

    def test_generate_tree_for_second_person_has_twenty_six_lines(self):
        path = self._cleanup_tree(FamilyService().generate_tree(TEST_SECOND_TC))
        self.assertEqual(self._line_count(path), 26)


class TestFamilyPure(unittest.TestCase):
    def test_get_full_person_rejects_invalid_tc_without_db(self):
        self.assertIsNone(FamilyService().get_full_person("ABC"))
        self.assertIsNone(FamilyService().get_full_person("123"))
        self.assertIsNone(FamilyService().get_full_person(None))

    @unittest.skipUnless(_DB_UP, _SKIP)
    def test_get_full_person_returns_record(self):
        person = FamilyService().get_full_person(TEST_TC)
        self.assertIsNotNone(person)
        self.assertEqual(person.TC, TEST_TC)
        self.assertTrue(person.AD)


if __name__ == "__main__":
    unittest.main()
