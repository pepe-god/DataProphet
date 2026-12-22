import importlib
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import paths


class TestPathConstants(unittest.TestCase):
    def test_default_config_path_points_to_project_root(self):
        from src.database import _config_path

        self.assertEqual(paths.CONFIG_PATH.name, "config.ini")
        self.assertEqual(paths.CONFIG_PATH.parent, paths.PROJECT_ROOT)
        self.assertEqual(paths.INDEX_DIR.name, "index")
        with mock.patch.dict(os.environ):
            os.environ.pop("DATAPROPHET_CONFIG", None)
            self.assertEqual(_config_path(), str(paths.CONFIG_PATH))

    def test_package_dir_is_absolute(self):
        self.assertTrue(paths.PACKAGE_DIR.is_absolute())
        self.assertTrue(paths.PROJECT_ROOT.is_absolute())

    def test_frozen_layout_uses_executable_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "DataProphet"
            try:
                with (
                    mock.patch.object(sys, "frozen", True, create=True),
                    mock.patch.object(sys, "executable", str(exe)),
                ):
                    reloaded = importlib.reload(paths)
                self.assertTrue(reloaded._FROZEN)
                self.assertEqual(reloaded.CONFIG_PATH, exe.parent / "config.ini")
                self.assertEqual(reloaded.INDEX_DIR, exe.parent / "index")
            finally:
                importlib.reload(paths)

    def test_installed_layout_uses_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            try:
                with (
                    mock.patch("pathlib.Path.is_file", return_value=False),
                    mock.patch("pathlib.Path.cwd", return_value=cwd),
                ):
                    reloaded = importlib.reload(paths)
                self.assertFalse(reloaded._IS_SOURCE)
                self.assertEqual(reloaded.CONFIG_PATH, cwd / "config.ini")
                self.assertEqual(reloaded.INDEX_DIR, cwd / "index")
            finally:
                importlib.reload(paths)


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

    def test_existing_looser_directory_is_tightened(self):
        self.target.mkdir()
        self.target.chmod(0o755)
        paths.ensure_index_dir()
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)

    def test_chmod_failure_propagates(self):
        with (
            mock.patch.object(Path, "chmod", side_effect=OSError("izinsiz")),
            self.assertRaises(OSError),
        ):
            paths.ensure_index_dir()

    def test_permission_verification_failure_propagates(self):
        self.target.mkdir()
        self.target.chmod(0o755)
        with (
            mock.patch.object(Path, "chmod"),
            self.assertRaises(PermissionError),
        ):
            paths.ensure_index_dir()

    def test_non_posix_branch_does_not_enforce_modes(self):
        with (
            mock.patch.object(paths, "_IS_POSIX", False),
            mock.patch.object(Path, "chmod") as chmod,
        ):
            result = paths.ensure_index_dir()
        self.assertEqual(result, self.target)
        self.assertTrue(self.target.is_dir())
        chmod.assert_not_called()

    def test_repeated_calls_retighten_directory(self):
        paths.ensure_index_dir()
        self.target.chmod(0o755)
        self.assertEqual(paths.ensure_index_dir(), self.target)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)

    def test_existing_directory_is_reused(self):
        self.target.mkdir()
        marker = self.target / "mevcut.txt"
        marker.write_text("x", encoding="utf-8")
        paths.ensure_index_dir()
        self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
