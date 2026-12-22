import configparser
import os
import tempfile
import threading
import traceback
import unittest
from pathlib import Path
from unittest import mock

from src.database import (
    ConfigError,
    DatabaseProvider,
    _config_path,
    _load_config,
    get_ui_port,
)
from src.paths import CONFIG_PATH


class _LegacyPool:
    """Yalnızca `_remove_connections()` sunan eski havuz."""

    def __init__(self):
        self.removed = 0

    def _remove_connections(self):
        self.removed += 1


class _FakePool:
    """`closeall()` çağrısını sayan sahte havuz."""

    def __init__(self, **_kwargs):
        self.closed = 0

    def closeall(self):
        self.closed += 1


class _RecordingLock:
    """Bölüm kilidi bekleyen iş parçacığını deterministik olarak yakalar."""

    def __init__(self):
        self._lock = threading.Lock()
        self.blocked = threading.Event()

    def __enter__(self):
        if not self._lock.acquire(blocking=False):
            self.blocked.set()
            self._lock.acquire()
        return self

    def __exit__(self, *_exc_info):
        self._lock.release()
        return False


class _ProviderTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = os.environ.get("DATAPROPHET_CONFIG")
        self._saved_pools = DatabaseProvider._pools
        self._saved_section_locks = DatabaseProvider._section_locks
        self._saved_config = DatabaseProvider._config
        self._saved_config_path = DatabaseProvider._config_path
        self._saved_lock = DatabaseProvider._lock

        # İzole et: canlı DB testlerinden kalan havuz/önbellek sonucu etkilemesin.
        DatabaseProvider._pools = {}
        DatabaseProvider._section_locks = {}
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
        DatabaseProvider._section_locks = self._saved_section_locks
        DatabaseProvider._config = self._saved_config
        DatabaseProvider._config_path = self._saved_config_path
        DatabaseProvider._lock = self._saved_lock

    def write_config(self, name="test.ini", body=None):
        path = self.tmpdir / name
        if body is None:
            body = "[data109m]\nhost = 127.0.0.1\n"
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
        path.write_text("[data109m]\npassword = %100\n", encoding="utf-8")
        config = _load_config(str(path))
        self.assertIsInstance(config, configparser.ConfigParser)
        self.assertEqual(config["data109m"]["password"], "%100")

    def test_malformed_ini_raises_sanitized_config_error(self):
        path = self.tmpdir / "bozuk.ini"
        path.write_text("[data109m\nhost = 127.0.0.1\n", encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            _load_config(str(path))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertIn(str(path), str(ctx.exception))
        self.assertIn("MissingSectionHeaderError", str(ctx.exception))
        self.assertIn("satır: 1", str(ctx.exception))
        self.assertNotIn("[data109m", str(ctx.exception))
        rendered = "".join(traceback.format_exception(ctx.exception))
        self.assertNotIn("[data109m", rendered)

    def test_malformed_ini_error_does_not_leak_offending_line(self):
        path = self.tmpdir / "sir.ini"
        path.write_text("[data109m]\npassword s3cr3t\n", encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            _load_config(str(path))
        message = str(ctx.exception)
        self.assertNotIn("s3cr3t", message)
        self.assertNotIn("password", message)
        self.assertIn(str(path), message)
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertIn("ParsingError", message)
        self.assertIn("satır: 2", message)
        rendered = "".join(traceback.format_exception(ctx.exception))
        self.assertNotIn("s3cr3t", rendered)
        self.assertNotIn("password", rendered)


class TestGetUiPort(_ProviderTestCase):
    def test_reads_configured_port(self):
        self.write_config(body="[UI]\nweb_port = 9090\n")
        self.assertEqual(get_ui_port("web_port", 8080), 9090)

    def test_uses_default_when_section_is_missing(self):
        self.write_config(body="[data109m]\nhost = 127.0.0.1\n")
        self.assertEqual(get_ui_port("web_port", 8080), 8080)

    def test_uses_default_when_key_is_missing(self):
        self.write_config(body="[UI]\nweb_port = 8080\n")
        self.assertEqual(get_ui_port("other_port", 8081), 8081)

    def test_db_port_default_does_not_leak_into_ui_port(self):
        self.write_config(body="[DEFAULT]\nport = 3307\n[UI]\n")
        self.assertEqual(get_ui_port("web_port", 8080), 8080)

    def test_uses_default_when_file_is_missing(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        self.assertEqual(get_ui_port("web_port", 8080), 8080)

    def test_accepts_boundary_ports(self):
        for value in ("1", "65535"):
            with self.subTest(value=value):
                self.write_config(body=f"[UI]\nweb_port = {value}\n")
                self.assertEqual(get_ui_port("web_port", 8080), int(value))

    def test_invalid_value_raises_config_error(self):
        self.write_config(body="[UI]\nweb_port = seksen\n")
        with self.assertRaisesRegex(ConfigError, "geçersiz"):
            get_ui_port("web_port", 8080)

    def test_malformed_config_does_not_leak_offending_line(self):
        path = self.write_config(body="[data109m]\npassword s3cr3t\n")
        with self.assertRaises(ConfigError) as ctx:
            get_ui_port("web_port", 8080)
        message = str(ctx.exception)
        self.assertNotIn("s3cr3t", message)
        self.assertNotIn("password", message)
        self.assertIn(str(path), message)
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertIn("ParsingError", message)
        self.assertIn("satır: 2", message)
        rendered = "".join(traceback.format_exception(ctx.exception))
        self.assertNotIn("s3cr3t", rendered)

    def test_out_of_range_values_raise_config_error(self):
        for value in ("0", "-1", "65536"):
            with self.subTest(value=value):
                self.write_config(body=f"[UI]\nweb_port = {value}\n")
                with self.assertRaisesRegex(ConfigError, "1-65535"):
                    get_ui_port("web_port", 8080)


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
        self.write_config("a.ini", "[data109m]\nhost = bir\n")
        first, _ = DatabaseProvider._get_config()
        self.assertEqual(first["data109m"]["host"], "bir")

        self.write_config("b.ini", "[data109m]\nhost = iki\n")
        still, _ = DatabaseProvider._get_config()
        self.assertEqual(still["data109m"]["host"], "bir")

        DatabaseProvider.closeall()
        config, path = DatabaseProvider._get_config()
        self.assertEqual(config["data109m"]["host"], "iki")
        self.assertEqual(path, str(self.tmpdir / "b.ini"))

    def test_has_database_requires_non_empty_database_value(self):
        self.write_config(body="[data109m]\nhost = 127.0.0.1\n")
        self.assertFalse(DatabaseProvider.has_database("data109m"))
        self.write_config(body="[data109m]\ndatabase = 109m\n")
        DatabaseProvider.closeall()
        self.assertTrue(DatabaseProvider.has_database("data109m"))
        self.assertFalse(DatabaseProvider.has_database("data101m"))
        self.write_config(body="[data109m]\ndatabase =   \n")
        DatabaseProvider.closeall()
        self.assertFalse(DatabaseProvider.has_database("data109m"))
        self.write_config(body="[DEFAULT]\ndatabase = 109m\n[data109m]\n")
        DatabaseProvider.closeall()
        self.assertTrue(DatabaseProvider.has_database("data109m"))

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
        self.assertIn("data109m", config)


class TestGetPool(_ProviderTestCase):
    def test_int_params_converted_and_pool_kwargs(self):
        self.write_config(
            body=(
                "[data109m]\n"
                "host = 127.0.0.1\n"
                "port = 3307\n"
                "connect_timeout = 5\n"
                "read_timeout = 7\n"
                "user = root\n"
            )
        )
        sentinel = object()
        with self._patch_pool(return_value=sentinel) as ctor:
            pool = DatabaseProvider.get_pool("data109m")

        self.assertIs(pool, sentinel)
        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["port"], 3307)
        self.assertEqual(kwargs["connect_timeout"], 5)
        self.assertEqual(kwargs["read_timeout"], 7)
        for key in ("port", "connect_timeout", "read_timeout"):
            self.assertIs(type(kwargs[key]), int)
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["user"], "root")
        self.assertEqual(kwargs["pool_name"], "data109m_pool")
        self.assertEqual(kwargs["pool_size"], 10)
        self.assertIs(kwargs["pool_reset_session"], True)

    def test_cached_pool_returned_without_second_construction(self):
        self.write_config()
        with self._patch_pool() as ctor:
            first = DatabaseProvider.get_pool("data109m")
            second = DatabaseProvider.get_pool("data109m")
        self.assertIs(first, second)
        self.assertEqual(ctor.call_count, 1)
        self.assertIs(DatabaseProvider._pools["data109m"], first)

    def test_missing_section_raises_with_path(self):
        path = self.write_config(body="[data101m]\nhost = 127.0.0.1\n")
        with self.assertRaises(ConfigError) as ctx:
            DatabaseProvider.get_pool("data109m")
        self.assertIn("data109m", str(ctx.exception))
        self.assertIn(str(path), str(ctx.exception))
        self.assertEqual(DatabaseProvider._pools, {})

    def test_missing_file_raises(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir / "yok.ini")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("data109m")

    def test_constructor_failure_releases_section_lock(self):
        self.write_config()
        calls: list[int] = []

        def make_pool(**_kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("ilk deneme")
            return _FakePool()

        with (
            self._patch_pool(side_effect=make_pool),
            mock.patch("src.database.logging.exception"),
        ):
            with self.assertRaises(ConnectionError):
                DatabaseProvider.get_pool("data109m")
            # Hata bölüm kilidini bırakmalı: sonraki çağrı yeniden kurabilmeli.
            results: list[object] = []
            retry = threading.Thread(
                target=lambda: results.append(DatabaseProvider.get_pool("data109m")),
                daemon=True,
            )
            retry.start()
            retry.join(timeout=5)

        self.assertFalse(retry.is_alive())
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0], _FakePool)
        self.assertEqual(len(calls), 2)

    def test_constructor_error_wrapped_and_logged(self):
        self.write_config()
        with (
            self._patch_pool(side_effect=RuntimeError("bağlantı yok")) as ctor,
            mock.patch("src.database.logging.exception") as log_exc,
            self.assertRaises(ConnectionError) as ctx,
        ):
            DatabaseProvider.get_pool("data109m")

        self.assertIn("data109m", str(ctx.exception))
        self.assertIn("bağlantı yok", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)
        self.assertTrue(ctor.called)
        log_exc.assert_called_once()
        self.assertIn("data109m", log_exc.call_args.args[0])
        self.assertEqual(DatabaseProvider._pools, {})

    def test_success_is_logged(self):
        self.write_config()
        with (
            self._patch_pool(return_value=object()),
            mock.patch("src.database.logging.info") as log_info,
        ):
            DatabaseProvider.get_pool("data109m")
        log_info.assert_called_once()
        self.assertIn("data109m", log_info.call_args.args[0])

    def test_pool_owned_keys_are_not_passed_to_pool(self):
        self.write_config(body="[data109m]\nhost = 127.0.0.1\npool_size = 3\npool_name = ccc\n")
        with self._patch_pool() as ctor:
            DatabaseProvider.get_pool("data109m")
        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["pool_size"], 10)
        self.assertEqual(kwargs["pool_name"], "data109m_pool")

    def test_invalid_int_param_raises_config_error(self):
        self.write_config(body="[data109m]\nport = abc\n")
        with self.assertRaises(ConfigError):
            DatabaseProvider.get_pool("data109m")

    def test_directory_config_raises_config_error(self):
        os.environ["DATAPROPHET_CONFIG"] = str(self.tmpdir)
        with self.assertRaises(ConfigError):
            _load_config(str(self.tmpdir))

    def test_closeall_clears_pools_and_config(self):
        self.write_config()
        with self._patch_pool() as ctor:
            DatabaseProvider.get_pool("data109m")
        DatabaseProvider.closeall()
        ctor.return_value.closeall.assert_called_once_with()
        self.assertEqual(DatabaseProvider._pools, {})
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)

    def test_legacy_pool_fallback_on_closeall(self):
        self.write_config()
        legacy = _LegacyPool()
        with self._patch_pool(return_value=legacy):
            DatabaseProvider.get_pool("data109m")
        DatabaseProvider.closeall()
        self.assertEqual(legacy.removed, 1)

    def test_closeall_isolates_pool_close_failures(self):
        failing = mock.Mock()
        failing.closeall.side_effect = RuntimeError("kapanamadı")
        healthy = _FakePool()
        DatabaseProvider._pools = {
            "data109m": failing,
            "GSMDATA": healthy,
            "ADRESSDATA": object(),
        }
        DatabaseProvider._config = configparser.ConfigParser()
        DatabaseProvider._config_path = "test.ini"

        DatabaseProvider.closeall()

        failing.closeall.assert_called_once_with()
        self.assertEqual(healthy.closed, 1)
        self.assertEqual(DatabaseProvider._pools, {})
        self.assertIsNone(DatabaseProvider._config)
        self.assertIsNone(DatabaseProvider._config_path)

    def test_truthy_non_callable_closeall_falls_back(self):
        self.write_config("a.ini")
        legacy = _LegacyPool()
        legacy.closeall = "kapalı"
        with self._patch_pool(return_value=legacy):
            DatabaseProvider.get_pool("data109m")
        DatabaseProvider.closeall()
        self.assertEqual(legacy.removed, 1)

    def test_same_section_race_waits_for_section_lock(self):
        self.write_config()
        lock = _RecordingLock()
        DatabaseProvider._section_locks["data109m"] = lock
        entered = threading.Event()
        release = threading.Event()
        results: list[object] = []

        def make_pool(**_kwargs):
            entered.set()
            release.wait(timeout=5)
            return _FakePool()

        def worker():
            results.append(DatabaseProvider.get_pool("data109m"))

        with self._patch_pool(side_effect=make_pool) as ctor:
            first = threading.Thread(target=worker)
            first.start()
            self.assertTrue(entered.wait(timeout=5))

            second = threading.Thread(target=worker)
            second.start()
            # İkinci iş parçacığı bölüm kilidinde beklemeli; ikinci kurulum başlamamalı.
            self.assertTrue(lock.blocked.wait(timeout=5))
            self.assertEqual(ctor.call_count, 1)

            release.set()
            first.join(timeout=5)
            second.join(timeout=5)

        self.assertEqual(len(results), 2)
        self.assertIs(results[0], results[1])
        self.assertEqual(ctor.call_count, 1)
        self.assertIs(DatabaseProvider._pools["data109m"], results[0])

    def test_construction_does_not_hold_lock_for_other_sections(self):
        self.write_config(body="[data109m]\nhost = h\n[GSMDATA]\nhost = g\n")
        started = threading.Event()
        release = threading.Event()
        other_done = threading.Event()
        errors: list[BaseException] = []

        def make_pool(**kwargs):
            if kwargs["pool_name"] == "data109m_pool":
                started.set()
                release.wait(timeout=5)
            return _FakePool()

        def worker(section, done=None):
            try:
                DatabaseProvider.get_pool(section)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if done is not None:
                    done.set()

        with self._patch_pool(side_effect=make_pool):
            first = threading.Thread(target=worker, args=("data109m",))
            second = threading.Thread(target=worker, args=("GSMDATA", other_done))
            first.start()
            self.assertTrue(started.wait(timeout=5))
            second.start()
            # data109m kurulumu sürerken GSMDATA bitebilmeli: kilit kurulumu kapsamaz.
            self.assertTrue(other_done.wait(timeout=5))
            release.set()
            first.join(timeout=5)
            second.join(timeout=5)

        self.assertEqual(errors, [])
        self.assertEqual(set(DatabaseProvider._pools), {"data109m", "GSMDATA"})

    def test_closeall_during_construction_retries_with_fresh_config(self):
        self.write_config(body="[data109m]\nhost = bir\n")
        hosts: list[str] = []
        instances: list[_FakePool] = []

        def make_pool(**kwargs):
            hosts.append(kwargs["host"])
            if len(hosts) > 3:
                raise AssertionError("closeall sonrası yeniden kurulum sınırı aşıldı")
            pool = _FakePool()
            instances.append(pool)
            if len(hosts) == 1:
                # Kurulum sürerken kapanış: ilk havuz saklanmamalı, yeni config okunmalı.
                self.write_config(body="[data109m]\nhost = iki\n")
                DatabaseProvider.closeall()
            return pool

        with self._patch_pool(side_effect=make_pool):
            pool = DatabaseProvider.get_pool("data109m")

        self.assertEqual(hosts, ["bir", "iki"])
        self.assertEqual(len(instances), 2)
        self.assertIs(DatabaseProvider._pools["data109m"], pool)
        self.assertEqual(instances[0].closed, 1)
        self.assertEqual(instances[1].closed, 0)


class TestGetConnection(_ProviderTestCase):
    def test_returns_pool_connection_when_pool_truthy(self):
        connection = object()
        pool = mock.Mock()
        pool.get_connection.return_value = connection
        with mock.patch.object(DatabaseProvider, "get_pool", return_value=pool):
            self.assertIs(DatabaseProvider.get_connection("data109m"), connection)
        pool.get_connection.assert_called_once_with()

    def test_honours_pool_get_connection_errors(self):
        boom = RuntimeError("havuz tükendi")
        pool = mock.Mock()
        pool.get_connection.side_effect = boom
        with (
            mock.patch.object(DatabaseProvider, "get_pool", return_value=pool),
            self.assertRaises(RuntimeError) as ctx,
        ):
            DatabaseProvider.get_connection("data109m")
        self.assertIs(ctx.exception, boom)


if __name__ == "__main__":
    unittest.main()
