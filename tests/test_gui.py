import importlib
import sys
import unittest

from src.models import SEARCH_FIELDS_MAP


class TestGuiLayout(unittest.TestCase):
    def test_search_fields_fit_ten_rows(self):
        self.assertEqual((len(SEARCH_FIELDS_MAP) + 1) // 2, 10)

    def test_import_does_not_create_tk_window(self):
        import tkinter as tk

        self.assertIsNone(tk._default_root)
        module = importlib.import_module("src.gui")
        self.assertTrue(hasattr(module, "DataProphetApp"))
        self.assertIsNone(tk._default_root)

    def test_import_is_idempotent(self):
        first = importlib.import_module("src.gui")
        second = importlib.import_module("src.gui")
        self.assertIs(first, second)
        self.assertIn("src.gui", sys.modules)
        self.assertEqual(second.STATUS_READY, "Hazır")


if __name__ == "__main__":
    unittest.main()
