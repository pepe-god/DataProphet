import importlib
import sys
import unittest
from unittest.mock import Mock, patch

from src.gui import STATUS_READY, DataProphetApp
from src.models import SEARCH_FIELDS_MAP

VALID_TC = "12345678901"


class FakeRoot:
    """mainloop/after yerine çağrıları kaydeden sahte kök pencere."""

    def __init__(self):
        self.after_calls = []
        self.events = []

    def after(self, delay, callback):
        self.after_calls.append((delay, callback))

    def mainloop(self):
        self.events.append("mainloop")

    def run_pending(self):
        pending, self.after_calls = self.after_calls, []
        for _, callback in pending:
            callback()
        return len(pending)


class FakeEntry:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value


class FakeButton:
    def __init__(self):
        self.states = []

    def config(self, **kwargs):
        self.states.append(kwargs["state"])

    @property
    def state(self):
        return self.states[-1] if self.states else None


class FakeVar:
    def __init__(self, value=""):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeExecutor:
    def __init__(self):
        self.submitted = []
        self.shutdowns = []

    def submit(self, fn, *args):
        self.submitted.append((fn, args))

    def shutdown(self, wait=True):
        self.shutdowns.append(wait)


class GuiTestCase(unittest.TestCase):
    def make_app(self, entries=None, family_value=""):
        app = object.__new__(DataProphetApp)
        app.root = FakeRoot()
        app.executor = FakeExecutor()
        app.search_service = Mock()
        app.search_entries = {} if entries is None else entries
        app.family_entry = FakeEntry(family_value)
        app.search_button = FakeButton()
        app.family_button = FakeButton()
        app.status_var = FakeVar(STATUS_READY)
        return app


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
