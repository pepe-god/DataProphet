import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import paths


class TestPathConstants(unittest.TestCase):
    def test_constants_are_under_project_root(self):
        self.assertEqual(paths.PROJECT_ROOT, paths.PACKAGE_DIR.parent)
        self.assertEqual(paths.PACKAGE_DIR.name, "src")
        self.assertEqual(paths.CONFIG_PATH, paths.PACKAGE_DIR / "config.ini")
        self.assertEqual(paths.INDEX_DIR, paths.PROJECT_ROOT / "index")

    def test_package_dir_is_absolute(self):
        self.assertTrue(paths.PACKAGE_DIR.is_absolute())
        self.assertTrue(paths.PROJECT_ROOT.is_absolute())


class TestEnsureIndexDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.target = self.root / "index"
        patcher = mock.patch.object(paths, "INDEX_DIR", self.target)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_creates_missing_directory(self):
        self.assertFalse(self.target.exists())
        result = paths.ensure_index_dir()
        self.assertEqual(result, self.target)
        self.assertTrue(self.target.is_dir())

    def test_creates_nested_parents(self):
        nested = self.root / "a" / "b" / "index"
        with mock.patch.object(paths, "INDEX_DIR", nested):
            self.assertEqual(paths.ensure_index_dir(), nested)
        self.assertTrue(nested.is_dir())

    def test_directory_mode_is_owner_only(self):
        paths.ensure_index_dir()
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)

    def test_is_idempotent(self):
        first = paths.ensure_index_dir()
        second = paths.ensure_index_dir()
        self.assertEqual(first, second)
        self.assertTrue(self.target.is_dir())

    def test_returns_the_configured_index_dir(self):
        self.assertIs(paths.ensure_index_dir(), self.target)

    def test_chmod_failure_is_suppressed(self):
        with mock.patch.object(Path, "chmod", side_effect=OSError("izinsiz")):
            result = paths.ensure_index_dir()
        self.assertEqual(result, self.target)
        self.assertTrue(self.target.is_dir())

    def test_existing_directory_is_reused(self):
        self.target.mkdir()
        marker = self.target / "mevcut.txt"
        marker.write_text("x", encoding="utf-8")
        paths.ensure_index_dir()
        self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
