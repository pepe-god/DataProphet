import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import paths


class TestPathConstants(unittest.TestCase):
    def test_default_config_path_points_to_packaged_config(self):
        from src.database import _config_path

        self.assertEqual(paths.CONFIG_PATH.name, "config.ini")
        self.assertEqual(paths.CONFIG_PATH.parent, paths.PACKAGE_DIR)
        self.assertEqual(paths.INDEX_DIR.name, "index")
        with mock.patch.dict(os.environ):
            os.environ.pop("DATAPROPHET_CONFIG", None)
            self.assertEqual(_config_path(), str(paths.CONFIG_PATH))

    def test_package_dir_is_absolute(self):
        self.assertTrue(paths.PACKAGE_DIR.is_absolute())
        self.assertTrue(paths.PROJECT_ROOT.is_absolute())


class TestIndexTtlDays(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        os.environ.pop(paths.INDEX_TTL_ENV, None)
        self.addCleanup(self.env.stop)

    def test_disabled_when_unset_or_empty(self):
        self.assertIsNone(paths.index_ttl_days())
        os.environ[paths.INDEX_TTL_ENV] = "  "
        self.assertIsNone(paths.index_ttl_days())

    def test_parses_positive_days(self):
        os.environ[paths.INDEX_TTL_ENV] = " 7 "
        self.assertEqual(paths.index_ttl_days(), 7.0)
        os.environ[paths.INDEX_TTL_ENV] = "0.5"
        self.assertEqual(paths.index_ttl_days(), 0.5)

    def test_invalid_and_nonpositive_are_disabled(self):
        for raw in ("abc", "0", "-3"):
            with self.subTest(raw=raw):
                os.environ[paths.INDEX_TTL_ENV] = raw
                self.assertIsNone(paths.index_ttl_days())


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
