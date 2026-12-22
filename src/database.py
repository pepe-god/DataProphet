import configparser
import contextlib
import logging
import os
import threading
from typing import ClassVar

import mysql.connector.pooling

from .paths import CONFIG_ENV, CONFIG_PATH
from .utils import coerce_ints

# Havuz kurulumuna ait anahtarlar config dosyasından havuza geçmez
POOL_OWNED_KEYS = frozenset({"pool_name", "pool_size", "pool_reset_session"})


class ConfigError(RuntimeError):
    """Yapılandırma dosyası veya bölümü eksik olduğunda fırlatılır."""


def _config_path() -> str:
    """Etkin yapılandırma dosyası yolu (DATAPROPHET_CONFIG ile değiştirilebilir)."""
    return os.environ.get(CONFIG_ENV, str(CONFIG_PATH))


def _load_config(path: str) -> configparser.ConfigParser:
    """Yapılandırma dosyasını okur; dizin/okunamayan dosya ConfigError fırlatır."""
    if not os.path.isfile(path):
        raise ConfigError(f"Yapılandırma dosyası bulunamadı: {path}")
    config = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as handle:
            config.read_file(handle)
    except OSError as exc:
        raise ConfigError(f"Yapılandırma okunamadı: {path}: {exc}") from exc
    except configparser.Error as exc:
        # Ham satır içeriği sızdırmadan güvenli ayrıntı: sınıf adı + satır numaraları.
        lines = [
            entry[0]
            for entry in getattr(exc, "errors", ())
            if isinstance(entry, tuple) and entry and isinstance(entry[0], int)
        ]
        lineno = getattr(exc, "lineno", None)
        if isinstance(lineno, int):
            lines.append(lineno)
        detail = type(exc).__name__
        if lines:
            detail += f" (satır: {', '.join(str(n) for n in sorted(set(lines)))})"
        # Zincirlemek değil: uncaught traceback veya logging.exception, cause'daki
        # ham config satırını yeniden yazdırır.
        raise ConfigError(f"Yapılandırma okunamadı: {path}: {detail}") from None
    return config


def _db_params(config, section: str) -> dict:
    """Bölümü havuz parametrelerine çevirir; sayısal alanları doğrular."""
    values = {key: value for key, value in config[section].items() if key not in POOL_OWNED_KEYS}
    return coerce_ints(values, section, ConfigError)


def get_ui_port(key: str, default: int) -> int:
    """[UI] bölümünden web arayüzü portunu okur; tanımsızsa varsayılanı döndürür."""
    path = _config_path()
    if not os.path.isfile(path):
        return default
    config = _load_config(path)
    if "UI" not in config:
        return default
    raw = config.get("UI", key, fallback=str(default)).strip()
    try:
        port = int(raw)
    except ValueError as exc:
        raise ConfigError(f"UI portu geçersiz ({key}={raw!r})") from exc
    if not 1 <= port <= 65535:
        raise ConfigError(f"UI portu 1-65535 aralığında olmalı ({key}={port})")
    return port


def _close_pool(pool: object) -> None:
    """`closeall()` varsa onu, yoksa eski `_remove_connections()` yöntemini çağırır."""
    closer = getattr(pool, "closeall", None)
    if not callable(closer):
        closer = getattr(pool, "_remove_connections", None)
    if callable(closer):
        closer()


class DatabaseProvider:
    """Veritabanı bağlantı havuzlarını yöneten ortak sağlayıcı.

    Config ilk kullanımda bir kez yüklenir; yol değişikliği `closeall()` sonrası
    geçerli olur. Havuz sözlüğü tek kilitle korunur; kurulum bölüm kilidiyle yapılır.
    """

    _pools: ClassVar[dict[str, mysql.connector.pooling.MySQLConnectionPool]] = {}
    _section_locks: ClassVar[dict[str, threading.Lock]] = {}
    _config: ClassVar[configparser.ConfigParser | None] = None
    _config_path: ClassVar[str | None] = None
    _lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _load_locked(cls) -> tuple[configparser.ConfigParser, str]:
        """Kilit altında: config yoksa yükler."""
        config, path = cls._config, cls._config_path
        if config is None or path is None:
            path = _config_path()
            config = _load_config(path)
            cls._config = config
            cls._config_path = path
        return config, path

    @classmethod
    def _get_config(cls) -> tuple[configparser.ConfigParser, str]:
        with cls._lock:
            return cls._load_locked()

    @classmethod
    def has_database(cls, section: str) -> bool:
        """Bölüm var ve `database` değeri doluysa True döner."""
        config, _ = cls._get_config()
        return section in config and bool(config.get(section, "database", fallback="").strip())

    @classmethod
    def get_pool(cls, section: str) -> mysql.connector.pooling.MySQLConnectionPool:
        """Bölüm için tekil havuzu döndürür.

        Kurulum (yavaş, ağa çıkar) yalnız aynı bölüm için kilitlenir; farklı
        bölümler paralel kurulur. closeall() kurulum sırasında çalışırsa eski
        config ile kurulan havuz kapatılıp güncel config ile yeniden denenir.
        """
        pool = cls._pools.get(section)
        if pool is not None:
            return pool
        with cls._lock:
            lock = cls._section_locks.get(section)
            if lock is None:
                lock = cls._section_locks.setdefault(section, threading.Lock())
        with lock:
            while True:
                with cls._lock:
                    pool = cls._pools.get(section)
                    if pool is not None:
                        return pool
                    config, path = cls._load_locked()
                    if section not in config:
                        raise ConfigError(f"'{section}' bölümü yok: {path}")
                db_params = _db_params(config, section)
                try:
                    created = mysql.connector.pooling.MySQLConnectionPool(
                        pool_name=f"{section}_pool",
                        pool_size=10,
                        pool_reset_session=True,
                        **db_params,
                    )
                except Exception as e:
                    logging.exception(f"'{section}' havuzu oluşturulurken hata")
                    raise ConnectionError(f"'{section}' havuzu oluşturulamadı: {e}") from e
                with cls._lock:
                    if cls._config is config:
                        cls._pools[section] = created
                        logging.info(f"'{section}' için bağlantı havuzu oluşturuldu.")
                        return created
                # closeall() kurulum sırasında çalıştı: eski havuzu kapat, yeniden dene.
                with contextlib.suppress(Exception):
                    _close_pool(created)

    @classmethod
    def get_connection(cls, section: str):
        pool = cls.get_pool(section)
        return pool.get_connection()

    @classmethod
    def closeall(cls) -> None:
        """Tüm havuzları kapatır ve config önbelleğini sıfırlar."""
        with cls._lock:
            for pool in cls._pools.values():
                with contextlib.suppress(Exception):
                    _close_pool(pool)
            cls._pools.clear()
            cls._config = None
            cls._config_path = None
