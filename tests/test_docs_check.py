import tempfile
import unittest
from pathlib import Path

from scripts import docs_check

PYPROJECT = """\
[project]
name = "fixture"

[project.scripts]
data = "src.main:main"
old101 = "src.old101:main"
"""
README = """\
# Fixture

uv run data
http://localhost:8080

uv run old101
http://localhost:8081
"""
MAIN = """\
from .gui import DataProphetApp


def main():
    DataProphetApp().run()
"""
GUI = """\
class BaseApp:
    PORT = 8080


class DataProphetApp(BaseApp):
    PORT = 8080
    TITLE = "DataProphet"
"""
OLD_INIT = """\
from .ui import main

__all__ = ["main"]
"""
OLD_UI = """\
class Old101App:
    PORT = 8081


def main():
    Old101App().run()
"""
TODO = "# Plan\n"


def _fixture(root: Path, **overrides: str) -> Path:
    files = {
        "pyproject.toml": PYPROJECT,
        "README.md": README,
        "src/main.py": MAIN,
        "src/gui.py": GUI,
        "src/old101/__init__.py": OLD_INIT,
        "src/old101/ui.py": OLD_UI,
        "todo.md": TODO,
    }
    files.update(overrides)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


class TestDocsCheck(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_clean_fixture_passes(self):
        _fixture(self.root)
        self.assertEqual(docs_check.check_entry_points(self.root), [])
        self.assertEqual(docs_check.check_legacy_labels(self.root), [])

    def test_repository_docs_are_clean(self):
        self.assertEqual(docs_check.check_entry_points(docs_check.ROOT), [])
        self.assertEqual(docs_check.check_legacy_labels(docs_check.ROOT), [])

    def test_unlabelled_legacy_term_fails(self):
        _fixture(self.root, **{"README.md": README + "\nmessagebox.showerror\n"})
        errors = docs_check.check_legacy_labels(self.root)
        self.assertTrue(
            any(e.startswith("README.md:") and "messagebox" in e for e in errors), errors
        )

    def test_labelled_legacy_term_passes(self):
        _fixture(self.root, todo=TODO + "eski Tk dönemi: messagebox.showerror\n")
        self.assertEqual(docs_check.check_legacy_labels(self.root), [])

    def test_global_warning_block_covers_terms(self):
        block = "> **Eski Tk dönemi uyarısı:** messagebox, root.after, askyesno\n"
        _fixture(self.root, todo=block)
        self.assertEqual(docs_check.check_legacy_labels(self.root), [])

    def test_port_drift_is_detected(self):
        drifted = GUI.replace(
            "class DataProphetApp(BaseApp):\n    PORT = 8080",
            "class DataProphetApp(BaseApp):\n    PORT = 9090",
        )
        _fixture(self.root, **{"src/gui.py": drifted})
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("'uv run data' yanında" in e for e in errors), errors)

    def test_baseapp_port_does_not_override_subclass(self):
        drifted = GUI.replace("class BaseApp:\n    PORT = 8080", "class BaseApp:\n    PORT = 9090")
        _fixture(self.root, **{"src/gui.py": drifted})
        self.assertEqual(docs_check.check_entry_points(self.root), [])

    def test_adjacent_swapped_ports_are_detected(self):
        swapped = (
            "# Fixture\n\nuv run data\nuv run old101\n"
            "http://localhost:8081\nhttp://localhost:8080\n"
        )
        _fixture(self.root, **{"README.md": swapped})
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("'uv run data' yanında" in e for e in errors), errors)

    def test_extra_localhost_url_is_allowed(self):
        _fixture(self.root, **{"README.md": README + "\nÖzel: http://localhost:9090\n"})
        self.assertEqual(docs_check.check_entry_points(self.root), [])

    def test_swapped_ports_are_detected(self):
        swapped = (
            "# Fixture\n\nuv run data\nhttp://localhost:8081\n\n"
            "uv run old101\nhttp://localhost:8080\n"
        )
        _fixture(self.root, **{"README.md": swapped})
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("'uv run data' yanında" in e for e in errors), errors)

    def test_missing_readme_command_is_detected(self):
        _fixture(self.root, **{"README.md": README.replace("uv run data\n", "")})
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("'uv run data'" in e for e in errors), errors)

    def test_missing_entry_function_is_detected(self):
        _fixture(
            self.root,
            **{"pyproject.toml": PYPROJECT.replace("src.main:main", "src.main:missing")},
        )
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("'missing' giriş noktası" in e for e in errors), errors)

    def test_missing_old101_reexport_is_detected(self):
        _fixture(self.root, **{"src/old101/__init__.py": '__all__ = ["main"]\n'})
        errors = docs_check.check_entry_points(self.root)
        self.assertTrue(any("__init__.py" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
