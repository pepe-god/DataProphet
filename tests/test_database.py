import configparser
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.database import ConfigError, DatabaseProvider, _config_path, _load_config
from src.paths import CONFIG_PATH


class _RacePools(dict):
    """İlk get çağrısında boş, kilit içindeki ikinci çağrıda dolu görünen sözlük."""

    def __init__(self, section, raced_pool):
        super().__init__()
        self._section = section
        self._raced_pool = raced_pool
        self.calls = 0

    def get(self, key, default=None):
        self.calls += 1
        if self.calls == 1:
            return None
        self[self._section] = self._raced_pool
        return dict.get(self, key, default)


class _ProviderTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = os.environ.get("DATAPROPHET_CONFIG")
        self._saved_pools = DatabaseProvider._pools
        self._saved_config = DatabaseProvider._config
        self._saved_config_path = DatabaseProvider._config_path

        # İzole et: canlı DB testlerinden kalan havuz/önbellek sonucu etkilemesin.
        DatabaseProvider._pools = {}
        DatabaseProvider._config = None
        DatabaseProvider._config_path = None

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)

    def tearDown(self):
        if self._saved_env is None:
            os.environ.pop("DATAPROPHET_CONFIG", None)
        else:
            os.environ["DATAPROPHET_CONFIG"] = self._saved_env

        DatabaseProvider._pools = self._saved_pools
        DatabaseProvider._config = self._saved_config
        DatabaseProvider._config_path = self._saved_config_path

    def write_config(self, name="test.ini", body=None):
        path = self.tmpdir / name
        if body is None:
            body = "[FULLDATA]\nhost = 127.0.0.1\n"
        path.write_text(body, encoding="utf-8")
        os.environ["DATAPROPHET_CONFIG"] = str(path)
        return path


class TestConfigPath(unittest.TestCase):
    def test_env_override_wins(self):
        with mock.patch.dict(os.environ, {"DATAPROPHET_CONFIG": "/tmp/ozel.ini"}):
            self.assertEqual(_config_path(), "/tmp/ozel.ini")

    def test_default_is_package_config(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATAPROPHET_CONFIG", None)
            self.assertEqual(_config_path(), str(CONFIG_PATH))


class TestLoadConfig(_ProviderTestCase):
    def test_missing_file_raises_config_error_with_path(self):
        missing = self.tmpdir / "yok.ini"
        os.environ["DATAPROPHET_CONFIG"] = str(missing)
        with self.assertRaises(ConfigError):
            DatabaseProvider._get_config()
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)

    def test_success_after_failure_retries(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")
        self.assertIn("FULLDATA", str(ctx.exception))
        self.assertIn(str(path), str(ctx.exception))
        self.assertEqual(DatabaseProvider._pools, {})

    def test_missing_file_raises(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")


if __name__ == "__main__":
    unittest.main()
