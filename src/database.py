import configparser
import logging
import os
import threading
from typing import ClassVar

import mysql.connector.pooling

from .paths import CONFIG_PATH

# Config'ten int'e çevrilerek havuza aktarılacak alanlar
INT_PARAMS = ("port", "connect_timeout", "read_timeout")


class ConfigError(RuntimeError):
    """Yapılandırma dosyası veya bölümü eksik olduğunda fırlatılır."""


def _config_path() -> str:
    """Etkin yapılandırma dosyası yolu (DATAPROPHET_CONFIG ile değiştirilebilir)."""
    return os.environ.get("DATAPROPHET_CONFIG", str(CONFIG_PATH))


def _load_config(path: str) -> configparser.ConfigParser:
    """Yapılandırma dosyasını okur; dosya yoksa ConfigError fırlatır."""
    if not os.path.exists(path):
        raise ConfigError(f"Yapılandırma dosyası bulunamadı: {path}")
    config = configparser.ConfigParser(interpolation=None)
    config.read(path, encoding="utf-8")
    return config


class DatabaseProvider:
    """Veritabanı bağlantı havuzlarını yöneten ortak sağlayıcı."""

    _pools: ClassVar[dict] = {}
    _config: ClassVar[configparser.ConfigParser | None] = None
    _config_path: ClassVar[str | None] = None
    _config_lock: ClassVar[threading.Lock] = threading.Lock()
    _pools_lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _get_config(cls) -> configparser.ConfigParser:
        """Config'i yol bazında önbellekler; başarısız okuma önbelleğe yazılmaz."""
        path = _config_path()
        with cls._config_lock:
            if cls._config is None or cls._config_path != path:
                cls._config = _load_config(path)
                cls._config_path = path
            return cls._config

    @classmethod
    def get_pool(cls, section: str) -> mysql.connector.pooling.MySQLConnectionPool:
        """Bölüm için tekil havuzu döndürür (çift kontrollü kilit)."""
        pool = cls._pools.get(section)
        if pool is not None:
            return pool

        path = _config_path()
        config = cls._get_config()
        if section not in config:
            raise ConfigError(f"'{section}' bölümü yok: {path}")

        with cls._pools_lock:
            pool = cls._pools.get(section)
            if pool is not None:
                return pool

            db_params = {
                key: int(value) if key in INT_PARAMS else value
                for key, value in config[section].items()
            }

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

            cls._pools[section] = pool
            logging.info(f"'{section}' için bağlantı havuzu oluşturuldu.")
            return pool

    @classmethod
    def get_connection(cls, section: str):
        pool = cls.get_pool(section)
        return pool.get_connection() if pool else None
