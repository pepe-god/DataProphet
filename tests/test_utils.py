import tempfile
import unittest
from pathlib import Path

from src.utils import clean_address, clean_value, is_valid_tc, safe_filename, unique_path


class TestIsValidTc(unittest.TestCase):
    def test_eleven_digits_is_valid(self):
        self.assertTrue(is_valid_tc("12345678901"))

    def test_letters_and_wrong_length_are_invalid(self):
        self.assertFalse(is_valid_tc("1234567890A"))
        self.assertFalse(is_valid_tc("1234567890"))
        self.assertFalse(is_valid_tc("1234567890123"))
        self.assertFalse(is_valid_tc(""))
        self.assertFalse(is_valid_tc(None))


class TestCleanValue(unittest.TestCase):
    def test_yok_variants(self):
        self.assertEqual(clean_value("YOK"), "")
        self.assertEqual(clean_value("Yok"), "Yok")

    def test_none_and_blank(self):
        self.assertEqual(clean_value(" None "), "")
        self.assertEqual(clean_value("   "), "")
        self.assertEqual(clean_value(None), "")


class TestCleanAddress(unittest.TestCase):
    def test_empty_inputs(self):
        self.assertEqual(clean_address(None), "")
        self.assertEqual(clean_address(""), "")

    def test_removes_trailing_address_noise(self):
        self.assertEqual(
            clean_address("ATATÜRK MAH. 123 SOK. NO:5 DAİRE:3"),
            "ATATÜRK MAH. 123",
        )


class TestSafeFilename(unittest.TestCase):
    def test_replaces_path_and_control_characters(self):
        self.assertEqual(safe_filename("A/B:C"), "A_B_C")

    def test_empty_name_falls_back(self):
        self.assertEqual(safe_filename(""), "dosya")


class TestUniquePath(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_free_path_is_returned_unchanged(self):
        target = self.dir / "x.csv"
        self.assertEqual(unique_path(target), target)

    def test_collision_adds_suffix(self):
        target = self.dir / "x.csv"
        target.write_text("ilk", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_2.csv")

        (self.dir / "x_2.csv").write_text("ikinci", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_3.csv")


if __name__ == "__main__":
    unittest.main()
