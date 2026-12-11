import configparser
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from src.database import ConfigError, DatabaseProvider, _config_path, _load_config
from src.paths import CONFIG_PATH


class _LegacyPool:
    """Yalnızca `_remove_connections()` sunan eski havuz."""

    def __init__(self):
        self.removed = 0

    def _remove_connections(self):
        self.removed += 1


class _ProviderTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = os.environ.get("DATAPROPHET_CONFIG")
        self._saved_pools = DatabaseProvider._pools
        self._saved_config = DatabaseProvider._config
        self._saved_config_path = DatabaseProvider._config_path
        self._saved_lock = DatabaseProvider._lock

        # İzole et: canlı DB testlerinden kalan havuz/önbellek sonucu etkilemesin.
        DatabaseProvider._pools = {}
        DatabaseProvider._config = None
        DatabaseProvider._config_path = None
        DatabaseProvider._lock = threading.Lock()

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
        DatabaseProvider._lock = self._saved_lock

    def write_config(self, name="test.ini", body=None):
        path = self.tmpdir / name
        if body is None:
            body = "[FULLDATA]\nhost = 127.0.0.1\n"
        path.write_text(body, encoding="utf-8")
        os.environ["DATAPROPHET_CONFIG"] = str(path)
        return path

    def _patch_pool(self, **kwargs):
        return mock.patch("src.database.mysql.connector.pooling.MySQLConnectionPool", **kwargs)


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
        with self.assertRaises(ConfigError) as ctx:
            _load_config(str(missing))
        self.assertIn(str(missing), str(ctx.exception))

    def test_existing_file_parsed_without_interpolation(self):
        path = self.tmpdir / "yuzde.ini"
        path.write_text("[FULLDATA]\npassword = %100\n", encoding="utf-8")
        config = _load_config(str(path))
        self.assertIsInstance(config, configparser.ConfigParser)
        self.assertEqual(config["FULLDATA"]["password"], "%100")

    def test_malformed_ini_raises_config_error_with_configparser_cause(self):
        path = self.tmpdir / "bozuk.ini"
        path.write_text("[FULLDATA\nhost = 127.0.0.1\n", encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            _load_config(str(path))
        self.assertIsInstance(ctx.exception.__cause__, configparser.Error)
        self.assertIn(str(path), str(ctx.exception))


class TestGetConfigCache(_ProviderTestCase):
    def test_repeated_calls_reuse_cached_config(self):
        self.write_config()
        with mock.patch("src.database._load_config", wraps=_load_config) as loader:
            first, first_path = DatabaseProvider._get_config()
            second, second_path = DatabaseProvider._get_config()
        self.assertEqual(first_path, second_path)
        self.assertIs(first, second)
        self.assertEqual(loader.call_count, 1)

    def test_env_change_needs_closeall_to_reload(self):
        self.write_config("a.ini", "[FULLDATA]\nhost = bir\n")
        first, _ = DatabaseProvider._get_config()
        self.assertEqual(first["FULLDATA"]["host"], "bir")

        self.write_config("b.ini", "[FULLDATA]\nhost = iki\n")
        still, _ = DatabaseProvider._get_config()
        self.assertEqual(still["FULLDATA"]["host"], "bir")

        DatabaseProvider.closeall()
        config, path = DatabaseProvider._get_config()
        self.assertEqual(config["FULLDATA"]["host"], "iki")
        self.assertEqual(path, str(self.tmpdir / "b.ini"))

    def test_has_section(self):
        self.write_config(body="[DATABASE]\nhost = 127.0.0.1\n")
        self.assertTrue(DatabaseProvider.has_section("DATABASE"))
        self.assertFalse(DatabaseProvider.has_section("OLD101"))

    def test_failed_load_is_not_cached(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider._get_config()
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)

    def test_success_after_failure_retries(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider._get_config()
        self.write_config()
        config, _ = DatabaseProvider._get_config()
        self.assertIn("FULLDATA", config)


class TestGetPool(_ProviderTestCase):
    def test_int_params_converted_and_pool_kwargs(self):
        self.write_config(
            body=(
                "[FULLDATA]\n"
                "host = 127.0.0.1\n"
                "port = 3307\n"
                "connect_timeout = 5\n"
                "read_timeout = 7\n"
                "user = root\n"
            )
        )
        sentinel = object()
        with self._patch_pool(return_value=sentinel) as ctor:
            pool = DatabaseProvider.get_pool("FULLDATA")

        self.assertIs(pool, sentinel)
        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["port"], 3307)
        self.assertEqual(kwargs["connect_timeout"], 5)
        self.assertEqual(kwargs["read_timeout"], 7)
        for key in ("port", "connect_timeout", "read_timeout"):
            self.assertIs(type(kwargs[key]), int)
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["user"], "root")
        self.assertEqual(kwargs["pool_name"], "FULLDATA_pool")
        self.assertEqual(kwargs["pool_size"], 10)
        self.assertIs(kwargs["pool_reset_session"], True)

    def test_cached_pool_returned_without_second_construction(self):
        self.write_config()
        with self._patch_pool() as ctor:
            first = DatabaseProvider.get_pool("FULLDATA")
            second = DatabaseProvider.get_pool("FULLDATA")
        self.assertIs(first, second)
        self.assertEqual(ctor.call_count, 1)
        self.assertIs(DatabaseProvider._pools["FULLDATA"], first)

    def test_missing_section_raises_with_path(self):
        path = self.write_config(body="[DATABASE]\nhost = 127.0.0.1\n")
        with self.assertRaises(ConfigError) as ctx:
            DatabaseProvider.get_pool("FULLDATA")
        self.assertIn("FULLDATA", str(ctx.exception))
        self.assertIn(str(path), str(ctx.exception))
        self.assertEqual(DatabaseProvider._pools, {})

    def test_missing_file_raises(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")

    def test_constructor_error_wrapped_and_logged(self):
        self.write_config()
        with (
            self._patch_pool(side_effect=RuntimeError("bağlantı yok")) as ctor,
            mock.patch("src.database.logging.exception") as log_exc,
            self.assertRaises(ConnectionError) as ctx,
        ):
            DatabaseProvider.get_pool("FULLDATA")

        self.assertIn("FULLDATA", str(ctx.exception))
        self.assertIn("bağlantı yok", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)
        self.assertTrue(ctor.called)
        log_exc.assert_called_once()
        self.assertIn("FULLDATA", log_exc.call_args.args[0])
        self.assertEqual(DatabaseProvider._pools, {})

    def test_success_is_logged(self):
        self.write_config()
        with (
            self._patch_pool(return_value=object()),
            mock.patch("src.database.logging.info") as log_info,
        ):
            DatabaseProvider.get_pool("FULLDATA")
        log_info.assert_called_once()
        self.assertIn("FULLDATA", log_info.call_args.args[0])

    def test_pool_owned_keys_are_not_passed_to_pool(self):
        self.write_config(body="[FULLDATA]\nhost = 127.0.0.1\npool_size = 3\npool_name = ccc\n")
        with self._patch_pool() as ctor:
            DatabaseProvider.get_pool("FULLDATA")
        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["pool_size"], 10)
        self.assertEqual(kwargs["pool_name"], "FULLDATA_pool")

    def test_invalid_int_param_raises_config_error(self):
        self.write_config(body="[FULLDATA]\nport = abc\n")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("FULLDATA")

    def test_directory_config_raises_config_error(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir)
        with self.assertRaises(ConfigError):
            _load_config(str(self.tmpdir))

    def test_closeall_clears_pools_and_config(self):
        self.write_config()
        with self._patch_pool() as ctor:
            DatabaseProvider.get_pool("FULLDATA")
        DatabaseProvider.closeall()
        ctor.return_value.closeall.assert_called_once_with()
        self.assertEqual(DatabaseProvider._pools, {})
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)

    def test_legacy_pool_fallback_on_closeall(self):
        self.write_config()
        legacy = _LegacyPool()
        with self._patch_pool(return_value=legacy):
            DatabaseProvider.get_pool("FULLDATA")
        DatabaseProvider.closeall()
        self.assertEqual(legacy.removed, 1)

    def test_truthy_non_callable_closeall_falls_back(self):
        self.write_config("a.ini")
        legacy = _LegacyPool()
        legacy.closeall = "kapalı"
        with self._patch_pool(return_value=legacy):
            DatabaseProvider.get_pool("FULLDATA")
        DatabaseProvider.closeall()
        self.assertEqual(legacy.removed, 1)

    def test_two_threads_construct_single_pool(self):
        self.write_config()
        sentinel = object()
        barrier = threading.Barrier(2)
        results: list[object] = []
        errors: list[BaseException] = []

        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(DatabaseProvider.get_pool("FULLDATA"))
            except BaseException as exc:
                errors.append(exc)

        with self._patch_pool(return_value=sentinel) as ctor:
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertIs(results[0], sentinel)
        self.assertIs(results[1], sentinel)
        self.assertEqual(ctor.call_count, 1)
        self.assertEqual(DatabaseProvider._pools, {"FULLDATA": sentinel})


class TestGetConnection(_ProviderTestCase):
    def test_returns_pool_connection_when_pool_truthy(self):
        connection = object()
        pool = mock.Mock()
        pool.get_connection.return_value = connection
        with mock.patch.object(DatabaseProvider, "get_pool", return_value=pool):
            self.assertIs(DatabaseProvider.get_connection("FULLDATA"), connection)
        pool.get_connection.assert_called_once_with()

    def test_honours_pool_get_connection_errors(self):
        pool = mock.Mock()
        pool.get_connection.side_effect = RuntimeError("havuz tükendi")
        with (
            mock.patch.object(DatabaseProvider, "get_pool", return_value=pool),
            self.assertRaises(RuntimeError),
        ):
            DatabaseProvider.get_connection("FULLDATA")


if __name__ == "__main__":
    unittest.main()
