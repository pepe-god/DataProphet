import os
import tempfile
import unittest
from pathlib import Path

from src.database import ConfigError, DatabaseProvider


class TestDatabaseConfigErrors(unittest.TestCase):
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

    def test_missing_config_file_raises(self):
        missing = self.tmpdir / "yok.ini"
        os.environ["DATAPROPHET_CONFIG"] = str(missing)
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")

    def test_missing_section_raises(self):
        config_path = self.tmpdir / "kismi.ini"
        config_path.write_text("[DATABASE]\nhost = 127.0.0.1\n", encoding="utf-8")
        os.environ["DATAPROPHET_CONFIG"] = str(config_path)
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")

    def test_failed_config_load_is_not_cached(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)


if __name__ == "__main__":
    unittest.main()
