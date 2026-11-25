import configparser
import contextlib
import logging
import os
import threading
from typing import ClassVar

import mysql.connector.pooling

from .paths import CONFIG_PATH

# Config'ten int'e çevrilerek havuza aktarılacak alanlar
INT_PARAMS = ("port", "connect_timeout", "read_timeout")
# Havuz kurulumuna ait anahtarlar config dosyasından havuza geçmez
POOL_OWNED_KEYS = frozenset({"pool_name", "pool_size", "pool_reset_session"})


class ConfigError(RuntimeError):
    """Yapılandırma dosyası veya bölümü eksik olduğunda fırlatılır."""


def _config_path() -> str:
    """Etkin yapılandırma dosyası yolu (DATAPROPHET_CONFIG ile değiştirilebilir)."""
    return os.environ.get("DATAPROPHET_CONFIG", str(CONFIG_PATH))


def _load_config(path: str) -> configparser.ConfigParser:
    """Yapılandırma dosyasını okur; dizin/okunamayan dosya ConfigError fırlatır."""
    if not os.path.isfile(path):
        raise ConfigError(f"Yapılandırma dosyası bulunamadı: {path}")
    config = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as handle:
            config.read_file(handle)
    except (OSError, configparser.Error) as exc:
        raise ConfigError(f"Yapılandırma okunamadı: {path}: {exc}") from exc
    return config


def _db_params(config, section: str) -> dict:
    """Bölümü havuz parametrelerine çevirir; sayısal alanları doğrular."""
    params: dict = {}
    for key, value in config[section].items():
        if key in POOL_OWNED_KEYS:
            continue
        if key in INT_PARAMS:
            try:
                params[key] = int(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"'{section}' bölümünde {key} sayı değil: {value!r}") from exc
        else:
            params[key] = value
    return params


def _close_pool(pool: object) -> None:
    """mysql-connector havuzu `closeall()` sunmaz; `_remove_connections()` kullanılır."""
    closer = getattr(pool, "closeall", None) or getattr(pool, "_remove_connections", None)
    if closer is not None:
        closer()


class DatabaseProvider:
    """Veritabanı bağlantı havuzlarını yöneten ortak sağlayıcı."""

    _pools: ClassVar[dict[tuple[str, str], mysql.connector.pooling.MySQLConnectionPool]] = {}
    _config: ClassVar[configparser.ConfigParser | None] = None
    _config_path: ClassVar[str | None] = None
    _config_lock: ClassVar[threading.Lock] = threading.Lock()
    _pools_lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _close_pools_for(cls, path: str) -> None:
        with cls._pools_lock:
            for (pool_path, section), pool in list(cls._pools.items()):
                if pool_path != path:
                    continue
                with contextlib.suppress(Exception):
                    _close_pool(pool)
                del cls._pools[(pool_path, section)]

    @classmethod
    def _get_config(cls) -> configparser.ConfigParser:
        """Config'i yol bazında önbellekler; yol değişince eski havuzları kapatır."""
        path = _config_path()
        with cls._config_lock:
            if cls._config is None or cls._config_path != path:
                if cls._config_path and cls._config_path != path:
                    cls._close_pools_for(cls._config_path)
                cls._config = _load_config(path)
                cls._config_path = path
            return cls._config

    @classmethod
    def get_pool(cls, section: str) -> mysql.connector.pooling.MySQLConnectionPool:
        """Yol+bölüm için tekil havuzu döndürür (çift kontrollü kilit)."""
        path = _config_path()
        config = cls._get_config()
        if section not in config:
            raise ConfigError(f"'{section}' bölümü yok: {path}")
        key = (path, section)
        pool = cls._pools.get(key)
        if pool is not None:
            return pool

        with cls._pools_lock:
            pool = cls._pools.get(key)
            if pool is not None:
                return pool

            db_params = _db_params(config, section)
            try:
                pool = mysql.connector.pooling.MySQLConnectionPool(
                    pool_name=f"{section}_pool",
                    pool_size=10,
                    pool_reset_session=True,
                    **db_params,
                )
            except Exception as e:
                logging.exception(f"'{section}' havuzu oluşturulurken hata")
                raise ConnectionError(f"'{section}' havuzu oluşturulamadı: {e}") from e

            cls._pools[key] = pool
            logging.info(f"'{section}' için bağlantı havuzu oluşturuldu.")
            return pool

    @classmethod
    def get_connection(cls, section: str):
        pool = cls.get_pool(section)
        return pool.get_connection()

    @classmethod
    def closeall(cls) -> None:
        """Tüm havuzları kapatır ve config önbelleğini sıfırlar."""
        with cls._pools_lock:
            for pool in cls._pools.values():
                with contextlib.suppress(Exception):
                    _close_pool(pool)
            cls._pools.clear()
            cls._config = None
            cls._config_path = None
